# Ryū KaeruOS OTA Server & Public Release Guide (`ota.reapingonline.org`)

Copyright (C) 2026 ReapinOnline <reaper@reapingonline.org> (https://reapingonline.org)

## URL Layout Expected by the ROM

`FroggerUpdaterOverlay` points the on-device Updater app to:

```text
https://ota.reapingonline.org/ryukaeruos/{device}.json
```

For `FroggerPro`, host the files staged by `frogger-build/release.sh` at:

```text
https://ota.reapingonline.org/ryukaeruos/FroggerPro.json
https://ota.reapingonline.org/ryukaeruos/FroggerPro/RyuKaeruOS-<ver>-<date>-FroggerPro.zip
https://ota.reapingonline.org/ryukaeruos/FroggerPro/SHA256SUMS
https://ota.reapingonline.org/ryukaeruos/FroggerPro/ryukaeruos-releasekey.x509.pem
```

> **Important:** LineageOS 24 Updater disables HTTP redirects (`followRedirects=false`) and
> requires `https://` with HTTP `Range` support for A/B streaming updates. Do **not** point
> `FroggerPro.json` at `github.com/.../releases/download/...` (which returns HTTP 302).

## Hosting Options

### Option A — Cloudflare R2 (Zero-egress static bucket, recommended)
1. Create an R2 bucket (e.g. `ryukaeruos-ota`) and attach custom domain `ota.reapingonline.org`
   in your `reapingonline.org` Cloudflare DNS zone.
2. Upload each release from `frogger-build/releases/<tag>/`. Normally `frogger-build/build-and-publish.sh`
   does this through `upload-r2-release.sh`, with the feed switched last. By hand:
   ```bash
   REL=frogger-build/releases/RyuKaeruOS-<ver>-<date>-FroggerPro
   rclone copy "$REL/RyuKaeruOS-<ver>-<date>-FroggerPro.zip" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/
   rclone copy "$REL/SHA256SUMS" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/
   rclone copy "$REL/ryukaeruos-releasekey.x509.pem" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/
   rclone copy "$REL/FroggerPro.json" r2:ryukaeruos-ota/ryukaeruos/
   ```
   *(Upload the `.zip` **before** `FroggerPro.json` so Updater never sees a missing file.)*

### Option B — Self-Hosted VPS (Caddy or nginx)
1. Point an `A`/`AAAA` DNS record for `ota.reapingonline.org` to your VPS.
2. Copy `Caddyfile` (automatic Let's Encrypt TLS) or `nginx-ota.conf` to your server.
3. Sync the release directory to `/srv/ota/ryukaeruos/`:
   ```bash
   REL=frogger-build/releases/RyuKaeruOS-<ver>-<date>-FroggerPro
   rsync -avP "$REL/RyuKaeruOS-<ver>-<date>-FroggerPro.zip" \
              "$REL/SHA256SUMS" "$REL/ryukaeruos-releasekey.x509.pem" \
              user@ota.reapingonline.org:/srv/ota/ryukaeruos/FroggerPro/
   rsync -avP "$REL/FroggerPro.json" user@ota.reapingonline.org:/srv/ota/ryukaeruos/
   ```

## Pre-Publication Checklist (GPL & Signing Compliance)

1. Verify checksums locally:
   ```bash
   cd frogger-build/releases/RyuKaeruOS-<ver>-<date>-FroggerPro && sha256sum -c SHA256SUMS
   ```
2. Optional GPG signing (on your host outside sandbox):
   ```bash
   gpg --armor --detach-sign frogger-build/releases/RyuKaeruOS-<ver>-<date>-FroggerPro/SHA256SUMS
   gpg --armor --detach-sign frogger-build/releases/RyuKaeruOS-<ver>-<date>-FroggerPro/FroggerPro.json
   ```
3. Tag & publish GPLv2/GPLv3 source repos on GitHub (`dellis495-oss`) matching the commits in
   `RELEASE_MANIFEST.txt`:
   - **Public (required by GPLv2/GPLv3):** `android_kernel_msm-6.6_nothing_sm7750`,
     `KernelSU-Next`, `rtl8812au`, `FroggerPro`, `FroggerPro-build`
   - **Keep Private:** `FroggerPro-prebuilts` (Nothing/QTI proprietary vendor blobs) and
     `vendor/lineage-priv/keys/` (never commit to Git; backed up offline).
