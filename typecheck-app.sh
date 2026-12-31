#!/usr/bin/env bash
# Compile-only Kotlin type check of one Kaeru app against Soong's last classpath.
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Needs a prior `m` of the app so Soong's kotlinc classpath.rsp exists under out/.
# Usage: typecheck-app.sh <AppDir> <ModuleName>   e.g. typecheck-app.sh KaeruOSINT KaeruOSINT
# Recompiles KaeruCommon first so new shared components are visible. Writes only to out/typecheck.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SP="$ROOT/out/typecheck"
APPS=device/nothing/FroggerPro/apps
# The combined RyuHeart sources exceed kotlinc’s default 256 MiB heap.
if [[ $1 == RyuHeart ]]; then export JAVA_OPTS="${JAVA_OPTS:--Xmx3g}"; fi
cd "$ROOT"
COMPOSE=out/soong/.intermediates/external/kotlin-compose-compiler/kotlin-compose-compiler-hosted/linux_glibc_common/local-combined/kotlin-compose-compiler-hosted.jar
FLAGS="-Xsuppress-version-warnings -Xconsistent-data-class-copy-visibility -Xsam-conversions=class -no-stdlib -no-jdk -jvm-target 21 -Xplugin=$COMPOSE -nowarn"
JDK=$(ls -d prebuilts/jdk/jdk21/linux-x86 2>/dev/null || true)
[ -n "$JDK" ] && export JAVA_HOME="$ROOT/$JDK"
mkdir -p "$SP"
cp_of() { tr ' ' '\n' < "out/soong/.intermediates/$APPS/$1/$2/android_common/kotlinc/classpath.rsp" | grep -v '^$' | grep -v 'kaeru-common.jar' | paste -sd:; }
# 1. KaeruCommon
CCP=$(cp_of KaeruCommon kaeru-common)
# SKIP_COMMON=1: KaeruCommon was compiled just now, so several apps can be checked side by side.
if [ "${SKIP_COMMON:-0}" != 1 ]; then
rm -rf "${SP:?}/common"; mkdir -p "$SP/common"
mapfile -t COMMON_SRC < <(find "$APPS/KaeruCommon/src" -name '*.kt')
python3 -I "$ROOT/frogger-build/typecheck-rstub.py" "$APPS/KaeruCommon/res" org.froggerpro.common "$SP/r-common/R.java"
# shellcheck disable=SC2086  # FLAGS holds several kotlinc options
external/kotlinc/bin/kotlinc $FLAGS -cp "$CCP" -d "$SP/common" "${COMMON_SRC[@]}" "$SP/r-common/R.java"
fi
[ "$1" = "KaeruCommon" ] && exit 0
# 2. App
ACP=$(cp_of "$1" "$2" | tr ':' '\n' | grep -v '/busybox/R.jar' | paste -sd:)
PKG=$(grep -oE 'package="[^"]+"' "$APPS/$1/AndroidManifest.xml" | head -1 | cut -d'"' -f2)
rm -rf "${SP:?}/${2:?}" "${SP:?}/r-${2:?}"; mkdir -p "$SP/$2"
python3 -I "$ROOT/frogger-build/typecheck-rstub.py" "$APPS/$1/res" "$PKG" "$SP/r-$2/R.java"
# KaeruQR keeps its parser in a second module next to the app.
SRC_DIRS=("$APPS/$1/src"); [ ! -d "$APPS/$1/core/src" ] || SRC_DIRS+=("$APPS/$1/core/src")
mapfile -t APP_SRC < <(find "${SRC_DIRS[@]}" -name '*.kt')
# shellcheck disable=SC2086
external/kotlinc/bin/kotlinc $FLAGS -cp "$SP/common:$ACP" -d "$SP/$2" "${APP_SRC[@]}" "$SP/r-$2/R.java"
echo "OK: $2 typechecks"
