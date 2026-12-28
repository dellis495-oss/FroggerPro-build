# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Sourced by the inputs.sh of NetHunter and Ryu Arch. Needs TOP and RYU_PUBLIC.
# Kaeru Camera: the sensor table comes from this phone's vendor files and the picture library from source.
# Both are made at build time; the table holds vendor settings and stays out of git and public downloads.
CAMERA_SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CAMERA_VENDOR=${CAMERA_VENDOR:-$TOP/vendor/nothing/FroggerPro/proprietary/vendor/lib64/camera}
make_camera() {
    mkdir -p "$1/camera"
    [[ ${RYU_PUBLIC:-0} != 0 ]] || python3 -I "$CAMERA_SRC/export-cameras.py" "$CAMERA_VENDOR" "$1/camera/cameras.json" >/dev/null
    clang --target=aarch64-linux-gnu -O3 -mcpu=cortex-a78 -ffreestanding -fno-builtin -fno-stack-protector \
        -shared -fPIC -nostdlib -fuse-ld=lld -Wall -Werror -o "$1/camera/libkaeru-pixels.so" "$CAMERA_SRC/kaeru_pixels.c"
}
check_camera() {
    local trial ok=0
    trial=$(mktemp -d)
    make_camera "$trial" || ok=1
    rm -rf "$trial"
    (( ! ok )) || { echo "Kaeru Camera parts can't be made (needs clang, lld and $CAMERA_VENDOR)" >&2; exit 1; }
}
