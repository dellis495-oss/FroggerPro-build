#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Build the Ryu Arch root tarball from the signature-verified Arch Linux ARM tarball.
#
#   bootstrap.sh --verify-tarball <tarball> <sig>
#   bootstrap.sh --check-size <dir> [max_bytes]
#   bootstrap.sh <inputs.tar> <out-root.tar|->
set -euo pipefail

ALARM_URL="${RYU_ALARM_URL:-http://os.archlinuxarm.org/os/ArchLinuxARM-aarch64-latest.tar.gz}"
ALARM_KEY="68B3537F39A313B3E574D06777193F152BDBE6A6"
DEFAULT_MAX_BYTES="${RYU_ARCH_MAX_BYTES:-5368709120}"   # 5 GiB

die() { echo "[arch-bootstrap] ERROR: $*" >&2; exit 1; }

verify_tarball() {
    local tarball=$1 sig=$2 gpgdir rc=0
    if [[ ! -r $tarball || ! -r $sig ]]; then
        echo "[arch-bootstrap] ERROR: missing tarball or signature: $tarball / $sig" >&2
        return 1
    fi
    gpgdir=$(mktemp -d)
    chmod 0700 "$gpgdir"
    if ! GNUPGHOME="$gpgdir" gpg -q --keyserver hkps://keyserver.ubuntu.com --recv-keys "$ALARM_KEY"; then
        echo "[arch-bootstrap] ERROR: could not fetch Arch Linux ARM signing key $ALARM_KEY" >&2
        rc=1
    elif ! GNUPGHOME="$gpgdir" gpg --status-fd 1 --verify "$sig" "$tarball" 2>/dev/null \
        | grep -q "VALIDSIG $ALARM_KEY"; then
        echo "[arch-bootstrap] ERROR: Arch Linux ARM tarball signature check failed" >&2
        rc=1
    fi
    rm -rf "$gpgdir"
    return "$rc"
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
        verify_tarball "$2" "$3" || exit 1
        echo "[arch-bootstrap] Signature OK ($ALARM_KEY)"
        exit 0 ;;
    --check-size)
        [[ $# -ge 2 && $# -le 3 ]] || die "usage: $0 --check-size <dir> [max_bytes]"
        check_size "$2" "${3:-$DEFAULT_MAX_BYTES}"
        exit 0 ;;
esac

[[ $# -eq 2 ]] || die "usage: $0 <inputs.tar> <out-root.tar|->"
INPUTS_TAR=$1
OUT_TAR=$2
[[ -r $INPUTS_TAR ]] || die "missing inputs archive: $INPUTS_TAR"

CACHE_DIR="${RYU_BOOTSTRAP_TMP:-/var/tmp}/ryu-arch-cache"
TMP_ROOT=$(mktemp -d "${RYU_BOOTSTRAP_TMP:-/var/tmp}/ryu-arch.XXXXXX")
cleanup_outer() {
    if [[ -d $TMP_ROOT ]]; then
        chmod -R u+w "$TMP_ROOT" 2>/dev/null || true
        rm -rf "$TMP_ROOT" 2>/dev/null || \
            unshare --user --map-user=0 --map-group=0 --map-auto bash -c 'chmod -R u+w "$1" 2>/dev/null || true; rm -rf "$1"' _ "$TMP_ROOT" 2>/dev/null || true
    fi
}
trap cleanup_outer EXIT
STAGE="$TMP_ROOT/rootfs"
mkdir -p "$STAGE" "$CACHE_DIR"

TARBALL="${RYU_ALARM_TARBALL:-$CACHE_DIR/ArchLinuxARM-aarch64-latest.tar.gz}"
SIG="${RYU_ALARM_SIG:-$TARBALL.sig}"
if [[ ! -r $TARBALL || ! -r $SIG ]]; then
    echo "[arch-bootstrap] Downloading Arch Linux ARM rootfs..." >&2
    curl -fL --retry 3 -o "$TARBALL.partial" "$ALARM_URL"
    curl -fL --retry 3 -o "$SIG.partial" "$ALARM_URL.sig"
    mv "$TARBALL.partial" "$TARBALL"
    mv "$SIG.partial" "$SIG"
fi
verify_tarball "$TARBALL" "$SIG" || exit 1

export ARCH_CUSTOMIZE_HOOK=1
run_unshare() {
    unshare --user --map-user=0 --map-group=0 --map-auto --mount --pid --fork --mount-proc bash -euo pipefail -c '
        stage=$1 inputs=$2 tarball=$3 max_bytes=$4
        unmount_stage() {
            umount -R "$stage/sys" "$stage/proc" "$stage/dev" 2>/dev/null || \
                umount -l "$stage/sys" "$stage/proc" "$stage/dev" 2>/dev/null || true
            umount "$stage" 2>/dev/null || umount -l "$stage" 2>/dev/null || true
        }
        cleanup() {
            unmount_stage
            chmod -R u+w "$stage" 2>/dev/null || true
            rm -rf "$stage" 2>/dev/null || true
        }
        trap cleanup EXIT
        bsdtar -xpf "$tarball" --no-xattrs --no-fflags --no-acls -C "$stage"
        mkdir -m 700 -p "$stage/tmp/ryukaeru-input"
        tar -xf "$inputs" -C "$stage/tmp/ryukaeru-input"
        rm -f "$stage/etc/resolv.conf"
        cp -L /etc/resolv.conf "$stage/etc/resolv.conf"
        mount --bind "$stage" "$stage"
        mount --rbind /dev "$stage/dev"
        mount --make-rslave "$stage/dev"
        mount -t proc proc "$stage/proc"
        mount --rbind /sys "$stage/sys"
        mount --make-rslave "$stage/sys"
        bash "$stage/tmp/ryukaeru-input/customize.sh" "$stage" >&2
        unmount_stage
        used=$(du -sb "$stage" | awk "{print \$1}")
        if (( used > max_bytes )); then
            echo "[arch-bootstrap] ERROR: rootfs exceeds size cap ($used > $max_bytes)" >&2
            exit 1
        fi
        echo "[arch-bootstrap] Size OK: $used / $max_bytes bytes" >&2
        # bsdtar writes directly to FD 1; GNU tar fails reopening "-" across userns.
        bsdtar --numeric-owner -cf - -C "$stage" .
    ' _ "$STAGE" "$INPUTS_TAR" "$TARBALL" "$DEFAULT_MAX_BYTES"
}
if [[ $OUT_TAR == - ]]; then
    run_unshare
else
    run_unshare > "$OUT_TAR"
fi
