#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Build the Step-6 native Arch Linux ARM (aarch64) hardware package repository.
#
#   build-ryu-pkgs.sh --check [--only <pkg>] [--sign]
#   build-ryu-pkgs.sh --build [--only <pkg>] [--sign]
set -euo pipefail

PKGS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ARCH_DIR=$(dirname "$PKGS_DIR")
FB=$(dirname "$ARCH_DIR")
PKGS_SRC_DIR="${RYU_PKGS_DIR:-$PKGS_DIR}"
RYU_ARCH_REPO="${RYU_ARCH_REPO:-$FB/local-builds/ryu-arch-repo}"
KAERU_KBD_SRC="${RYU_KAERU_KBD_SRC:-/home/reaper/Frogger/kaeru-keyboard}"

ALARM_URL="${RYU_ALARM_URL:-http://os.archlinuxarm.org/os/ArchLinuxARM-aarch64-latest.tar.gz}"
ALARM_KEY="68B3537F39A313B3E574D06777193F152BDBE6A6"
CACHE_DIR="${RYU_BOOTSTRAP_TMP:-/var/tmp}/ryu-arch-cache"
TARBALL="${RYU_ALARM_TARBALL:-$CACHE_DIR/ArchLinuxARM-aarch64-latest.tar.gz}"
SIG="${RYU_ALARM_SIG:-$TARBALL.sig}"

# Strict dependency order:
#   qrtr -> rmtfs, tqftpserv, pd-mapper
#   ryu-hexagonrpcd
#   ryu-audioreach
#   libssc -> iio-sensor-proxy-ssc
#   kaeru-keyboard (local source tree from RYU_KAERU_KBD_SRC)
#   ryu-llama
ALL_PKGS=(
    qrtr
    rmtfs
    tqftpserv
    pd-mapper
    ryu-hexagonrpcd
    ryu-audioreach
    libssc
    iio-sensor-proxy-ssc
    kaeru-keyboard
    ryu-llama
)

die() { echo "[ryu-pkgs] ERROR: $*" >&2; exit 1; }

usage() {
    cat <<'USAGE'
Usage: build-ryu-pkgs.sh (--check | --build) [--only <pkg>] [--sign]
  --check        Read-only dry-run: verify build order, PKGBUILDs, and host tools.
  --build        Build packages in an unprivileged aarch64 Arch staging rootfs
                 and emit ryu.db.tar.gz + SHA256SUMS into RYU_ARCH_REPO.
  --only <pkg>   Check or rebuild only the specified package (pre-installing any
                 already-built local dependencies from RYU_ARCH_REPO).
  --sign         GPG-sign built packages and ryu.db.tar.gz using RYU_GPG_KEY.

Environment:
  RYU_ARCH_REPO      Output repo dir (default: $FB/local-builds/ryu-arch-repo)
  RYU_GPG_KEY        GPG key ID/fingerprint for --sign
  RYU_BOOTSTRAP_TMP  Temp/cache parent directory (default: /var/tmp)
  RYU_ALARM_TARBALL  Override cached ArchLinuxARM-aarch64-latest.tar.gz path
  RYU_ALARM_SIG      Override cached tarball signature path
  RYU_ALARM_URL      Override Arch Linux ARM tarball download URL
  RYU_PKGS_DIR       Override PKGBUILDs source directory
  RYU_KAERU_KBD_SRC  Override kaeru-keyboard source directory
USAGE
}

is_known_pkg() {
    local target=$1 p
    for p in "${ALL_PKGS[@]}"; do
        [[ $p == "$target" ]] && return 0
    done
    return 1
}

pkg_local_deps() {
    case "$1" in
        rmtfs|tqftpserv|pd-mapper) echo "qrtr" ;;
        iio-sensor-proxy-ssc) echo "libssc" ;;
        *) echo "" ;;
    esac
}

verify_tarball() {
    local tarball=$1 sig=$2 gpgdir rc=0
    if [[ ! -r $tarball || ! -r $sig ]]; then
        echo "[ryu-pkgs] ERROR: missing tarball or signature: $tarball / $sig" >&2
        return 1
    fi
    gpgdir=$(mktemp -d)
    chmod 0700 "$gpgdir"
    if ! GNUPGHOME="$gpgdir" gpg -q --keyserver hkps://keyserver.ubuntu.com --recv-keys "$ALARM_KEY"; then
        echo "[ryu-pkgs] ERROR: could not fetch Arch Linux ARM signing key $ALARM_KEY" >&2
        rc=1
    elif ! GNUPGHOME="$gpgdir" gpg --status-fd 1 --verify "$sig" "$tarball" 2>/dev/null \
        | grep -q "VALIDSIG $ALARM_KEY"; then
        echo "[ryu-pkgs] ERROR: Arch Linux ARM tarball signature check failed" >&2
        rc=1
    fi
    rm -rf "$gpgdir"
    return "$rc"
}

mode=""
only_pkg=""
do_sign=0

while (($# > 0)); do
    case "$1" in
        --check|--build)
            [[ -z $mode ]] || die "choose one of --check or --build"
            mode=${1#--}
            shift ;;
        --only)
            [[ $# -ge 2 ]] || die "--only requires a package name"
            only_pkg=$2
            is_known_pkg "$only_pkg" || die "unknown package: $only_pkg (expected one of: ${ALL_PKGS[*]})"
            shift 2 ;;
        --sign)
            do_sign=1
            shift ;;
        -h|--help)
            usage
            exit 0 ;;
        *)
            die "unknown option: $1" ;;
    esac
done

[[ -n $mode ]] || { usage >&2; exit 2; }

if [[ -n $only_pkg ]]; then
    BUILD_LIST=("$only_pkg")
else
    BUILD_LIST=("${ALL_PKGS[@]}")
fi

if [[ $mode == check ]]; then
    missing=0
    echo "Ryu Arch Step-6 build plan (dependency order):"
    echo "  Full order: qrtr -> {rmtfs, tqftpserv, pd-mapper}; ryu-hexagonrpcd; ryu-audioreach; libssc -> iio-sensor-proxy-ssc; kaeru-keyboard; ryu-llama"
    echo "  Output repo: $RYU_ARCH_REPO"
    echo "  Signing: $( (( do_sign )) && echo "enabled (RYU_GPG_KEY=${RYU_GPG_KEY:-<unset>})" || echo "disabled" )"
    echo "Selected packages:"
    for p in "${BUILD_LIST[@]}"; do
        deps=$(pkg_local_deps "$p")
        pkgbuild="$PKGS_SRC_DIR/$p/PKGBUILD"
        if [[ -r $pkgbuild ]]; then
            status="OK"
        else
            status="MISSING"
            missing=1
        fi
        if [[ -n $deps ]]; then
            echo "  - $p (local dep: $deps) [$status: $pkgbuild]"
        else
            echo "  - $p [$status: $pkgbuild]"
        fi
        if [[ $p == kaeru-keyboard ]]; then
            if [[ -f $KAERU_KBD_SRC/meson.build ]]; then
                echo "    source: OK ($KAERU_KBD_SRC/meson.build)"
            else
                echo "    source: MISSING ($KAERU_KBD_SRC/meson.build)"
                missing=1
            fi
        fi
    done
    echo "Host tools:"
    for tool in qemu-aarch64-static repo-add bsdtar; do
        if path=$(command -v "$tool" 2>/dev/null); then
            echo "  - $tool: OK ($path)"
        else
            echo "  - $tool: MISSING"
            missing=1
        fi
    done
    for tool in unshare curl gpg sha256sum; do
        if path=$(command -v "$tool" 2>/dev/null); then
            echo "  - $tool: OK ($path)"
        else
            echo "  - $tool: MISSING (required for --build)"
        fi
    done
    if (( do_sign )); then
        if [[ -n ${RYU_GPG_KEY:-} ]]; then
            echo "  - RYU_GPG_KEY: set ($RYU_GPG_KEY)"
        else
            echo "  - RYU_GPG_KEY: MISSING (required for --sign)"
            missing=1
        fi
    fi
    if (( missing )); then
        die "check failed: missing required PKGBUILD(s), tool(s), or signing key"
    fi
    echo "[ryu-pkgs] Check passed (read-only)."
    exit 0
fi

# --build
[[ $EUID != 0 ]] || die "run as a regular build user (not root)"
for tool in qemu-aarch64-static repo-add bsdtar unshare curl gpg sha256sum; do
    command -v "$tool" >/dev/null || die "missing host tool: $tool"
done
if [[ $(uname -m) != aarch64 ]]; then
    binfmt=/proc/sys/fs/binfmt_misc/qemu-aarch64
    grep -qx enabled "$binfmt" && grep -q '^flags: .*F' "$binfmt" \
        || die "need enabled ARM64 binfmt with F flag ($binfmt)"
fi
if (( do_sign )); then
    [[ -n ${RYU_GPG_KEY:-} ]] || die "--sign requires RYU_GPG_KEY"
    gpg --list-secret-keys "$RYU_GPG_KEY" >/dev/null 2>&1 \
        || die "GPG secret key not found: $RYU_GPG_KEY"
fi
for p in "${BUILD_LIST[@]}"; do
    [[ -r $PKGS_SRC_DIR/$p/PKGBUILD ]] || die "missing PKGBUILD: $PKGS_SRC_DIR/$p/PKGBUILD"
    if [[ $p == kaeru-keyboard ]]; then
        [[ -f $KAERU_KBD_SRC/meson.build ]] || die "missing kaeru-keyboard source: $KAERU_KBD_SRC/meson.build"
    fi
done

mkdir -p "$CACHE_DIR" "$RYU_ARCH_REPO"
if [[ ! -r $TARBALL || ! -r $SIG ]]; then
    echo "[ryu-pkgs] Downloading Arch Linux ARM rootfs..." >&2
    curl -fL --retry 3 -o "$TARBALL.partial" "$ALARM_URL"
    curl -fL --retry 3 -o "$SIG.partial" "$ALARM_URL.sig"
    mv "$TARBALL.partial" "$TARBALL"
    mv "$SIG.partial" "$SIG"
fi
verify_tarball "$TARBALL" "$SIG" || exit 1

TMP_ROOT=$(mktemp -d "${RYU_BOOTSTRAP_TMP:-/var/tmp}/ryu-pkgbuild.XXXXXX")
cleanup_outer() {
    if [[ -d $TMP_ROOT ]]; then
        chmod -R u+w "$TMP_ROOT" 2>/dev/null || true
        rm -rf "$TMP_ROOT" 2>/dev/null || \
            unshare --user --map-user=0 --map-group=0 --map-auto bash -c \
                'chmod -R u+w "$1" 2>/dev/null || true; rm -rf "$1"' _ "$TMP_ROOT" 2>/dev/null || true
    fi
}
trap cleanup_outer EXIT

STAGE="$TMP_ROOT/rootfs"
OUT_STAGE="$TMP_ROOT/out"
mkdir -p "$STAGE" "$OUT_STAGE"

BUILD_LIST_STR="${BUILD_LIST[*]}"
HOST_QEMU=$(command -v qemu-aarch64-static)

GUEST_SCRIPT="$TMP_ROOT/build-guest.sh"
cat > "$GUEST_SCRIPT" <<'GUEST'
#!/bin/bash
set -euo pipefail

pacman-key --init
pacman-key --populate archlinuxarm
drop_pkgs=$(pacman -Qq 2>/dev/null | grep -E '^(linux-aarch64|linux-firmware|mkinitcpio)' || true)
if [[ -n $drop_pkgs ]]; then
    pacman -Rdd --noconfirm $drop_pkgs
fi
pacman -Syu --noconfirm --disable-sandbox
pacman -S --noconfirm --needed --disable-sandbox base-devel git meson ninja cmake pkgconf python

# Non-root builder user for makepkg (deps are pre-installed as chroot uid 0 so no sudo is needed).
id builder >/dev/null 2>&1 || useradd -m -u 1001 -s /bin/bash builder
chown -R builder:builder /work/src /work/out

pkg_local_deps() {
    case "$1" in
        rmtfs|tqftpserv|pd-mapper) echo qrtr ;;
        iio-sensor-proxy-ssc) echo libssc ;;
        *) echo "" ;;
    esac
}

is_local_pkg() {
    case "$1" in
        qrtr|rmtfs|tqftpserv|pd-mapper|ryu-hexagonrpcd|ryu-audioreach|libssc|iio-sensor-proxy-ssc|kaeru-keyboard|ryu-llama) return 0 ;;
        *) return 1 ;;
    esac
}

shopt -s nullglob
for p in "$@"; do
    echo "[ryu-pkgs] === Building $p ===" >&2
    deps=$(pkg_local_deps "$p")
    for d in $deps; do
        if ! pacman -Qq "$d" >/dev/null 2>&1; then
            cand=("/work/out/${d}"-[0-9]*.pkg.tar.zst "/work/pre/${d}"-[0-9]*.pkg.tar.zst)
            if [[ ${#cand[@]} -eq 0 ]]; then
                echo "[ryu-pkgs] ERROR: missing built local dependency '$d' for '$p'" >&2
                exit 1
            fi
            echo "[ryu-pkgs] Installing local dependency: ${cand[0]}" >&2
            pacman -U --noconfirm --disable-sandbox "${cand[0]}"
        fi
    done
    if [[ $p == iio-sensor-proxy-ssc ]] && pacman -Qq iio-sensor-proxy >/dev/null 2>&1; then
        pacman -Rdd --noconfirm iio-sensor-proxy
    fi
    # Pre-install repo depends/makedepends as chroot uid 0 (rootless unshare cannot sudo back to root).
    mapfile -t repo_deps < <(
        (
            depends=()
            makedepends=()
            source "/work/src/$p/PKGBUILD"
            for dep in "${depends[@]}" "${makedepends[@]}"; do
                dep=${dep%%[<>=]*}
                [[ -n $dep ]] && printf '%s\n' "$dep"
            done
        ) | sort -u | while IFS= read -r dep; do
            is_local_pkg "$dep" || printf '%s\n' "$dep"
        done
    )
    if [[ ${#repo_deps[@]} -gt 0 ]]; then
        echo "[ryu-pkgs] Installing deps for $p: ${repo_deps[*]}" >&2
        pacman -S --noconfirm --needed --disable-sandbox "${repo_deps[@]}"
    fi
    su - builder -c "cd /work/src/$p && PKGDEST=/work/out PKGEXT=.pkg.tar.zst makepkg --noconfirm --cleanbuild"
    built=("/work/out/${p}"-[0-9]*.pkg.tar.zst)
    if [[ ${#built[@]} -eq 0 ]]; then
        echo "[ryu-pkgs] ERROR: no ${p}-*.pkg.tar.zst produced in /work/out" >&2
        exit 1
    fi
    # Install newly built package so downstream deps (rmtfs->qrtr, iio-sensor-proxy-ssc->libssc) resolve.
    if [[ $p == qrtr || $p == libssc ]]; then
        for bp in "${built[@]}"; do
            [[ $(basename "$bp") == "${p}"-* ]] || continue
            pacman -U --noconfirm --disable-sandbox "$bp"
        done
    fi
done
GUEST
chmod 755 "$GUEST_SCRIPT"

# Build packages inside an unprivileged Arch Linux ARM aarch64 staging rootfs.
unshare --user --map-user=0 --map-group=0 --map-auto --mount --pid --fork --mount-proc bash -euo pipefail -c '
    stage=$1 tarball=$2 pkgs_src=$3 repo_in=$4 out_stage=$5 build_list_str=$6 host_qemu=$7 guest_script=$8 kaeru_kbd_src=$9
    read -r -a build_list <<< "$build_list_str"

    unmount_stage() {
        umount -R "$stage/sys" "$stage/proc" "$stage/dev" 2>/dev/null || \
            umount -l "$stage/sys" "$stage/proc" "$stage/dev" 2>/dev/null || true
        umount "$stage" 2>/dev/null || umount -l "$stage" 2>/dev/null || true
    }
    cleanup() {
        unmount_stage
    }
    trap cleanup EXIT

    bsdtar -xpf "$tarball" --no-xattrs --no-fflags --no-acls -C "$stage"
    rm -f "$stage/etc/resolv.conf"
    cp -L /etc/resolv.conf "$stage/etc/resolv.conf"

    if [[ -x $host_qemu && ! -e $stage/usr/bin/qemu-aarch64-static ]]; then
        install -m 755 "$host_qemu" "$stage/usr/bin/qemu-aarch64-static"
    fi

    # Disable Landlock filesystem sandboxing & CheckSpace for emulated chroot builds.
    if grep -q "^#DisableSandboxFilesystem$" "$stage/etc/pacman.conf"; then
        sed -i "s/^#DisableSandboxFilesystem$/DisableSandboxFilesystem/" "$stage/etc/pacman.conf"
    elif grep -q "^#DisableSandbox$" "$stage/etc/pacman.conf"; then
        sed -i "s/^#DisableSandbox$/DisableSandbox/" "$stage/etc/pacman.conf"
    fi
    sed -i "s/^CheckSpace$/#CheckSpace/" "$stage/etc/pacman.conf"
    if ! grep -q "^IgnorePkg = .*linux-aarch64" "$stage/etc/pacman.conf"; then
        sed -i "/^\[options\]/a IgnorePkg = linux-aarch64 linux-firmware* mkinitcpio" "$stage/etc/pacman.conf"
    fi

    mkdir -p "$stage/work/src" "$stage/work/out" "$stage/work/pre"
    install -m 755 "$guest_script" "$stage/work/build-guest.sh"
    for p in "${build_list[@]}"; do
        cp -a --no-preserve=ownership "$pkgs_src/$p" "$stage/work/src/$p"
        if [[ $p == kaeru-keyboard ]]; then
            mkdir -p "$stage/work/src/kaeru-keyboard/kaeru-keyboard-src"
            tar --exclude=.git --exclude=build --exclude=stage-arm64 -cf - -C "$kaeru_kbd_src" . | \
                tar -xf - -C "$stage/work/src/kaeru-keyboard/kaeru-keyboard-src"
        fi
    done
    # Copy any previously built packages so --only can satisfy local deps (qrtr, libssc).
    shopt -s nullglob
    for f in "$repo_in"/*.pkg.tar.zst; do
        cp -a --no-preserve=ownership "$f" "$stage/work/pre/"
    done
    shopt -u nullglob

    mount --bind "$stage" "$stage"
    mount --rbind /dev "$stage/dev"
    mount --make-rslave "$stage/dev"
    mount -t proc proc "$stage/proc"
    mount --rbind /sys "$stage/sys"
    mount --make-rslave "$stage/sys"

    chroot "$stage" /bin/bash /work/build-guest.sh "${build_list[@]}"

    shopt -s nullglob
    for f in "$stage/work/out"/*.pkg.tar.zst; do
        cp -a --no-preserve=ownership "$f" "$out_stage/"
    done
    shopt -u nullglob
' _ "$STAGE" "$TARBALL" "$PKGS_SRC_DIR" "$RYU_ARCH_REPO" "$OUT_STAGE" "$BUILD_LIST_STR" "$HOST_QEMU" "$GUEST_SCRIPT" "$KAERU_KBD_SRC"

shopt -s nullglob
new_pkgs=("$OUT_STAGE"/*.pkg.tar.zst)
shopt -u nullglob
(( ${#new_pkgs[@]} > 0 )) || die "no .pkg.tar.zst packages produced"

# Replace only rebuilt package filenames in RYU_ARCH_REPO so --only preserves the rest.
for newp in "${new_pkgs[@]}"; do
    base=$(basename "$newp")
    # Strip -<pkgver>-<pkgrel>-<arch>.pkg.tar.zst to derive <pkgname>.
    pkgname=$(echo "$base" | sed -E 's/-[^-]+-[^-]+-[^-]+\.pkg\.tar\.zst$//')
    rm -f "$RYU_ARCH_REPO/${pkgname}"-[0-9]*.pkg.tar.zst "$RYU_ARCH_REPO/${pkgname}"-[0-9]*.pkg.tar.zst.sig
    install -m 644 "$newp" "$RYU_ARCH_REPO/$base"
    if (( do_sign )); then
        gpg --batch --yes --detach-sign --use-agent -u "$RYU_GPG_KEY" -o "$RYU_ARCH_REPO/$base.sig" "$RYU_ARCH_REPO/$base"
    fi
done

shopt -s nullglob
repo_pkgs=("$RYU_ARCH_REPO"/*.pkg.tar.zst)
shopt -u nullglob
(( ${#repo_pkgs[@]} > 0 )) || die "no packages found in $RYU_ARCH_REPO"

rm -f "$RYU_ARCH_REPO"/ryu.db* "$RYU_ARCH_REPO"/ryu.files*
repo_add_args=()
if (( do_sign )); then
    repo_add_args+=(-s -k "$RYU_GPG_KEY")
fi
repo-add "${repo_add_args[@]}" "$RYU_ARCH_REPO/ryu.db.tar.gz" "${repo_pkgs[@]}"

(
    cd "$RYU_ARCH_REPO"
    sum_files=(*.pkg.tar.zst ryu.db.tar.gz)
    shopt -s nullglob
    sigs=(*.sig)
    shopt -u nullglob
    sum_files+=("${sigs[@]}")
    sha256sum "${sum_files[@]}" > SHA256SUMS
    sha256sum -c --quiet SHA256SUMS
)

echo "[ryu-pkgs] Built repository: $RYU_ARCH_REPO"
ls -lh "$RYU_ARCH_REPO"
