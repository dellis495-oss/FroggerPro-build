# Deploying `reapingonline.org` & `ota.reapingonline.org` on Cloudflare

Copyright (C) 2026 ReapinOnline <reaper@reapingonline.org> (https://reapingonline.org)

This directory (`frogger-build/site/`) is a zero-dependency static site (its only scripts are `assets/site.js` and `assets/ota-check.js`) designed for
**Cloudflare Pages** (`reapingonline.org`) paired with **Cloudflare R2** (`ota.reapingonline.org`)
for $0-egress ROM downloads and direct HTTPS OTA updates.

---

## 1. Cloudflare Pages — `https://reapingonline.org`

### Option A: Deploy directly from this folder via Wrangler CLI (fastest)
```bash
npx wrangler login
npx wrangler pages project create reapingonline --production-branch main
npx wrangler pages deploy frogger-build/site --project-name reapingonline --branch main   # from the checkout root
```
`frogger-build/build-and-publish.sh` runs this deploy as its last step.

### Option B: Connect via GitHub (`dellis495-oss/FroggerPro-build`)
1. In **Cloudflare Dashboard → Workers & Pages → Create → Pages → Connect to Git**.
2. Select `dellis495-oss/FroggerPro-build` (branch `main`).
3. Build settings:
   - **Framework preset:** None
   - **Build command:** *(leave empty)*
   - **Build output directory:** `site`
4. Under **Custom domains**, add **`reapingonline.org`** (and optionally `www.reapingonline.org`).
   Cloudflare automatically creates the proxied CNAME/ALIAS record and issues TLS certificates.

Cloudflare Pages automatically picks up `_headers` (strict CSP, HSTS, `X-Frame-Options: DENY`)
and `_redirects` (`/legal`, `/downloads`, `/ryukaeruos/*`).

---

## 2. Cloudflare R2 — `https://ota.reapingonline.org` ($0 Egress for 4.6 GB Zips)

1. In **Cloudflare Dashboard → R2 Object Storage → Create bucket**:
   - Name: **`ryukaeruos-ota`**
   - Location: Automatic
2. Open the bucket → **Settings → Public Access → Custom Domains → Connect Domain**:
   - Domain: **`ota.reapingonline.org`**
   - Cloudflare automatically creates the DNS record and serves HTTPS directly with **HTTP Range**
     support and **zero 302 redirects** (required by LineageOS 24 Updater).
3. Create an R2 API Token (**R2 → Manage R2 API Tokens → Object Read & Write** scoped to `ryukaeruos-ota`).
4. Configure `rclone` once (`rclone config` → new remote `r2`, type `s3`, provider `Cloudflare`,
   endpoint `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`). Releases normally go up through
   `build-and-publish.sh` and `upload-r2-release.sh`. By hand:
   ```bash
   REL=frogger-build/releases/RyuKaeruOS-<ver>-<YYYYMMDD>-FroggerPro

   # Upload the ROM zip & verification files FIRST (before the JSON feed)
   rclone copy -P "$REL/RyuKaeruOS-<ver>-<YYYYMMDD>-FroggerPro.zip" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/
   rclone copy -P "$REL/SHA256SUMS" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/
   rclone copy -P "$REL/ryukaeruos-releasekey.x509.pem" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/
   rclone copy -P "$REL/RELEASE_MANIFEST.txt" r2:ryukaeruos-ota/ryukaeruos/FroggerPro/

   # Upload FroggerPro.json LAST so Updater never sees a missing download URL
   rclone copy -P "$REL/FroggerPro.json" r2:ryukaeruos-ota/ryukaeruos/
   ```
5. Verify live HTTPS + Range support (must return `200 OK` / `206 Partial Content` with NO `301`/`302`):
   ```bash
   curl -fsSI https://ota.reapingonline.org/ryukaeruos/FroggerPro.json
   curl -fsSI -r 0-1023 https://ota.reapingonline.org/ryukaeruos/FroggerPro/RyuKaeruOS-<ver>-<YYYYMMDD>-FroggerPro.zip
   ```
