#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Generate a LineageOS Updater JSON feed for Ryū KaeruOS from a built ROM zip.
#
# Usage:
#   frogger-build/generate-ota-feed.sh <https-base-url> [path/to/RyuKaeruOS-*.zip]
#
# Example (GitHub Releases):
#   frogger-build/generate-ota-feed.sh https://github.com/<user>/RyuKaeruOS/releases/download/v0.1
#
# Host the output JSON (frogger-build/ota/FroggerPro.json) over HTTPS and set its URL in:
#   device/nothing/FroggerPro/overlay/FroggerUpdaterOverlay/res/values/strings.xml
set -euo pipefail

ROOT="/mnt/frogger/FroggerPro"
OUT_DIR="$ROOT/frogger-build/ota"
BASE_URL="${1:-}"
ZIP="${2:-}"

[ -n "$BASE_URL" ] || { sed -n '2,12p' "$0"; exit 2; }
BASE_URL="${BASE_URL%/}"

if [ -z "$ZIP" ]; then
    ZIP=$(ls -t "$ROOT/out/target/product/FroggerPro"/RyuKaeruOS-*.zip 2>/dev/null | head -n 1 || true)
fi
[ -f "$ZIP" ] || { echo "ERROR: no RyuKaeruOS-*.zip found (pass path as arg 2)" >&2; exit 1; }

mkdir -p "$OUT_DIR"
python3 - "$ZIP" "$BASE_URL" "$OUT_DIR/FroggerPro.json" <<'PY'
import hashlib, json, os, re, sys, zipfile

zip_path, base_url, out_json = sys.argv[1:4]
fname = os.path.basename(zip_path)
size = os.path.getsize(zip_path)
sha256 = hashlib.sha256(open(zip_path, "rb").read()).hexdigest()

datetime_val = int(os.path.getmtime(zip_path))
version = "24.0"
romtype = os.environ.get("KAERU_ROMTYPE", "").strip()
with zipfile.ZipFile(zip_path) as z:
    if "META-INF/com/android/metadata" in z.namelist():
        meta = z.read("META-INF/com/android/metadata").decode("utf-8", "replace")
        m = re.search(r"post-timestamp=(\d+)", meta)
        if m:
            datetime_val = int(m.group(1))
        if not romtype:
            m_rt = re.search(r"ro\.lineage\.releasetype=(\S+)", meta)
            if m_rt:
                romtype = m_rt.group(1)
if not romtype:
    romtype = "UNOFFICIAL"

m_ver = re.search(r"RyuKaeruOS-([0-9.]+)-", fname)
if m_ver:
    version = m_ver.group(1)

feed = {
    "response": [
        {
            "datetime": datetime_val,
            "filename": fname,
            "id": sha256,
            "romtype": romtype,
            "size": size,
            "url": f"{base_url}/{fname}",
            "version": version,
        }
    ]
}
with open(out_json, "w") as f:
    json.dump(feed, f, indent=2)
    f.write("\n")

print(f"Wrote {out_json}:")
print(json.dumps(feed, indent=2))
PY
