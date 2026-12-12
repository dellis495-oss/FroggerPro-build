# RyuKaeruOS — Cloudflare Hardening Runbook

Living checklist for the Cloudflare surface that serves RyuKaeruOS: the Pages site
`reapingonline.org`, the R2-backed `ota.reapingonline.org` (bucket `ryukaeruos-ota`) and
`fdroid.reapingonline.org` (bucket `ryukaeruos-fdroid`), and `intake.reapingonline.org`.
Re-check on every release and whenever the Cloudflare config changes.

## ✅ Verified in-repo (audit 2026-12-11)

- **No secrets in the tree.** R2 creds come from a gitignored AWS profile (`cf-r2`) / env
  (`host.local.conf`), never hardcoded. The Cloudflare account ID in the upload scripts is an
  identifier, not a secret.
- **Pages security headers** (`site/_headers`, served on `reapingonline.org`): HSTS
  `max-age=63072000; includeSubDomains; preload`, strict CSP (`default-src 'none'`,
  `base-uri/form-action/frame-ancestors 'none'`, `upgrade-insecure-requests`), `nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, COOP/CORP `same-origin`, locked
  `Permissions-Policy`. `.apk` served `application/vnd.android.package-archive` + attachment.
  **2026-12-11:** CSP gained `script-src 'self'` + `connect-src 'self'` (deliberate, minimal) for
  the downloads-page "Check for Updates" widget (`assets/ota-check.js` fetching the same-origin
  `/updates.json` mirror of the OTA feed). No third-party script/connect origins; everything else
  stays `'none'`. This is intended, not a regression.
- **CSP matches the site**: `index.html`, `legal.html` have zero inline scripts/styles and no
  `<form>`; `downloads.html` loads one same-origin external script (`/assets/ota-check.js`, no
  inline handlers), which `script-src 'self'` permits — so the CSP does not silently break anything.
- **Disclosure**: `.well-known/security.txt` present (Contact, Canonical, Policy, Expires
  2027-12-01). ⏰ Renew before expiry (RFC 9116 < 1 year).
- **Release integrity**: `upload-r2-release.sh` verifies the ROM zip SHA-256 + size against
  `FroggerPro.json`, validates the filename regex and public URL, uploads the JSON feed **last**
  (no dangling URL), and range-GET verifies each file post-upload. APKs are signer-cert pinned
  (`privacy-app-pins.tsv`) and the OTA is release-key signed.

## ✅ Account-level — verified/applied live via the Cloudflare connector (audit 2026-12-11)

Account: `dellis217@gmail.com`. Zone `reapingonline.org` (id `c177c2e0…`), Free plan.

- **DNSSEC**: active ✓
- **TLS**: SSL mode **strict** (full strict), min TLS **1.2**, TLS 1.3 on ✓
- **Always Use HTTPS**: was **off** → **turned ON this session** ✓ (edge 301 http→https)
- **Edge HSTS**: enabled, **bumped 1y → 2y** this session; includeSubDomains + preload + nosniff ✓.
  Because `ota.`/`fdroid.`/`beta-ota.` are **proxied**, this Edge HSTS+nosniff also covers the R2
  custom domains — so account-item "R2 response headers" is largely satisfied (HSTS+nosniff). A
  Transform Rule could still add `Content-Disposition: attachment` on the R2 `*.apk`/`*.zip` if
  wanted (nice-to-have, not critical).
- **R2 exposure**: both buckets' **managed `r2.dev` public access is DISABLED** ✓ — reachable only
  via the proxied custom domains (behind Edge protections). Custom-domain SSL active, minTLS 1.2.
  Lifecycle has only the default 7-day multipart-abort rule. No public write/list observed.
- **Bot Fight Mode**: **enabled** ✓ (`fight_mode: true`), crawler protection on, JS detections on,
  AI training disallowed, robots.txt managed — applies zone-wide, `intake.` included.
- **WAF**: **Cloudflare Managed Free Ruleset deployed** ✓, plus a custom firewall ruleset present.

### Applied with owner approval (2026-12-11)

- **CAA records**: **added** ✓ — `issue` + `issuewild` for `letsencrypt.org`,
  `pki.goog; cansignhttpexchanges=yes`, `ssl.com`, `sectigo.com`, plus
  `iodef mailto:security@reapingonline.org` (9 records, live & verified). Covers all Cloudflare
  partner CAs so renewal is unaffected.
- **Rate-limit rule on `intake.reapingonline.org`**: **added** ✓ — http_ratelimit entrypoint,
  >20 req / 10s per `ip.src`+`cf.colo.id` → **block** for 10s (Free plan: `block` only; one rule).

### Still pending (dashboard-only)

- **R2 API token least-privilege / rotation**: confirm the `cf-r2` token is *Object R&W* scoped to
  only the two buckets, with an expiry; rotate and record the date. (`GET /user/tokens` returns 403
  for this OAuth connection — **dashboard-only check**.)
- **HSTS preload**: **verified 2026-12-11 — status `unknown` (NOT on the preload list).** The edge
  header advertises `preload` but the domain was never submitted. Submitting at hstspreload.org is a
  deliberate, hard-to-reverse commitment (removal takes months) — Dave's call, not automated here.
- **security.txt**: renew before `Expires: 2027-12-01`.

## Next review

Re-run this audit each release (`release.sh`) and after any DNS/Pages/R2 change. The Cloudflare
connector is authorized in-session, so Claude can re-verify these live.

---
*Built in memory of Rip.*
