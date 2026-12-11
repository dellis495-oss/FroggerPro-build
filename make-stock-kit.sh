#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Build a kit for running stock Nothing OS for a while with the Ryū KaeruOS kernel and apps:
#   kernel/  our kernel set: boot, init_boot, vendor_boot, dtbo, recovery (the ROM's OrangeFox),
#            vendor_dlkm, system_dlkm, and stock vbmeta with verification off
#   stock/   the matching stock images, for restore-stock-kernel.sh
#   kit.env + stock-logical.sha256: where stock's odm/product/system/system_ext/vendor images and
#            lpmake are, and their hashes. flash-kernel.sh builds one super image from them and
#            our dlkm images and flashes it from the bootloader (fastbootd won't run on our kernel).
#   apps/    Kaeru apps that run without the ROM; extras/ the third-party APKs the ROM preinstalls
#   flash-kernel.sh, restore-stock-kernel.sh, install-apps.sh: copied from frogger-build/stock-kit/
#            (tested by frogger-build/tests/stock-kit/run.sh)
#
# Why the whole kernel set: Nothing's own modules do not load on our kernel (symbol CRCs differ
# for 316 of 322 stock modules), so our vendor_boot/vendor_dlkm/system_dlkm modules have to come
# along. Recovery has no kernel of its own (it runs on boot's kernel with vendor_boot's modules),
# so stock recovery, and with it fastbootd, dies on our kernel set: the ROM's recovery comes along.
# Stock vbmeta pins the stock images, so the kit flashes stock vbmeta with verification disabled.
#
# KeyMint: the bootloader reports init_boot's os_version/os_patch_level (stock boot.img has none);
# recovery reports its own header and prop.default. Ours say 17.0.0 / 2026-11, stock 2026-10. A
# higher patch level upgrades /data's keys, and stock's lower one then locks /data for good. So
# the kit's boot.img has no version (like stock's), and its init_boot and recovery report exactly
# stock's version, patch level and security-patch props.
#
# Reads only. Nothing is flashed. Usage:
#   frogger-build/make-stock-kit.sh [--stock DIR] [--stock-dump DIR] [--out DIR]
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
OUT="$ROOT/out/target/product/FroggerPro"
HOST="$ROOT/out/host/linux-x86/bin"
PROPS_PY="$ROOT/device/nothing/FroggerPro/recovery/kaeru-recovery-props.py"
STOCK="$ROOT/FroggerPro_C5.0-261021-1625-image-/flash_20261122_013500"
STOCK_DUMP="$ROOT/stock-dump-261021"
STOCK_BUILD="C5.0-261021-1625"
KIT=""

while [ $# -gt 0 ]; do
    case "$1" in
        --stock) STOCK="${2:?}"; shift ;;
        --stock-dump) STOCK_DUMP="${2:?}"; shift ;;
        --out) KIT="${2:?}"; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
    shift
done

die() { echo "ERROR: $*" >&2; exit 1; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
prop() { sed -n "s/^$2=//p" "$1" | tail -n 1; }
hdr() { "$HOST/unpack_bootimg" --boot_img "$1" --out "$(mktemp -d "$WORK/hdr.XXXX")" | sed -n "s/^$2: //p"; }
# same <image a> <image b> <section>: the unpacked section (kernel, ramdisk) is byte-identical
same() {
    local a b
    a=$(mktemp -d "$WORK/same.XXXX")
    b=$(mktemp -d "$WORK/same.XXXX")
    "$HOST/unpack_bootimg" --boot_img "$1" --out "$a" > /dev/null
    "$HOST/unpack_bootimg" --boot_img "$2" --out "$b" > /dev/null
    cmp -s "$a/$3" "$b/$3"
}
# repack <in> <out> <partition> [<os_version> <os_patch_level> [<lz4 ramdisk segment>]]: the same
# boot image with the header's version fields replaced (cleared when not given), an optional
# ramdisk segment appended, and a fresh AVB hash footer sized for the stock partition.
repack() {
    local in="$1" out="$2" part="$3" osv="${4:-}" spl="${5:-}" seg="${6:-}" w args
    w=$(mktemp -d "$WORK/repack-$part.XXXX")
    args=$("$HOST/unpack_bootimg" --boot_img "$in" --out "$w" --format mkbootimg)
    args=$(echo "$args" | sed -e 's#--os_version [^ ]*##' -e 's#--os_patch_level [^ ]*##')
    [ -z "$osv" ] || args="$args --os_version $osv --os_patch_level $spl"
    [ -z "$seg" ] || cat "$seg" >> "$w/ramdisk"
    eval "\"$HOST/mkbootimg\" $args --output \"$out\""
    "$HOST/avbtool" add_hash_footer --image "$out" --partition_name "$part" \
        --partition_size "$(stat -c %s "$STOCK/$part.img")"
}

pgrep -x soong_ui >/dev/null && die "a build is running and may be rewriting $OUT; run this after it finishes"
for t in unpack_bootimg mkbootimg avbtool aapt2 apksigner lz4 toybox lpmake; do
    [ -x "$HOST/$t" ] || die "missing $HOST/$t"
done
[ -f "$PROPS_PY" ] || die "missing $PROPS_PY"
for f in boot init_boot vendor_boot dtbo recovery vendor_dlkm system_dlkm; do
    [ -f "$OUT/$f.img" ] || die "missing $OUT/$f.img"
    [ -f "$STOCK/$f.img" ] || die "missing stock $STOCK/$f.img"
done
[ -f "$STOCK/vbmeta.img" ] || die "missing stock vbmeta.img"
STOCK_LOGICAL=(odm product system system_ext vendor)
for f in "${STOCK_LOGICAL[@]}"; do [ -f "$STOCK/$f.img" ] || die "missing stock $STOCK/$f.img"; done
grep -q "$STOCK_BUILD" "$STOCK/spike0en_nothing_archive.txt" 2>/dev/null \
    || die "$STOCK does not look like stock $STOCK_BUILD"
case "$(prop "$STOCK_DUMP/system/build.prop" ro.build.display.id 2>/dev/null)" in
    *"$STOCK_BUILD"*) ;;
    *) die "$STOCK_DUMP is not an extract of stock $STOCK_BUILD (needs system/ and vendor/build.prop)" ;;
esac

# What stock reports to KeyMint.
STOCK_OSV=$(hdr "$STOCK/init_boot.img" "os version")
STOCK_OSPL=$(hdr "$STOCK/init_boot.img" "os patch level")
STOCK_RELEASE=$(prop "$STOCK_DUMP/system/build.prop" ro.build.version.release)
STOCK_SPL=$(prop "$STOCK_DUMP/system/build.prop" ro.build.version.security_patch)
STOCK_VENDOR_SPL=$(prop "$STOCK_DUMP/vendor/build.prop" ro.vendor.build.security_patch)
for v in STOCK_OSV STOCK_OSPL STOCK_RELEASE STOCK_SPL STOCK_VENDOR_SPL; do
    [ -n "${!v}" ] && [ "${!v}" != None ] || die "could not read $v from stock"
done

KREL=$(cat "$OUT/obj/KERNEL_OBJ/include/config/kernel.release")
[ -n "$KIT" ] || KIT="$ROOT/stock-kit-$(date +%Y%m%d)"
[ -e "$KIT" ] && die "$KIT already exists; move it or pass --out"
mkdir -p "$KIT"/{kernel,stock,apps,extras}

echo "== Kernel $KREL"
# Every module we ship must be built for this kernel.
bad=0
for img in vendor_dlkm system_dlkm; do
    for ko in "$OUT/$img"/lib/modules/*.ko; do
        vm=$(modinfo -F vermagic "$ko" | cut -d' ' -f1)
        [ "$vm" = "$KREL" ] || { echo "  $(basename "$ko"): vermagic $vm" >&2; bad=1; }
    done
done
[ "$bad" -eq 0 ] || die "modules in out/ are not from kernel $KREL; rebuild before making the kit"

# boot.img without os_version/os_patch_level, like stock.
repack "$OUT/boot.img" "$KIT/kernel/boot.img" boot
[ "$(hdr "$KIT/kernel/boot.img" "os version")" = None ] || die "kit boot.img still carries an os_version"
same "$OUT/boot.img" "$KIT/kernel/boot.img" kernel || die "kit boot.img kernel differs from the built one"

echo "== init_boot and recovery, reporting stock's $STOCK_OSV / $STOCK_OSPL"
repack "$OUT/init_boot.img" "$KIT/kernel/init_boot.img" init_boot "$STOCK_OSV" "$STOCK_OSPL"
same "$OUT/init_boot.img" "$KIT/kernel/init_boot.img" ramdisk || die "kit init_boot.img ramdisk differs from the built one"
# Recovery: the build's image plus one more ramdisk segment whose prop.default carries stock's
# release and security patches (the last copy of a path wins, as the kernel unpacks it).
REC="$WORK/recovery"
mkdir -p "$REC/root"
"$HOST/unpack_bootimg" --boot_img "$OUT/recovery.img" --out "$REC/unpack" > /dev/null
"$HOST/lz4" -dc "$REC/unpack/ramdisk" > "$REC/ramdisk.cpio"
python3 -I "$PROPS_PY" "$REC/ramdisk.cpio" "$REC/root" "$STOCK_RELEASE" "$STOCK_SPL" "$STOCK_VENDOR_SPL"
(cd "$REC/root" && find . -type f | sed 's#^\./##' | LC_ALL=C sort | "$HOST/toybox" cpio -o -H newc -R 0:0) \
    > "$REC/overlay.cpio"
"$HOST/lz4" -l -12 --favor-decSpeed -c "$REC/overlay.cpio" > "$REC/overlay.cpio.lz4"
repack "$OUT/recovery.img" "$KIT/kernel/recovery.img" recovery "$STOCK_OSV" "$STOCK_OSPL" "$REC/overlay.cpio.lz4"
for i in init_boot recovery; do
    got="$(hdr "$KIT/kernel/$i.img" "os version") / $(hdr "$KIT/kernel/$i.img" "os patch level")"
    [ "$got" = "$STOCK_OSV / $STOCK_OSPL" ] || die "kit $i.img reports $got, not stock's $STOCK_OSV / $STOCK_OSPL"
done

for f in vendor_boot dtbo vendor_dlkm system_dlkm; do cp "$OUT/$f.img" "$KIT/kernel/"; done
for f in boot init_boot vendor_boot dtbo recovery vendor_dlkm system_dlkm vbmeta; do cp "$STOCK/$f.img" "$KIT/stock/"; done
# Stock vbmeta with flags 3 (verity + verification off), patched here: fastboot 37's own
# --disable-verity/--disable-verification fails on it with "Failed to find AVB_MAGIC at offset: 0".
# Flags is the big-endian u32 at offset 120 of the AvbVBMetaImageHeader.
cp "$STOCK/vbmeta.img" "$KIT/kernel/vbmeta-disabled.img"
printf '\x00\x00\x00\x03' | dd of="$KIT/kernel/vbmeta-disabled.img" bs=1 seek=120 conv=notrunc status=none
"$HOST/avbtool" info_image --image "$KIT/kernel/vbmeta-disabled.img" | grep >/dev/null "^Flags: *3$" \
    || die "could not make vbmeta-disabled.img"
[ "$(cmp -l "$STOCK/vbmeta.img" "$KIT/kernel/vbmeta-disabled.img" | wc -l)" = 1 ] \
    || die "vbmeta-disabled.img differs from stock vbmeta in more than the flags byte"

echo "== Apps"
APPS=(KaeruDolphy KaeruFiles KaeruOSINT KaeruPrivacyAudit KaeruRecon)
for a in "${APPS[@]}"; do
    src="$OUT/system_ext/app/$a/$a.apk"
    [ -f "$src" ] || die "missing $src"
    cp "$src" "$KIT/apps/$a.apk"
done
RYU=$(ls "${STANDALONE_OUT_DIR:-$ROOT/out-standalone}"/RyuHeart-v*-arm64.apk "$ROOT"/out/standalone/RyuHeart-v*-arm64.apk 2>/dev/null | sort -V | tail -n 1)
[ -n "$RYU" ] || die "no standalone RyuHeart APK; run frogger-build/build-standalone-ryuheart.sh"
cp "$RYU" "$KIT/apps/RyuHeart.apk"
for apk in "$KIT"/apps/*.apk; do
    "$HOST/apksigner" verify "$apk" >/dev/null || die "$(basename "$apk") does not verify"
    min=$("$HOST/aapt2" dump badging "$apk" | sed -n "s/^minSdkVersion:'\([0-9]*\)'.*/\1/p")
    echo "  $(basename "$apk")  minSdk ${min:-?}"
done
EXTRA_DIR="$OUT/product/etc/kaeru-apps"
while IFS='|' read -r apk _pkg; do
    case "$apk" in ''|\#*) continue ;; esac
    [ -f "$EXTRA_DIR/$apk" ] && cp "$EXTRA_DIR/$apk" "$KIT/extras/"
done < "$EXTRA_DIR/apps.list"

echo "== Hashing stock's logical images (flash-kernel.sh checks them before building super)"
STOCK_ABS=$(realpath "$STOCK")
(cd "$STOCK_ABS" && sha256sum "${STOCK_LOGICAL[@]/%/.img}") > "$KIT/stock-logical.sha256"
cat > "$KIT/kit.env" <<EOF
KREL=$KREL
STOCK_BUILD=$STOCK_BUILD
STOCK_IMAGES=$STOCK_ABS
LPMAKE=$HOST/lpmake
EOF

# The scripts live in frogger-build/stock-kit/ (tested by frogger-build/tests/stock-kit/run.sh).
for s in flash-kernel.sh restore-stock-kernel.sh install-apps.sh; do
    cp "$ROOT/frogger-build/stock-kit/$s" "$KIT/$s"
done

cat > "$KIT/README.txt" <<EOF
Ryū KaeruOS kit for stock Nothing OS $STOCK_BUILD (Nothing Phone (4a) Pro)
Made $(date '+%Y-%m-%d %H:%M'). Kernel $KREL (KernelSU-Next built in).

Order
  1. Flash stock $STOCK_BUILD (its flash_all.sh). Do not set the phone up yet.
  2. ./flash-kernel.sh (all from the bootloader, ends there), then fastboot reboot.
     It builds a ~9 GB super image from stock's logical images in $STOCK_ABS
     (keep that directory) plus our dlkm images, then deletes it.
  3. Set the phone up, enable USB debugging, then ./install-apps.sh  (add --extras for
     Molly, NetHunter, Orbot, Tor Browser, ProtonVPN, SimpleX, PCAPdroid, KeePassDX,
     App Manager, Flipper).
  4. Root: install the KernelSU-Next manager app; the kernel side is already there.

Back to Kaeru: flash-lineage.sh --wipe as usual (it rewrites every partition this kit touches).
Stay on stock but drop our kernel: ./restore-stock-kernel.sh (also ends in the bootloader).

What changes on stock
  - Verified boot is off (vbmeta flags 3) until restore-stock-kernel.sh; don't take a Nothing
    OTA while the kit kernel is on.
  - Our module set replaces Nothing's. Same set the ROM runs, so anything that works on Kaeru
    works here. Not built in our kernel: aw37004/sgm38120/wl28681 regulators, hardware_id.
  - No working recovery or fastbootd while the kit kernel is on: recovery runs on boot's kernel
    with vendor_boot's modules, and neither stock's nor the ROM's OrangeFox (flashed by the kit)
    came up that way. Don't use Settings > Factory reset; restore-stock-kernel.sh first.
  - Only the current slot has logical partitions after the super flash; the other is empty.
  - init_boot is the ROM's. boot.img carries no version, like stock's.
  - KeyMint keeps seeing stock: init_boot and recovery report $STOCK_OSV / $STOCK_OSPL, and recovery's
    props say security patch $STOCK_SPL, vendor $STOCK_VENDOR_SPL. Going back to stock can't lock /data.

Apps not included: KaeruGlyph and eSIM Mode need the ROM's platform signature.
The Kaeru apps are signed with the ROM release key; RyuHeart is the standalone build
(org.froggerpro.ryuheart.standalone).
EOF

chmod +x "$KIT"/*.sh
(cd "$KIT" && find kernel stock apps extras kit.env stock-logical.sha256 -type f | sort | xargs sha256sum > SHA256SUMS)
echo
echo "== Kit ready: $KIT"
du -sh "$KIT"/{kernel,stock,apps,extras}
echo "Check it: frogger-build/tests/stock-kit/run.sh --check-kit $KIT"
