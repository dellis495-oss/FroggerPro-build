#!/usr/bin/env bash
# Ryū KaeruOS: put the GmsCompat app (GmsCompat, GmsCompatLib, GmsCompatConfig)
# at packages/apps/GmsCompat. Run from anywhere; nothing is built.
#
# Source: the local port clone, branch kaeru-17 (GrapheneOS GmsCompat "17" +
# the KaeruOS commits). Until that branch is pushed to a fork, this clones it
# locally; afterwards use gmscompat.xml.template in .repo/local_manifests/.
#
#   place-gmscompat.sh            clone, or fast-forward an existing clone
#   place-gmscompat.sh --remove   delete packages/apps/GmsCompat again
set -euo pipefail

TREE=${TREE:-/home/reaper/frogger/android/lineage-24.0}
SRC=${GMSCOMPAT_SRC:-/home/reaper/frogger/gmscompat-port/GmsCompat}
BRANCH=${GMSCOMPAT_BRANCH:-kaeru-17}
DEST="$TREE/packages/apps/GmsCompat"

if [[ ${1:-} == --remove ]]; then
    [[ -d $DEST ]] || { echo "nothing at $DEST"; exit 0; }
    if [[ -n $(git -C "$DEST" status --porcelain) ]]; then
        echo "refusing: $DEST has uncommitted changes" >&2; exit 1
    fi
    rm -rf -- "$DEST"; echo "removed $DEST"; exit 0
fi

if [[ -f $TREE/.repo/local_manifests/gmscompat.xml ]]; then
    echo "gmscompat.xml local manifest is in place: use 'repo sync packages/apps/GmsCompat' instead" >&2
    exit 1
fi

git -C "$SRC" rev-parse --verify -q "refs/heads/$BRANCH" >/dev/null \
    || { echo "no branch $BRANCH in $SRC" >&2; exit 1; }

if [[ -d $DEST/.git ]]; then
    git -C "$DEST" fetch -q origin "$BRANCH"
    git -C "$DEST" merge --ff-only -q FETCH_HEAD
    echo "updated $DEST to $(git -C "$DEST" rev-parse --short HEAD)"
elif [[ -e $DEST ]]; then
    echo "$DEST exists but is not a git clone; move it away first" >&2; exit 1
else
    git clone -q --branch "$BRANCH" "$SRC" "$DEST"
    echo "placed $DEST at $(git -C "$DEST" rev-parse --short HEAD)"
fi

# Soong must see exactly one definition of each module.
for m in GmsCompat GmsCompatLib GmsCompatConfig; do
    n=$(grep -rl --include=Android.bp -E "name: \"$m\"" "$TREE/packages" "$TREE/vendor" 2>/dev/null | wc -l)
    [[ $n -eq 1 ]] || echo "warning: module $m is defined $n times under packages/ and vendor/" >&2
done
