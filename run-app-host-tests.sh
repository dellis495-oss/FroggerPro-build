#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Runs plain Kotlin JUnit tests (no Android calls) of one app on this computer, without a phone.
# Needs a finished typecheck-app.sh <App> <App> for the current source.
# Usage: run-app-host-tests.sh <App> <TestClass>...
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
name=$1; shift
here=$ROOT/device/nothing/FroggerPro/apps/$name/tests
app=$ROOT/out/typecheck/$name common=$ROOT/out/typecheck/common
im=$ROOT/out/soong/.intermediates
junit=$im/external/junit/junit/linux_glibc_common/javac/junit.jar
hamcrest=$(find "$im/external/hamcrest" -path '*linux_glibc_common/javac/*.jar' 2>/dev/null | paste -sd:)
if [ -d "$ROOT/prebuilts/jdk/jdk21/linux-x86" ]; then export JAVA_HOME=$ROOT/prebuilts/jdk/jdk21/linux-x86; fi
[ -d "$app/org" ] && [ -f "$junit" ] || { echo "run typecheck-app.sh $name $name first"; exit 1; }
if [ -n "$(find "$here/../src" -name '*.kt' -newer "$app/META-INF" -print -quit)" ]; then
    echo "source changed since the last typecheck: run typecheck-app.sh $name $name again"; exit 1
fi
work=$(mktemp -d); trap 'rm -rf -- "$work"' EXIT
names=()
for t in "$@"; do
    sed '/AndroidJUnit4/d;/org.junit.runner.RunWith/d' "$(find "$here/src" -name "$t.kt")" > "$work/$t.kt"
    names+=("$(sed -n "s/^package //p" "$work/$t.kt").$t")
done
libs=$(tr ' ' '\n' < "$im/device/nothing/FroggerPro/apps/$name/$name/android_common/kotlinc/classpath.rsp" | grep -v '^$' | grep -v kaeru-common.jar | sed "s|^|$ROOT/|" | paste -sd:)
"$ROOT/external/kotlinc/bin/kotlinc" -nowarn -no-stdlib -no-jdk -jvm-target 21 -Xfriend-paths="$app" \
    -cp "$app:$common:$junit:$libs" -d "$work/out" "$work"/*.kt
"$JAVA_HOME/bin/java" -cp "$work/out:$app:$common:$junit:$hamcrest:$ROOT/external/kotlinc/lib/kotlin-stdlib.jar:$libs" org.junit.runner.JUnitCore "${names[@]}"
