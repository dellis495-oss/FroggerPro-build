#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Generate a LineageOS 24 Updater JSON feed (List<NetworkUpdate>) for Ryū KaeruOS from a built ROM zip.
#
# Usage:
#   frogger-build/generate-ota-feed.sh <https-base-url> [path/to/RyuKaeruOS-*.zip]
#
# Example (direct HTTPS host — no HTTP redirects, since LOS 24 Updater disables redirects):
#   frogger-build/generate-ota-feed.sh https://ota.reapingonline.org/ryukaeruos/FroggerPro
#
# Host the output JSON (frogger-build/ota/FroggerPro.json) at:
#   https://ota.reapingonline.org/ryukaeruos/FroggerPro.json
# matching device/nothing/FroggerPro/overlay/FroggerUpdaterOverlay/res/values/strings.xml.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="$ROOT/frogger-build/ota"
BASE_URL="${1:-}"
ZIP="${2:-}"

[ -n "$BASE_URL" ] || { sed -n '2,12p' "$0"; exit 2; }
BASE_URL="${BASE_URL%/}"

case "$BASE_URL" in
    https://*) ;;
    *)
        echo "ERROR: BASE_URL must use https:// (LineageOS 24 Updater rejects non-HTTPS URLs): $BASE_URL" >&2
        exit 2
        ;;
esac

if [[ "$BASE_URL" =~ ^https://(www\.)?github\.com/.*/releases/download(/|$) ]]; then
    echo "WARNING: GitHub Releases download URLs return HTTP 302 redirects, which LineageOS 24 Updater disables (followRedirects=false). Host the OTA zip on a direct HTTPS endpoint without redirects." >&2
fi

if [ -z "$ZIP" ]; then
    ZIP=$(ls "$ROOT/out/target/product/FroggerPro"/RyuKaeruOS-*-FroggerPro.zip 2>/dev/null | sort -V | tail -n 1 || true)
fi
[ -f "$ZIP" ] || { echo "ERROR: no RyuKaeruOS-*.zip found (pass path as arg 2)" >&2; exit 1; }

mkdir -p "$OUT_DIR"
python3 -I - "$ZIP" "$BASE_URL" "$OUT_DIR/FroggerPro.json" <<'PY'
import hashlib, json, os, re, sys, zipfile

zip_path, base_url, out_json = sys.argv[1:4]
fname = os.path.basename(zip_path)
size = os.path.getsize(zip_path)
with open(zip_path, "rb") as f:
    if hasattr(hashlib, "file_digest"):
        sha256 = hashlib.file_digest(f, "sha256").hexdigest()
    else:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        sha256 = h.hexdigest()

datetime_val = int(os.path.getmtime(zip_path))
version = "24.0"
romtype = os.environ.get("KAERU_ROMTYPE", "").strip()
os_sdk_level = None
os_patch_level = None
ota_property_files = None

with zipfile.ZipFile(zip_path) as z:
    if "META-INF/com/android/metadata" in z.namelist():
        meta = z.read("META-INF/com/android/metadata").decode("utf-8", "replace")
        kv = {}
        for line in meta.splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()
        if "post-timestamp" in kv and kv["post-timestamp"].isdigit():
            datetime_val = int(kv["post-timestamp"])
        if not romtype and kv.get("ro.lineage.releasetype"):
            romtype = kv["ro.lineage.releasetype"]
        if "post-sdk-level" in kv and kv["post-sdk-level"].isdigit():
            os_sdk_level = int(kv["post-sdk-level"])
        if kv.get("post-security-patch-level"):
            os_patch_level = kv["post-security-patch-level"]
        if kv.get("ota-property-files"):
            # Normalize out any trailing/empty comma tokens so NetworkUpdate.parsePackageFileRanges() never fails.
            tokens = [t.strip() for t in kv["ota-property-files"].split(",") if t.strip()]
            if tokens:
                ota_property_files = ",".join(tokens)

if not romtype:
    romtype = "UNOFFICIAL"

m_ver = re.search(r"RyuKaeruOS-([0-9.]+)-", fname)
if m_ver:
    version = m_ver.group(1)

file_entry = {
    "filename": fname,
    "sha256": sha256,
    "size": size,
    "url": f"{base_url}/{fname}",
}
if os_sdk_level is not None:
    file_entry["os_sdk_level"] = os_sdk_level
if os_patch_level is not None:
    file_entry["os_patch_level"] = os_patch_level
if ota_property_files is not None:
    file_entry["ota_property_files"] = ota_property_files

# LineageOS 24 Updater expects a top-level JSON array: List<NetworkUpdate>
feed = [
    {
        "datetime": datetime_val,
        "type": romtype,
        "version": version,
        "files": [file_entry],
    }
]

with open(out_json, "w") as f:
    json.dump(feed, f, indent=2)
    f.write("\n")

print(f"Wrote {out_json}:")
print(json.dumps(feed, indent=2))
PY
