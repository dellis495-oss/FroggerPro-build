#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# make.sh OUT.so: build the Phosh quick setting for the phone. Needs clang and lld.
set -euo pipefail
clang --target=aarch64-linux-gnu -O2 -ffreestanding -fvisibility=hidden -fno-stack-protector -shared -fPIC \
    -nostdlib -fuse-ld=lld -Wl,-z,now -Wl,-soname,libphosh-plugin-ryu-android.so -Wall -Wextra -Werror \
    -o "${1:?usage: make.sh OUT.so}" "$(dirname "${BASH_SOURCE[0]}")/ryu-android.c"
