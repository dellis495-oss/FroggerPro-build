#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Pack a public solo bundle for end users. Writes local files only; uploads nothing.
#   package-public.sh SOLO_BUNDLE OUT_DIR NAME
# OUT_DIR gets NAME.tar.zst (split below GitHub's 2 GiB limit when needed) and SHA256SUMS.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOP=$(dirname "$(dirname "$HERE")")
fail() { echo "STOPPED: $*" >&2; exit 1; }
[[ $# == 3 ]] || { sed -n '5,7p' "$0"; exit 2; }
B=$(cd "$1" && pwd) OUT=$2 NAME=$3
[[ $NAME =~ ^[A-Za-z0-9._-]+$ ]] || fail "bad name"
[[ ! -e $OUT ]] || fail "$OUT exists"
[[ -f $B/PUBLIC.txt ]] || fail "not a public image: it can hold a login and this phone's calibration"
[[ $(python3 "$HERE/login_slot.py" --status "$B") == empty ]] || fail "a login was already written into this copy"
(cd "$B" && sha256sum -c --quiet SHA256SUMS) || fail "checksum mismatch"
mkdir -p "$OUT/$NAME"
D=$OUT/$NAME
for f in "$B"/*; do
    case ${f##*/} in
        userdata.img) ;;       # the same data as userdata.simg
        *) cp --reflink=auto "$f" "$D/" ;;
    esac
done
install -m 755 "$HERE/flash-solo.sh" "$D/install.sh"
install -m 755 "$HERE/login_slot.py" "$D/login_slot.py"
install -m 755 "$TOP/external/avb/avbtool.py" "$D/avbtool"
install -m 644 "$HERE/PUBLIC-README.md" "$D/README.md"
install -m 644 "$(dirname "$HERE")/LICENSE" "$D/LICENSE" 2>/dev/null || true
"$D/install.sh" "$D" --check
(cd "$OUT" && tar --owner=0 --group=0 --numeric-owner --sort=name -cf - "$NAME" |
    zstd -19 -T0 --long=27 -q -o "$NAME.tar.zst")
rm -rf "$D"
cd "$OUT"
if (($(stat -c %s "$NAME.tar.zst") >= 2000000000)); then
    split -b 1900M -d -a 2 "$NAME.tar.zst" "$NAME.tar.zst.part"
    rm "$NAME.tar.zst"
fi
sha256sum -- "$NAME".tar.zst* > SHA256SUMS
ls -l
