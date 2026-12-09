#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Tests for the stock-kit flash scripts (frogger-build/stock-kit/) against a fake phone
# (fake-fastboot), and for frogger-build/make-stock-kit.sh against the real build in out/.
#
#   frogger-build/tests/stock-kit/run.sh                  all (builds a ~1 GB kit under
#                                                         /mnt/frogger/FroggerPro, then deletes it)
#   frogger-build/tests/stock-kit/run.sh --quick          flash-script tests only
#   frogger-build/tests/stock-kit/run.sh --check-kit DIR  kit checks on an existing kit
# STOCK_KIT_TEMPLATES=DIR runs the flash-script tests on other copies of the scripts.
set -uo pipefail

ROOT=/mnt/frogger/FroggerPro
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
TPL="${STOCK_KIT_TEMPLATES:-${HERE}/../../stock-kit}"
HOST="$ROOT/out/host/linux-x86/bin"
TEST_HOST="$HERE/../../../out/host/linux-x86/bin"
[ -x "$TEST_HOST/lpmake" ] || TEST_HOST="$HOST"
TEST_HOST="${FAKE_LP_BIN:-$TEST_HOST}"
OUT="$ROOT/out/target/product/FroggerPro"
STOCK="$ROOT/FroggerPro_C5.0-261021-1625-image-/flash_20261122_013500"
STOCK_DUMP="$ROOT/stock-dump-261021"
SCRIPTS=(flash-kernel.sh restore-stock-kernel.sh install-apps.sh)
KERNEL_SET=(boot init_boot vendor_boot dtbo recovery vendor_dlkm system_dlkm)
PHYSICAL_SET=(boot init_boot vendor_boot dtbo recovery)
STOCK_LOGICAL=(odm product system system_ext vendor)

MODE=all
KIT_UNDER_TEST=""
case "${1:-}" in
    "") ;;
    --quick) MODE=quick ;;
    --check-kit) MODE=check; KIT_UNDER_TEST="$(realpath "${2:?--check-kit needs a kit directory}")" ;;
    *) echo "usage: $0 [--quick | --check-kit DIR]" >&2; exit 2 ;;
esac

TMP=$(mktemp -d)
GEN_KIT=""
cleanup() { rm -rf "$TMP"; [ -z "$GEN_KIT" ] || rm -rf "$GEN_KIT"; }
trap cleanup EXIT
PASS=0
FAILED=()

# t <description> <function>: run one test in a subshell; show its output only if it fails.
t() {
    if ( "$2" ) > "$TMP/t.out" 2>&1; then
        PASS=$((PASS + 1))
        echo "ok    $1"
    else
        FAILED+=("$1")
        echo "FAIL  $1"
        sed 's/^/        /' "$TMP/t.out"
    fi
}
sha() { sha256sum < "$1" | cut -d' ' -f1; }

# ---------------------------------------------------------------- flash scripts, fake phone

mkimg() { printf '%s' "$2" > "$1" && truncate -s 4096 "$1"; }  # lpmake wants 4 KiB multiples

# A kit laid out like make-stock-kit.sh's, with tiny stand-in images; stock's logical images
# (odm, product, system, system_ext, vendor) sit outside it in <kit>.stock-images, as the real
# ones stay in the stock firmware directory.
mkkit() {
    local k="$1" s="$1.stock-images" p
    mkdir -p "$k"/kernel "$k"/stock "$k"/apps "$k"/extras "$s"
    for p in "${KERNEL_SET[@]}"; do
        mkimg "$k/kernel/$p.img" "kit $p"
        mkimg "$k/stock/$p.img" "stock $p"
    done
    mkimg "$k/kernel/vbmeta-disabled.img" "stock vbmeta, flags 3"
    mkimg "$k/stock/vbmeta.img" "stock vbmeta"
    for p in "${STOCK_LOGICAL[@]}"; do mkimg "$s/$p.img" "stock $p"; done
    printf 'KREL=6.6.0-test\nSTOCK_BUILD=C5.0-TEST\nSTOCK_IMAGES=%s\nLPMAKE=%s\n' "$s" "$TEST_HOST/lpmake" > "$k/kit.env"
    (cd "$s" && sha256sum "${STOCK_LOGICAL[@]/%/.img}") > "$k/stock-logical.sha256"
    for p in "${SCRIPTS[@]}"; do cp "$TPL/$p" "$k/$p" || return 1; done
    (cd "$k" && find kernel stock apps extras kit.env stock-logical.sha256 -type f | sort | xargs sha256sum > SHA256SUMS)
}

# A phone in the bootloader on slot a, both slots stock, then <state> on slot a:
#   stock  freshly flashed stock
#   half   what the first flash-kernel.sh run left on 2026-12-05: the kit's vbmeta, boot,
#          vendor_boot and dtbo, stock recovery, init_boot and dlkm partitions
#   nodlkm what the second run left: the kit's vbmeta and physical partitions, stock dlkm
#   kit    the whole kit kernel set
mkphone() {
    local ph="$1" k="$2" state="$3" s p d
    mkdir -p "$ph/part"
    echo bootloader > "$ph/mode"
    echo a > "$ph/slot"
    : > "$ph/log"
    for s in a b; do
        for p in "${KERNEL_SET[@]}"; do sha "$k/stock/$p.img" > "$ph/part/${p}_$s"; done
        sha "$k/stock/vbmeta.img" > "$ph/part/vbmeta_$s"
        for p in "${STOCK_LOGICAL[@]}"; do sha "$k.stock-images/$p.img" > "$ph/part/${p}_$s"; done
    done
    case "$state" in
        half) for p in boot vendor_boot dtbo; do sha "$k/kernel/$p.img" > "$ph/part/${p}_a"; done ;;
        nodlkm) for p in "${PHYSICAL_SET[@]}"; do sha "$k/kernel/$p.img" > "$ph/part/${p}_a"; done ;;
        kit) for p in "${KERNEL_SET[@]}"; do sha "$k/kernel/$p.img" > "$ph/part/${p}_a"; done ;;
    esac
    [ "$state" = stock ] || sha "$k/kernel/vbmeta-disabled.img" > "$ph/part/vbmeta_a"
    # As on the real phone (2026-12-05): stock recovery's fastbootd starts on the stock kernel
    # set only, and neither recovery's does on ours.
    echo "$(sha "$k/stock/recovery.img") $(sha "$k/stock/boot.img") $(sha "$k/stock/vendor_boot.img") $(sha "$k/stock/dtbo.img")" \
        > "$ph/fastbootd-ok"
}

fixture() {  # fixture <state>: sets k (kit) and ph (phone)
    k=$(mktemp -d "$TMP/kit.XXXX")
    ph=$(mktemp -d "$TMP/phone.XXXX")
    mkkit "$k" && mkphone "$ph" "$k" "$1"
}

# run <script> <typed answer>: output in $ph/out, exit status in $ph/rc
run() {
    ( cd "$k" && FASTBOOT="$HERE/fake-fastboot" ADB=false FAKE_PHONE="$ph" FAKE_LP_BIN="$TEST_HOST" timeout 60 "./$1" <<< "$2" ) \
        > "$ph/out" 2>&1
    echo $? > "$ph/rc"
}

expect_rc0() {
    [ "$(cat "$ph/rc")" = 0 ] && return 0
    echo "exit status $(cat "$ph/rc"); output:"
    sed 's/^/  /' "$ph/out"
    return 1
}
expect_mode() {
    [ "$(cat "$ph/mode")" = "$1" ] && return 0
    echo "phone ended in $(cat "$ph/mode"), expected $1"
    return 1
}
expect_part() {  # expect_part <partition> <kit-relative image>
    [ "$(cat "$ph/part/$1")" = "$(sha "$k/$2")" ] && return 0
    echo "$1 does not hold $2"
    return 1
}
expect_slot_a() {  # expect_slot_a kernel|stock: the kit's or stock's whole kernel set on slot a
    local p rc=0 vb=stock/vbmeta.img
    [ "$1" = kernel ] && vb=kernel/vbmeta-disabled.img
    for p in "${KERNEL_SET[@]}"; do expect_part "${p}_a" "$1/$p.img" || rc=1; done
    expect_part vbmeta_a "$vb" || rc=1
    return $rc
}
expect_slot_b_stock() {  # physical partitions only: a super flash empties slot b's logical ones
    local p rc=0
    for p in "${PHYSICAL_SET[@]}"; do expect_part "${p}_b" "stock/$p.img" || rc=1; done
    expect_part vbmeta_b stock/vbmeta.img || rc=1
    return $rc
}
expect_stock_logical_a() {
    local p rc=0
    for p in "${STOCK_LOGICAL[@]}"; do
        [ "$(cat "$ph/part/${p}_a")" = "$(sha "$k.stock-images/$p.img")" ] || { echo "${p}_a is not stock's $p.img"; rc=1; }
    done
    return $rc
}
expect_no_super_left() {
    local f
    for f in "$k"/super-flash-*.img; do [ -e "$f" ] && { echo "left $(basename "$f") behind"; return 1; }; done
    return 0
}

test_flash_fresh_stock() {
    fixture stock || return 1
    run flash-kernel.sh FLASH
    expect_rc0 && expect_slot_a kernel && expect_stock_logical_a && expect_slot_b_stock && expect_no_super_left
}
test_flash_after_failed_first_run() {
    fixture half || return 1
    run flash-kernel.sh FLASH
    expect_rc0 && expect_slot_a kernel && expect_stock_logical_a && expect_slot_b_stock
}
test_flash_after_failed_second_run() {
    fixture nodlkm || return 1
    run flash-kernel.sh FLASH
    expect_rc0 && expect_slot_a kernel && expect_stock_logical_a && expect_slot_b_stock
}
test_flash_never_uses_fastbootd() {
    fixture stock || return 1
    run flash-kernel.sh FLASH
    if grep -n 'reboot fastboot' "$ph/log"; then echo "^ fastbootd does not start on our kernel"; return 1; fi
    grep -q ' flash super ' "$ph/log" || { echo "super never flashed; log:"; sed 's/^/  /' "$ph/log"; return 1; }
}
test_flash_refuses_changed_stock_images() {
    fixture stock || return 1
    mkimg "$k.stock-images/system.img" "some other system"
    run flash-kernel.sh FLASH
    [ "$(cat "$ph/rc")" != 0 ] || { echo "exited 0 with a stock system.img the kit never saw"; return 1; }
    if grep -n ' flash ' "$ph/log"; then echo "^ flashed with unverified stock images"; return 1; fi
}
test_flash_ends_in_bootloader() {
    fixture stock || return 1
    run flash-kernel.sh FLASH
    expect_rc0 && expect_mode bootloader
}
test_flash_avoids_fastboot37_pitfalls() {
    fixture stock || return 1
    run flash-kernel.sh FLASH
    if grep -nE 'wait-for-device|--disable-veri' "$ph/log"; then
        echo "^ fastboot 37 has no wait-for-device and fails on --disable-verity/--disable-verification"
        return 1
    fi
    grep -q ' flash vbmeta' "$ph/log" || { echo "vbmeta never flashed"; return 1; }
}
test_flash_needs_flash_typed() {
    fixture stock || return 1
    run flash-kernel.sh no
    [ "$(cat "$ph/rc")" != 0 ] || { echo "exited 0 without FLASH"; return 1; }
    if grep -n ' flash ' "$ph/log"; then echo "^ flashed without FLASH typed"; return 1; fi
}
test_restore_from_kit() {
    fixture kit || return 1
    run restore-stock-kernel.sh RESTORE
    expect_rc0 && expect_slot_a stock && expect_mode bootloader
}
test_restore_after_failed_first_run() {
    fixture half || return 1
    run restore-stock-kernel.sh RESTORE
    expect_rc0 && expect_slot_a stock && expect_mode bootloader
}

# ---------------------------------------------------------------- generated kit, real images

hdr() {  # hdr <boot image> <field>: a header field as unpack_bootimg prints it
    "$HOST/unpack_bootimg" --boot_img "$1" --out "$(mktemp -d "$TMP/u.XXXX")" | sed -n "s/^$2: //p"
}
ramdisk() {  # ramdisk <boot image> <out.cpio>
    local d
    d=$(mktemp -d "$TMP/rd.XXXX")
    "$HOST/unpack_bootimg" --boot_img "$1" --out "$d" > /dev/null && "$HOST/lz4" -dc "$d/ramdisk" > "$2"
}
prop() { sed -n "s/^$2=//p" "$1" | tail -n 1; }

check_versions_pinned_to_stock() {
    local K="$KIT_UNDER_TEST" osv spl i rc=0 got
    osv=$(hdr "$STOCK/init_boot.img" "os version")
    spl=$(hdr "$STOCK/init_boot.img" "os patch level")
    [ -n "$osv" ] && [ -n "$spl" ] || { echo "could not read stock init_boot's header"; return 1; }
    for i in init_boot recovery; do
        [ -f "$K/kernel/$i.img" ] || { echo "kernel/$i.img missing"; rc=1; continue; }
        got="$(hdr "$K/kernel/$i.img" "os version") / $(hdr "$K/kernel/$i.img" "os patch level")"
        [ "$got" = "$osv / $spl" ] || { echo "kernel/$i.img reports $got, stock $osv / $spl"; rc=1; }
    done
    got=$(hdr "$K/kernel/boot.img" "os version")
    [ "$got" = None ] || { echo "kernel/boot.img reports os version $got, stock boot has none"; rc=1; }
    return $rc
}
check_recovery_props_pinned_to_stock() {
    local K="$KIT_UNDER_TEST" c="$TMP/kit-recovery.cpio" f kv key want got rc=0
    local -A seen=()
    [ -f "$K/kernel/recovery.img" ] || { echo "kernel/recovery.img missing"; return 1; }
    ramdisk "$K/kernel/recovery.img" "$c" || return 1
    for f in prop.default system/etc/prop.default; do
        python3 -I "$HERE/cpio-cat.py" "$c" "$f" > "$TMP/props" || continue
        for kv in "ro.build.version.release=$(prop "$STOCK_DUMP/system/build.prop" ro.build.version.release)" \
                  "ro.build.version.security_patch=$(prop "$STOCK_DUMP/system/build.prop" ro.build.version.security_patch)" \
                  "ro.vendor.build.security_patch=$(prop "$STOCK_DUMP/vendor/build.prop" ro.vendor.build.security_patch)"; do
            key=${kv%%=*}
            want=${kv#*=}
            got=$(prop "$TMP/props" "$key")
            [ -n "$got" ] || continue
            seen[$key]=1
            [ "$got" = "$want" ] || { echo "$f: $key=$got, stock $want"; rc=1; }
        done
    done
    for key in ro.build.version.release ro.build.version.security_patch ro.vendor.build.security_patch; do
        [ -n "${seen[$key]:-}" ] || { echo "$key is not set in the recovery ramdisk"; rc=1; }
    done
    return $rc
}
check_recovery_has_fastbootd_for_kit_kernel() {
    local K="$KIT_UNDER_TEST" c="$TMP/kit-recovery-m.cpio" krel m vm n=0 rc=0
    [ -f "$K/kernel/recovery.img" ] || { echo "kernel/recovery.img missing"; return 1; }
    ramdisk "$K/kernel/recovery.img" "$c" || return 1
    python3 -I "$HERE/cpio-cat.py" "$c" system/bin/fastbootd > /dev/null \
        || { echo "no system/bin/fastbootd in the recovery ramdisk"; rc=1; }
    krel=$(sed -n 's/^KREL=//p' "$K/kit.env")
    for m in $(python3 -I "$HERE/cpio-cat.py" "$c" --list lib/modules/ | grep '\.ko$'); do
        python3 -I "$HERE/cpio-cat.py" "$c" "$m" > "$TMP/m.ko"
        vm=$(modinfo -F vermagic "$TMP/m.ko" | cut -d' ' -f1)
        n=$((n + 1))
        [ "$vm" = "$krel" ] || { echo "$m is built for $vm, the kit kernel is $krel"; rc=1; }
    done
    [ "$n" -gt 0 ] || { echo "no kernel modules in the recovery ramdisk"; rc=1; }
    return $rc
}
check_only_headers_and_props_changed() {
    local K="$KIT_UNDER_TEST" a b
    [ -f "$K/kernel/init_boot.img" ] && [ -f "$K/kernel/recovery.img" ] || { echo "kernel/init_boot.img or recovery.img missing"; return 1; }
    a=$(mktemp -d "$TMP/a.XXXX")
    b=$(mktemp -d "$TMP/b.XXXX")
    "$HOST/unpack_bootimg" --boot_img "$OUT/init_boot.img" --out "$a/ib" > /dev/null
    "$HOST/unpack_bootimg" --boot_img "$K/kernel/init_boot.img" --out "$b/ib" > /dev/null
    cmp "$a/ib/ramdisk" "$b/ib/ramdisk" || { echo "kit init_boot ramdisk is not the build's"; return 1; }
    "$HOST/unpack_bootimg" --boot_img "$OUT/recovery.img" --out "$a/rec" > /dev/null
    "$HOST/unpack_bootimg" --boot_img "$K/kernel/recovery.img" --out "$b/rec" > /dev/null
    cmp -n "$(stat -c %s "$a/rec/ramdisk")" "$a/rec/ramdisk" "$b/rec/ramdisk" \
        || { echo "kit recovery ramdisk does not start with the build's recovery ramdisk"; return 1; }
}
check_super_inputs() {
    local K="$KIT_UNDER_TEST" s l p
    s=$(sed -n 's/^STOCK_IMAGES=//p' "$K/kit.env")
    l=$(sed -n 's/^LPMAKE=//p' "$K/kit.env")
    [ -x "$l" ] || { echo "kit.env LPMAKE='$l' is not executable"; return 1; }
    [ -f "$K/stock-logical.sha256" ] || { echo "stock-logical.sha256 missing"; return 1; }
    for p in "${STOCK_LOGICAL[@]}"; do
        grep -q " $p.img\$" "$K/stock-logical.sha256" || { echo "$p.img not in stock-logical.sha256"; return 1; }
    done
    (cd "$s" && sha256sum -c --quiet "$K/stock-logical.sha256") || { echo "stock images in '$s' do not match"; return 1; }
}
check_stock_images_and_scripts() {
    local K="$KIT_UNDER_TEST" i rc=0
    for i in "${KERNEL_SET[@]}" vbmeta; do
        cmp -s "$K/stock/$i.img" "$STOCK/$i.img" || { echo "stock/$i.img is not stock's"; rc=1; }
    done
    for i in "${SCRIPTS[@]}"; do
        cmp -s "$K/$i" "${HERE}/../../stock-kit/$i" || { echo "$i is not frogger-build/stock-kit/$i"; rc=1; }
    done
    (cd "$K" && sha256sum -c --quiet SHA256SUMS) || rc=1
    return $rc
}

# ---------------------------------------------------------------- run

if [ "$MODE" != check ]; then
    echo "== flash scripts ($TPL) on a fake phone"
    t "flash-kernel: fresh stock phone gets the kit kernel set on its slot, other slot untouched" test_flash_fresh_stock
    t "flash-kernel: phone left by the failed first run (stock recovery, kit kernel) finishes" test_flash_after_failed_first_run
    t "flash-kernel: phone left by the failed second run (kit physical set, stock dlkm) finishes" test_flash_after_failed_second_run
    t "flash-kernel: never reboots into fastbootd; logical partitions go in as one super from the bootloader" test_flash_never_uses_fastbootd
    t "flash-kernel: stock images that differ from the kit's record: nothing flashed" test_flash_refuses_changed_stock_images
    t "flash-kernel: ends in the bootloader" test_flash_ends_in_bootloader
    t "flash-kernel: no wait-for-device, no --disable-verity/--disable-verification" test_flash_avoids_fastboot37_pitfalls
    t "flash-kernel: flashes nothing unless FLASH is typed" test_flash_needs_flash_typed
    t "restore-stock-kernel: phone with the kit gets every stock image back, ends in the bootloader" test_restore_from_kit
    t "restore-stock-kernel: phone left by the failed first run gets stock back" test_restore_after_failed_first_run
fi

if [ "$MODE" = all ]; then
    GEN_KIT="$ROOT/stock-kit-test.$$"
    echo "== make-stock-kit.sh --out $GEN_KIT"
    if "$ROOT/frogger-build/make-stock-kit.sh" --out "$GEN_KIT" > "$TMP/gen.out" 2>&1; then
        KIT_UNDER_TEST="$GEN_KIT"
        PASS=$((PASS + 1))
        echo "ok    make-stock-kit.sh builds a kit"
    else
        FAILED+=("make-stock-kit.sh builds a kit")
        echo "FAIL  make-stock-kit.sh builds a kit"
        tail -n 15 "$TMP/gen.out" | sed 's/^/        /'
    fi
fi

if [ -n "$KIT_UNDER_TEST" ]; then
    echo "== kit $KIT_UNDER_TEST"
    t "kit: init_boot and recovery report stock's Android version and patch level, boot none" check_versions_pinned_to_stock
    t "kit: recovery's release and security-patch props are stock's" check_recovery_props_pinned_to_stock
    t "kit: recovery has fastbootd and its modules are built for the kit kernel" check_recovery_has_fastbootd_for_kit_kernel
    t "kit: init_boot keeps the build's ramdisk; recovery keeps it and appends an overlay" check_only_headers_and_props_changed
    t "kit: kit.env and stock-logical.sha256 point at the stock logical images and lpmake" check_super_inputs
    t "kit: stock/ holds stock's images, scripts are frogger-build/stock-kit's, SHA256SUMS verifies" check_stock_images_and_scripts
fi

echo
echo "$PASS passed, ${#FAILED[@]} failed"
[ "${#FAILED[@]}" -eq 0 ]
