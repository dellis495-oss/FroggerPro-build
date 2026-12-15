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
    ZIP=$(bash "$ROOT/frogger-build/select-built-ota.sh" "$ROOT/out/target/product/FroggerPro")
fi
[ -f "$ZIP" ] || { echo "ERROR: no RyuKaeruOS-*.zip found (pass path as arg 2)" >&2; exit 1; }

mkdir -p "$OUT_DIR"
python3 -I - "$ZIP" "$BASE_URL" "$OUT_DIR/FroggerPro.json" <<'PY'
import hashlib, json, os, re, stat, sys, tempfile, zipfile
from urllib.parse import quote, urlsplit

zip_path, base_url, out_json = sys.argv[1:4]
fname = os.path.basename(zip_path)
base = urlsplit(base_url)
if not base.hostname or base.username or base.password or base.query or base.fragment:
    sys.exit("Base URL must be an HTTPS directory URL without credentials, query, or fragment")

with open(zip_path, "rb") as f:
    before = os.fstat(f.fileno())
    size = before.st_size
    try:
        with zipfile.ZipFile(f) as z:
            meta = z.read("META-INF/com/android/metadata").decode("utf-8")
            for entry in ("payload.bin", "payload_properties.txt"):
                if z.getinfo(entry).file_size <= 0:
                    sys.exit(f"OTA has an empty {entry}")
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError) as exc:
        sys.exit(f"Cannot read OTA metadata or payload: {exc}")

    kv = dict(
        (key.strip(), value.strip())
        for key, value in (line.split("=", 1) for line in meta.splitlines()
                           if "=" in line and not line.lstrip().startswith("#"))
    )
    devices = kv.get("pre-device", "").lower().split(",")
    if kv.get("ota-type") != "AB" or "froggerpro" not in devices:
        sys.exit("Expected a FroggerPro A/B OTA")
    timestamp = kv.get("post-timestamp", "")
    if not timestamp.isascii() or not timestamp.isdigit() or int(timestamp) <= 0:
        sys.exit("OTA metadata is missing a valid post-timestamp")
    datetime_val = int(timestamp)

    tokens = [token.strip() for token in kv.get("ota-property-files", "").split(",") if token.strip()]
    names = set()
    for token in tokens:
        match = re.fullmatch(r"([^:]+):([0-9]+):([0-9]+)", token)
        if not match:
            sys.exit(f"Malformed OTA file range: {token}")
        name, offset, length = match[1], int(match[2]), int(match[3])
        if name in names or length <= 0 or offset + length > size:
            sys.exit(f"Invalid or duplicate OTA file range: {token}")
        names.add(name)

    f.seek(0)
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        h.update(chunk)
    sha256 = h.hexdigest()
    after = os.fstat(f.fileno())
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        sys.exit("OTA changed while generating the feed")

version = "24.0"
romtype = os.environ.get("KAERU_ROMTYPE", "").strip() or kv.get("ro.lineage.releasetype")
sdk = kv.get("post-sdk-level", "")
os_sdk_level = int(sdk) if sdk.isascii() and sdk.isdigit() else None
os_patch_level = kv.get("post-security-patch-level")
ota_property_files = ",".join(tokens) or None

if not romtype:
    romtype = "UNOFFICIAL"

m_ver = re.search(r"RyuKaeruOS-([0-9.]+)-", fname)
if m_ver:
    version = m_ver.group(1)

file_entry = {
    "filename": fname,
    "sha256": sha256,
    "size": size,
    "url": f"{base_url}/{quote(fname)}",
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

mode = stat.S_IMODE(os.stat(out_json).st_mode) if os.path.exists(out_json) else 0o644
with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(out_json), delete=False) as f:
    temp_path = f.name
    try:
        os.fchmod(f.fileno(), mode)
        json.dump(feed, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
        f.close()
        os.replace(temp_path, out_json)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)

print(f"Wrote {out_json}:")
print(json.dumps(feed, indent=2))
PY
