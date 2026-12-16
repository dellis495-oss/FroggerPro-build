#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Publish standalone Kaeru Suite APKs + SHA256SUMS + latest.json (and optional signed F-Droid
# index) to Cloudflare R2 `ryukaeruos-fdroid` (https://fdroid.reapingonline.org/repo/) and
# `ryukaeruos-ota` (https://ota.reapingonline.org/ryukaeruos/apps/) via AWS CLI v2.
# The OTA mirror's feed links directly to apps on the OTA download hostname.
#
# Usage:
#   ./publish-fdroid-r2.sh [/path/to/out-standalone] [--version 1.0]

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_DIR="${1:-${STANDALONE_OUT_DIR:-$ROOT/out-standalone}}"
ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-2fc505ec562f5ee29f24a9b720476391}"
ENDPOINT="https://${ACCOUNT_ID}.r2.cloudflarestorage.com"
PROFILE="${AWS_PROFILE:-cf-r2}"
FDROID_BUCKET="${FDROID_R2_BUCKET:-ryukaeruos-fdroid}"
OTA_BUCKET="${OTA_R2_BUCKET:-ryukaeruos-ota}"
OTA_APP_URL="https://ota.reapingonline.org/ryukaeruos/apps"

export AWS_DEFAULT_REGION="auto"
export AWS_REQUEST_CHECKSUM_CALCULATION="when_required"
export AWS_RESPONSE_CHECKSUM_VALIDATION="when_required"

if [[ ! -d "$SRC_DIR" ]]; then
  echo "error: directory not found: $SRC_DIR" >&2
  exit 1
fi

mirror_dir=$(mktemp -d)
trap 'rm -rf -- "$mirror_dir"' EXIT
# Publish ONLY the APKs this build's latest.json lists (never stale/old files left in SRC_DIR),
# and refuse if any listed APK is missing or does not match its recorded SHA-256/size.
[[ -f "$SRC_DIR/latest.json" ]] || { echo "error: $SRC_DIR/latest.json missing" >&2; exit 1; }
mapfile -t NEW_APKS < <(jq -r '.apps[].filename' "$SRC_DIR/latest.json")
[[ ${#NEW_APKS[@]} -gt 0 ]] || { echo "error: latest.json lists no apps" >&2; exit 1; }
for base in "${NEW_APKS[@]}"; do
  [[ "$base" =~ ^[A-Za-z0-9]+-v[0-9.]+-arm64\.apk$ ]] || { echo "error: bad filename $base" >&2; exit 1; }
  want=$(jq -r --arg f "$base" '.apps[] | select(.filename==$f) | "\(.sha256) \(.size)"' "$SRC_DIR/latest.json")
  have="$(sha256sum "$SRC_DIR/$base" | cut -d' ' -f1) $(stat -c %s "$SRC_DIR/$base")"
  [[ "$want" == "$have" ]] || { echo "error: $base does not match latest.json" >&2; exit 1; }
done
jq -e 'all(.apps[]; .otaUrl | type == "string")' "$SRC_DIR/latest.json" >/dev/null ||
  { echo "error: latest.json app missing otaUrl" >&2; exit 1; }
jq --arg url "$OTA_APP_URL" '.url = $url | .apps |= map(.url = .otaUrl)' \
  "$SRC_DIR/latest.json" > "$mirror_dir/latest.json"

echo "[1/3] Uploading standalone APKs to s3://$FDROID_BUCKET/repo/ and s3://$OTA_BUCKET/ryukaeruos/apps/ ..."
for base in "${NEW_APKS[@]}"; do
  apk="$SRC_DIR/$base"
  aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
    "$apk" "s3://$FDROID_BUCKET/repo/$base" \
    --content-type "application/vnd.android.package-archive" \
    --content-disposition "attachment; filename=\"$base\"" \
    --cache-control "public, max-age=604800"
  aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
    "$apk" "s3://$OTA_BUCKET/ryukaeruos/apps/$base" \
    --content-type "application/vnd.android.package-archive" \
    --content-disposition "attachment; filename=\"$base\"" \
    --cache-control "public, max-age=604800"
  if [[ -f "${apk}.sha256" ]]; then
    aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
      "${apk}.sha256" "s3://$OTA_BUCKET/ryukaeruos/apps/${base}.sha256" \
      --content-type "text/plain; charset=utf-8" \
      --cache-control "public, max-age=604800"
  fi
done

echo "[2/3] Publishing SHA256SUMS and latest.json LAST ..."
for meta in SHA256SUMS latest.json; do
  [[ -f "$SRC_DIR/$meta" ]] || continue
  ct="text/plain; charset=utf-8"
  [[ "$meta" == *.json ]] && ct="application/json; charset=utf-8"
  aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
    "$SRC_DIR/$meta" "s3://$FDROID_BUCKET/repo/$meta" \
    --content-type "$ct" \
    --cache-control "public, max-age=300"
  mirror_file="$SRC_DIR/$meta"
  [[ "$meta" == latest.json ]] && mirror_file="$mirror_dir/latest.json"
  aws --profile "$PROFILE" --region auto --endpoint-url "$ENDPOINT" s3 cp \
    "$mirror_file" "s3://$OTA_BUCKET/ryukaeruos/apps/$meta" \
    --content-type "$ct" \
    --cache-control "public, max-age=60"
done

echo "[3/3] Verifying live HTTPS ..."
if [[ -f "$mirror_dir/latest.json" ]]; then
  curl -fsS "$OTA_APP_URL/latest.json?published=$(date +%s)" | cmp "$mirror_dir/latest.json" -
fi
echo "[+] Standalone suite published to https://fdroid.reapingonline.org/repo/ and https://ota.reapingonline.org/ryukaeruos/apps/"
