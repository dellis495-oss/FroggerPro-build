#!/usr/bin/env bash
# Ryū KaeruOS: pull GrapheneOS's latest gmscompat config into the kaeru-17 branch.
#
# Who: the ROM maintainer (Reaps). When: twice a month, before each ROM
# release, and whenever a Play services update breaks something on device.
# GrapheneOS ships config changes through its own app repository, which
# KaeruOS devices cannot use (the config holder there is signed with
# GrapheneOS's key). On KaeruOS the config only reaches devices in the next
# OTA, built from packages/apps/GmsCompat.
#
# What it does, in the port clone (no push, no build):
#   1. fetch GrapheneOS branch 17
#   2. rebase the KaeruOS commits of kaeru-17 onto it
#   3. copy the Gradle versionCode into config-holder/soong/AndroidManifest.xml
#      and commit that if it changed
#   4. list upstream changes outside the config, which need a closer look,
#      because app code may depend on framework changes the port lacks
# Then refresh the tree copy with place-gmscompat.sh (or repo sync).
set -euo pipefail

REPO=${GMSCOMPAT_SRC:-/home/reaper/frogger/gmscompat-port/GmsCompat}
BRANCH=kaeru-17
UPSTREAM=17
cd "$REPO"

[[ -z $(git status --porcelain) ]] || { echo "uncommitted changes in $REPO" >&2; exit 1; }
[[ $(git symbolic-ref --short HEAD) == "$BRANCH" ]] || { echo "check out $BRANCH first" >&2; exit 1; }

old_base=$(git merge-base HEAD "origin/$UPSTREAM")
git fetch -q origin "$UPSTREAM"
new_base=$(git rev-parse "origin/$UPSTREAM")

if [[ $old_base == "$new_base" ]]; then
    echo "already on the latest upstream $UPSTREAM ($(git rev-parse --short "$new_base"))"
else
    echo "upstream $UPSTREAM: $(git rev-parse --short "$old_base") -> $(git rev-parse --short "$new_base")"
    git log --oneline "$old_base..$new_base"
    echo
    echo "upstream files changed outside the config (review these):"
    git diff --stat "$old_base" "$new_base" -- . ':!gmscompat_config' ':!config-holder/app/build.gradle.kts' || true
    git rebase -q "origin/$UPSTREAM"
fi

gradle_vc=$(sed -n 's/^ *versionCode = \([0-9]\+\).*/\1/p' config-holder/app/build.gradle.kts)
[[ -n $gradle_vc ]] || { echo "can't read versionCode from build.gradle.kts" >&2; exit 1; }
manifest=config-holder/soong/AndroidManifest.xml
sed -i -E "s/android:versionCode=\"[0-9]+\"/android:versionCode=\"$gradle_vc\"/; s/android:versionName=\"[0-9]+\"/android:versionName=\"$gradle_vc\"/" "$manifest"

if [[ -n $(git status --porcelain -- "$manifest") ]]; then
    git commit -q -m "Ryū KaeruOS: GmsCompatConfig version $gradle_vc" -- "$manifest"
    echo "committed config holder version $gradle_vc"
else
    echo "config holder already at version $gradle_vc"
fi
echo "next: patches-gmscompat/place-gmscompat.sh, then rebuild GmsCompatConfig"
