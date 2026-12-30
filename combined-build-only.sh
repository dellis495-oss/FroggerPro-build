#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Local Android + standalone apps + Debian ARM64/Phosh. Never delegate to publishing or flashing.
# Parse the entire job before any prompt. Edits during an interactive run must
# never shift Bash's next read into the middle of another command.
{
set -euo pipefail
FB=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOP=$(dirname "$FB")
CFG=$FB/debian-ryu
DEBIAN_CFG=$FB/debian-ryu
LINUX=${RYU_ROOT:-$(dirname "$(dirname "$TOP")")/ryu-linux}
KALI_NH_PRO=${KALI_NH_PRO:-$(dirname "$(dirname "$TOP")")/kali-nethunter-pro}
KAERU_KEYBOARD=${KAERU_KEYBOARD:-$(dirname "$(dirname "$TOP")")/kaeru-keyboard/stage-arm64}
RYU_GESTURES=${RYU_GESTURES:-$(dirname "$(dirname "$TOP")")/ryu-gestures/stage-arm64}
RYU_VOICE_STAGE=${RYU_VOICE_STAGE:-$(dirname "$(dirname "$TOP")")/ryu-voice-arm64}
# Display/seatd overlay from the bring-up. The external drive it came from is retired; archive/ holds the copy.
NH=${NETHUNTER_ROOT:-$FB/archive}
OVERLAY=$NH/nethunter-pro-bringup/kali-rootfs/device-overlay
# Kernel, initramfs, drivers, vendor_boot and dtbo from one clean build (ryu-kernel-root.py).
KVER=6.6.167-rc1-4k-ns-ryu-g11bfc88bd6e1
HW=$LINUX/kernels/$KVER/hw
DEVICE=$LINUX/pmaports/device/downstream/device-nothing-froggerpro
DONOR=$LINUX/images/ryu-linux-20261216-174430
ROM_OUT=$TOP/out/target/product/FroggerPro
VENDOR_BOOT=$LINUX/kernels/$KVER/vendor_boot.img
DTBO=$LINUX/kernels/$KVER/dtbo.img
AVB_KEY=${AVB_KEY:-$TOP/vendor/lineage-priv/keys/avb_rsa4096.pem}
# Slot b DTB with the WCN6750 Bluetooth serdev node (the vendor_boot_b live since 2026-12-17).
BT_DTB=${BT_DTB:-$FB/dualboot-45g/bt-dtb/dtb.slow}
BT_DTB_SHA256=38d9103e7926eb1de838ae7becda48de3ba22b37139f8de8167f7c28e9faae6c
export TOP ROM_OUT LINUX KALI_NH_PRO KAERU_KEYBOARD RYU_GESTURES RYU_VOICE_STAGE DEVICE OVERLAY KVER HW VENDOR_BOOT DTBO AVB_KEY
export PATH="/usr/sbin:/sbin:$PATH"
fail() { echo "Stopped: $*" >&2; exit 1; }
mode=plan
reuse=0
clean=0
distro=debian
distro_set=0
layout=""
plain=0
public=0
for arg in "$@"; do
    case "$arg" in
        --build|--check|--plan)
            [[ -z ${selected:-} ]] || fail "Choose one of --build, --check or --plan"
            mode=${arg#--}; selected=yes ;;
        --arch|--debian|--nethunter)
            (( ! distro_set )) || fail "Choose one of --arch, --debian or --nethunter"
            distro=${arg#--}; distro_set=1 ;;
        --reuse-android) reuse=1 ;;
        --clean) clean=1 ;;
        --plain) plain=1 ;;
        --public) public=1 ;;
        --layout=super|--layout=ryu_linux)
            [[ -z $layout ]] || fail "Choose one --layout"
            layout=${arg#--layout=} ;;
        --help|-h) echo "Usage: $0 [--plan | --check | --build] [--arch [--public] | --debian | --nethunter [--plain] [--public]] [--reuse-android] [--clean] [--layout=ryu_linux|super]"
            echo "  --arch    Ryu Arch: Arch Linux ARM + Plasma Mobile (55 GiB ryu_linux layout only)"
            echo "  --plain   stock NetHunter Pro: Kali name, look and user (kali), no RyuKaeru apps or Android switch"
            echo "  --public  safe to share: no login (the installer asks for one), device keys, phone calibration or vendor firmware"
            echo "  --clean   full m clean (deletes out/) before the Android build, after every preflight passes"
            echo "  --layout  ryu_linux: 55 GiB sda14 partition (Arch/NetHunter default); super: ryu_rootfs in super (Debian default)"
            exit 0 ;;
        *) fail "Unknown option: $arg" ;;
    esac
done
(( ! plain )) || [[ $distro == nethunter ]] || fail "--plain needs --nethunter"
(( ! public )) || [[ $distro == nethunter || $distro == arch ]] || fail "--public needs --nethunter or --arch"
LINUX_USER=ryu
(( ! plain )) || LINUX_USER=kali
export LINUX_USER RYU_PLAIN=$plain RYU_PUBLIC=$public
if [[ $distro == nethunter ]]; then
    CFG=$FB/nethunter-ryu
    KALI_KEYRING=$KALI_NH_PRO/kali-archive-keyring.gpg
elif [[ $distro == arch ]]; then
    CFG=$FB/arch-ryu
fi
[[ -n $layout ]] || { [[ $distro == debian ]] && layout=super || layout=ryu_linux; }
[[ $distro != arch || $layout == ryu_linux ]] || fail "--arch requires --layout=ryu_linux (super is too small)"
(( ! (clean && reuse) )) || fail "--clean rebuilds Android; it cannot be combined with --reuse-android"
if (( reuse )); then echo "RyuKaeru Android: use existing product images, skip ROM and APK builds"
elif (( clean )); then echo "RyuKaeru Android: FULL CLEAN (m clean deletes out/), then user OTA and standalone apps"
else echo "RyuKaeru Android: user OTA and standalone apps at current source versions"; fi
if [[ $distro == arch ]]; then
    echo "Ryu Arch: Arch Linux ARM + Plasma Mobile, $KVER, signed boot chain"
    echo "Read-only donor: $DONOR"
elif [[ $distro == nethunter ]]; then
    if (( plain )); then echo "Linux: plain Kali NetHunter Pro (user kali, no RyuKaeru branding or apps), $KVER, signed boot chain"
    else echo "RyuKaeru Linux: NetHunter Pro (Kali Rolling arm64 + Phosh), $KVER, signed boot chain"; fi
    echo "Read-only donors: $DONOR, $OVERLAY and $KALI_NH_PRO"
else
    echo "RyuKaeru Linux: Debian 13 arm64 + Phosh, $KVER, signed boot chain"
    echo "Read-only donors: $DONOR and $OVERLAY"
fi
(( ! public )) || echo "Public image: no login, device keys, sensor calibration or vendor firmware inside"
if [[ $layout == ryu_linux ]]; then
    echo "Slot B uses LUKS2 enrollment on first boot. The bundle contains plaintext Linux data."
    echo "Slot b root: 55 GiB ryu_linux partition (sda14), nested GPT, Bluetooth DTB in vendor_boot"
else
    echo "Slot b root: ryu_rootfs inside super (2,869 MiB)"
fi
echo "Output: $FB/local-builds/RyuKaeru-FroggerPro-<unique run>/$distro/"
[[ $mode != plan ]] || exit 0

cd "$TOP"
[[ $EUID != 0 ]] || fail "Run as a regular build user"
# arch-test is optional: without it, mmdebstrap must be told to skip its own emulation check.
# The binfmt check below is what matters.
emu_check=()
command -v arch-test >/dev/null || emu_check=(--skip=check/qemu)
host_tools=(python3 newuidmap newgidmap openssl mkfs.ext4 e2fsck dumpe2fs flock cpio lz4 zstd systemctl sha256sum)
if [[ $distro == arch ]]; then
    host_tools+=(bsdtar gpg curl unshare)
else
    host_tools+=(mmdebstrap)
fi
for tool in "${host_tools[@]}"; do
    command -v "$tool" >/dev/null || fail "Missing host tool: $tool"
done
if [[ $(uname -m) != aarch64 ]]; then
    binfmt=/proc/sys/fs/binfmt_misc/qemu-aarch64
    grep -qx enabled "$binfmt" && grep -q '^flags: .*F' "$binfmt" || fail "Need enabled ARM64 binfmt with F flag"
fi
packer=$LINUX/pack-boot-images.sh
if [[ $layout == ryu_linux ]]; then
    packer=$FB/slotb-crypt/pack.sh
    for tool in cmp readelf; do
        command -v "$tool" >/dev/null || fail "Missing early boot tool: $tool"
    done
    bash -n "$packer"
    for source in init early lib.sh unl0kr.conf modules.list ramdisk.py; do
        [[ -s $FB/slotb-crypt/$source ]] || fail "Missing early boot file: $source"
    done
    export SLOTB_CRYPT_APKS=${SLOTB_CRYPT_APKS:-$(dirname "$LINUX")/slotb-crypt-apks}
    (cd "$SLOTB_CRYPT_APKS" && sha256sum --quiet -c "$FB/slotb-crypt/packages.sha256") ||
        fail "Missing or changed early boot packages in $SLOTB_CRYPT_APKS"
fi
req_files=(
    "$CFG"/{customize.sh,packages,brand.py,inputs.sh} "$DEBIAN_CFG"/{layout.py,boot.sha256,ryukaeru-tools.py}
    "$packer"
    "$LINUX/ryu-linux-base"/{install.sh,apps/ryu-control.py} "$AVB_KEY" "$DTBO" "$VENDOR_BOOT"
    "$HW"/{boot/boot.img,boot/initramfs-extra,usr/bin/qbootctl,lib/ld-musl-aarch64.so.1}
    "$HW/usr/lib/modules/$KVER/modules.dep" "$DEVICE"/{ryu-adsp,froggerpro-wifi-init}
)
if [[ $distro != arch ]]; then
    req_files+=(
        "$DEVICE/phoc.ini"
        "$OVERLAY"/etc/systemd/system/phosh.service.d/{device-layout,froggerpro,native-session}.conf
        "$OVERLAY"/etc/systemd/system/{seatd.service.d/froggerpro.conf,froggerpro-display-setup.service}
        "$OVERLAY/usr/libexec/froggerpro-display-setup" "$OVERLAY/usr/share/froggerpro/display-panels/nothing,froggerpro.json"
    )
fi
if [[ $distro == arch ]]; then
    req_files+=("$CFG/bootstrap.sh" "$CFG/ryu-plasma.service" "$CFG/froggerpro-display-setup" "$CFG/froggerpro-display-setup.service" "$CFG/froggerpro-backlight-kick" "$CFG/froggerpro-backlight-kick.service" "$CFG/ryu-usb-ncm" "$CFG/ryu-usb-ncm.service" "$CFG/ryu-usb.nmconnection" "$CFG/95-ryu-arch-display.conf" "$CFG/99-ryu-accel.rules")
elif [[ $distro == nethunter ]]; then
    req_files+=(
        "$KALI_KEYRING" "$CFG/fossfrog.gpg"
        "$KALI_NH_PRO/overlays/kali-motd/disable-minimal-warning"
    )
    (( plain )) || req_files+=("$KAERU_KEYBOARD/SHA256SUMS" "$RYU_GESTURES/SHA256SUMS")
else
    req_files+=(/usr/share/keyrings/debian-archive-keyring.gpg)
fi
for file in "${req_files[@]}"; do
    [[ -r $file && ( -s $file || $file == *disable-minimal-warning ) ]] || fail "Missing input: $file"
done
(cd "$LINUX" && sha256sum -c --quiet "$DEBIAN_CFG/boot.sha256")
grep -qx CONFIG_DEVTMPFS=y "$HW/boot/config-nothing-froggerpro" || fail "Kernel needs devtmpfs"
# customize.sh works around missing container namespaces only while the kernel lacks them.
KERNEL_NS=0
! grep -qx CONFIG_USER_NS=y "$HW/boot/config-nothing-froggerpro" || KERNEL_NS=1
export KERNEL_NS
python3 "$CFG/brand.py" --check
bash "$CFG/inputs.sh" "$CFG" --check
[[ -w /tmp && -x /tmp ]] || fail "Need a traversable, writable /tmp"
[[ $(df -PB1 /tmp | awk 'NR==2 {print $4}') -ge 4294967296 ]] || fail "Need 4 GiB free in /tmp"
# mmdebstrap builds the root here. The root and its .deb cache can outgrow a tmpfs /tmp.
# Disk-backed, world-writable (the namespace's sub-UID must write it), cleaned by mmdebstrap.
BOOTSTRAP_TMP=${RYU_BOOTSTRAP_TMP:-/var/tmp}
[[ $(df -PB1 "$BOOTSTRAP_TMP" | awk 'NR==2 {print $4}') -ge 17179869184 ]] ||
    fail "Need 16 GiB free in $BOOTSTRAP_TMP (set RYU_BOOTSTRAP_TMP)"
geometry=$(python3 "$DEBIAN_CFG/layout.py" "$DONOR" --verify)
read -r BOOT_ID ROOT_ID blocks <<< "$geometry"
export BOOT_ID ROOT_ID
grep -qF "UUID=$ROOT_ID / ext4 " "$HW/etc/fstab" || fail "Mismatched root export"
grep -qF "UUID=$BOOT_ID /boot ext2 " "$HW/etc/fstab" || fail "Mismatched boot export"
if [[ $layout == ryu_linux ]]; then
    # The donor's IDs prove the export pairing above; the 55 GiB partition uses its own.
    read -r BOOT_ID ROOT_ID blocks <<< "$(python3 "$FB/ryu_linux_layout.py" --geometry)"
    export BOOT_ID ROOT_ID PMOS_BOOT_UUID=$BOOT_ID PMOS_ROOT_UUID=$ROOT_ID
    echo "$BT_DTB_SHA256  $BT_DTB" | sha256sum -c --quiet || fail "Bluetooth DTB missing or changed: $BT_DTB"
    export VENDOR_DTB=$BT_DTB VENDOR_DTB_SHA256=$BT_DTB_SHA256
fi
check_android() {
    for file in "$ROM_OUT"/{vbmeta,pvmfw,recovery}.img "$TOP"/out/host/linux-x86/bin/{mkbootimg,unpack_bootimg,avbtool}; do
        [[ -s $file ]] || fail "Missing Android output: $file"
    done
    # ryu_linux keeps Linux out of super, so only the super layout has a shared budget.
    [[ $layout == ryu_linux ]] || python3 "$DEBIAN_CFG/layout.py" "$DONOR" --android "$ROM_OUT"
}
if [[ $mode == check ]]; then
    if (( reuse )); then
        check_android
    else
        python3 "$TOP/device/nothing/FroggerPro/tools/check-kaeru-packaging.py"
        echo "Android outputs: will be built by combined-build.sh before Slot B packing."
    fi
    echo "Read-only preflight passed. No builds or device operations."
    exit 0
fi
mkdir -p "$FB/local-builds"
exec 8>"$FB/local-builds/.lock"
flock -n 8 || fail "Another combined build is running"
pgrep -f '[s]oong_ui --build-mode' >/dev/null && fail "Android build already running"
RUN=$(mktemp -d "$FB/local-builds/RyuKaeru-FroggerPro-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
WORK=$(mktemp -d "$RUN/.work-XXXXXX")
KEYDIR=""
export WORK
trap 'rm -rf -- "$WORK" ${KEYDIR:+"$KEYDIR"}' EXIT
echo "Run directory: $RUN"
# No preset login or source-controlled password. Keep prompts outside build logs.
if (( public )); then
    python3 "$FB/solo/login_slot.py" --empty > "$WORK/credential"
elif [[ -n ${RYU_PASSWORD_HASH_FILE:-} ]]; then
    install -m600 "$RYU_PASSWORD_HASH_FILE" "$WORK/credential"
else
    echo "Set the local $LINUX_USER account password (use a strong numeric PIN for the touch keyboard)"
    openssl passwd -6 > "$WORK/credential"
fi
(( public )) || { [[ $(wc -l < "$WORK/credential") == 1 ]] && grep -Eq '^\$6\$[./a-zA-Z0-9]{1,16}\$[./a-zA-Z0-9]{86}$' "$WORK/credential"; } || fail "Expected one SHA-512 crypt hash"
exec > >(tee "$RUN/build.log") 2>&1
if (( ! reuse )); then
    source "${RYUKAERU_MAIN:-$FB/ryukaeru.sh}"
    ryukaeru_build_environment
    python3 "$TOP/device/nothing/FroggerPro/tools/check-kaeru-packaging.py"
    FULL_CLEAN=$clean SKIP_INSTALLCLEAN=1 bash "$FB/combined-build.sh" || fail "Android build failed"
    ota=$(bash "$FB/select-built-ota.sh" "$ROM_OUT")
    cp --reflink=auto "$ota" "$RUN/"
    app_version=$(sed -nE 's/.*"--version-name", "([^"]+)".*/\1/p' "$TOP/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp")
    [[ $app_version =~ ^[0-9]+(\.[0-9]+)+$ ]] || fail "Unreadable standalone version"
    bash "$FB/build-standalone-apps.sh" "$app_version" --variant user --out-dir "$RUN/apps"
    python3 - "$RUN/apps/latest.json" <<'PYTHON'
import json
import sys
from pathlib import Path
feed = Path(sys.argv[1])
data = json.loads(feed.read_text())
data["name"] = "RyuKaeru Standalone App Suite"
feed.write_text(json.dumps(data, indent=2) + "\n")
PYTHON
    (cd "$RUN/apps" && sha256sum -c SHA256SUMS)
fi
check_android
# libarchive must decode UTF-8 paths while mkfs.ext4 reads the Debian tarball.
export LC_ALL=C.UTF-8
packages=$(xargs < "$CFG/packages" | tr ' ' ',')
# Namespace root has a subordinate UID. Only the outer process accesses
# /run/media, including the private input archive and output redirection.
bash "$CFG/inputs.sh" "$CFG" --transfer
if [[ $distro == nethunter ]]; then
    KEYDIR=$(mktemp -d /tmp/ryukaeru-keys-XXXXXX)
    chmod 755 "$KEYDIR"
    install -m 644 "$KALI_KEYRING" "$KEYDIR/kali-archive-keyring.gpg"
    install -m 644 "$CFG/fossfrog.gpg" "$KEYDIR/fossfrog.gpg"
fi
(
cd /tmp
export TMPDIR="$BOOTSTRAP_TMP"
if [[ $distro == arch ]]; then
    bash "$CFG/bootstrap.sh" "$WORK/inputs.tar" -
elif [[ $distro == nethunter ]]; then
    mmdebstrap --mode=unshare --format=tar --variant=minbase --architectures=arm64 \
        "${emu_check[@]}" \
        --keyring="$KEYDIR" \
        --aptopt='APT::Install-Recommends "false"' --include="$packages" \
        --setup-hook='mkdir -p "$1/etc/apt/preferences.d" && printf "Package: *\nPin: release o=fossfrog\nPin-Priority: 100\n" > "$1/etc/apt/preferences.d/10-fossfrog-priority"' \
        --customize-hook='mkdir -m 700 "$1/tmp/ryukaeru-input"' \
        --customize-hook="tar-in $WORK/inputs.tar /tmp/ryukaeru-input" \
        --customize-hook='bash "$1/tmp/ryukaeru-input/customize.sh" "$1" >&2' \
        kali-rolling - \
        'deb https://kali.download/kali kali-rolling main contrib non-free non-free-firmware' \
        'deb https://raw.githubusercontent.com/Shubhamvis98/deb/repo rolling main'
else
    mmdebstrap --mode=unshare --format=tar --variant=minbase --architectures=arm64 \
        "${emu_check[@]}" \
        --keyring=/usr/share/keyrings/debian-archive-keyring.gpg \
        --aptopt='APT::Install-Recommends "false"' --include="$packages" \
        --customize-hook='mkdir -m 700 "$1/tmp/ryukaeru-input"' \
        --customize-hook="tar-in $WORK/inputs.tar /tmp/ryukaeru-input" \
        --customize-hook='bash "$1/tmp/ryukaeru-input/customize.sh" "$1" >&2' \
        trixie - \
        'deb https://deb.debian.org/debian trixie main' \
        'deb https://deb.debian.org/debian trixie-updates main' \
        'deb https://deb.debian.org/debian-security trixie-security main'
fi
) > "$WORK/root.tar"
if (( public )); then
    # Extra private words (one per line) come from the ignored host file, never from git.
    words=()
    [[ ! -r $FB/private-words.local ]] || mapfile -t words < "$FB/private-words.local"
    python3 "$FB/nethunter-ryu/public/check-public.py" "$WORK/root.tar" \
        --proprietary "$TOP/vendor/nothing/FroggerPro/proprietary" --proprietary "$HW/usr/lib/firmware" \
        --proprietary "${SLOTB_HW:-$FB/local-builds/slotb-hw}/etc/acdbdata" \
        --proprietary "${SLOTB_HW:-$FB/local-builds/slotb-hw}/usr/lib/firmware" \
        --proprietary "${SLOTB_HW:-$FB/local-builds/slotb-hw}/var/lib/droid-juicer/sensors" \
        "$(id -un)@" "/home/$(id -un)/" "$(uname -n)" "${words[@]}"
fi
pkg_tsv="./usr/share/ryu-debian-packages.tsv"
[[ $distro == nethunter ]] && pkg_tsv="./usr/share/ryu-nethunter-packages.tsv"
[[ $distro == arch ]] && pkg_tsv="./usr/share/ryu-arch-packages.tsv"
tar -xOf "$WORK/root.tar" "$pkg_tsv" > "$RUN/packages.tsv"
mkfs.ext4 -q -b 4096 -m 1 -L pmOS_root -U "$ROOT_ID" -d "$WORK/root.tar" "$WORK/root.ext4" "$blocks"
e2fsck -fn "$WORK/root.ext4"
dumpe2fs -h "$WORK/root.ext4" > "$RUN/filesystem.txt"
awk '/^Free blocks:/ {ok=($3 >= 65536)} END {exit !ok}' "$RUN/filesystem.txt" || fail "Less than 256 MiB free"
mkdir "$WORK/export"
cp "$HW/boot/boot.img" "$WORK/export/boot.img"
unset ROLLBACK_INDEX
export PVMFW="$ROM_OUT/pvmfw.img"
candidate=$RUN/$distro.partial
if [[ $layout == ryu_linux ]]; then
    bash "$packer" --build "$WORK/export" "$candidate"
else
    bash "$packer" "$WORK/export" "$candidate"
fi
if [[ $layout == ryu_linux ]]; then
    python3 "$FB/ryu_linux_layout.py" --assemble "$DONOR" "$WORK/root.ext4" "$candidate/ryu_linux.img"
    # Not img2simg: the bootloader writes its FILL chunks wrongly (ext4 bitmaps arrived as zeros).
    python3 "$FB/ryu_linux_layout.py" --simg "$candidate/ryu_linux.img" "$candidate/ryu_linux.simg"
    rootimg=ryu_linux
else
    python3 "$DEBIAN_CFG/layout.py" "$DONOR" --android "$ROM_OUT" --assemble "$WORK/root.ext4" "$candidate/ryu-linux-rootfs.img"
    rootimg=ryu-linux-rootfs
fi
echo "$layout" > "$candidate/LAYOUT.txt"
avb=$TOP/out/host/linux-x86/bin/avbtool
rollback() { "$avb" info_image --image "$1" | awk '/^Rollback Index:/ {print $3}'; }
rb=$(rollback "$ROM_OUT/vbmeta.img")
[[ $rb =~ ^[0-9]+$ && $rb != 0 ]] || fail "Invalid Android rollback index"
for img in boot vbmeta; do
    [[ $(rollback "$candidate/$img.img") == "$rb" ]] || fail "Rollback index mismatch"
done
info=$("$avb" info_image --image "$candidate/vbmeta.img")
for name in dtbo init_boot pvmfw vendor_boot; do
    grep -Eq "Partition Name: +${name}$" <<< "$info" || fail "Missing AVB descriptor: $name"
done
for img in boot init_boot vendor_boot dtbo pvmfw recovery vbmeta vbmeta_system vbmeta_vendor $rootimg; do
    [[ -s $candidate/$img.img ]] || fail "Missing $img.img"
done
(cd "$candidate" && "$avb" verify_image --image vbmeta.img --follow_chain_partitions &&
    sha256sum *.img $( [[ $layout == ryu_linux ]] && echo ryu_linux.simg ) > SHA256SUMS && sha256sum -c SHA256SUMS)
if [[ $layout == ryu_linux && -f $FB/check-ryu-recovery.py ]]; then
    python3 -I "$FB/check-ryu-recovery.py" "$candidate/recovery.img" \
        --out "$ROM_OUT" --boot "$ROM_OUT/boot.img" \
        --vendor-boot "$ROM_OUT/vendor_boot.img" --vendor-boot "$candidate/vendor_boot.img" ||
        fail "Ryu Recovery check failed against $distro vendor_boot"
fi
if [[ $distro == arch ]]; then
    printf 'Ryu Arch · FroggerPro\nArch Linux ARM · Plasma Mobile\nKernel %s\n' "$KVER" > "$candidate/PRODUCT.txt"
elif [[ $distro == nethunter ]]; then
    product='RyuKaeru NetHunter Pro'
    (( ! plain )) || product='Kali NetHunter Pro'
    printf '%s · FroggerPro\nKali Rolling ARM64 · Phosh\nKernel %s\n' "$product" "$KVER" > "$candidate/PRODUCT.txt"
else
    printf 'RyuKaeru Linux 13 · FroggerPro\nDebian ARM64 · Phosh\nKernel %s\n' "$KVER" > "$candidate/PRODUCT.txt"
fi
(( ! public )) || echo "public" > "$candidate/PUBLIC.txt"
mv "$candidate" "$RUN/$distro"
(cd "$RUN" && find . -type f ! -path './.work-*/*' ! -name build.log ! -name SHA256SUMS -print0 |
    sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "RyuKaeru local build complete: $RUN"
exit 0
}
