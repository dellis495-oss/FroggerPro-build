#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Pack a public bundle (solo-userdata or ryu_linux layout) for end users. Writes local files only; uploads nothing.
#   package-public.sh BUNDLE OUT_DIR NAME
# OUT_DIR gets NAME.tar.zst (split when it would pass SourceForge's 5 GB limit per file) and SHA256SUMS.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOP=$(dirname "$(dirname "$HERE")")
fail() { echo "STOPPED: $*" >&2; exit 1; }
[[ $# == 3 ]] || { sed -n '5,7p' "$0"; exit 2; }
"$TOP/frogger-build/security-check.sh" || fail "the security check failed"
B=$(cd "$1" && pwd) OUT=$2 NAME=$3
[[ $NAME =~ ^[A-Za-z0-9._-]+$ ]] || fail "bad name"
[[ ! -e $OUT ]] || fail "$OUT exists"
[[ -f $B/PUBLIC.txt ]] || fail "not a public image: it can hold a login and this phone's calibration"
[[ $(python3 "$HERE/login_slot.py" --status "$B") == empty ]] || fail "a login was already written into this copy"
(cd "$B" && sha256sum -c --quiet SHA256SUMS) || fail "checksum mismatch"
case $(cat "$B/LAYOUT.txt" 2>/dev/null) in
    solo-userdata) image=userdata readme=PUBLIC-README.md ;;
    ryu_linux) image=ryu_linux readme=PUBLIC-README-DUALBOOT.md ;;
    *) fail "unknown layout" ;;
esac
mkdir -p "$OUT/$NAME"
D=$OUT/$NAME
for f in "$B"/*; do
    case ${f##*/} in
        "$image.img") ;;       # the same data as the sparse image
        *) cp --reflink=auto "$f" "$D/" ;;
    esac
done
# The raw image stays behind, so list exactly the files that are shipped.
(cd "$D" && sha256sum -- *.img "$image.simg" "$image.img.chunks" > SHA256SUMS)
install -m 755 "$HERE/flash-solo.sh" "$D/install.sh"
install -m 755 "$HERE/login_slot.py" "$D/login_slot.py"
install -m 755 "$TOP/external/avb/avbtool.py" "$D/avbtool"
install -m 755 "$HERE/repartition.sh" "$D/repartition.sh"
mkdir "$D/partition"
install -m 644 "$TOP"/frogger-build/dualboot-45g/grow-55g/{make-gpt,make-gpt-stock,make-gpt-undo}.py \
    "$TOP/frogger-build/dualboot-45g/grow-55g/repartition-55g.sh" "$D/partition/"
# The RyuHeart and Arch images have the user "ryu"; the plain Kali one has "kali".
emergency="**Emergency calls:** 911 worked on our test phone and carrier. Other phones, carriers and countries may differ, so do not rely on this phone alone."
title="RyuKaeru NetHunter Pro" base="Kali NetHunter Pro" tested="an earlier build of this system"
status="This edition has been tested on our phone; this download is a newer build with a newer kernel and has not been installed on a phone yet."
tools='The image has the basic NetHunter tools. To add more, use `sudo apt install`, for example `kali-linux-default` (many GB, use Wi-Fi).'
sources="Kali packages come unmodified from https://kali.download/kali and their sources from the same place."
case $(head -n1 "$B/PRODUCT.txt") in
    "Ryu Arch"*)
        user=ryu desktop="with the Plasma Mobile desktop, RyuHeart, KaeruKeyboard and the Kaeru apps"
        status="**Test release.** Calls, texts, mobile data and 911 worked on our phone with an earlier private build. This public download has not been installed on a phone yet."
        title="Ryu Arch" base="Arch Linux ARM" tested="an earlier private build of this system"
        tools='Update with `sudo pacman -Syu`. Add security tools with `sudo ryu-role-install install ROLE` (`ryu-role-install list` shows the roles) or `sudo pacman -S NAME`; the signed BlackArch repository is on. Use Wi-Fi.'
        sources="Arch Linux ARM packages come unmodified from https://archlinuxarm.org and BlackArch's from https://blackarch.org. Our own package recipes: https://github.com/dellis495-oss/FroggerPro-build (folder arch-ryu)." ;;
    RyuKaeru*) user=ryu desktop="with the Phosh phone desktop, RyuHeart and KaeruKeyboard" ;;
    *) user=kali desktop="with the Phosh phone desktop" ;;
esac
sed "s|@USER@|$user|g; s|@DESKTOP@|$desktop|g; s|@TITLE@|$title|g; s|@EMERGENCY@|$emergency|g; s|@STATUS@|$status|g; s|@BASE@|$base|g; s|@TESTED@|$tested|g; s|@TOOLS@|$tools|g; s|@SOURCES@|$sources|g" \
    "$HERE/$readme" > "$D/README.md"
chmod 644 "$D/README.md"
! grep -q '@[A-Z]*@' "$D/README.md" || fail "unfilled README"
install -m 644 "$(dirname "$HERE")/LICENSE" "$D/LICENSE" 2>/dev/null || true
"$D/install.sh" "$D" --check
(cd "$OUT" && tar --owner=0 --group=0 --numeric-owner --sort=name -cf - "$NAME" |
    zstd -19 -T0 --long=27 -q -o "$NAME.tar.zst")
rm -rf "$D"
cd "$OUT"
if (($(stat -c %s "$NAME.tar.zst") >= 5000000000)); then
    split -b 4900MB -d -a 2 "$NAME.tar.zst" "$NAME.tar.zst.part"
    rm "$NAME.tar.zst"
fi
sha256sum -- "$NAME".tar.zst* > SHA256SUMS
ls -l
