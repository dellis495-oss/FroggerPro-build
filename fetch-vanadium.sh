#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Fetch, verify, and stage official GrapheneOS-signed Vanadium System WebView (arm64-v8a)
# and Vanadium Config APKs from apps.grapheneos.org into device/nothing/FroggerPro/prebuilts/vanadium/.
#
# Both APKs are rejected unless:
#   - apksigner verifies the signature cleanly,
#   - signer cert SHA-256 matches GrapheneOS's pinned Vanadium signing cert,
#   - package name matches app.vanadium.webview / app.vanadium.config,
#   - check_prebuilt_presigned_apk.py --preprocessed passes.
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DEST="$ROOT/device/nothing/FroggerPro/prebuilts/vanadium"
PIN_CERT="c6adb8b83c6d4c17d292afde56fd488a51d316ff8f2c11c5410223bff8a7dbb3"

APKSIGNER="$(command -v apksigner || find "$ROOT/out/host/linux-x86" /opt/android-sdk "$HOME/Android/Sdk" -name apksigner 2>/dev/null | head -n 1 || true)"
AAPT2="$(command -v aapt2 || find "$ROOT/out/host/linux-x86" /opt/android-sdk "$HOME/Android/Sdk" -name aapt2 2>/dev/null | head -n 1 || true)"
ZIPALIGN="$(command -v zipalign || find "$ROOT/out/host/linux-x86" /opt/android-sdk "$HOME/Android/Sdk" -name zipalign 2>/dev/null | head -n 1 || true)"
CHECK_PREBUILT="$ROOT/build/soong/scripts/check_prebuilt_presigned_apk.py"

die() { echo "ERROR: $*" >&2; exit 1; }
[ -x "$APKSIGNER" ] || die "apksigner not found"
[ -x "$AAPT2" ] || die "aapt2 not found"
[ -x "$ZIPALIGN" ] || die "zipalign not found"
mkdir -p "$DEST"

verify_and_stage() {
    local tmp_apk="$1" final_apk="$2" expected_pkg="$3" out certs pkg
    out=$("$APKSIGNER" verify --print-certs "$tmp_apk" 2>&1) || die "apksigner FAILED for $expected_pkg: $out"
    certs=$(printf '%s\n' "$out" | sed -n 's/.*certificate SHA-256 digest: *\([0-9a-fA-F]\{64\}\).*/\1/p' | tr 'A-F' 'a-f' | sort -u | paste -sd, -)
    [ "$certs" = "$PIN_CERT" ] || die "$expected_pkg signer mismatch (expected $PIN_CERT, got ${certs:-<none>})"
    pkg=$("$AAPT2" dump badging "$tmp_apk" 2>/dev/null | sed -n "s/^package: name='\([^']*\)'.*/\1/p")
    [ "$pkg" = "$expected_pkg" ] || die "package mismatch: expected $expected_pkg, got ${pkg:-<none>}"
    python3 "$CHECK_PREBUILT" --aapt2 "$AAPT2" --zipalign "$ZIPALIGN" --preprocessed "$tmp_apk" "$tmp_apk.check" \
        || die "check_prebuilt_presigned_apk.py failed for $expected_pkg"
    rm -f "$tmp_apk.check"
    mv -f "$tmp_apk" "$final_apk"
    echo "Staged & verified: $(basename "$final_apk") ($pkg, cert ${PIN_CERT:0:16}...)"
}

TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT

echo "Fetching apps.grapheneos.org metadata..."
curl -fsSL "https://apps.grapheneos.org/metadata.1.0.sjson" -o "$TMPDIR/metadata.sjson"

python3 -I - "$TMPDIR/metadata.sjson" "$TMPDIR/urls.txt" <<'PY'
import json, sys

with open(sys.argv[1]) as f:
    meta = json.loads(f.readline())

def pick_variant(pkg, want_abi=None):
    variants = meta["packages"][pkg]["variants"]
    best = None
    for vc, v in variants.items():
        if v.get("channel") != "stable":
            continue
        abis = v.get("abis")
        if want_abi is not None and abis != [want_abi]:
            continue
        if best is None or int(vc) > int(best[0]):
            best = (vc, v)
    if best is None:
        raise SystemExit(f"No stable variant found for {pkg} (abi={want_abi})")
    vc, v = best
    return vc, v["versionName"], f"https://apps.grapheneos.org/packages/{pkg}/{vc}/base.apk"

wv_vc, wv_ver, wv_url = pick_variant("app.vanadium.webview", want_abi="arm64-v8a")
cfg_vc, cfg_ver, cfg_url = pick_variant("app.vanadium.config", want_abi=None)
print(f"Vanadium WebView: {wv_ver} (vc={wv_vc})")
print(f"Vanadium Config:  {cfg_ver} (vc={cfg_vc})")
with open(sys.argv[2], "w") as out:
    out.write(f"VanadiumWebView.apk app.vanadium.webview {wv_url}\n")
    out.write(f"VanadiumConfig.apk app.vanadium.config {cfg_url}\n")
PY

while read -r fname pkg url; do
    echo "Downloading $fname from $url..."
    curl -fsSL "$url" -o "$TMPDIR/$fname"
    verify_and_stage "$TMPDIR/$fname" "$DEST/$fname" "$pkg"
done < "$TMPDIR/urls.txt"
