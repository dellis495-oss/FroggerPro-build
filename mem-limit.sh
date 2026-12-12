#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Run a command (e.g. an Android build) in its own systemd user scope with a memory cap, so
# soong_build (~22 GB RSS during analysis) is pushed to swap at MEM_HIGH and, past MEM_MAX,
# only the build is OOM-killed -- not the desktop or whatever launched it.
#   frogger-build/mem-limit.sh bash -c 'source build/envsetup.sh; lunch ryukaeruos_FroggerPro-cp2a-user && m bacon'
#   MEM_HIGH=16G MEM_MAX=22G frogger-build/mem-limit.sh m RyuHeart
set -euo pipefail
MEM_HIGH="${MEM_HIGH:-18G}"
MEM_MAX="${MEM_MAX:-24G}"
exec systemd-run --user --scope --quiet --collect \
    -p MemoryHigh="$MEM_HIGH" -p MemoryMax="$MEM_MAX" -p MemorySwapMax=infinity \
    -- "$@"
