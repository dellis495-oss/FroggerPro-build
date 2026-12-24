#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Split GKI / AVB layout derived from ryu-linux/pack-boot-images.sh.
# Only combined-build-only.sh supplies the matched kernel, DTB and ROM inputs.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
[[ $# == 3 && $1 == --build ]] || { echo "Use combined-build-only.sh --check first" >&2; exit 2; }
EXPORT=$2
OUT=$3
KEY=${AVB_KEY:?}
: "${HW:?}" "${SLOTB_CRYPT_APKS:?}" "${VENDOR_DTB:?}" "${VENDOR_DTB_SHA256:?}" "${ROM_OUT:?}"
PATH="$TOP/out/host/linux-x86/bin:$TOP/out-ryu-linux/host/linux-x86/bin:$PATH"
OS_VERSION="${OS_VERSION:-17.0.0}"
OS_PATCH_LEVEL="${OS_PATCH_LEVEL:-2026-11}"
BOOT_SIZE=100663296       # boot_a/b, from BoardConfig.mk
INIT_BOOT_SIZE=8388608    # init_boot_a/b

die() { echo "ERROR: $*" >&2; exit 1; }
for t in mkbootimg unpack_bootimg avbtool; do command -v "$t" >/dev/null || die "$t missing (checked $TOP/out/host/linux-x86/bin)"; done
[ -f "$KEY" ] || die "AVB key $KEY missing"

[[ -s $ROM_OUT/recovery.img ]] || die "Missing recovery"
RB="$(avbtool info_image --image "$ROM_OUT/vbmeta.img" 2>/dev/null | sed -n 's/^ *Rollback Index: *//p' | head -n1)"
[ -n "$RB" ] && [ "$RB" -gt 0 ] || die "could not read Rollback Index from $ROM_OUT/vbmeta.img"
[ -f "${VENDOR_BOOT:-}" ] || die "VENDOR_BOOT not found (run collect-kernel.sh or pass VENDOR_BOOT=...)"
[ -f "${DTBO:-}" ]        || die "DTBO not found (run collect-kernel.sh or pass DTBO=...)"
[ -f "${PVMFW:-}" ]       || die "PVMFW not found (FroggerPro ABL requires pvmfw.img + vbmeta descriptor; expected $ROM_OUT/pvmfw.img)"

src_boot="$(readlink -f "$EXPORT/boot.img" 2>/dev/null || true)"
[ -f "$src_boot" ] || die "no boot.img in $EXPORT (run: ./pmb export)"

work="$(mktemp -d "${TMPDIR:-/tmp}/froggerpro-pack.XXXXXX")"
trap 'rm -rf "$work"' EXIT
unpack_bootimg --boot_img "$src_boot" --out "$work/u" > "$work/info.txt"
grep -Eq '^boot image header version: [024]' "$work/info.txt" || die "unexpected boot.img header from boot-deploy"
cmdline="$(sed -n 's/^command line args: //p' "$work/info.txt")"
[ -s "$work/u/kernel" ] || die "no kernel in boot.img"
: "${PMOS_BOOT_UUID:?}" "${PMOS_ROOT_UUID:?}"
for pair in "boot:${PMOS_BOOT_UUID:-}" "root:${PMOS_ROOT_UUID:-}"; do
	name=${pair%%:*} value=${pair#*:}
	[ -n "$value" ] || continue
	echo "$value" | grep -Eqx '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}' || die "bad pmos_${name}_uuid: $value"
	[ "$(printf '%s\n' $cmdline | grep -c "^pmos_${name}_uuid=")" = 1 ] || die "cmdline needs one pmos_${name}_uuid"
	cmdline="$(printf '%s\n' $cmdline | sed "s/^pmos_${name}_uuid=.*/pmos_${name}_uuid=$value/" | paste -sd' ')"
done
# Disable Android SELinux enforcement for bare-metal postmarketOS userspace
case " $cmdline " in *" selinux=0 "*) ;; *) cmdline="$cmdline selinux=0" ;; esac


RAMDISK="$work/init.lz4"
python3 "$ROOT/ramdisk.py" --packages "$SLOTB_CRYPT_APKS" --kernel "$HW" \
    --vendor "$work/vendor.lz4" --init "$RAMDISK"
mkdir -- "$OUT"
echo "cmdline: $cmdline"

mkbootimg --header_version 4 --kernel "$work/u/kernel" --cmdline "$cmdline" \
	--os_version "$OS_VERSION" --os_patch_level "$OS_PATCH_LEVEL" \
	--output "$OUT/boot.img"
mkbootimg --header_version 4 --ramdisk "$RAMDISK" \
	--os_version "$OS_VERSION" --os_patch_level "$OS_PATCH_LEVEL" \
	--output "$OUT/init_boot.img"

ib="$(stat -c%s "$OUT/init_boot.img")"
[ "$ib" -le $((INIT_BOOT_SIZE - 65536)) ] || die "init_boot is $ib bytes; must fit in $INIT_BOOT_SIZE with footer (trim modules-initfs)"

avbtool add_hash_footer --image "$OUT/boot.img" --partition_name boot \
	--partition_size $BOOT_SIZE --key "$KEY" --algorithm SHA256_RSA4096 \
	--rollback_index "$RB" \
	--prop "com.android.build.boot.os_version:${OS_VERSION%%.*}" \
	--prop "com.android.build.boot.security_patch:${OS_PATCH_LEVEL}-01"
avbtool add_hash_footer --image "$OUT/init_boot.img" --partition_name init_boot \
	--partition_size $INIT_BOOT_SIZE --algorithm NONE \
	--prop "com.android.build.init_boot.os_version:${OS_VERSION%%.*}" \
	--prop "com.android.build.init_boot.security_patch:${OS_PATCH_LEVEL}-01"

avbtool extract_public_key --key "$KEY" --output "$work/key.avbpubkey"

unpack_bootimg --boot_img "$VENDOR_BOOT" --out "$work/vb" > "$work/vb_info.txt"
vb_cmdline="$(sed -n 's/^vendor command line args: //p' "$work/vb_info.txt")"
# Optional replacement DTB (e.g. FroggerPro slot b with the WCN6750 Bluetooth serdev node).
vb_dtb="$work/vb/dtb"
if [ -n "${VENDOR_DTB:-}" ]; then
	[ -s "$VENDOR_DTB" ] || die "VENDOR_DTB not found: $VENDOR_DTB"
	if [ -n "${VENDOR_DTB_SHA256:-}" ]; then
		echo "$VENDOR_DTB_SHA256  $VENDOR_DTB" | sha256sum -c --quiet || die "VENDOR_DTB checksum mismatch"
	fi
	vb_dtb="$VENDOR_DTB"
	echo "vendor_boot:    DTB from $VENDOR_DTB"
fi
vb_args=(
	--header_version 4
	--pagesize 4096
	--base 0x00000000
	--kernel_offset 0x00008000
	--ramdisk_offset 0x01000000
	--tags_offset 0x00000100
	--dtb_offset 0x01f00000
	--dtb "$vb_dtb"
	--vendor_cmdline "$vb_cmdline"
	--vendor_ramdisk "$work/vendor.lz4"
	--vendor_boot "$OUT/vendor_boot.img"
)
[ -s "$work/vb/bootconfig" ] && vb_args+=(--vendor_bootconfig "$work/vb/bootconfig")
mkbootimg "${vb_args[@]}"
avbtool add_hash_footer --image "$OUT/vendor_boot.img" --partition_name vendor_boot \
	--partition_size $BOOT_SIZE --algorithm NONE

# Check the actual payloads after packing, before signing their descriptors.
unpack_bootimg --boot_img "$OUT/vendor_boot.img" --out "$work/vendor-check" >/dev/null
unpack_bootimg --boot_img "$OUT/init_boot.img" --out "$work/init-check" >/dev/null
shopt -s nullglob
fragments=("$work/vendor-check"/vendor_ramdisk[0-9]*)
(( ${#fragments[@]} == 1 )) || die "Expected one vendor ramdisk"
cmp "$work/vendor.lz4" "${fragments[0]}"
cmp "$RAMDISK" "$work/init-check/ramdisk"
inc=(
	--include_descriptors_from_image "$OUT/init_boot.img"
	--include_descriptors_from_image "$OUT/vendor_boot.img"
)
for v in DTBO PVMFW; do
	f="${!v:-}"
	[ -n "$f" ] || continue
	[ -f "$f" ] || die "$v=$f not found"
	inc+=(--include_descriptors_from_image "$f")
	cp "$f" "$OUT/$(echo "$v" | tr 'A-Z' 'a-z').img"
done

# Copy matched recovery from ROM_OUT (chained at rollback location 1)
[ -f "$ROM_OUT/recovery.img" ] && cp "$ROM_OUT/recovery.img" "$OUT/recovery.img"

# Generate EMPTY signed vbmeta_system.img and vbmeta_vendor.img (same AVB key & rollback index,
# ZERO Android slot-B system/product/vendor hashtree descriptors so ABL AVB Flags: 0 passes!).
for subvb in vbmeta_system vbmeta_vendor; do
	avbtool make_vbmeta_image --output "$OUT/${subvb}.img" \
		--key "$KEY" --algorithm SHA256_RSA4096 --padding_size 4096 \
		--rollback_index "$RB"
done

# Build Flags: 0 vbmeta.img (matching working Android Slot A) chaining boot/recovery/vbmeta_system/vbmeta_vendor.
avbtool make_vbmeta_image --output "$OUT/vbmeta.img" --flags 0 \
	--key "$KEY" --algorithm SHA256_RSA4096 --padding_size 4096 \
	--rollback_index "$RB" \
	--chain_partition "boot:3:$work/key.avbpubkey" \
	--chain_partition "recovery:1:$work/key.avbpubkey" \
	--chain_partition "vbmeta_system:2:$work/key.avbpubkey" \
	--chain_partition "vbmeta_vendor:4:$work/key.avbpubkey" \
	"${inc[@]}"

# Cryptographically verify the ENTIRE Slot B AVB boot chain right now!
(cd "$OUT" && avbtool verify_image --image vbmeta.img --follow_chain_partitions)

for f in boot init_boot vbmeta; do avbtool info_image --image "$OUT/$f.img" > "$OUT/$f.avb.txt"; done
(cd "$OUT" && sha256sum *.img > SHA256SUMS)
printf '%s\n' "$cmdline" > "$OUT/cmdline.txt"
