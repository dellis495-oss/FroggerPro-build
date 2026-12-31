#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Packages Ryū KaeruOS Android 17 (Slot A) + Ryu Linux Phosh (Slot B) into ONE
# self-contained, locked-bootloader-safe (AVB Yellow state) release bundle:
#
#   RyuKaeruOS-DualBoot-<ver>-FroggerPro-<YYYYMMDD>.tar.zst
#     ├── SHA256SUMS
#     ├── README.txt
#     ├── pkmd.bin               (AVB RSA-4096 public key matching BOTH Slot A & Slot B)
#     ├── install-dualboot.sh    (standalone user flasher + safe --lock flow; needs ONLY fastboot)
#     ├── android-slot-a/        (9 signed Slot A physical images)
#     ├── linux-slot-b/          (9 signed Slot B physical images)
#     ├── radio/                 (A/B radio firmware from vendor/nothing/FroggerPro/radio)
#     └── super-dualboot.img     (pre-built sparse lpmake super: Android Slot A + ryu_rootfs)
#
# Hard cryptographic lock-safety gate: refuses to pack unless BOTH Slot A and Slot B
# pass `avbtool verify_image --follow_chain_partitions --key pkmd.bin`, both have
# `Flags: 0`, and both share the exact same rollback index.
#
# Usage:
#   frogger-build/package-dualboot-release.sh [--check] [--private] [--ryu-dir DIR] [--out-dir DIR] [--version VER]
#
# A Linux image without PUBLIC.txt holds its owner's login hash and phone calibration. It is only
# packed with --private, and the archive is then named ...-PRIVATE.tar.zst. Never upload that one.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/out/target/product/FroggerPro"
RYU_ROOT="${RYU_ROOT:-/run/media/reaper/FroggerPro/ryu-linux}"
RADIO_DIR="$ROOT/vendor/nothing/FroggerPro/radio"
AVB="$ROOT/out/host/linux-x86/bin/avbtool"
LPMAKE="$ROOT/out/host/linux-x86/bin/lpmake"
AVB_KEY="${AVB_KEY:-$ROOT/vendor/lineage-priv/keys/avb_rsa4096.pem}"

CHECK_ONLY=0
PRIVATE=""
RYU_DIR=""
REL_OUT="$ROOT/frogger-build/releases"
VER=""

while [ $# -gt 0 ]; do
    case "$1" in
        --check)   CHECK_ONLY=1 ;;
        --private) PRIVATE=-PRIVATE ;;
        --ryu-dir) RYU_DIR="${2:?--ryu-dir requires a dir}"; shift ;;
        --out-dir) REL_OUT="${2:?--out-dir requires a dir}"; shift ;;
        --version) VER="${2:?--version requires a string}"; shift ;;
        -h|--help) sed -n '2,28p' "$0"; exit 0 ;;
        *)         echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

fail() { echo "LOCK-GATE FAIL: $*" >&2; exit 1; }
ok()   { echo "  ok  $*"; }

[ -x "$AVB" ]     || fail "avbtool missing ($AVB)"
[ -x "$LPMAKE" ]  || fail "lpmake missing ($LPMAKE)"
[ -f "$AVB_KEY" ] || fail "private AVB key missing ($AVB_KEY)"

if [ -z "$RYU_DIR" ]; then
    RYU_DIR="$(ls -dt "$RYU_ROOT"/images/ryu-linux-* 2>/dev/null | head -n1 || true)"
fi
[ -n "$RYU_DIR" ] && [ -d "$RYU_DIR" ] || fail "no Ryu Linux image bundle found (pass --ryu-dir)"
[ -n "$PRIVATE" ] || [ -f "$RYU_DIR/PUBLIC.txt" ] ||
    fail "$RYU_DIR is not a public image: it can hold your login hash and this phone's calibration (--private packs it for yourself)"

if [ -z "$VER" ]; then
    VER="$(sed -n 's/^ro\.kaeru\.version=//p' "$OUT/product/etc/build.prop" "$OUT/system/build.prop" 2>/dev/null | head -n1 || true)"
    [ -n "$VER" ] || fail "cannot read the Android version from $OUT (pass --version)"
fi

echo "========================================================================"
echo "  [1/4] Android Slot A Release Preflight"
echo "========================================================================"
"$ROOT/frogger-build/flash-lineage.sh" --check

echo
echo "========================================================================"
echo "  [2/4] Cryptographic Dual-Slot Lock-Safety Gate (AVB Yellow State)"
echo "========================================================================"
TMPWORK="$(mktemp -d "${TMPDIR:-/tmp}/kaeru-dualboot-pkg.XXXXXX")"
trap 'rm -rf "$TMPWORK"' EXIT

PKMD="$TMPWORK/pkmd.bin"
"$AVB" extract_public_key --key "$AVB_KEY" --output "$PKMD"
PK_SHA="$(sha256sum "$PKMD" | awk '{print $1}')"
PK_SHA1="$(sha1sum "$PKMD" | awk '{print $1}')"
ok "extracted pkmd.bin (sha256: ${PK_SHA:0:16}..., sha1: ${PK_SHA1:0:16}...)"

# Verify Slot A against pkmd.bin
FLAGS_A="$("$AVB" info_image --image "$OUT/vbmeta.img" | awk '/^Flags:/{print $2; exit}')"
RB_A="$("$AVB" info_image --image "$OUT/vbmeta.img" | awk '/^Rollback Index:/{print $3; exit}')"
KEY_A="$("$AVB" info_image --image "$OUT/vbmeta.img" | awk '/^Public key \(sha1\):/{print $4; exit}')"
[ "$FLAGS_A" = "0" ] || fail "Slot A vbmeta.img Flags=$FLAGS_A (must be 0 for locked bootloader!)"
[ "$KEY_A" = "$PK_SHA1" ] || fail "Slot A public key ($KEY_A) != pkmd.bin ($PK_SHA1)"
(cd "$OUT" && "$AVB" verify_image --image vbmeta.img --follow_chain_partitions >/dev/null) \
    || fail "Slot A AVB chain failed verification"
ok "Slot A (Android) AVB chain verified against pkmd.bin (Flags=0, Rollback=$RB_A)"

# The installer below only writes super, so a ryu_linux bundle would leave slot B without a root.
if [ -f "$RYU_DIR/LAYOUT.txt" ] && [ "$(<"$RYU_DIR/LAYOUT.txt")" != super ]; then
    fail "$RYU_DIR uses the $(<"$RYU_DIR/LAYOUT.txt") layout; release bundles only support Linux inside super"
fi

# Checksums, GPT and a readable ext4 root: an encrypted root holds somebody's own files.
python3 "$ROOT/frogger-build/dualboot_bundle.py" auto "$RYU_ROOT" "$ROOT/frogger-build/local-builds" \
    --directory "$RYU_DIR" >/dev/null || fail "$RYU_DIR is not a complete, unencrypted Linux bundle"

# Verify Slot B against the EXACT SAME pkmd.bin
for p in boot init_boot vendor_boot dtbo pvmfw recovery vbmeta vbmeta_system vbmeta_vendor ryu-linux-rootfs; do
    [ -f "$RYU_DIR/$p.img" ] || fail "missing $RYU_DIR/$p.img"
done
FLAGS_B="$("$AVB" info_image --image "$RYU_DIR/vbmeta.img" | awk '/^Flags:/{print $2; exit}')"
RB_B="$("$AVB" info_image --image "$RYU_DIR/vbmeta.img" | awk '/^Rollback Index:/{print $3; exit}')"
KEY_B="$("$AVB" info_image --image "$RYU_DIR/vbmeta.img" | awk '/^Public key \(sha1\):/{print $4; exit}')"
[ "$FLAGS_B" = "0" ] || fail "Slot B vbmeta.img Flags=$FLAGS_B (must be 0 for locked bootloader!)"
[ "$RB_A" = "$RB_B" ] || fail "Rollback mismatch: Slot A=$RB_A vs Slot B=$RB_B"
[ "$KEY_B" = "$PK_SHA1" ] || fail "Slot B public key ($KEY_B) != pkmd.bin ($PK_SHA1)"
(cd "$RYU_DIR" && "$AVB" verify_image --image vbmeta.img --follow_chain_partitions >/dev/null) \
    || fail "Slot B (Ryu Linux) AVB chain failed verification"
ok "Slot B (Ryu Linux) AVB chain verified against SAME pkmd.bin (Flags=0, Rollback=$RB_B)"

echo
echo "========================================================================"
echo "  [3/4] Combined super Sizing Check (Android Slot A + ryu_rootfs)"
echo "========================================================================"
SUPER_DEV_SIZE=9663676416
GROUP_MAX=9659482112
img_size() {
    python3 - "$1" <<'PY'
import struct, sys
with open(sys.argv[1], "rb") as f:
    h = f.read(28)
if len(h) >= 28 and struct.unpack("<I", h[:4])[0] == 0xed26ff3a:
    _, _, _, _, _, bsz, tblk = struct.unpack("<IHHHHII", h[:20])
    print(bsz * tblk)
else:
    import os
    print(os.path.getsize(sys.argv[1]))
PY
}

LOGICAL=(system system_ext product vendor odm system_dlkm vendor_dlkm)
ANDROID_TOTAL=0
for p in "${LOGICAL[@]}"; do
    sz="$(img_size "$OUT/$p.img")"
    [ "$sz" -gt 0 ] || fail "bad size for $OUT/$p.img"
    ANDROID_TOTAL=$((ANDROID_TOTAL + sz))
done
RYU_RAW_SIZE="$(stat -c %s "$RYU_DIR/ryu-linux-rootfs.img")"
ALIGN=$((4 * 1024 * 1024))
RYU_PART_SIZE=$(( ((RYU_RAW_SIZE + ALIGN - 1) / ALIGN) * ALIGN ))
COMBINED_TOTAL=$((ANDROID_TOTAL + RYU_PART_SIZE))
FREE_MIB=$(( (GROUP_MAX - COMBINED_TOTAL) / 1048576 ))
echo "  Android slot A: $((ANDROID_TOTAL / 1048576)) MiB"
echo "  Ryu Linux root: $((RYU_PART_SIZE / 1048576)) MiB"
echo "  Combined super: $((COMBINED_TOTAL / 1048576)) / $((GROUP_MAX / 1048576)) MiB (${FREE_MIB} MiB free)"
[ "$COMBINED_TOTAL" -le "$GROUP_MAX" ] || fail "combined super exceeds capacity!"
ok "combined super fits cleanly with ${FREE_MIB} MiB headroom"

if [ "$CHECK_ONLY" -eq 1 ]; then
    echo
    echo "== Lock-Safe Dual-Boot Package Check PASSED (no archive written). =="
    exit 0
fi

echo
echo "========================================================================"
echo "  [4/4] Staging & Packing Release Bundle"
echo "========================================================================"
STAMP="$(date +%Y%m%d)"
BUNDLE_NAME="RyuKaeruOS-DualBoot-${VER}-FroggerPro-${STAMP}${PRIVATE}"
STAGE="$TMPWORK/$BUNDLE_NAME"
mkdir -p "$STAGE/android-slot-a" "$STAGE/linux-slot-b" "$STAGE/radio" "$REL_OUT"

cp "$PKMD" "$STAGE/pkmd.bin"

for p in boot init_boot vendor_boot dtbo pvmfw recovery vbmeta vbmeta_system vbmeta_vendor; do
    cp --reflink=auto "$OUT/$p.img" "$STAGE/android-slot-a/$p.img"
    cp --reflink=auto "$RYU_DIR/$p.img" "$STAGE/linux-slot-b/$p.img"
done

if [ -d "$RADIO_DIR" ]; then
    for rimg in "$RADIO_DIR"/*.img; do
        [ -f "$rimg" ] || continue
        base="$(basename "$rimg")"
        [ "$base" = "pvmfw.img" ] && continue
        cp --reflink=auto "$rimg" "$STAGE/radio/$base"
    done
    ok "bundled $(ls "$STAGE/radio"/*.img 2>/dev/null | wc -l) radio firmware image(s)"
fi

echo "  Building sparse super-dualboot.img with lpmake..."
lp_args=(
    --metadata-size 65536 --super-name super --metadata-slots 3 --virtual-ab
    --device "super:$SUPER_DEV_SIZE"
    --group "qualcomm_dynamic_partitions_a:$GROUP_MAX"
    --group "qualcomm_dynamic_partitions_b:$GROUP_MAX"
)
for p in "${LOGICAL[@]}"; do
    sz="$(img_size "$OUT/$p.img")"
    lp_args+=(
        --partition "${p}_a:readonly:${sz}:qualcomm_dynamic_partitions_a"
        --image "${p}_a=$OUT/$p.img"
        --partition "${p}_b:readonly:0:qualcomm_dynamic_partitions_b"
    )
done
lp_args+=(
    --partition "ryu_rootfs:none:${RYU_PART_SIZE}:default"
    --image "ryu_rootfs=$RYU_DIR/ryu-linux-rootfs.img"
)
"$LPMAKE" "${lp_args[@]}" --sparse --output "$STAGE/super-dualboot.img" \
    || fail "lpmake failed building super-dualboot.img"
ok "built sparse super-dualboot.img ($(du -h "$STAGE/super-dualboot.img" | cut -f1))"

# Write standalone user installer (requires ONLY fastboot!)
cat > "$STAGE/install-dualboot.sh" <<'INSTALLER'
#!/usr/bin/env bash
# Standalone Dual-Boot Flasher & Safe Bootloader Locker for Nothing Phone (4a) Pro (FroggerPro)
#   Slot A: Ryū KaeruOS Android 17
#   Slot B: Ryu Linux (Phosh)
#
# Usage:
#   ./install-dualboot.sh --check
#   ./install-dualboot.sh --flash [--wipe] [--skip-radio] [--boot-linux]
#   ./install-dualboot.sh --lock
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE=""
WIPE=0
SKIP_RADIO=0
BOOT_LINUX=0

while [ $# -gt 0 ]; do
    case "$1" in
        --check)      MODE="check" ;;
        --flash)      MODE="flash" ;;
        --lock)       MODE="lock" ;;
        --wipe)       WIPE=1 ;;
        --skip-radio) SKIP_RADIO=1 ;;
        --boot-linux) BOOT_LINUX=1 ;;
        -h|--help)    sed -n '2,12p' "$0"; exit 0 ;;
        *)            echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

[ -n "$MODE" ] || { sed -n '2,12p' "$0"; exit 2; }
die() { echo "ERROR: $*" >&2; exit 1; }

echo "== Verifying SHA256SUMS of all dual-boot images =="
(cd "$HERE" && sha256sum -c SHA256SUMS --quiet) || die "SHA-256 verification failed! Do NOT flash or lock."
echo "  ok  all images match SHA256SUMS"
[ "$MODE" = "check" ] && exit 0

command -v fastboot >/dev/null 2>&1 || die "fastboot not found in PATH"
[ "$(fastboot devices | grep -c fastboot)" -eq 1 ] || die "connect exactly one device in fastboot bootloader mode"
PRODUCT="$(fastboot getvar product 2>&1 | tr -d '\r' | awk '/^product:/{print $2; exit}')"
[ "${PRODUCT,,}" = froggerpro ] || die "this is '${PRODUCT:-unknown}', not a Nothing Phone (4a) Pro (FroggerPro)"

if [ "$MODE" = "flash" ]; then
    UNLOCKED="$(fastboot getvar unlocked 2>&1 | tr -d '\r' | awk '/unlocked:/{print $2; exit}')"
    [ "$UNLOCKED" = "yes" ] || die "bootloader must be unlocked before flashing (got '${UNLOCKED:-unknown}')"

    echo ""
    echo "About to flash Ryū KaeruOS Dual-Boot (Slot A Android + Slot B Ryu Linux):"
    echo "  Radio firmware: $([ "$SKIP_RADIO" -eq 1 ] && echo 'SKIP' || echo 'flash both slots')"
    echo "  Wipe userdata:  $([ "$WIPE" -eq 1 ] && echo 'YES (erases all user data!)' || echo 'no')"
    echo "  Active slot:    $([ "$BOOT_LINUX" -eq 1 ] && echo 'B (Ryu Linux)' || echo 'A (Android)')"
    read -r -p "Type DUALBOOT to proceed: " ans
    [ "$ans" = "DUALBOOT" ] || { echo "Aborted."; exit 1; }

    if [ "$SKIP_RADIO" -eq 0 ] && [ -d "$HERE/radio" ]; then
        echo "== Flashing radio firmware (Slot A & Slot B) =="
        for rimg in "$HERE/radio"/*.img; do
            [ -f "$rimg" ] || continue
            part="$(basename "$rimg" .img)"
            fastboot flash "${part}_a" "$rimg"
            fastboot flash "${part}_b" "$rimg"
        done
    fi

    echo "== Flashing Slot A (Ryū KaeruOS Android 17) =="
    for p in boot init_boot vendor_boot dtbo pvmfw recovery vbmeta vbmeta_system vbmeta_vendor; do
        fastboot flash "${p}_a" "$HERE/android-slot-a/$p.img"
    done

    echo "== Flashing Slot B (Ryu Linux Phosh) =="
    for p in boot init_boot vendor_boot dtbo pvmfw recovery vbmeta vbmeta_system vbmeta_vendor; do
        fastboot flash "${p}_b" "$HERE/linux-slot-b/$p.img"
    done

    echo "== Flashing combined super (Android Slot A + ryu_rootfs) =="
    fastboot flash super "$HERE/super-dualboot.img"

    echo "== Flashing AVB custom public key (pkmd.bin) =="
    fastboot flash avb_custom_key "$HERE/pkmd.bin"

    TARGET_ACTIVE=a
    [ "$BOOT_LINUX" -eq 1 ] && TARGET_ACTIVE=b
    fastboot set_active "$TARGET_ACTIVE"

    if [ "$WIPE" -eq 1 ]; then
        fastboot -w
        fastboot erase metadata
    fi

    echo ""
    echo "FLASH COMPLETE! IMPORTANT before locking bootloader:"
    echo "  1. Boot and verify BOTH Slot A (Android) and Slot B (Ryu Linux) while unlocked."
    echo "  2. Once both slots boot cleanly, reboot to bootloader and run: ./install-dualboot.sh --lock"
    exit 0
fi

if [ "$MODE" = "lock" ]; then
    echo ""
    echo "========================================================================"
    echo "  SAFE AVB YELLOW-STATE BOOTLOADER LOCK"
    echo "========================================================================"
    echo "  Checklist before locking:"
    echo "    [1] You flashed THIS exact bundle to BOTH Slot A and Slot B."
    echo "    [2] You already boot-tested BOTH Slot A (Android) AND Slot B (Ryu Linux)."
    echo "    [3] You understand locking wipes Android userdata (NOT super / Slot A / Slot B)."
    echo ""
    read -r -p "Type LOCK to flash avb_custom_key and lock bootloader: " ans
    [ "$ans" = "LOCK" ] || { echo "Aborted."; exit 1; }

    echo "== Verifying & flashing avb_custom_key (pkmd.bin) =="
    fastboot erase avb_custom_key 2>/dev/null || true
    fastboot flash avb_custom_key "$HERE/pkmd.bin" || die "ABL rejected avb_custom_key! Refusing to lock."

    echo "== Locking bootloader (confirm on phone screen with Volume + Power) =="
    fastboot flashing lock
    echo "Done. Both Slot A (Android) and Slot B (Ryu Linux) are signed with pkmd.bin (AVB Yellow state)."
fi
INSTALLER
chmod 755 "$STAGE/install-dualboot.sh"

cat > "$STAGE/README.txt" <<README
Ryū KaeruOS Dual-Boot Release — Nothing Phone (4a) Pro (FroggerPro)
Version:        ${VER}
Date:           ${STAMP}
AVB Public Key: ${PK_SHA} (shared across Slot A & Slot B, Flags: 0)
Rollback Index: ${RB_A}
Super Layout:   Android Slot A ($((ANDROID_TOTAL / 1048576)) MiB) + Ryu Linux ryu_rootfs ($((RYU_PART_SIZE / 1048576)) MiB), ${FREE_MIB} MiB free

Quick Install (from bootloader):
  1. ./install-dualboot.sh --check
  2. ./install-dualboot.sh --flash --wipe
  3. Boot-test BOTH Slot A (Android) and Slot B (Ryu Linux) while unlocked.
  4. Optional locked bootloader (AVB Yellow state):
       ./install-dualboot.sh --lock
README

echo "  Generating SHA256SUMS..."
(cd "$STAGE" && find pkmd.bin install-dualboot.sh super-dualboot.img android-slot-a linux-slot-b radio -type f | sort | xargs sha256sum > SHA256SUMS)

ARCHIVE="$REL_OUT/${BUNDLE_NAME}.tar.zst"
echo "  Compressing $ARCHIVE (zstd -T0 -6)..."
tar --zstd -cf "$ARCHIVE" -C "$TMPWORK" "$BUNDLE_NAME"
(cd "$REL_OUT" && sha256sum "$(basename "$ARCHIVE")" > "$(basename "$ARCHIVE").sha256")

echo
echo "========================================================================"
echo "  LOCK-SAFE DUAL-BOOT RELEASE PACKED!"
echo "========================================================================"
ls -lh "$ARCHIVE" "${ARCHIVE}.sha256"
echo "  AVB pkmd.bin SHA-256: $PK_SHA"
echo "  Both Slot A & Slot B verified against pkmd.bin (Flags=0, Rollback=$RB_A)."
