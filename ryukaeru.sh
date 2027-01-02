#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# One front door for building, imaging, flashing, cleaning and publishing RyuKaeruOS.
# It calls the existing frogger-build scripts; their own preflights and prompts still apply.
#
#   ryukaeru.sh / ryukaeru.bat              interactive menu (also: menu --check for previews only)
#   ryukaeru.sh status                      what is built, staged and running right now
#   ryukaeru.sh build android|all|release|apps   Android OTA | OTA + apps + 55 GiB image | versioned release | 25 standalone APKs
#   ryukaeru.sh image                       55 GiB Linux image for slot B, reusing built Android
#   ryukaeru.sh repartition                 first dual boot setup: make the 55 GiB Linux partition.
#                                           ERASES THE PHONE; run "flash both --wipe" straight after
#   ryukaeru.sh flash A|B|both|recovery     android (A), linux (B), both slots, or recovery_a only
#   ryukaeru.sh verify --go                 compare the flashed 55 GiB partition with its image;
#                                           only between a flash and the first Linux start
#   ryukaeru.sh test                        read-only verification runner (packaging, host, offline tests)
#   ryukaeru.sh clean staging|out|partial|images   see "Clean" below
#   ryukaeru.sh stage                       stage already-built Android OTA and apps into releases/ without rebuilding
#   ryukaeru.sh field-usb-kit [args...]     build or verify a USB Field Kit (make-field-usb-kit.py). No --go:
#                                           it runs at once and only adds a new folder under --out
#   ryukaeru.sh publish rom|apps|site       upload an already built release (rom also uploads apps) or deploy site
#
# Every command is a dry run until you add --go. With --go it prints the plan again and asks
# you to confirm [y/N]. One --go is one job: a build never flashes, and nothing publishes itself.
#
# Options
#   --check           Explicit dry run (default). Cannot be combined with --go.
#   --go              Do it. Needs a terminal, because it asks you to type a phrase.
#   --clean           build android|all: delete out/ first (full rebuild, many hours).
#   -j N              build release: parallel jobs (default: half the CPUs).
#   --recovery NAME   build android|all|release|apps: ryu, the only recovery (kept so old commands work).
#   --linux NAME      image, build all, repartition, flash, verify: nethunter (default) or arch.
#   --bundle DIR      image check, repartition, flash, verify: use this slot B image, not the newest one.
#   --wipe            flash android|both: also erase Android userdata and metadata.
#   --replace-linux   flash android: go on even if Linux lives inside super and will be erased.
#   --repair          verify: rewrite only the chunks that differ.
#   --keep N          clean images: how many finished images to keep (default 2, minimum 1).
#   --again           publish: repeat it although these files are public, to finish a failed run.
#   --verify          image: do not build; check the GPT, filesystems and checksums of an image.
#   BUILD_NUMBER=...  optional env override for Android builds (default: kaeru.<UTC timestamp>).
#
# Clean
#   staging   m installclean: drop staged files, keep compiled objects
#   out       m clean: delete out/
#   partial   delete slot B runs that never finished; keeps any with an OTA, apps or a root image
#   images    delete finished slot B runs except the newest --keep N
#   Nothing here touches releases/, R2, keys or the phone.
#
# This PC
#   Optional settings come from ~/.config/ryukaeru/host.sh; see ryukaeru.host.example. If it
#   names a read-only project drive, Android work happens in a writable layer over that drive.
#   Mounting the layer needs root: the script asks sudo, or start it with "wsl -u root".
#   It drops back to your own user before it does anything else.
#
# The whole file is parsed before it runs, so an edit cannot change a job that is under way.
{
# Android helpers source this entry point to reuse the same settings. Sourcing
# must not start the menu, mount anything or change the caller's shell options.
ryukaeru_build_environment() {
    export USE_CCACHE=1 CCACHE_EXEC=/usr/bin/ccache
    # nsjail creates an empty file here if the cache directory is missing.
    mkdir -p "$("$CCACHE_EXEC" -k cache_dir)" || return 1
    export RELEASE=RELEASE RELEASE_TYPE=RELEASE KAERU_RELEASE_HARDEN=true
    export FROGGER_RECOVERY=ryu FROGGER_GAPPS=sandboxed
    if [[ -z ${BUILD_NUMBER:-} ]]; then
        BUILD_NUMBER="kaeru.$(date -u +%Y%m%d%H%M%S)" || return 1
    fi
    export BUILD_NUMBER
}
if [[ ${BASH_SOURCE[0]} != "$0" ]]; then return 0; fi

set -euo pipefail

SELF=$(readlink -f "${BASH_SOURCE[0]}")
TOOLS=$(cd "$(dirname "$SELF")" && pwd)
# A copy opened outside the source tree delegates to this PC's installed checkout.
if [[ ! -f $TOOLS/combined-build-only.sh ]]; then
    installed=${RYUKAERU_INSTALLED:-/home/reaps/ryu/ryukaeru.sh}
    if [[ -x $installed && ! $SELF -ef $installed ]]; then
        exec "$installed" "$@"
    fi
    echo "Missing frogger-build helpers. Run the installed RyuKaeru checkout." >&2
    exit 1
fi
if [[ ${1:-} == field-usb-kit ]]; then
    shift
    exec python3 "$TOOLS/make-field-usb-kit.py" "$@"
fi
BUILDS=$TOOLS/local-builds
OTA_URL=https://ota.reapingonline.org/ryukaeruos
OWNER=$(stat -c %U "$SELF")
ARGS=("$@")
# Every slot B image that the bootloader checks. The root filesystem is flashed after these.
SLOT_B=(boot init_boot dtbo vendor_boot pvmfw vbmeta recovery vbmeta_system vbmeta_vendor)
STANDALONE_APPS_COUNT=25
# Which Linux goes on slot B. LINUX_SET stays empty until someone chooses with --linux.
LINUX_OS=nethunter LINUX_SET=""
RECOVERY_SET=""
linux_name() { if [[ $LINUX_OS == arch ]]; then echo "Ryu Arch"; else echo "NetHunter Pro"; fi; }

# TTY-only Obsidian + Emerald ANSI palette (ZERO escape codes when piped or NO_COLOR is set).
if [[ -t 1 && -z ${NO_COLOR:-} && ${TERM:-} != dumb ]]; then
    C_EM=$'\033[38;2;22;184;112m'
    C_GL=$'\033[38;2;44;232;150m'
    C_MT=$'\033[38;2;159;216;190m'
    C_AM=$'\033[38;2;245;158;11m'
    C_CR=$'\033[38;2;240;82;79m'
    C_DIM=$'\033[38;2;160;169;166m'
    C_BD=$'\033[1m'
    C_RS=$'\033[0m'
else
    C_EM="" C_GL="" C_MT="" C_AM="" C_CR="" C_DIM="" C_BD="" C_RS=""
fi
if [[ -t 2 && -z ${NO_COLOR:-} && ${TERM:-} != dumb ]]; then
    E_CR=$'\033[38;2;240;82;79m'
    E_BD=$'\033[1m'
    E_RS=$'\033[0m'
else
    E_CR="" E_BD="" E_RS=""
fi

usage() { sed -n '5,/^# The whole file/{ /^# The whole file/!s/^# \{0,1\}//p; }' "$SELF"; }
fail()  { printf '%s%sSTOP:%s %s\n' "$E_BD" "$E_CR" "$E_RS" "$*" >&2; exit 1; }
say()   { printf '\n%s%s== %s%s\n' "$C_BD" "$C_EM" "$*" "$C_RS"; }

# Each child gets its own option parser, private mount namespace and locks.
# Never turn menu input into shell code or carry an approval into another job.
menu_pick() {
    local title=$1 label n=0
    shift
    say "$title"
    for label in "$@"; do
        n=$((n+1))
        printf '  %2d   %s\n' "$n" "$label"
    done
    printf '   0   %s\n' "$back"
    while :; do
        read -r -p 'Choose a number: ' choice || exit 0
        case $choice in
            0|q|Q) choice=0; return ;;
            *) if [[ $choice =~ ^[1-9][0-9]{0,5}$ ]] && (( choice <= n )); then return 0; fi ;;
        esac
        echo "Choose 0 through $n."
    done
}

# The image used without --bundle. $1 is the frogger-build folder to load the picker from.
newest_bundle() {
    PYTHONDONTWRITEBYTECODE=1 python3 - "$1" "$BUILDS" "${2:-$LINUX_OS}" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import dualboot_bundle
try:
    print(dualboot_bundle.select(sys.argv[3], Path(sys.argv[1]), Path(sys.argv[2])))
except (OSError, ValueError) as error:
    sys.exit(str(error))
PY
}

menu_bundle() {
    local entry path run label stamp size newest os
    local -a paths=() names=()
    if [[ -d $BUILDS && ! -L $BUILDS ]]; then
        newest=" $(newest_bundle "$TOOLS" nethunter 2>/dev/null || true) $(newest_bundle "$TOOLS" arch 2>/dev/null || true) "
        while IFS= read -r -d '' entry; do
            path=${entry#* }
            path=${path%/SHA256SUMS}
            [[ -f $path/SHA256SUMS && -f $path/LAYOUT.txt && ! -L $path ]] || continue
            [[ $(<"$path/LAYOUT.txt") == ryu_linux ]] || continue
            [[ $path != *$'\n'* && $path != *$'\e'* ]] || continue
            os=${path##*/}
            run=$(basename "${path%/*}")
            [[ $os == nethunter ]] || run="$run $os"
            stamp=$(date -r "$path/SHA256SUMS" '+%F %H:%M' 2>/dev/null || echo "unknown")
            size=$(du -sh "$path" 2>/dev/null | cut -f1 || echo "?")
            label="$run  ($stamp, $size)"
            [[ $newest != *" $path "* ]] || label="$label  [newest]"
            paths+=("$path")
            names+=("$label")
        # The order dualboot_bundle.select uses. A folder's own date changes when it is moved.
        done < <(find "$BUILDS" -mindepth 3 -maxdepth 3 -type f \( -path '*/nethunter/SHA256SUMS' -o -path '*/arch/SHA256SUMS' \) -printf '%T@ %p\0' 2>/dev/null |
            LC_ALL=C sort -z -k1,1nr -k2r)
    fi
    if (( ! ${#paths[@]} )); then
        echo "No completed 55 GiB Linux bundles. Choose Build to create one."
        return 1
    fi
    echo "Older bundles may lack encryption support. Flash preflight checks the boot scripts."
    menu_pick "Select a Slot B bundle" "${names[@]}"
    (( choice )) || return 1
    job+=(--bundle "${paths[choice-1]}")
}

menu_linux() {
    menu_pick "Slot B Linux distro" \
        "NetHunter Pro (Debian / Kali)" \
        "Ryu Arch (Arch Linux ARM + Plasma Mobile)"
    case $choice in
        1) job+=(--linux nethunter) ;;
        2) job+=(--linux arch) ;;
        0) return 1 ;;
    esac
}

interactive_menu() {
    local choice section back reply keep preview=$1
    local -a job
    [[ -t 0 ]] || fail "Menu needs an interactive terminal"
    while :; do
        job=()
        back=Exit
        printf '\n%s%sRyuKaeruOS%s  %s/%s  %sNothing Phone 4a Pro%s  %s(recovery=%s, %s apps)%s\n' \
            "$C_BD" "$C_GL" "$C_RS" "$C_EM" "$C_RS" "$C_BD" "$C_RS" "$C_DIM" "ryu" "$STANDALONE_APPS_COUNT" "$C_RS"
        if (( preview )); then printf '%sPreview only. Execution is disabled.%s\n' "$C_AM" "$C_RS"
        else printf '%sEvery action starts with a dry run. Enter cancels at the approval prompt.%s\n' "$C_DIM" "$C_RS"; fi
        menu_pick "Main menu" "Build or create a 55 GiB image" "Flash" "Clean" "Publish" "Verify or repair" "Status" "Test suite (read-only)"
        section=$choice
        back=Back
        case $section in
            0) return 0 ;;
            1)
                menu_pick "Build" "Full build - Android, apps and 55 GiB Linux image" \
                    "Slot A - Android only" "Slot B - create 55 GiB .img and .simg using existing Android" \
                    "Stage a ROM and apps release without publishing" \
                    "Clean full build - delete Android out/ first" "Clean Android build - delete out/ first" \
                    "Slot B - create 55 GiB Ryu Arch image using existing Android" \
                    "Standalone apps - build & sign all ${STANDALONE_APPS_COUNT} APKs"
                case $choice in
                    1) job=(build all); menu_linux || continue ;; 2) job=(build android) ;; 3) job=(image) ;;
                    4) job=(build release) ;; 5) job=(build all --clean); menu_linux || continue ;; 6) job=(build android --clean) ;;
                    7) job=(image --linux arch) ;; 8) job=(build apps) ;;
                    0) continue ;;
                esac ;;
            2)
                menu_pick "Flash" "Slot A - Android" "Slot B - replace Linux" "Both - replace Linux, keep Android data" \
                    "Slot A - wipe Android data" "Both - erase Android and Linux data" \
                    "First dual boot setup - make the 55 GiB Linux partition (ERASES THE PHONE)" \
                    "Slot A recovery - flash recovery_a only"
                case $choice in
                    1) job=(flash A) ;; 2) job=(flash B) ;; 3) job=(flash both) ;;
                    4) job=(flash A --wipe) ;; 5) job=(flash both --wipe) ;;
                    6) job=(repartition) ;; 7) job=(flash recovery) ;;
                    0) continue ;;
                esac
                if [[ ${job[1]:-} != A && ${job[1]:-} != recovery ]]; then menu_bundle || continue; fi ;;
            3)
                menu_pick "Clean" "Clear staged Android files" "Delete Android out/" \
                    "Remove incomplete image runs" "Remove old completed image runs"
                case $choice in
                    1) job=(clean staging) ;; 2) job=(clean out) ;; 3) job=(clean partial) ;;
                    4)
                        read -r -p "Finished images to keep [2]: " keep || return 0
                        job=(clean images --keep "${keep:-2}") ;;
                    0) continue ;;
                esac ;;
            4)
                menu_pick "Publish staged files to R2" "ROM and apps" "Apps only" \
                    "Stage built ROM and apps into releases/ (no rebuild)" \
                    "Deploy reapingonline.org site"
                case $choice in
                    1) job=(publish rom) ;; 2) job=(publish apps) ;; 3) job=(stage) ;; 4) job=(publish site) ;; 0) continue ;;
                esac ;;
            5)
                menu_pick "Verify before first Linux boot" "Check a local image" "Compare phone with bundle" \
                    "Repair mismatched phone chunks - writes to Slot B"
                case $choice in 1) job=(image --verify) ;; 2) job=(verify) ;; 3) job=(verify --repair) ;; 0) continue ;; esac
                menu_bundle || continue ;;
            6) job=(status) ;;
            7) job=(test) ;;
        esac
        printf '\nPreview: '; printf '%q ' "$SELF" "${job[@]}" --check; printf '\n'
        if ! bash "$SELF" "${job[@]}" --check </dev/null; then
            echo "Check failed. No action started."
            continue
        fi
        if (( preview )) || [[ ${job[0]} == status || ${job[0]} == test || ${job[1]:-} == --verify ]]; then continue; fi
        read -r -p "Continue? [y/N]: " reply || return 0
        if [[ $reply != [yY] ]]; then echo "Cancelled."; continue; fi
        if ! bash "$SELF" "${job[@]}" --go; then
            echo "Action cancelled or stopped. Review the output above."
        fi
    done
}

if (( $# == 0 )); then
    if [[ -t 0 ]]; then interactive_menu 0; else usage; fi
    exit 0
elif [[ $1 == menu ]]; then
    case $# in
        1) interactive_menu 0 ;;
        2) [[ $2 == --check ]] || fail "menu accepts only --check"; interactive_menu 1 ;;
        *) fail "Usage: ryukaeru.sh menu [--check]" ;;
    esac
    exit 0
fi

CHECK=0 GO=0 CLEAN=0 WIPE=0 REPLACE_LINUX=0 REPAIR=0 VERIFY=0 AGAIN=0 KEEP="" JOBS="" BUNDLE=""
words=()
while (( $# )); do
    case "$1" in
        --check)         CHECK=1 ;;
        --go)            GO=1 ;;
        --clean)         CLEAN=1 ;;
        --wipe)          WIPE=1 ;;
        --replace-linux) REPLACE_LINUX=1 ;;
        --repair)        REPAIR=1 ;;
        --verify)        VERIFY=1 ;;
        --again)         AGAIN=1 ;;
        --keep)          KEEP=${2:-}; [[ $KEEP =~ ^[1-9][0-9]{0,8}$ ]] || fail "--keep must be between 1 and 999999999"; shift ;;
        -j)              JOBS=${2:-}; [[ $JOBS =~ ^[1-9][0-9]*$ ]] || fail "-j needs a number"; shift ;;
        --linux)         [[ ${2:-} == arch || ${2:-} == nethunter ]] || fail "--linux needs arch or nethunter"
                         LINUX_OS=$2 LINUX_SET=1; shift ;;
        --recovery)      case ${2:-} in ryu) export FROGGER_RECOVERY=$2; RECOVERY_SET=1 ;;
                         *) fail "--recovery: Ryu Recovery (ryu) is the only recovery" ;; esac; shift ;;
        --bundle)        [[ -n ${2:-} && $2 != -* ]] || fail "--bundle needs a directory"; BUNDLE=$2; shift ;;
        -h|--help)       usage; exit 0 ;;
        -*)              fail "Unknown option: $1 (see --help)" ;;
        *)               words+=("$1") ;;
    esac
    shift
done
CMD=${words[0]:-} WHAT=${words[1]:-}
[[ -n $CMD ]] || { usage; exit 0; }
(( ${#words[@]} <= 2 )) || fail "Unexpected argument: ${words[2]}"
(( ! (CHECK && GO) )) || fail "Choose either --check or --go"
case "$CMD $WHAT" in
    "flash A"|"flash a") WHAT=android ;;
    "flash B"|"flash b") WHAT=linux ;;
esac
JOB="$CMD${WHAT:+ $WHAT}"

# An option that the chosen command ignores is a mistake worth stopping for.
only_for() {
    local option=$1 used=$2 job
    shift 2
    [[ $used != 0 && -n $used ]] || return 0
    for job in "$@"; do [[ $JOB != "$job" ]] || return 0; done
    fail "$option does nothing for '$JOB'"
}
case "$JOB" in
    status|image|verify|stage|repartition|test) ;;
    "build android"|"build all"|"build release"|"build apps") ;;
    "flash android"|"flash linux"|"flash both"|"flash recovery") ;;
    "clean staging"|"clean out"|"clean partial"|"clean images") ;;
    "publish rom"|"publish apps"|"publish site") ;;
    build)   fail "Say what to build: android, all, release or apps" ;;
    flash)   fail "Say which side to flash: android (slot A), linux (slot B), both or recovery" ;;
    clean)   fail "Say what to clean: staging, out, partial or images" ;;
    publish) fail "Say what to publish: rom, apps or site" ;;
    *)       fail "Unknown command: $JOB (see --help)" ;;
esac
only_for --clean "$CLEAN" "build android" "build all"
only_for -j "$JOBS" "build release"
only_for --recovery "$RECOVERY_SET" "build android" "build all" "build release" "build apps"
only_for --bundle "$BUNDLE" image repartition "flash android" "flash linux" "flash both" "flash recovery" verify
only_for --linux "$LINUX_SET" image repartition "build all" "flash android" "flash linux" "flash both" verify
only_for --wipe "$WIPE" "flash android" "flash both"
only_for --replace-linux "$REPLACE_LINUX" "flash android"
only_for --repair "$REPAIR" verify
only_for --verify "$VERIFY" image
only_for --again "$AGAIN" "publish rom" "publish apps"
only_for --keep "$KEEP" "clean images"
[[ $JOB != status ]] || (( ! GO )) || fail "status never changes anything; drop --go"
[[ $JOB != test ]] || (( ! GO )) || fail "test only reads; drop --go"
(( ! (VERIFY && GO) )) || fail "image --verify only reads; drop --go"
[[ $JOB != image || -z $BUNDLE || $VERIFY == 1 ]] || fail "--bundle needs --verify here"

# ---------------------------------------------------------------- this PC
# Settings a host file may give. Without one, everything happens in this checkout.
ROM_LOWER="" ROM_WORK="" ROM_MOUNT=/mnt/data ROM_TREE=android/lineage-24.0
MIN_MEMORY_GIB=40 MIN_DISK_GIB=""    # empty = auto per build type; host.sh may override
[[ $OWNER != root ]] || fail "$SELF belongs to root; it must belong to your normal build user"
HOME=$(getent passwd "$OWNER" | cut -d: -f6)   # also when root started this
HOST_FILE=${RYUKAERU_HOST:-$HOME/.config/ryukaeru/host.sh}
[[ ! -f $HOST_FILE ]] || source "$HOST_FILE"
# A sibling device checkout takes precedence over the older tree on the drive.
SLOT_A_SOURCE=${SLOT_A_SOURCE:-}
if [[ -n $ROM_WORK && -z $SLOT_A_SOURCE && -d ${ROM_WORK%/*}/slot-a-FroggerPro ]]; then
    SLOT_A_SOURCE=${ROM_WORK%/*}/slot-a-FroggerPro
fi

# Local staging folders live outside the private Android mount.
if [[ -n $ROM_WORK && -n $ROM_LOWER ]]; then
    project=$(dirname "$ROM_WORK")
    export KAERU_KEYBOARD=${KAERU_KEYBOARD:-$project/kaeru-keyboard/stage-arm64}
    export RYU_GESTURES=${RYU_GESTURES:-$project/ryu-gestures/stage-arm64}
    export RYU_VOICE_STAGE=${RYU_VOICE_STAGE:-$project/ryu-voice-arm64}
    export SLOTB_CRYPT_APKS=${SLOTB_CRYPT_APKS:-$project/slotb-crypt-apks}
    export KALI_NH_PRO=${KALI_NH_PRO:-$project/kali-nethunter-pro}
fi

# Which files the job works on:
#   layer  the writable layer over the project drive, with the scripts it has always used
#   both   the same layer, but with this checkout's frogger-build in place of the drive's
#   here   this checkout only
case "$JOB" in
    "build release"|"clean staging"|"clean out"|publish*) AREA=layer ;;
    image|stage|repartition|"build android"|"build all"|"build apps"|"flash android"|"flash both"|"flash recovery") AREA=both ;;
    *) AREA=here ;;
esac
[[ -n $ROM_LOWER ]] || AREA=here

keep_env=()
for name in RYUKAERU_HOST BUILD_NUMBER FROGGER_RECOVERY ANDROID_SERIAL RYU_PASSWORD_HASH_FILE WSL_INTEROP WSL_DISTRO_NAME TERM NO_COLOR; do
    [[ -z ${!name:-} ]] || keep_env+=("$name=${!name}")
done
as_owner() {
    runuser -u "$OWNER" -- env -i HOME="$HOME" USER="$OWNER" \
        LOGNAME="$OWNER" LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin "${keep_env[@]}" "$@"
}
if [[ $EUID == 0 ]]; then
    if [[ $AREA == here ]]; then as_owner bash "$SELF" "${ARGS[@]}"; exit; fi
    if [[ -z ${RYUKAERU_LAYER:-} ]]; then
        mountpoint -q "$ROM_LOWER" || fail "The project drive is not mounted at $ROM_LOWER. Unlock it first."
        # Started out here, or the adb server would keep the layer and its lock alive.
        [[ ( $CMD != flash && $CMD != repartition ) || $GO == 0 ]] || as_owner adb start-server || fail "adb did not start"
        exec env RYUKAERU_LAYER=1 unshare --mount --propagation private bash "$SELF" "${ARGS[@]}"
    fi
    mkdir -p "$ROM_MOUNT"
    install -d -o "$OWNER" -g "$(id -gn "$OWNER")" "$ROM_WORK" "$ROM_WORK/upper" "$ROM_WORK/work"
    exec 9>"$ROM_WORK/lock"
    flock -n 9 || fail "An Android build is currently using $ROM_WORK (flashing Slot A/both cannot read a mutating out/; Slot B flash and verify still work while a build runs)"
    mount -t overlay overlay \
        -o "redirect_dir=on,lowerdir=$ROM_LOWER,upperdir=$ROM_WORK/upper,workdir=$ROM_WORK/work" "$ROM_MOUNT"
    [[ $AREA != both ]] || mount --bind "$TOOLS" "$ROM_MOUNT/$ROM_TREE/frogger-build"
    if [[ -n $SLOT_A_SOURCE && ( $CMD == build || $CMD == publish ) ]]; then
        [[ -f $SLOT_A_SOURCE/ryukaeruos_FroggerPro.mk ]] || fail "Invalid Android checkout: $SLOT_A_SOURCE"
        mount -o bind,ro "$SLOT_A_SOURCE" "$ROM_MOUNT/$ROM_TREE/device/nothing/FroggerPro"
        if [[ $AREA == layer ]]; then
            # Keep releases and site files in the persistent layer.
            for helper in build-and-publish.sh release.sh; do
                mount -o bind,ro "$TOOLS/$helper" "$ROM_MOUNT/$ROM_TREE/frogger-build/$helper"
            done
        fi
    fi
    keep_env+=("RYUKAERU_TREE=$ROM_MOUNT/$ROM_TREE")
    as_owner bash "$SELF" "${ARGS[@]}"
    exit
fi
if [[ $AREA != here && -z ${RYUKAERU_TREE:-} ]]; then
    echo "Android files are in a layer over $ROM_LOWER. Mounting it needs your sudo password."
    exec sudo env "${keep_env[@]}" bash "$SELF" "${ARGS[@]}"
fi

ROOT=${RYUKAERU_TREE:-$(dirname "$TOOLS")}
# status only looks, so it reads the layer's own files and needs no mount.
[[ $JOB != status || -z $ROM_LOWER ]] || ROOT=$ROM_WORK/upper/$ROM_TREE
FB=$ROOT/frogger-build
[[ $AREA != here || $JOB == status ]] || FB=$TOOLS
OUT=$ROOT/out/target/product/FroggerPro
RELEASES=$FB/releases
export PATH="$PATH:/usr/sbin:/sbin"
FASTBOOT=$(command -v fastboot || echo "$ROOT/out/host/linux-x86/bin/fastboot")
ADB=$(command -v adb || echo "$ROOT/out/host/linux-x86/bin/adb")
HOST_BIN=$ROOT/out/host/linux-x86/bin
if [[ ! -x $HOST_BIN/avbtool ]]; then
    for cand in "${ROM_LOWER:+$ROM_LOWER/$ROM_TREE/out/host/linux-x86/bin}" "$HOME/ryu/$ROM_TREE/out/host/linux-x86/bin"; do
        [[ -n $cand && -x $cand/avbtool ]] || continue
        HOST_BIN=$cand
        break
    done
fi
AVB=$HOST_BIN/avbtool
HALF=$(( ($(nproc) + 1) / 2 ))

# ---------------------------------------------------------------- shared helpers
busy_phone_jobs() {
    pgrep -af 'fastboot(\.exe)? .*flash |/(flash-dualboot-clean|flash-lineage|sideload-ota|verify-ryu-linux)\.sh' || true
}
busy_jobs() {
    pgrep -af 'soong_ui --build-mode|mmdebstrap|fastboot(\.exe)? .*flash |/(combined-build|combined-build-only|build-and-publish|build-standalone-apps|release|package-dualboot-release|flash-dualboot-clean|flash-lineage|sideload-ota|verify-ryu-linux|upload-r2-release|publish-fdroid-r2)\.sh' || true
}
busy_flash_blockers() {
    pgrep -af 'soong_ui --build-mode|mmdebstrap|fastboot(\.exe)? .*flash |/(combined-build|combined-build-only|build-and-publish|build-standalone-apps|release|package-dualboot-release|flash-dualboot-clean|flash-lineage|sideload-ota|verify-ryu-linux)\.sh' || true
}
require_phone_idle() {
    local busy
    busy=$(busy_phone_jobs)
    [[ -z $busy ]] || { printf '%s\n' "$busy" >&2; fail "Another flash or verify is already using the phone (above)"; }
}
require_flash_idle() {
    local busy
    busy=$(busy_flash_blockers)
    [[ -z $busy ]] || { printf '%s\n' "$busy" >&2; fail "Another build or flash is running (above)"; }
}
require_idle() {
    local busy
    busy=$(busy_jobs)
    [[ -z $busy ]] || { printf '%s\n' "$busy" >&2; fail "Another build, flash or upload is running (above)"; }
}
hold_phone_lock() {   # serializes phone flashes/verifies without blocking on builds
    [[ ! -L $BUILDS && ! -L $BUILDS/.phone-lock ]] || fail "Refusing symlinked build directory or phone lock"
    mkdir -p "$BUILDS"
    exec 7>"$BUILDS/.phone-lock"
    flock -n 7 || fail "Another flash or verify is using the phone"
}
hold_lock() {   # the lock combined-build-only.sh takes, so no image changes under us
    [[ ! -L $BUILDS && ! -L $BUILDS/.lock ]] || fail "Refusing symlinked build directory or lock"
    mkdir -p "$BUILDS"
    exec 8>"$BUILDS/.lock"
    flock -n 8 || fail "A slot B build is running"
}
dry_run_end() {
    (( ! GO )) || return 0
    printf '\n%s%s== Dry run:%s nothing was built, flashed, deleted or uploaded. Add %s--go%s to do it.\n' \
        "$C_BD" "$C_AM" "$C_RS" "$C_GL" "$C_RS"
    exit 0
}
confirm() {
    local answer
    [[ -t 0 ]] || fail "--go needs a terminal so you can confirm"
    echo
    read -r -p "${C_BD}${C_AM}Confirm $1?${C_RS} [y/N]: " answer
    [[ $answer == [yY] ]] || fail "Not confirmed. Nothing was changed."
}
pick_bundle() {
    [[ -n $BUNDLE ]] || BUNDLE=$(newest_bundle "$FB") || fail "No finished $(linux_name) image. Build one: $0 image --linux $LINUX_OS --go"
    BUNDLE=$(cd "$BUNDLE" 2>/dev/null && pwd -P) || fail "No such image directory: $BUNDLE"
    [[ $BUNDLE != *.partial ]] || fail "$BUNDLE never finished building"
    # The folder name says what is inside; flash-dualboot-clean.sh checks that against the image.
    case ${BUNDLE##*/} in
        arch|nethunter)
            [[ -z $LINUX_SET || ${BUNDLE##*/} == "$LINUX_OS" ]] || fail "$BUNDLE holds ${BUNDLE##*/}, not $LINUX_OS"
            LINUX_OS=${BUNDLE##*/} ;;
    esac
}
bundle_layout() { if [[ -f $BUNDLE/LAYOUT.txt ]]; then cat "$BUNDLE/LAYOUT.txt"; else echo super; fi; }
linux_bytes()   { python3 "$FB/ryu_linux_layout.py" --bytes; }
gib()           { echo "$(($1 >> 30)) GiB"; }
# Half the CPUs at the lowest priority, so the PC stays usable.
gently()        { nice -n 19 taskset -c "0-$((HALF - 1))" "$@"; }
prop()          { sed -n "s/^$1=//p" "$OUT/system/build.prop" "$OUT/product/etc/build.prop" 2>/dev/null | head -n1; }
android_line()  { echo "Android $(prop ro.kaeru.version), build $(prop ro.build.version.incremental), from $OUT"; }
version_line() {
    local tree=$ROOT/device/nothing/FroggerPro
    if [[ -n $SLOT_A_SOURCE && -n $ROM_LOWER ]]; then
        echo "Slot A source  $SLOT_A_SOURCE"
        [[ $JOB != status ]] || tree=$SLOT_A_SOURCE
    fi
    if [[ -r $tree/apps/KaeruCommon/Android.bp ]]; then
        echo "App version    $(sed -nE 's/.*"--version-name", "([^"]+)".*/\1/p' "$tree/apps/KaeruCommon/Android.bp")"
    fi
    echo "ROM version    $(awk '$1 == "KAERU_VERSION" {print $3}' "$tree/ryukaeruos_FroggerPro.mk" 2>/dev/null)"
    git -C "$tree" log -1 --format='device tree    %h %s (%cs)' 2>/dev/null || true
}
check_room() {
    local memory disk need_disk
    memory=$(awk '/^(MemTotal|SwapTotal)/ {s += $2} END {print int(s / 1048576)}' /proc/meminfo)
    disk=$(df -PB1G "$ROOT" | awk 'NR == 2 {print $4}')
    if [[ -n $MIN_DISK_GIB ]]; then
        need_disk=$MIN_DISK_GIB
    elif [[ $WHAT == apps ]]; then
        need_disk=30
    elif (( CLEAN )) || [[ ! -d $ROOT/out/soong ]]; then
        if [[ $WHAT == all ]]; then need_disk=200; else need_disk=150; fi
    elif [[ $WHAT == all ]]; then
        need_disk=100
    else
        need_disk=60
    fi
    echo "This PC: $memory GiB memory with swap, $disk GiB free disk (need >= $need_disk GiB for build $WHAT)"
    (( memory >= MIN_MEMORY_GIB )) || fail "An Android build needs $MIN_MEMORY_GIB GiB of memory and swap"
    (( disk >= need_disk )) || fail "build $WHAT needs $need_disk GiB of free disk (have $disk GiB; run './ryukaeru.sh clean images --keep 2 --go')"
}
rollback_of()   { "$AVB" info_image --image "$1" | sed -n 's/^ *Rollback Index: *//p' | head -n1; }

# ---------------------------------------------------------------- phone
SERIAL=""
fb() { "$FASTBOOT" -s "$SERIAL" "$@"; }
getvar() { fb getvar "$1" 2>&1 | tr -d '\r' | sed -n "s/^\((bootloader) \)\{0,1\}$1: *//p" | head -n1; }

enter_fastboot() {   # restarts Android into the bootloader; call only after confirm
    local devices product found=()
    SERIAL=${ANDROID_SERIAL:-}
    if "$ADB" ${SERIAL:+-s "$SERIAL"} get-state >/dev/null 2>&1; then
        SERIAL=$("$ADB" ${SERIAL:+-s "$SERIAL"} get-serialno)
        [[ -n $SERIAL && $SERIAL != unknown ]] || fail "adb could not identify the phone"
        product=$("$ADB" -s "$SERIAL" shell getprop ro.product.device | tr -d '\r') ||
            fail "Cannot identify Android before reboot"
        [[ ${product,,} == froggerpro ]] || fail "Expected FroggerPro, got ${product:-unknown}"
        echo "Restarting $SERIAL into the bootloader"
        "$ADB" -s "$SERIAL" reboot bootloader
    fi
    for _ in $(seq 1 30); do
        devices=$("$FASTBOOT" devices) || fail "fastboot could not list devices"
        mapfile -t found < <(awk -v s="$SERIAL" '$2 == "fastboot" && (s == "" || $1 == s) {print $1}' <<< "$devices")
        (( ${#found[@]} == 0 )) || break
        sleep 2
    done
    (( ${#found[@]} != 0 )) || fail "No phone in fastboot after 60 seconds. Start its bootloader by hand and run this again"
    (( ${#found[@]} == 1 )) || fail "Several phones in fastboot; set ANDROID_SERIAL"
    SERIAL=${found[0]}
    export ANDROID_SERIAL=$SERIAL
    product=$(getvar product) || fail "Cannot identify the bootloader product"
    [[ ${product,,} == froggerpro ]] || fail "Expected FroggerPro, got ${product:-unknown}"
    [[ $(getvar unlocked) == yes ]] || fail "The bootloader is not unlocked"
}
linux_partition_ok() {
    local size
    size=$(getvar partition-size:ryu_linux)
    [[ $size =~ ^(0[xX][0-9a-fA-F]{1,16}|[1-9][0-9]{0,17})$ ]] || return 1
    (( size == $(linux_bytes) ))
}
select_slot_a() {   # this bootloader has refused a first set_active for no reason, so retry
    for _ in 1 2 3; do
        if fb set_active a && [[ $(getvar current-slot) == a ]]; then return 0; fi
        sleep 2
    done
    return 1
}

repo_status_line() {
    local label=$1 path=$2 branch sha dirty
    [[ -d $path/.git || -f $path/.git ]] || return 0
    branch=$(git -C "$path" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "?")
    sha=$(git -C "$path" rev-parse --short HEAD 2>/dev/null || echo "?")
    dirty=$(git -C "$path" status --porcelain 2>/dev/null | wc -l)
    printf '%-18s %s  %s  (%s dirty)\n' "$label" "$branch" "$sha" "$dirty"
}

phone_status_line() {
    local adb_out="" fb_out=""
    if command -v adb >/dev/null 2>&1 || [[ -x $ADB ]]; then
        adb_out=$("$ADB" devices 2>/dev/null | awk 'NR>1 && ($2=="device" || $2=="recovery" || $2=="sideload") {print $1" ("$2")"}' | paste -sd ', ' - || true)
    fi
    if command -v fastboot >/dev/null 2>&1 || [[ -x $FASTBOOT ]]; then
        fb_out=$("$FASTBOOT" devices 2>/dev/null | awk '$2=="fastboot" {print $1" (fastboot)"}' | paste -sd ', ' - || true)
    fi
    if [[ -n $adb_out || -n $fb_out ]]; then
        printf '%s%s\n' "${adb_out:+$adb_out}${adb_out:+${fb_out:+, }}" "$fb_out"
    else
        echo "none connected"
    fi
}

# ---------------------------------------------------------------- commands
do_status() {
    local dir image count=0 partials=0 memory disk log_file log_tail ryu_repo
    say "Running now"
    dir=$(busy_jobs)
    echo "${dir:-no build, flash or upload}"
    say "Host and drive"
    if [[ -n $ROM_LOWER ]]; then
        if mountpoint -q "$ROM_LOWER" 2>/dev/null; then
            echo "Project drive  $ROM_LOWER (mounted)"
        else
            echo "Project drive  $ROM_LOWER (NOT MOUNTED - unlock it before building or flashing)"
        fi
    fi
    memory=$(awk '/^(MemTotal|SwapTotal)/ {s += $2} END {print int(s / 1048576)}' /proc/meminfo 2>/dev/null || echo "?")
    disk=$(df -PB1G "$TOOLS" 2>/dev/null | awk 'NR == 2 {print $4}' || echo "?")
    echo "Resources      $memory GiB memory+swap, $disk GiB free disk"
    echo "Recovery       ryu"
    echo "Standalone     ${STANDALONE_APPS_COUNT} apps"
    echo "Phone          $(phone_status_line)"
    say "Source"
    repo_status_line "frogger-build" "$TOOLS"
    repo_status_line "FroggerPro" "$ROOT/device/nothing/FroggerPro"
    repo_status_line "SetupWizard" "$ROOT/packages/apps/SetupWizard"
    for ryu_repo in "${RYU_ROOT:-}" "$(dirname "$(dirname "$ROOT")")/ryu-linux" "$(dirname "$ROOT")/ryu-linux"; do
        if [[ -n $ryu_repo && ( -d $ryu_repo/.git || -f $ryu_repo/.git ) ]]; then
            repo_status_line "ryu-linux" "$ryu_repo"
            break
        fi
    done
    version_line
    say "Android images ($OUT)"
    if [[ -s $OUT/vbmeta.img ]]; then android_line; else echo "not built"; fi
    log_file=$(ls -t "$TOOLS"/logs/combined-build-*.log 2>/dev/null | head -n1 || true)
    if [[ -n $log_file ]]; then
        log_tail=$(grep -E 'build exit code' "$log_file" 2>/dev/null | tail -n1 || true)
        echo "Latest log     $(basename "$log_file") ($(date -r "$log_file" '+%F %H:%M'))${log_tail:+ - $log_tail}"
    fi
    say "Slot B images ($BUILDS), newest first"
    while IFS= read -r image; do
        BUNDLE=$(dirname "$image")
        printf '%s  %-9s  %6s on disk  %s\n' "$(date -r "$image" '+%F %H:%M')" "$(bundle_layout)" \
            "$(du -sh "$BUNDLE" | cut -f1)" "$BUNDLE"
        count=$((count + 1))
    done < <(ls -t "$BUILDS"/RyuKaeru-FroggerPro-*/{arch,nethunter,debian}/SHA256SUMS 2>/dev/null || true)
    (( count )) || echo "none"
    while IFS= read -r -d '' _; do partials=$((partials + 1)); done < <(runs partial)
    (( ! partials )) || echo "Incomplete     $partials partial run(s) (run 'clean partial' to reclaim space)"
    say "Staged releases ($RELEASES)"
    ls -1t "$RELEASES" 2>/dev/null | head -n 6 || echo "none"
    local sr="" br="" ba="" sr_ver="" br_ver="" ba_ver="" sa_ver="" unstaged=()
    sr=$(newest_staged_rom || true)
    [[ -z $sr ]] || sr_ver=${sr%% *}
    sa_ver=$(find "$RELEASES" -maxdepth 1 -type d -name 'standalone-*' -printf '%f\n' 2>/dev/null |
        sed 's/^standalone-//' | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V | tail -n1 || true)
    br=$(newest_built_rom || true)
    if [[ -n $br ]]; then
        br_ver=${br%% *}
        [[ -n $sr_ver ]] && ! ver_gt "$br_ver" "$sr_ver" || unstaged+=("ROM $br_ver (${br#* })")
    fi
    ba=$(newest_built_apps || true)
    if [[ -n $ba ]]; then
        ba_ver=${ba%% *}
        [[ -n $sa_ver ]] && ! ver_gt "$ba_ver" "$sa_ver" || unstaged+=("apps $ba_ver (${ba#* })")
    fi
    if (( ${#unstaged[@]} )); then
        echo "Unstaged       ${unstaged[*]}"
        echo "               Run 'ryukaeru.sh stage --go' to stage without rebuilding."
    fi
}

do_build() {
    local clean_args=() release_args=()
    if [[ -n $SLOT_A_SOURCE && -n $ROM_LOWER ]]; then
        [[ $(git -C "$SLOT_A_SOURCE" rev-parse HEAD) == "$(git -C "$ROOT/device/nothing/FroggerPro" rev-parse HEAD)" ]] ||
            fail "Mounted Android tree does not match $SLOT_A_SOURCE"
        changes=$(git -C "$SLOT_A_SOURCE" status --porcelain)
        [[ -z $changes ]] || fail "Android checkout has uncommitted changes"
        release_args=(--source-versions)
    fi
    (( ! CLEAN )) || clean_args=(--clean)
    case "$WHAT" in
        android)
            say "Plan: build the Android user OTA (slot A) at the current source"
            echo "Recovery: ryu"
            echo "Runs: $( ((CLEAN)) && echo 'FULL_CLEAN=1 ')combined-build.sh"
            echo "Then: $OUT" ;;
        all)
            say "Plan: build the Android OTA, the standalone apps and the 55 GiB $(linux_name) slot B image"
            echo "Recovery: ryu"
            echo "Bundle: $BUILDS/RyuKaeru-FroggerPro-<run>/$LINUX_OS/"
            echo "Runs: combined-build-only.sh --$LINUX_OS --build ${clean_args[*]}"
            "$FB/combined-build-only.sh" "--$LINUX_OS" --check "${clean_args[@]}" ;;
        release)
            say "Plan: build a public release (ROM and ${STANDALONE_APPS_COUNT} apps) without uploading it"
            echo "Recovery: ryu"
            if (( ${#release_args[@]} )); then
                echo "Uses the Android checkout's ROM and app versions without editing it."
            else
                echo "Increments the ROM and app versions for this release."
            fi
            echo "Runs: PUBLISH=0 build-and-publish.sh --build --no-dualboot ${release_args[*]} -j ${JOBS:-$HALF}"
            echo "Then: $RELEASES"
            "$FB/release.sh" --check-only ;;
        apps)
            local app_ver="1.0" app_out="$ROOT/out-standalone"
            if [[ -r $ROOT/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp ]]; then
                app_ver=$(sed -nE 's/.*"--version-name", "([^"]+)".*/\1/p' "$ROOT/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp" | head -n1 || true)
                app_ver=${app_ver:-1.0}
            fi
            say "Plan: build & sign all ${STANDALONE_APPS_COUNT} standalone Kaeru Suite APKs"
            echo "App version: $app_ver"
            echo "Recovery:    ryu"
            echo "Runs:        build-standalone-apps.sh $app_ver --variant user --out-dir $app_out"
            echo "Then:        $app_out" ;;
    esac
    (( ! CLEAN )) || echo "--clean deletes $ROOT/out first."
    say "Source and room"
    version_line
    check_room
    dry_run_end
    require_idle
    confirm "BUILD ${WHAT^^}"
    export RYUKAERU_MAIN="$SELF"
    ryukaeru_build_environment
    echo "Android build number: $BUILD_NUMBER (recovery=ryu)"
    case "$WHAT" in
        android) FULL_CLEAN=$CLEAN gently bash "$FB/combined-build.sh" ;;
        all)     gently "$FB/combined-build-only.sh" "--$LINUX_OS" --build "${clean_args[@]}" ;;
        release) env -u SKIP_BUILD PUBLISH=0 nice -n 19 taskset -c "0-$((HALF - 1))" bash "$FB/build-and-publish.sh" --build --no-dualboot "${release_args[@]}" -j "${JOBS:-$HALF}" ;;
        apps)
            local app_ver="1.0" app_out="$ROOT/out-standalone"
            if [[ -r $ROOT/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp ]]; then
                app_ver=$(sed -nE 's/.*"--version-name", "([^"]+)".*/\1/p' "$ROOT/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp" | head -n1 || true)
                app_ver=${app_ver:-1.0}
            fi
            gently bash "$FB/build-standalone-apps.sh" "$app_ver" --variant user --out-dir "$app_out" ;;
    esac
    say "Build finished. Nothing was flashed or published."
}

do_image() {
    local bytes
    bytes=$(linux_bytes)
    if (( VERIFY )); then
        pick_bundle
        [[ $(bundle_layout) == ryu_linux ]] || fail "$BUNDLE is not a ryu_linux partition image"
        say "Checking $BUNDLE/ryu_linux.img"
        python3 "$FB/ryu_linux_layout.py" --verify "$BUNDLE/ryu_linux.img"
        return
    fi
    say "Plan: build the $(gib "$bytes") $(linux_name) image for slot B ($bytes bytes)"
    echo "Runs: combined-build-only.sh --$LINUX_OS --layout=ryu_linux --build --reuse-android"
    echo "Uses: $(android_line)"
    echo "Then: $BUILDS/RyuKaeru-FroggerPro-<run>/$LINUX_OS/ryu_linux.img and .simg"
    if (( GO )); then require_idle; fi
    "$FB/combined-build-only.sh" "--$LINUX_OS" --layout=ryu_linux --check --reuse-android
    dry_run_end
    confirm "BUILD IMAGE"
    export RYUKAERU_MAIN="$SELF"
    gently "$FB/combined-build-only.sh" "--$LINUX_OS" --layout=ryu_linux --build --reuse-android
    say "Image finished. Nothing was flashed."
}

slot_b_incomplete() {
    fail "Slot B is incomplete. Android (slot A) is active and was not written. Run the same command again."
}
prepare_linux_flash() {
    local mode=${1:-both}
    if (( GO )); then
        hold_phone_lock
        if [[ $mode == slotb ]]; then
            require_phone_idle
        else
            require_flash_idle
            hold_lock
        fi
    fi
    pick_bundle
    [[ $(bundle_layout) == ryu_linux ]] || fail "Refusing legacy Linux inside super. Use a 55 GiB ryu_linux bundle."
    if [[ -f $BUNDLE/PUBLIC.txt ]]; then
        [[ $(python3 "$FB/solo/login_slot.py" --status "$BUNDLE") == set ]] ||
            fail "Public image needs login setup before flashing"
    fi
}
verify_steps() {
    echo "1. Start Android:   fastboot${SERIAL:+ -s $SERIAL} reboot"
    echo "   Finish setup, turn on USB debugging, and allow root for Shell in KernelSU."
    echo "2. Check the image: $SELF verify --go --bundle \"$BUNDLE\""
    echo "   This bootloader has dropped parts of large images before, so do not skip it."
    echo "3. Switch to Linux once the check passes."
}

flash_android() {
    local mine theirs
    say "Plan: flash slot A only"
    echo "Slot A: $(android_line)"
    echo "super:  rewritten with Android only"
    echo "Slot B: not written. Linux files survive only if they are on the ryu_linux partition."
    echo "Data:   $( ((WIPE)) && echo 'ERASES all Android userdata and metadata' || echo 'Android userdata kept')"
    if [[ -n $BUNDLE || -n $(ls -d "$BUILDS"/RyuKaeru-FroggerPro-*/"$LINUX_OS" 2>/dev/null) ]]; then
        pick_bundle
        mine=$(rollback_of "$OUT/vbmeta.img")
        theirs=$(rollback_of "$BUNDLE/vbmeta.img")
        [[ -n $mine && $mine == "$theirs" ]] ||
            fail "Rollback index differs: Android ${mine:-none}, slot B image ${theirs:-none} ($BUNDLE). Flash both, or pass --bundle with the image that is on the phone."
        echo "Rollback index $mine matches $BUNDLE"
    else
        echo "NOT checked: no slot B image here to compare the rollback index with."
    fi
    if (( ! GO )); then "$FB/flash-lineage.sh" --check; dry_run_end; fi
    hold_phone_lock
    require_flash_idle
    "$FB/flash-lineage.sh" --check
    echo
    echo "This restarts the phone into the bootloader, then flash-lineage.sh asks once more."
    confirm "$( ((WIPE)) && echo 'FLASH ANDROID AND WIPE' || echo 'FLASH ANDROID')"
    enter_fastboot
    # flash-lineage.sh writes to whichever slot is active, and on slot B that is Linux.
    [[ $(getvar current-slot) == a ]] || fail "Slot B is active, so this would overwrite Linux. Run: fastboot -s $SERIAL set_active a   then start again."
    if ! linux_partition_ok && (( ! REPLACE_LINUX )); then
        fail "The phone has no $(gib "$(linux_bytes)") ryu_linux partition, so Linux may be inside super and would be erased. Add --replace-linux to accept that."
    fi
    export RYU_EXPECT_SLOT=a
    if (( WIPE )); then "$FB/flash-lineage.sh" --wipe; else "$FB/flash-lineage.sh"; fi
}

flash_recovery() {
    local mine theirs
    [[ -s $OUT/recovery.img ]] || fail "Missing recovery image: $OUT/recovery.img"
    [[ -s $OUT/vbmeta.img ]] || fail "Missing vbmeta image: $OUT/vbmeta.img"
    say "Plan: flash recovery_a only"
    echo "Image:  $OUT/recovery.img"
    echo "Slot A: $(android_line)"
    echo "Slot B: not written (Linux protected)"
    if [[ -n $BUNDLE || -n $(ls -d "$BUILDS"/RyuKaeru-FroggerPro-*/"$LINUX_OS" 2>/dev/null) ]]; then
        pick_bundle
        mine=$(rollback_of "$OUT/vbmeta.img")
        theirs=$(rollback_of "$BUNDLE/vbmeta.img")
        [[ -n $mine && $mine == "$theirs" ]] ||
            fail "Rollback index differs: Android ${mine:-none}, slot B image ${theirs:-none} ($BUNDLE). Pass --bundle matching the phone or rebuild both."
        echo "Rollback index $mine matches $BUNDLE"
    else
        echo "NOT checked: no slot B image here to compare the rollback index with."
    fi
    if [[ -f $FB/check-ryu-recovery.py ]]; then
        local check_args=("$OUT/recovery.img" --out "$OUT" --boot "$OUT/boot.img" --vendor-boot "$OUT/vendor_boot.img")
        [[ -n $BUNDLE && -f $BUNDLE/vendor_boot.img ]] && check_args+=(--vendor-boot "$BUNDLE/vendor_boot.img")
        python3 -I "$FB/check-ryu-recovery.py" "${check_args[@]}" ||
            fail "Ryu Recovery check failed ($OUT/recovery.img). Fix the reported issues before flashing."
    fi
    dry_run_end
    hold_phone_lock
    require_phone_idle
    echo
    echo "This restarts the phone into the bootloader and writes ONLY recovery_a."
    confirm "FLASH RECOVERY"
    enter_fastboot
    [[ $(getvar current-slot) == a ]] || fail "Slot B is active, so this would not target Android recovery_a. Run: fastboot -s $SERIAL set_active a   then start again."
    fb flash recovery_a "$OUT/recovery.img"
    say "recovery_a written. Slot B was left untouched."
}

flash_linux() {
    local bytes part
    prepare_linux_flash slotb
    bytes=$(linux_bytes)
    say "Plan: flash slot B only"
    echo "Slot B:    $BUNDLE"
    echo "Writes:    ${SLOT_B[*]/%/_b}"
    echo "Linux:     ryu_linux ($(gib "$bytes")). ERASES every file in Linux, home folder included"
    echo "Slot A:    not written; Android, its data and super are left alone"
    echo "Safe while a build runs: reads only this finished bundle and never touches Android out/."
    echo "Afterwards slot A is active, so you can run '$(basename "$SELF") verify' before Linux first starts."
    RYU_HOST_BIN="$HOST_BIN" "$FB/flash-dualboot-clean.sh" "--$LINUX_OS" --ryu-dir "$BUNDLE" --slot-b-only --check
    dry_run_end
    echo "This restarts the phone into the bootloader if Android is running."
    confirm "FLASH LINUX"
    enter_fastboot
    linux_partition_ok || fail "The phone has no $(gib "$bytes") ryu_linux partition. Make it first: $(basename "$SELF") repartition"
    # Before any write, so an interrupted flash still starts Android.
    select_slot_a || fail "Could not make slot A active. Nothing was written."
    for part in "${SLOT_B[@]}"; do fb flash "${part}_b" "$BUNDLE/$part.img" || slot_b_incomplete; done
    fb flash ryu_linux "$BUNDLE/ryu_linux.simg" || slot_b_incomplete
    say "Slot B written. The phone is still in fastboot with slot A active."
    verify_steps
}

flash_both() {
    local args=()
    prepare_linux_flash
    args=("--$LINUX_OS" --ryu-dir "$BUNDLE")
    say "Plan: flash both slots"
    echo "Slot A: $(android_line)"
    echo "Slot B: $BUNDLE ($(bundle_layout) layout)"
    echo "ERASES every file in Linux, home folder included"
    echo "Data:   $( ((WIPE)) && echo 'ERASES all Android userdata and metadata' || echo 'Android userdata kept')"
    echo "Afterwards slot A is active."
    if (( ! GO )); then
        "$FB/flash-dualboot-clean.sh" "${args[@]}" --check
        dry_run_end
    fi
    (( ! WIPE )) || args+=(--wipe)
    echo
    echo "flash-dualboot-clean.sh checks everything, restarts the phone into the bootloader,"
    echo "then asks once more before it writes."
    confirm "$( ((WIPE)) && echo 'FLASH BOTH AND WIPE' || echo 'FLASH BOTH')"
    "$FB/flash-dualboot-clean.sh" "${args[@]}" --flash
    [[ $(bundle_layout) != ryu_linux ]] || { say "Next"; verify_steps; }
}

# ---------------------------------------------------------------- 55 GiB partition
# sda, in 4 KiB blocks. repartition-55g.sh checks the disk size again on the phone.
SDA_BLOCKS=61390848
STOCK_USERDATA=241153290240   # sda13 2515528-61390842, the layout Nothing ships
SMALL_USERDATA=182096461824   # sda13 2515528-46972671, next to ryu_linux
rec() { "$ADB" -s "$SERIAL" "$@" </dev/null; }
wait_recovery() {
    for _ in $(seq 1 60); do
        [[ $(rec get-state 2>/dev/null) != recovery ]] || return 0
        sleep 1
    done
    return 1
}
save_table() {   # DIR NAME: copy the phone's live partition table to the PC
    rec exec-out "dd if=/dev/block/sda bs=4096 count=6 2>/dev/null" > "$1/primary.$2" &&
        rec exec-out "dd if=/dev/block/sda bs=4096 skip=$((SDA_BLOCKS - 5)) count=5 2>/dev/null" > "$1/secondary.$2"
}
same_table() { cmp -s "$1/primary.$2" "$1/primary.$3" && cmp -s "$1/secondary.$2" "$1/secondary.$3"; }
partition_bytes() {
    local size
    size=$(getvar "partition-size:$1")
    [[ $size =~ ^(0[xX][0-9a-fA-F]{1,15}|[1-9][0-9]{0,17})$ ]] || size=0
    echo $((size))
}
flash_after_repartition() { echo "$SELF flash both --wipe --go --bundle \"$BUNDLE\""; }

do_repartition() {
    local tools=$FB/dualboot-45g/grow-55g keep file
    prepare_linux_flash
    say "Plan: make the 55 GiB Linux partition for dual boot"
    echo "ERASES THE PHONE: Android data, and Linux if it was installed as Solo. Back up first."
    echo "Now:    userdata 224.59 GiB, no Linux partition (checked on the phone before any write)"
    echo "After:  userdata 169.59 GiB, ryu_linux 55 GiB"
    echo "Steps:  1. bootloader: check the phone, make slot A active"
    echo "        2. slot A recovery: save the live partition table under $TOOLS/backups/"
    echo "        3. build the new table from that copy, write it, read it back"
    echo "        4. bootloader: check both sizes, then erase and format userdata"
    echo "Then:   $(flash_after_repartition)"
    echo "Keep the phone charged and the cable still. Android does not start until that flash is done."
    for file in make-gpt.py make-gpt-stock.py repartition-55g.sh; do
        [[ -f $tools/$file ]] || fail "Missing $tools/$file"
    done
    say "Checking the images that go on afterwards"
    "$FB/flash-dualboot-clean.sh" "--$LINUX_OS" --ryu-dir "$BUNDLE" --check
    dry_run_end
    confirm "ERASE THE PHONE AND REPARTITION IT"

    enter_fastboot
    if linux_partition_ok; then
        say "This phone already has the 55 GiB Linux partition. Nothing was changed."
        echo "Next: $(flash_after_repartition)"
        return
    fi
    [[ $(getvar partition-size:ryu_linux) != [0-9]* ]] || fail "ryu_linux exists with another size. Nothing was changed."
    [[ $(partition_bytes userdata) == "$STOCK_USERDATA" ]] ||
        fail "userdata is not the stock size, so this table is unknown. Nothing was changed."
    [[ $(getvar battery-soc-ok) != no ]] || fail "The battery is too low. Charge the phone first. Nothing was changed."
    # Slot B has no recovery of its own while Linux is on it.
    select_slot_a || fail "Could not make slot A active. The partition table was not changed."
    echo "Restarting into recovery"
    fb reboot recovery || fail "Could not start recovery. The partition table was not changed."
    wait_recovery || fail "Recovery did not appear over adb. The partition table was not changed."
    rec root >/dev/null 2>&1 || true
    sleep 2
    wait_recovery || fail "Recovery did not come back. The partition table was not changed."
    [[ $(rec shell id -u | tr -d '\r') == 0 ]] || fail "Recovery gave no root over adb. The partition table was not changed."
    [[ $(rec shell readlink -f /dev/block/by-name/userdata | tr -d '\r') == /dev/block/sda13 ]] ||
        fail "userdata is not sda13. The partition table was not changed."
    rec shell 'sync; umount /data/user/0; umount /data' >/dev/null 2>&1 || true

    # Built from the live table: saved copies go stale, because the slot flags in it change.
    keep=$TOOLS/backups/repartition-$(date +%Y%m%d-%H%M%S)
    (umask 077; mkdir -p "$TOOLS/backups"; mkdir "$keep") || fail "Cannot create $keep"
    save_table "$keep" old || fail "Could not read the partition table. Nothing was changed."
    python3 -B "$tools/make-gpt-stock.py" "$keep/primary.old" "$keep/secondary.old" "$keep/primary.new" "$keep/secondary.new" ||
        fail "Refusing this partition table. Nothing was changed."
    (cd "$keep" && sha256sum primary.old secondary.old primary.new secondary.new > SHA256SUMS)
    echo "Saved the old and new tables in $keep"
    rec shell 'rm -rf /tmp/ryu-gpt && mkdir /tmp/ryu-gpt' || fail "Cannot use /tmp in recovery. The partition table was not changed."
    for file in "$keep"/{primary,secondary}.{old,new} "$keep/SHA256SUMS" "$tools/repartition-55g.sh"; do
        rec push "$file" /tmp/ryu-gpt/ >/dev/null || fail "Copy to the phone failed. The partition table was not changed."
    done
    say "Writing the partition table. Do not unplug the phone."
    # Judged by reading the table back, not by this exit status: the cable may drop after the write.
    rec shell 'cd /tmp/ryu-gpt && sha256sum -c SHA256SUMS >/dev/null && TMPDIR=/tmp sh repartition-55g.sh primary.new secondary.new primary.old secondary.old --yes' || true
    rec shell 'echo 3 > /proc/sys/vm/drop_caches' >/dev/null 2>&1 || true
    if ! save_table "$keep" live || ! same_table "$keep" live new; then
        ! same_table "$keep" live old || fail "The table was not written and the phone still has the old one. To start slot B again: fastboot set_active b"
        fail "The table on the phone could not be confirmed. LEAVE THE PHONE ON in recovery. The old table is in $keep"
    fi
    echo "Read back: the phone has the new table"

    enter_fastboot
    linux_partition_ok && [[ $(partition_bytes userdata) == "$SMALL_USERDATA" ]] ||
        fail "The bootloader does not show the new sizes. Do not flash. The old table is in $keep"
    # The erase also removes a Solo Linux table inside userdata.
    { fb erase userdata && fb -w; } ||
        fail "The partition is ready but userdata was not formatted. Continue with: $(flash_after_repartition)"
    say "The 55 GiB Linux partition is ready. The phone is empty and in the bootloader."
    echo "Next: $(flash_after_repartition)"
}

# One phone for every check here and for verify-ryu-linux.sh, which follows ANDROID_SERIAL.
pick_phone() {
    [[ $("$ADB" get-state 2>/dev/null) == device ]] || fail "No phone running Android over adb"
    SERIAL=$("$ADB" get-serialno) || fail "adb could not identify the phone"
    [[ -n $SERIAL && $SERIAL != unknown ]] || fail "adb could not identify the phone"
    export ANDROID_SERIAL=$SERIAL
}
# Stop unless the phone's Linux root still starts like the image, or is blank (the bootloader has
# dropped whole regions of a flash). The first start of Linux puts a LUKS2 header there, and so does
# an encryption that was cut off. Reads every place where either copy of that header can be, and the
# ext4 superblock. Only reads. There is deliberately no option to skip this.
require_unstarted_linux() {
    PYTHONDONTWRITEBYTECODE=1 python3 - "$FB" "$BUNDLE/ryu_linux.img" "$ADB" "$SERIAL" <<'PY' ||
import io
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import ryu_linux_layout as layout

image, adb, serial = Path(sys.argv[2]), *sys.argv[3:]
try:
    _, (first, blocks, _) = layout.repair_probes(image)
    size = blocks * layout.BLOCK
    with image.open("rb") as f:
        f.seek(first * layout.BLOCK)
        want = f.read(size)
    read = f"dd if=/dev/block/by-name/ryu_linux bs={layout.BLOCK} skip={first} count={blocks} 2>/dev/null"
    phone = subprocess.run([adb, "-s", serial, "exec-out", f"su -c '{read}'"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, timeout=60)
except (OSError, ValueError, subprocess.SubprocessError) as error:
    sys.exit(f"Cannot compare the start of Linux: {error}")
got = phone.stdout
if phone.returncode or len(got) != size or len(want) != size:
    sys.exit(f"The start of Linux on the phone could not be read ({len(got)} of {size} bytes). "
             "Android must be running, with root allowed for Shell.")
if layout.has_luks_header(io.BytesIO(got), 0):
    sys.exit("Linux on the phone is already encrypted.")
if got != want and any(got):
    old, new = want[1024:2048], got[1024:2048]
    if new != old and new[56:58] == b"\x53\xef":
        sys.exit("Linux has already started, or another image is on the phone.")
    sys.exit("The start of Linux on the phone is not from this image. It may be damaged. Do not repair it.")
PY
        fail "Verify stopped. Nothing on the phone was changed."
}
do_verify() {
    pick_bundle
    say "Plan: compare the phone's ryu_linux partition with $BUNDLE"
    echo "Needs Android running with adb and root. Run it before Linux starts for the first time:"
    echo "Linux encrypts its own disk the first time it runs. After that this refuses to go on."
    if (( ! REPAIR )); then
        dry_run_end
        hold_phone_lock
        require_phone_idle
        pick_phone
        require_unstarted_linux
        "$FB/verify-ryu-linux.sh" "$BUNDLE"
        return
    fi
    echo "--repair REWRITES the differing chunks. It refuses if Linux has already started, because that would destroy it."
    dry_run_end
    hold_phone_lock
    require_phone_idle
    pick_phone
    require_unstarted_linux
    confirm "REPAIR LINUX"
    require_unstarted_linux      # the phone may have been restarted while waiting
    "$FB/verify-ryu-linux.sh" "$BUNDLE" --repair
}

# Why an unfinished run must stay, or nothing. Someone may have kept these on purpose.
# A folder that cannot be read stays too.
keep_reason() {
    local found
    found=$(find "$1" -mindepth 1 -maxdepth 2 \( -name '*.zip' -o -path "$1/apps" \) -print -quit) ||
        { echo "cannot be read"; return; }
    [[ -z $found ]] || { echo "holds an OTA or apps"; return; }
    found=$(find "$1" -mindepth 1 -maxdepth 2 \( -name '*.corrupt-root' -o -name ryu-linux-rootfs.img \
        -o -name ryu_linux.img -o -name ryu_linux.simg \) -print -quit) || { echo "cannot be read"; return; }
    [[ -z $found ]] || echo "holds a root filesystem"
}
# Slot B run directories, newest first: "finished", "partial" or "kept" (unfinished, but see above).
# The order comes from the build time in the name: moving or copying a run changes its date.
runs() {
    local want=$1 dir state
    [[ -d $BUILDS && ! -L $BUILDS ]] || return 0
    while IFS= read -r -d '' dir; do
        [[ ${dir##*/} =~ ^RyuKaeru-FroggerPro-([0-9]{8})T([0-9]{2})([0-9]{2})([0-9]{2})Z-[A-Za-z0-9]{6}$ ]] || continue
        date -u -d "${BASH_REMATCH[1]} ${BASH_REMATCH[2]}:${BASH_REMATCH[3]}:${BASH_REMATCH[4]}" >/dev/null 2>&1 || continue
        [[ -d $dir && ! -L $dir ]] || continue
        state=finished
        if [[ ! -s $dir/arch/SHA256SUMS && ! -s $dir/nethunter/SHA256SUMS && ! -s $dir/debian/SHA256SUMS ]]; then
            state=partial
            [[ -z $(keep_reason "$dir") ]] || state=kept
        fi
        [[ $state != "$want" ]] || printf '%s\0' "$dir"
    done < <(find "$BUILDS" -mindepth 1 -maxdepth 1 -type d -print0 | LC_ALL=C sort -zr)
}
do_clean() {
    local targets=() kept=() goal dir
    case "$WHAT" in
        staging|out)
            goal=installclean
            [[ $WHAT == staging ]] || goal=clean
            say "Plan: m $goal in $ROOT"
            [[ $WHAT == staging ]] || echo "DELETES $ROOT/out. The next Android build starts from nothing."
            [[ $WHAT == staging ]] || echo "It also removes avbtool and lpmake, so every flash stops until Android is rebuilt."
            dry_run_end
            require_idle
            confirm "CLEAN ${WHAT^^}"
            (
                cd "$ROOT"
                ryukaeru_build_environment
                set +euo pipefail   # envsetup.sh and lunch do not support strict mode
                source build/envsetup.sh || exit 1
                lunch ryukaeruos_FroggerPro-cp2a-user || exit 1
                gently m "$goal"
            ) || fail "m $goal failed" ;;
        partial|images)
            if (( GO )); then hold_lock; hold_phone_lock; fi
            if [[ $WHAT == partial ]]; then
                mapfile -d "" -t targets < <(runs partial)
                mapfile -d "" -t kept < <(runs kept)
            else mapfile -d "" -t targets < <(runs finished | tail -z -n +$(( ${KEEP:-2} + 1 ))); fi
            say "Plan: delete ${#targets[@]} slot B run(s) from $BUILDS"
            if (( ${#kept[@]} )); then
                echo "Kept: ${#kept[@]} unfinished run(s). Look inside before you delete one by hand."
                for dir in "${kept[@]}"; do echo "$dir  kept: $(keep_reason "$dir")"; done
            fi
            (( ${#targets[@]} )) || { echo "Nothing to delete."; return; }
            du -sh "${targets[@]}"
            dry_run_end
            require_idle
            confirm "DELETE ${#targets[@]}"
            for dir in "${targets[@]}"; do
                [[ ${dir%/*} == "$BUILDS" && ! -L $BUILDS && -d $dir && ! -L $dir ]] || fail "Refusing to delete $dir"
                rm -rf -- "$dir"
                echo "deleted $dir"
            done ;;
    esac
}

# Compare a local feed with the public one. A version number is never used for two builds.
FRESH=0   # feeds that differ from the public ones
check_public() {   # KIND LOCAL_FEED PUBLIC_URL
    local live state=0
    live=$(curl -fsS --max-time 30 "$3?c=$(date +%s)") || fail "Could not read $3, so a reused version cannot be ruled out"
    python3 -I - "$1" "$2" "$live" <<'PY' || state=$?
import json, re, sys
kind, path, live = sys.argv[1:]
def read(text):
    data = json.loads(text)
    if kind == "rom":
        [entry] = data
        return entry["version"], sorted(f["sha256"] for f in entry["files"])
    versions = {re.search(r"-v([0-9.]+)-arm64\.apk$", a["filename"])[1] for a in data["apps"]}
    if len(versions) != 1:
        sys.exit(f"{kind}: expected one version, found {sorted(versions)}")
    return versions.pop(), sorted(a["sha256"] for a in data["apps"])
key = lambda v: [int(n) for n in v.split(".")]
(ours, our_sums), (public, public_sums) = read(open(path).read()), read(live)
print(f"{kind}: this build is {ours}, the public one is {public}")
if key(ours) < key(public):
    sys.exit(f"{ours} is older than the public {public}")
if ours == public and our_sums != public_sums:
    sys.exit(f"{ours} is already public with different files; build a new version")
if ours == public:
    print(f"{kind}: these exact files are already public")
    sys.exit(3)
PY
    case $state in
        0) FRESH=$((FRESH + 1)) ;;
        3) ;;
        *) fail "The public $1 feed rules this upload out" ;;
    esac
}
ver_gt() {   # returns 0 iff semantic version $1 > $2
    python3 -I - "$1" "$2" <<'PY'
import sys
def key(v): return tuple(int(p) for p in v.split("."))
raise SystemExit(0 if key(sys.argv[1]) > key(sys.argv[2]) else 1)
PY
}
newest_staged_rom() {   # prints "<ver> <feed_path>" (highest semantic version, then date)
    python3 -I - "$RELEASES" <<'PY'
import re, sys
from pathlib import Path
base = Path(sys.argv[1])
found = []
for feed in base.glob("RyuKaeruOS-*-FroggerPro/FroggerPro.json"):
    m = re.fullmatch(r"RyuKaeruOS-([0-9]+(?:\.[0-9]+)+)-([0-9]{8})-FroggerPro", feed.parent.name)
    if m and feed.is_file():
        ver, date = m.groups()
        found.append((tuple(int(p) for p in ver.split(".")), date, ver, str(feed)))
if found:
    _, _, ver, feed = max(found)
    print(f"{ver} {feed}")
PY
}
newest_built_rom() {   # prints "<ver> <zip_path>" from $OUT (if any)
    local zip=""
    if [[ -f $FB/select-built-ota.sh && -d $OUT ]]; then
        zip=$(bash "$FB/select-built-ota.sh" "$OUT" 2>/dev/null || true)
    fi
    if [[ -z $zip && -d $OUT ]]; then
        zip=$(python3 -I - "$OUT" <<'PY'
import re, sys
from pathlib import Path
out = Path(sys.argv[1])
found = []
for z in out.glob("RyuKaeruOS-*-FroggerPro.zip"):
    m = re.fullmatch(r"RyuKaeruOS-([0-9]+(?:\.[0-9]+)+)-([0-9]{8})-FroggerPro\.zip", z.name)
    if m and z.is_file():
        ver, date = m.groups()
        found.append((tuple(int(p) for p in ver.split(".")), date, str(z)))
if found:
    print(max(found)[2])
PY
)
    fi
    [[ -n $zip && -f $zip ]] || return 0
    if [[ $(basename "$zip") =~ ^RyuKaeruOS-([0-9]+(\.[0-9]+)+)-[0-9]{8}-FroggerPro\.zip$ ]]; then
        printf '%s %s\n' "${BASH_REMATCH[1]}" "$zip"
    fi
}
newest_built_apps() {   # prints "<ver> <apps_dir>" from $BUILDS/RyuKaeru-FroggerPro-*/apps
    python3 -I - "$BUILDS" <<'PY'
import json, re, sys
from pathlib import Path
base = Path(sys.argv[1])
if not base.is_dir():
    raise SystemExit(0)
found = []
for feed in base.glob("RyuKaeru-FroggerPro-*/apps/latest.json"):
    d = feed.parent
    if not (d / "SHA256SUMS").is_file():
        continue
    try:
        data = json.loads(feed.read_text())
        vers = {re.search(r"-v([0-9]+(?:\.[0-9]+)+)-arm64\.apk$", a["filename"])[1] for a in data["apps"]}
    except Exception:
        continue
    if len(vers) != 1:
        continue
    ver = vers.pop()
    found.append((tuple(int(p) for p in ver.split(".")), d.parent.name, ver, str(d)))
if found:
    _, _, ver, d = max(found)
    print(f"{ver} {d}")
PY
}

do_stage() {
    local br ba rom_ver="" rom_zip="" app_ver="" src_apps="" rel_tag rel_dir dst_apps
    local need_rom=0 need_apps=0
    br=$(newest_built_rom || true)
    ba=$(newest_built_apps || true)
    [[ -n $br || -n $ba ]] || fail "No built ROM in $OUT or apps in $BUILDS/*/apps to stage"
    if [[ -n $br ]]; then
        rom_ver=${br%% *}
        rom_zip=${br#* }
        rel_tag=$(basename "$rom_zip" .zip)
        rel_dir=$RELEASES/$rel_tag
        if [[ -s $rel_dir/FroggerPro.json && -s $rel_dir/SHA256SUMS ]] &&
            (cd "$rel_dir" && sha256sum -c --quiet SHA256SUMS 2>/dev/null) &&
            cmp -s "$rel_dir/FroggerPro.json" "$FB/ota/FroggerPro.json"; then
            need_rom=0
        else
            need_rom=1
        fi
    fi
    if [[ -n $ba ]]; then
        app_ver=${ba%% *}
        src_apps=${ba#* }
        dst_apps=$RELEASES/standalone-$app_ver
        (cd "$src_apps" && sha256sum -c --quiet SHA256SUMS) || fail "Source app checksums failed in $src_apps"
        if [[ -e $dst_apps ]]; then
            if [[ -s $dst_apps/latest.json && -s $dst_apps/SHA256SUMS ]] &&
                cmp -s "$src_apps/SHA256SUMS" "$dst_apps/SHA256SUMS"; then
                need_apps=0
            else
                fail "$dst_apps already exists with different files; refusing to overwrite"
            fi
        else
            need_apps=1
        fi
    fi
    say "Plan: stage already-built release artifacts (no rebuild)"
    if [[ -n $br ]]; then
        if (( need_rom )); then
            echo "ROM:   stage $rom_ver from $rom_zip -> $rel_dir"
            bash "$FB/release.sh" --check-only
        else
            echo "ROM:   $rom_ver already staged in $rel_dir"
        fi
    else
        echo "ROM:   none found in $OUT (skipping)"
    fi
    if [[ -n $ba ]]; then
        if (( need_apps )); then
            echo "Apps:  stage $app_ver from $src_apps -> $dst_apps"
        else
            echo "Apps:  $app_ver already staged in $dst_apps"
        fi
    else
        echo "Apps:  none found in $BUILDS/*/apps (skipping)"
    fi
    if (( ! need_rom && ! need_apps )); then
        say "Nothing new to stage."
        return 0
    fi
    dry_run_end
    require_idle
    confirm "STAGE RELEASE"
    if (( need_rom )); then
        bash "$FB/release.sh" "$rom_zip"
    fi
    if (( need_apps )); then
        (
            mkdir -p "$RELEASES"
            tmp_apps=$(mktemp -d "$RELEASES/.standalone-$app_ver.XXXXXXXX")
            trap 'rm -rf -- "$tmp_apps"' EXIT
            cp -a "$src_apps/." "$tmp_apps/"
            (cd "$tmp_apps" && sha256sum -c --quiet SHA256SUMS) || fail "Copied app checksums failed"
            mv -T -- "$tmp_apps" "$dst_apps"
            trap - EXIT
        )
        echo "Staged apps: $dst_apps"
    fi
    say "Staging complete. Nothing was uploaded."
}

do_publish() {
    if [[ $WHAT == site ]]; then
        local site_dir="$FB/site" deploy_cmd=()
        [[ -f $site_dir/updates.json ]] || fail "Missing $site_dir/updates.json"
        [[ -f $site_dir/downloads.html ]] || fail "Missing $site_dir/downloads.html"
        if [[ -x $FB/security-check.sh ]]; then
            "$FB/security-check.sh" || fail "security-check.sh failed"
        fi
        say "Plan: deploy reapingonline.org site"
        echo "Source: $site_dir (updates.json + downloads.html present)"
        if command -v wrangler >/dev/null 2>&1; then
            deploy_cmd=(wrangler pages deploy "$site_dir" --project-name reapingonline --branch main --commit-dirty=true)
        elif command -v npx >/dev/null 2>&1; then
            deploy_cmd=(npx --yes wrangler pages deploy "$site_dir" --project-name reapingonline --branch main --commit-dirty=true)
        else
            deploy_cmd=(wrangler pages deploy "$site_dir" --project-name reapingonline --branch main --commit-dirty=true)
        fi
        echo "Runs:   ${deploy_cmd[*]}"
        dry_run_end
        require_idle
        confirm "PUBLISH SITE"
        if [[ -x $FB/security-check.sh ]]; then
            "$FB/security-check.sh" || fail "security-check.sh failed"
        fi
        command -v "${deploy_cmd[0]}" >/dev/null 2>&1 || fail "${deploy_cmd[0]} is not installed; install npm/wrangler first"
        "${deploy_cmd[@]}"
        say "Site deployed."
        return 0
    fi
    local sr="" feed="" rel="" apps version="" staged_rom_ver="" br="" ba="" br_ver="" ba_ver="" stale=()
    local args=(--no-dualboot)
    # Pick highest semantic version (not mtime) from releases/.
    sr=$(newest_staged_rom || true)
    [[ -n $sr ]] || fail "No staged ROM release. Run: $0 stage --go (if built) or $0 build release --go"
    staged_rom_ver=${sr%% *}
    feed=${sr#* }
    rel=$(dirname "$feed")
    version=$(find "$RELEASES" -maxdepth 1 -type d -name 'standalone-*' -printf '%f\n' 2>/dev/null |
        sed 's/^standalone-//' | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V | tail -n1 || true)
    [[ -n $version ]] || fail "No staged apps. Run: $0 stage --go (if built) or $0 build release --go"
    apps=$RELEASES/standalone-$version
    if [[ $WHAT == rom ]]; then
        br=$(newest_built_rom || true)
        if [[ -n $br ]]; then
            br_ver=${br%% *}
            if ver_gt "$br_ver" "$staged_rom_ver"; then
                stale+=("ROM staged $staged_rom_ver < built $br_ver (${br#* })")
            fi
        fi
    fi
    ba=$(newest_built_apps || true)
    if [[ -n $ba ]]; then
        ba_ver=${ba%% *}
        if ver_gt "$ba_ver" "$version"; then
            stale+=("apps staged $version < built $ba_ver (${ba#* })")
        fi
    fi
    if (( ${#stale[@]} )); then
        local stale_msg
        stale_msg=$(printf '%s; ' "${stale[@]}")
        fail "Staged release is older than your newest build (${stale_msg%; }). Stage them first (no rebuild): $0 stage --go"
    fi
    if [[ -n $SLOT_A_SOURCE && -n $ROM_LOWER ]]; then
        local device=$ROOT/device/nothing/FroggerPro rom_version app_version
        rom_version=$(awk '$1=="KAERU_VERSION" {print $3}' "$device/ryukaeruos_FroggerPro.mk")
        app_version=$(sed -nE 's/.*"--version-name", "([^"]+)".*/\1/p' "$device/apps/KaeruCommon/Android.bp")
        [[ $version == "$app_version" && ${rel##*/} == RyuKaeruOS-"$rom_version"-* ]] ||
            fail "Staged files do not match ROM $rom_version and apps $app_version. Check build release first."
    fi
    say "Plan: publish $WHAT to real users"
    if [[ $WHAT == rom ]]; then
        echo "ROM:  $rel"
        check_public rom "$feed" "$OTA_URL/FroggerPro.json"
        (cd "$rel" && sha256sum -c --quiet SHA256SUMS) || fail "ROM checksums do not match"
    else
        args=(--apps-only)
        echo "ROM:  not uploaded (the site keeps pointing at $(basename "$rel"))"
    fi
    echo "Apps: $apps"
    check_public apps "$apps/latest.json" "$OTA_URL/apps/latest.json"
    (cd "$apps" && sha256sum -c --quiet SHA256SUMS) || fail "App checksums do not match"
    if (( ! FRESH && ! AGAIN )); then
        say "Nothing new to publish. If an earlier run stopped part way, add --again to repeat it."
        exit 0
    fi
    echo "Goes to: R2 buckets ryukaeruos-ota and ryukaeruos-fdroid, then reapingonline.org"
    echo "Phones running RyuKaeruOS will be offered $( [[ $WHAT == rom ]] && echo 'the ROM and the apps' || echo 'the apps')."
    echo "Old releases stay online. Slot B images are never uploaded: they hold your login hash."
    echo "Runs: SKIP_BUILD=1 build-and-publish.sh ${args[*]} --apps $version"
    dry_run_end
    require_idle
    confirm "PUBLISH ${WHAT^^} $( [[ $WHAT == rom ]] && basename "$rel" | cut -d- -f2 || echo "$version")"
    SKIP_BUILD=1 PUBLISH=1 OTA_PRUNE_PREVIOUS=false bash "$FB/build-and-publish.sh" "${args[@]}" --apps "$version"
}

do_test() {
    local passed=0 failed=0 skipped=0 name
    local -a results=()
    run_check() {
        local label=$1
        shift
        say "Test: $label"
        if "$@"; then
            passed=$((passed + 1))
            results+=("${C_GL}PASS${C_RS}  $label")
        else
            failed=$((failed + 1))
            results+=("${C_CR}FAIL${C_RS}  $label")
        fi
    }
    skip_check() {
        skipped=$((skipped + 1))
        results+=("${C_AM}SKIP${C_RS}  $1 ($2)")
    }

    local pkg_check="$ROOT/device/nothing/FroggerPro/tools/check-kaeru-packaging.py"
    if [[ -f $pkg_check ]]; then
        run_check "check-kaeru-packaging.py" python3 "$pkg_check"
    else
        skip_check "check-kaeru-packaging.py" "not present"
    fi

    if [[ -f $FB/tests/test_ryukaeru.py ]]; then
        if [[ ${RYUKAERU_IN_TEST:-0} == 1 ]]; then
            skip_check "tests/test_ryukaeru.py" "already inside test run"
        else
            run_check "tests/test_ryukaeru.py" env RYUKAERU_IN_TEST=1 python3 -m pytest -p no:cacheprovider -q "$FB/tests/test_ryukaeru.py"
        fi
    else
        skip_check "tests/test_ryukaeru.py" "not present"
    fi

    local rec_tests="$ROOT/device/nothing/FroggerPro/recovery/ryu/tests/run-host-tests.sh"
    if [[ -f $rec_tests ]]; then
        run_check "recovery/ryu/tests/run-host-tests.sh" bash "$rec_tests"
    else
        skip_check "recovery/ryu/tests/run-host-tests.sh" "not present"
    fi

    local off_tests=""
    for cand in "$ROOT/support/offline-tests.sh" "$(dirname "$(dirname "$ROOT")")/support/offline-tests.sh"; do
        if [[ -f $cand ]]; then off_tests=$cand; break; fi
    done
    if [[ -n $off_tests ]]; then
        run_check "support/offline-tests.sh" bash "$off_tests"
    else
        skip_check "support/offline-tests.sh" "not present"
    fi

    say "Verification summary"
    for name in "${results[@]}"; do
        printf '  %s\n' "$name"
    done
    printf '\nTotal: %d passed, %d failed, %d skipped\n' "$passed" "$failed" "$skipped"
    (( failed == 0 )) || fail "$failed verification check(s) failed"
}

case "$CMD" in
    flash) "flash_$WHAT" ;;
    *)     "do_$CMD" ;;
esac
exit 0
}
