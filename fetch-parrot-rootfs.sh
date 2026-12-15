#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Fetch a pinned Parrot OS "core" arm64 rootfs and stage it for the Parrot chroot.
# Produces frogger-build/pending/parrot/parrot-core-arm64.tar.gz(+.sha256).
# With --push, also copies both to the phone's /data/local/chroots/ via adb.
#
# Pinned 2026-11-30 from docker.io/parrotsec/core:latest (arm64 manifest entry).
set -euo pipefail

# Keep in sync with OciPull.PARROT_MANIFEST_DIGEST in RyuHeart.
PARROT_DIGEST="sha256:f5f466de9e670eb65ca645b9c33d8340b64fac9abce801884834395819c0ef76"
SRC="docker://docker.io/parrotsec/core@${PARROT_DIGEST}"

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT_DIR="$HERE/pending/parrot"
TARBALL="$OUT_DIR/parrot-core-arm64.tar.gz"
PUSH=0
[ "${1:-}" = "--push" ] && PUSH=1

mkdir -p "$OUT_DIR"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

build_with_skopeo() {
    command -v skopeo >/dev/null 2>&1 || return 1
    command -v umoci  >/dev/null 2>&1 || return 1
    echo "[parrot] skopeo copy $SRC"
    skopeo copy --override-arch arm64 --override-os linux "$SRC" "oci:$WORK/oci:parrot"
    umoci unpack --rootless --image "$WORK/oci:parrot" "$WORK/bundle"
    ROOTFS="$WORK/bundle/rootfs"
}

build_with_podman() {
    command -v podman >/dev/null 2>&1 || return 1
    echo "[parrot] podman pull (arm64)"
    podman pull --platform linux/arm64 "docker.io/parrotsec/core@${PARROT_DIGEST}"
    cid="$(podman create --platform linux/arm64 "docker.io/parrotsec/core@${PARROT_DIGEST}" /bin/true)"
    mkdir -p "$WORK/rootfs"
    podman export "$cid" | tar -C "$WORK/rootfs" -xf -
    podman rm "$cid" >/dev/null
    ROOTFS="$WORK/rootfs"
}

ROOTFS=""
build_with_skopeo || build_with_podman || {
    echo "[parrot] ERROR: need skopeo+umoci or podman to build the rootfs" >&2
    exit 1
}

[ -x "$ROOTFS/usr/bin/apt" ] || { echo "[parrot] ERROR: rootfs has no /usr/bin/apt" >&2; exit 1; }
if command -v file >/dev/null 2>&1; then
    file "$ROOTFS/usr/bin/apt" | grep >/dev/null -i 'aarch64\|ARM aarch64' \
        || { echo "[parrot] ERROR: /usr/bin/apt is not aarch64" >&2; exit 1; }
fi

echo "[parrot] packing $TARBALL"
tar -C "$ROOTFS" -czf "$TARBALL" .
( cd "$OUT_DIR" && sha256sum "$(basename "$TARBALL")" > "$(basename "$TARBALL").sha256" )
echo "[parrot] $(cat "$TARBALL.sha256")"
echo "[parrot] apt present: $(tar tzf "$TARBALL" | grep -c '^\./usr/bin/apt$' || true)"

if [ "$PUSH" = 1 ]; then
    echo "[parrot] pushing to phone /data/local/chroots/"
    adb push "$TARBALL" /data/local/chroots/parrot-core-arm64.tar.gz
    adb push "$TARBALL.sha256" /data/local/chroots/parrot-core-arm64.tar.gz.sha256
fi
echo "[parrot] done"
