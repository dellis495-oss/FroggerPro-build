#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Upload a staged Ryū KaeruOS release directory to Cloudflare R2 (`ryukaeruos-ota`)
# using AWS CLI v2 (preinstalled at /usr/bin/aws) with S3 multipart upload.
# Uploads the 4.4 GB ROM zip & verification files FIRST and FroggerPro.json LAST
# so on-device Updater never sees a missing download URL.
#
# Setup once (create an R2 API token with Object Read & Write on `ryukaeruos-ota`):
#   aws configure --profile cf-r2
#     (Access Key ID = R2 Access Key ID, Secret = R2 Secret Access Key, Region = auto)
#
# Usage:
#   ./upload-r2-release.sh /home/reaper/frogger/android/lineage-24.0/frogger-build/releases/RyuKaeruOS-1.0-20261206-FroggerPro

set -euo pipefail

REL_DIR="${1:-}"
if [[ -z "$REL_DIR" || ! -d "$REL_DIR" ]]; then
  echo "Usage: $0 <staged-release-dir>" >&2
  exit 2
fi

ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-2fc505ec562f5ee29f24a9b720476391}"
ENDPOINT="https://${ACCOUNT_ID}.r2.cloudflarestorage.com"
BUCKET="${OTA_R2_BUCKET:-ryukaeruos-ota}"
PROFILE="${AWS_PROFILE:-cf-r2}"

# Cloudflare R2 requires region=auto and disables AWS CLI v2.23+ trailing CRC64 checksums
export AWS_DEFAULT_REGION="auto"
export AWS_REQUEST_CHECKSUM_CALCULATION="when_required"
export AWS_RESPONSE_CHECKSUM_VALIDATION="when_required"

OTA_BASE="https://ota.reapingonline.org/ryukaeruos"
ZIP_NAME=$(python3 - "$REL_DIR" "$OTA_BASE" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys

release = Path(sys.argv[1])
base = sys.argv[2]
with (release / "FroggerPro.json").open() as stream:
    [entry] = json.load(stream)
    [item] = entry["files"]
name = item["filename"]
if not re.fullmatch(r"RyuKaeruOS-[-.\w]+-FroggerPro\.zip", name):
    sys.exit("Invalid OTA filename in FroggerPro.json")
if item["url"] != f"{base}/FroggerPro/{name}":
    sys.exit("OTA feed URL does not match the public upload destination")
archive = release / name
with archive.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
if archive.stat().st_size != item["size"] or digest != item["sha256"]:
    sys.exit("Staged OTA size or SHA-256 does not match FroggerPro.json")
print(name)
PY
)
ZIP_FILE="$REL_DIR/$ZIP_NAME"
KIT_NAME="${ZIP_NAME%.zip}-fastboot-images.zip"   # fastboot images for installs from stock

verify_download() {
  local file="$1" size length status headers
  size=$(stat -c %s "$REL_DIR/$file")
  length=$((size < 1024 ? size : 1024))
  headers=$(curl -fsSI --max-time 30 -r "0-$((length - 1))" "$OTA_BASE/FroggerPro/$file" | tr -d '\r')
  status=$(awk '/^HTTP\// { code = $2 } END { print code }' <<< "$headers")
  if [[ "$status" != 206 ]] ||
    ! grep -Fxiq "content-range: bytes 0-$((length - 1))/$size" <<< "$headers"; then
    echo "Public download failed range or size verification: $file" >&2
    return 1
  fi
}

echo "[1/3] Uploading $ZIP_NAME (multipart) to s3://$BUCKET/ryukaeruos/FroggerPro/$ZIP_NAME ..."
aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
  "$ZIP_FILE" "s3://$BUCKET/ryukaeruos/FroggerPro/$ZIP_NAME" \
  --content-type "application/zip" \
  --cache-control "public, max-age=604800"

if [[ -f "$REL_DIR/$KIT_NAME" ]]; then
  echo "[1/3] Uploading $KIT_NAME ..."
  aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
    "$REL_DIR/$KIT_NAME" "s3://$BUCKET/ryukaeruos/FroggerPro/$KIT_NAME" \
    --content-type "application/zip" \
    --cache-control "public, max-age=604800"
else
  echo "[1/3] No $KIT_NAME in $REL_DIR (older release.sh); skipping fastboot images"
fi

echo "[2/3] Uploading checksums, manifest, and signing key ..."
for f in "${ZIP_NAME}.sha256" "${KIT_NAME}.sha256" SHA256SUMS RELEASE_MANIFEST.txt ryukaeruos-releasekey.x509.pem; do
  [[ -f "$REL_DIR/$f" ]] || continue
  aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
    "$REL_DIR/$f" "s3://$BUCKET/ryukaeruos/FroggerPro/$f" \
    --content-type "text/plain; charset=utf-8" \
    --cache-control "public, max-age=300"
done

echo "[3/3] Verifying public downloads before publishing the OTA feed ..."
verify_download "$ZIP_NAME"
if [[ -f "$REL_DIR/$KIT_NAME" ]]; then
  verify_download "$KIT_NAME"
fi

echo "[+] Publishing OTA feed FroggerPro.json ..."
aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
  "$REL_DIR/FroggerPro.json" "s3://$BUCKET/ryukaeruos/FroggerPro.json" \
  --content-type "application/json; charset=utf-8" \
  --cache-control "public, max-age=60"

echo "[+] Verifying the published OTA feed ..."
curl -fsS --max-time 30 "$OTA_BASE/FroggerPro.json?verify=$(date +%s)" | cmp "$REL_DIR/FroggerPro.json" -

if [[ "${OTA_PRUNE_PREVIOUS:-false}" != true ]]; then
  echo "[+] Release $ZIP_NAME is live. Previous downloads remain available."
  exit 0
fi

echo "[4/4] Pruning superseded ROM zips from s3://$BUCKET/ryukaeruos/FroggerPro/ ..."
for old_key in $(aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 ls "s3://$BUCKET/ryukaeruos/FroggerPro/" | awk '{print $4}'); do
  if [[ "$old_key" == RyuKaeruOS-*-FroggerPro.zip || "$old_key" == RyuKaeruOS-*-FroggerPro.zip.sha256 ||
        "$old_key" == RyuKaeruOS-*-FroggerPro-fastboot-images.zip ||
        "$old_key" == RyuKaeruOS-*-FroggerPro-fastboot-images.zip.sha256 ]]; then
    # Keep this release's zip and fastboot images (and their .sha256). If this release has no
    # fastboot images, leave older ones alone so a From Stock link never 404s.
    if [[ "$old_key" != "$ZIP_NAME" && "$old_key" != "${ZIP_NAME}.sha256" &&
          ( ! -f "$REL_DIR/$KIT_NAME" || ( "$old_key" != "$KIT_NAME" && "$old_key" != "${KIT_NAME}.sha256" ) ) &&
          ( -f "$REL_DIR/$KIT_NAME" || "$old_key" != *-fastboot-images.zip* ) ]]; then
      echo "  deleting old $old_key"
      aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 rm \
        "s3://$BUCKET/ryukaeruos/FroggerPro/$old_key"
    fi
  fi
done
echo "[+] Release $ZIP_NAME is live (old zips pruned)!"
