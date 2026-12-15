#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Generates a verified JSON update manifest for ROM-signed first-party org.froggerpro.* APKs.
# Does not compile or build anything; inspects already-built APKs and verifies signing cert pins.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
KEYS_DIR="${KEYS_DIR:-$ROOT/vendor/lineage-priv/keys}"
BASE_URL="${KAERU_APPS_BASE_URL:-https://ota.reapingonline.org/ryukaeruos/rom-apps}"
OUT_JSON="${1:-$SCRIPT_DIR/ota/kaeru-apps-feed.json}"
shift || true

APKSIGNER="${APKSIGNER:-$(command -v apksigner || true)}"
AAPT2="${AAPT2:-$(command -v aapt2 || true)}"
if [ -z "$APKSIGNER" ] && [ -x "$ROOT/out/host/linux-x86/bin/apksigner" ]; then
    APKSIGNER="$ROOT/out/host/linux-x86/bin/apksigner"
fi
if [ -z "$AAPT2" ] && [ -x "$ROOT/out/host/linux-x86/bin/aapt2" ]; then
    AAPT2="$ROOT/out/host/linux-x86/bin/aapt2"
fi

if [ "$#" -eq 0 ]; then
    echo "Usage: $0 <output.json> <apk1> [apk2 ...]" >&2
    echo "Verifies ROM-signed org.froggerpro.* APKs (non-debuggable, cert pinned) and writes a JSON feed." >&2
    exit 2
fi

[ -n "$APKSIGNER" ] || { echo "ERROR: apksigner not found" >&2; exit 1; }
[ -n "$AAPT2" ] || { echo "ERROR: aapt2 not found" >&2; exit 1; }

cert_sha256() {
    local pem="$1"
    [ -f "$pem" ] || return 0
    openssl x509 -in "$pem" -outform DER 2>/dev/null | sha256sum | awk '{print tolower($1)}'
}

RELEASE_CERT_SHA="$(cert_sha256 "$KEYS_DIR/releasekey.x509.pem")"
PLATFORM_CERT_SHA="$(cert_sha256 "$KEYS_DIR/platform.x509.pem")"
if [ -z "$RELEASE_CERT_SHA" ] && [ -z "$PLATFORM_CERT_SHA" ]; then
    echo "ERROR: no ROM signing certificates found in $KEYS_DIR" >&2
    exit 1
fi

TMP_TSV="$(mktemp)"
trap 'rm -f "$TMP_TSV"' EXIT

for apk in "$@"; do
    [ -f "$apk" ] || { echo "ERROR: missing APK: $apk" >&2; exit 1; }
    badging="$("$AAPT2" dump badging "$apk")"
    pkg="$(printf '%s\n' "$badging" | sed -n "s/^package: name='\([^']*\)'.*/\1/p" | head -1)"
    vcode="$(printf '%s\n' "$badging" | sed -n "s/^package: .*versionCode='\([^']*\)'.*/\1/p" | head -1)"
    vname="$(printf '%s\n' "$badging" | sed -n "s/^package: .*versionName='\([^']*\)'.*/\1/p" | head -1)"
    case "$pkg" in
        org.froggerpro.*) ;;
        *) echo "ERROR: $apk has non-Kaeru package '$pkg'" >&2; exit 1 ;;
    esac
    case "$pkg" in
        *.standalone) echo "ERROR: $apk is a .standalone package; ROM feed only accepts org.froggerpro.*" >&2; exit 1 ;;
    esac
    if printf '%s\n' "$badging" | grep -q '^application-debuggable'; then
        echo "ERROR: $apk ($pkg) has android:debuggable=true" >&2
        exit 1
    fi
    certs="$("$APKSIGNER" verify --print-certs "$apk")"
    signer="$(printf '%s\n' "$certs" | sed -n 's/^Signer #1 certificate SHA-256 digest: //p' | head -1 | tr 'A-Z' 'a-z')"
    if [ "$signer" != "$RELEASE_CERT_SHA" ] && [ "$signer" != "$PLATFORM_CERT_SHA" ]; then
        echo "ERROR: $apk ($pkg) signer $signer does not match ROM releasekey ($RELEASE_CERT_SHA) or platform ($PLATFORM_CERT_SHA)" >&2
        exit 1
    fi
    sha="$(sha256sum "$apk" | awk '{print $1}')"
    size="$(stat -c %s "$apk")"
    fname="$(basename "$apk")"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$pkg" "$vcode" "$vname" "$signer" "$sha" "$size" "$fname" >> "$TMP_TSV"
done

mkdir -p "$(dirname "$OUT_JSON")"
python3 - "$TMP_TSV" "$OUT_JSON" "$BASE_URL" <<'PY'
import datetime, json, sys
tsv_path, out_path, base_url = sys.argv[1], sys.argv[2], sys.argv[3].rstrip("/")
apps = []
with open(tsv_path, "r", encoding="utf-8") as fh:
    for line in fh:
        pkg, vcode, vname, signer, sha, size, fname = line.rstrip("\n").split("\t")
        apps.append({
            "package": pkg,
            "versionCode": int(vcode),
            "versionName": vname,
            "signerSha256": signer,
            "sha256": sha,
            "sizeBytes": int(size),
            "filename": fname,
            "url": f"{base_url}/{fname}",
        })
doc = {
    "schema": "kaeru-rom-apps-v1",
    "generatedAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "apps": sorted(apps, key=lambda a: a["package"]),
}
with open(out_path, "w", encoding="utf-8") as out:
    json.dump(doc, out, indent=2)
    out.write("\n")
print(f"Wrote {len(apps)} verified Kaeru ROM app entries to {out_path}")
PY
