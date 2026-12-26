#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Build the Ryu Arch root tarball from the signature-verified Arch Linux ARM tarball.
#
#   bootstrap.sh --verify-tarball <tarball> <sig>
#   bootstrap.sh --check-size <dir> [max_bytes]
#   bootstrap.sh <inputs.tar> <out-root.tar>
set -euo pipefail

ALARM_URL="${RYU_ALARM_URL:-http://os.archlinuxarm.org/os/ArchLinuxARM-aarch64-latest.tar.gz}"
ALARM_KEY="68B3537F39A313B3E574D06777193F152BDBE6A6"
DEFAULT_MAX_BYTES="${RYU_ARCH_MAX_BYTES:-5368709120}"   # 5 GiB

die() { echo "[arch-bootstrap] ERROR: $*" >&2; exit 1; }

verify_tarball() {
    local tarball=$1 sig=$2 gpgdir
    [[ -r $tarball && -r $sig ]] || die "missing tarball or signature: $tarball / $sig"
    gpgdir=$(mktemp -d)
    chmod 0700 "$gpgdir"
    trap 'rm -rf "$gpgdir"' RETURN
    GNUPGHOME="$gpgdir" gpg -q --keyserver hkps://keyserver.ubuntu.com --recv-keys "$ALARM_KEY" \
        || die "could not fetch Arch Linux ARM signing key $ALARM_KEY"
    GNUPGHOME="$gpgdir" gpg --status-fd 1 --verify "$sig" "$tarball" 2>/dev/null \
        | grep -q "VALIDSIG $ALARM_KEY" \
        || die "Arch Linux ARM tarball signature check failed"
}

check_size() {
    local dir=$1 max=${2:-$DEFAULT_MAX_BYTES} used
    [[ -d $dir ]] || die "not a directory: $dir"
    [[ $max =~ ^[1-9][0-9]*$ ]] || die "invalid max_bytes: $max"
    used=$(du -sb "$dir" | awk '{print $1}')
    if (( used > max )); then
        die "Ryu Arch rootfs exceeds size cap: $used bytes > $max bytes"
    fi
    echo "[arch-bootstrap] Size OK: $used / $max bytes"
}

case "${1:-}" in
    --verify-tarball)
        [[ $# -eq 3 ]] || die "usage: $0 --verify-tarball <tarball> <sig>"
        verify_tarball "$2" "$3"
        echo "[arch-bootstrap] Signature OK ($ALARM_KEY)"
        exit 0 ;;
    --check-size)
        [[ $# -ge 2 && $# -le 3 ]] || die "usage: $0 --check-size <dir> [max_bytes]"
        check_size "$2" "${3:-$DEFAULT_MAX_BYTES}"
        exit 0 ;;
esac

[[ $# -eq 2 ]] || die "usage: $0 <inputs.tar> <out-root.tar>"
INPUTS_TAR=$1
OUT_TAR=$2
[[ -r $INPUTS_TAR ]] || die "missing inputs archive: $INPUTS_TAR"

TMP_ROOT=$(mktemp -d "${RYU_BOOTSTRAP_TMP:-/var/tmp}/ryu-arch.XXXXXX")
trap 'rm -rf "$TMP_ROOT"' EXIT
STAGE="$TMP_ROOT/rootfs"
mkdir -p "$STAGE"

TARBALL="${RYU_ALARM_TARBALL:-$TMP_ROOT/alarm.tar.gz}"
SIG="${RYU_ALARM_SIG:-$TARBALL.sig}"
if [[ ! -r $TARBALL ]]; then
    echo "[arch-bootstrap] Downloading Arch Linux ARM rootfs..." >&2
    curl -fL --retry 3 -o "$TARBALL" "$ALARM_URL"
    curl -fL --retry 3 -o "$SIG" "$ALARM_URL.sig"
fi
verify_tarball "$TARBALL" "$SIG"

export ARCH_CUSTOMIZE_HOOK=1
unshare --user --map-auto --mount --pid --fork --mount-proc bash -euo pipefail -c '
    stage=$1 inputs=$2 tarball=$3 max_bytes=$4
    bsdtar -xpf "$tarball" -C "$stage"
    mkdir -m 700 -p "$stage/tmp/ryukaeru-input"
    tar -xf "$inputs" -C "$stage/tmp/ryukaeru-input"
    mount --bind /dev "$stage/dev"
    mount -t proc proc "$stage/proc"
    mount -t sysfs sysfs "$stage/sys"
    cleanup() {
        umount -l "$stage/sys" "$stage/proc" "$stage/dev" 2>/dev/null || true
    }
    trap cleanup EXIT
    bash "$stage/tmp/ryukaeru-input/customize.sh" "$stage" >&2
    cleanup
    trap - EXIT
    used=$(du -sb "$stage" | awk "{print \$1}")
    if (( used > max_bytes )); then
        echo "[arch-bootstrap] ERROR: rootfs exceeds size cap ($used > $max_bytes)" >&2
        exit 1
    fi
    tar --create --numeric-owner -C "$stage" .
' _ "$STAGE" "$INPUTS_TAR" "$TARBALL" "$DEFAULT_MAX_BYTES" > "$OUT_TAR"
