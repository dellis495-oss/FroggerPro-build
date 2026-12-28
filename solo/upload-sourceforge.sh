#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Upload packed public bundles (package-public.sh) to SourceForge. An interrupted upload continues.
#   SF_USER=name upload-sourceforge.sh VERSION PACKED_DIR...         check, and show what would be sent
#   SF_USER=name upload-sourceforge.sh VERSION PACKED_DIR... --go    upload to real users
# SF_USER's SSH key must be registered at https://sourceforge.net/auth/shell_services
# SF_KEY picks the private key file (default ~/.ssh/SF_USER if it exists).
set -euo pipefail
PROJECT=${SF_PROJECT:-froggerpro-nethunter}
LIMIT=5000000000          # SourceForge cannot serve larger files
fail() { echo "STOPPED: $*" >&2; exit 1; }
go=0
[[ ${*: -1} != --go ]] || { go=1; set -- "${@:1:$#-1}"; }
[[ $# -ge 2 ]] || { sed -n '5,8p' "$0"; exit 2; }
version=$1; shift
[[ $version =~ ^[A-Za-z0-9._-]+$ && $version != .* ]] || fail "bad version"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
files=()
for dir in "$@"; do
    dir=$(cd "$dir" && pwd)
    (cd "$dir" && sha256sum -c --quiet SHA256SUMS) || fail "checksum mismatch in $dir"
    for f in "$dir"/*; do
        name=${f##*/}
        [[ $name != SHA256SUMS ]] || continue
        [[ $name =~ \.tar\.zst(\.part[0-9]+)?$ ]] || fail "unexpected file $f"
        grep -q " \*\?$name\$" "$dir/SHA256SUMS" || fail "$name has no checksum"
        (($(stat -c %s "$f") < LIMIT)) || fail "$name is over 5 GB"
        [[ ! -e $stage/$name ]] || fail "$name is given twice"
        ln -s "$f" "$stage/$name"
        files+=("$name")
    done
    cat "$dir/SHA256SUMS" >> "$stage/SHA256SUMS"
done
[[ ${#files[@]} -gt 0 ]] || fail "nothing to upload"
echo "Project: https://sourceforge.net/projects/$PROJECT/files/$version/"
(cd "$stage" && ls -lL)
((go)) || { echo "Nothing was sent. Add --go to publish."; exit 0; }
[[ ${SF_USER:-} =~ ^[a-z0-9-]+$ ]] || fail "set SF_USER to your SourceForge username"
key=${SF_KEY:-$HOME/.ssh/$SF_USER}
remote="ssh"
[[ ! -f $key ]] || remote="ssh -i $key -o IdentitiesOnly=yes"
rsync -rL --partial --append-verify --info=progress2 -e "$remote" "$stage/" \
    "$SF_USER@frs.sourceforge.net:/home/frs/project/$PROJECT/$version/"
echo "Uploaded. New files can take a few minutes to appear on the mirrors."
