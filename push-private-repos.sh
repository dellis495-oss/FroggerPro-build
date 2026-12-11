#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Push the FroggerPro / Ryu KaeruOS repos to GitHub, keeping every one PRIVATE until release.
#
# Needs: github-cli + git-lfs, logged in once with `gh auth login` (you do that yourself).
#   sudo pacman -S github-cli && gh auth login && gh auth setup-git
#   frogger-build/push-private-repos.sh          # dry run: shows what would happen
#   frogger-build/push-private-repos.sh --go     # do it
#
# 1. Makes the two existing public repos (FroggerPro, android_kernel_...) private.
# 2. Creates private FroggerPro-prebuilts, FroggerPro-build, KernelSU-Next, rtl8812au
#    (plain private repos: GitHub does not allow private forks of public repos).
# 3. Refuses to push to any repo that is not private, then pushes submodules before parents.
set -euo pipefail

OWNER=dellis495-oss
ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DT=$ROOT/device/nothing/FroggerPro
K=$ROOT/device/nothing/FroggerPro-kernel/android_kernel_msm-6.6_nothing_sm7750
GO=0; [ "${1:-}" = --go ] && GO=1

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }
run() { echo "+ $*"; if [ "$GO" -eq 1 ]; then "$@"; fi; }

command -v gh >/dev/null || die "install github-cli first: sudo pacman -S github-cli"
gh auth status >/dev/null 2>&1 || die "run: gh auth login && gh auth setup-git"
git lfs version >/dev/null || die "git-lfs missing"
[ "$GO" -eq 1 ] || echo "(dry run; pass --go to apply)"

visibility() { gh repo view "$OWNER/$1" --json visibility -q .visibility 2>/dev/null || echo MISSING; }

ensure_private() {   # ensure_private <repo> <description>
    local r=$1 v
    v=$(visibility "$r")
    case "$v" in
        PRIVATE) echo "  $r: private" ;;
        MISSING) run gh repo create "$OWNER/$r" --private --description "$2" ;;
        *) run gh repo edit "$OWNER/$r" --visibility private --accept-visibility-change-consequences ;;
    esac
}

push() {   # push <dir> <repo> <branch>
    local d=$1 r=$2 b=$3
    if [ "$GO" -eq 1 ]; then
        [ "$(visibility "$r")" = PRIVATE ] || die "$OWNER/$r is not private; not pushing"
    fi
    run git -C "$d" push -u "$(git -C "$d" remote get-url mine >/dev/null 2>&1 && echo mine || echo origin)" "$b"
}

say "Visibility"
ensure_private FroggerPro "Ryu KaeruOS device tree for Nothing Phone (4a) Pro (FroggerPro)"
ensure_private android_kernel_msm-6.6_nothing_sm7750 "msm-6.6 kernel for FroggerPro"
ensure_private FroggerPro-prebuilts "FroggerPro binary prebuilts (proprietary blobs; private)"
ensure_private FroggerPro-build "FroggerPro / Ryu KaeruOS build, flash and OTA tooling"
ensure_private KernelSU-Next "KernelSU-Next with the FroggerPro manager key"
ensure_private rtl8812au "rtl8812au for the FroggerPro msm-6.6 kernel"

say "Push (submodules first)"
push "$DT/prebuilts" FroggerPro-prebuilts main
push "$K/KernelSU-Next" KernelSU-Next froggerpro
push "$K/drivers/net/wireless/rtl8812au" rtl8812au froggerpro
push "$K" android_kernel_msm-6.6_nothing_sm7750 ryukaeru-0.1
push "$DT" FroggerPro ryukaeru-0.1
push "$ROOT/frogger-build" FroggerPro-build main

say "Done"
echo "Submodule URLs point at $OWNER/{FroggerPro-prebuilts,KernelSU-Next,rtl8812au}."
echo "Each submodule's default branch should be set to the pushed branch (froggerpro/main) on GitHub."
