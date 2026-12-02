# Handoff — RyuHeart tooling bugs (for Antigravity)

**Written:** 2026-11-30. By Claude Code. Two confirmed bugs, root-caused from source. Phone was
not connected (adb: no devices), so nothing below was tested on-device — verify against a live
chroot before closing out.

App source: `device/nothing/FroggerPro/apps/RyuHeart/` (Jetpack Compose, Kotlin). Built with Soong
(`m RyuHeart` / `m RyuHeartStandalone`). The app is a chroot tool launcher for authorized security
testing on the user's own device; four chroots exist: BlackArch (pacman), Kali (apt), Alpine (apk),
Parrot (apt).

---

## Bug 1 — Parrot shows no tool categories (only a handful of tools)

**Symptom:** On the **Tools** tab with **Parrot** selected, almost nothing appears and there are no
category group headers. "Choose category…" (whole-category install) is also empty. BlackArch and
Kali are fine.

**Root cause:** Parrot has no distinct index path. The chroot type only distinguishes pacman and
apk; everything else falls through to the **Kali** branch.

- `src/org/froggerpro/ryuheart/Chroots.kt`
  - `Chroot` enum: `usesPacman = (this == BLACKARCH)`, `usesApk = (this == ALPINE)`. `PARROT` has
    neither flag.
  - `indexTools()` picks the index script `when { usesPacman -> BLACKARCH_INDEX; usesApk ->
    ALPINE_INDEX; else -> KALI_INDEX }`. **Parrot → KALI_INDEX.**
  - `KALI_INDEX` derives categories (`G` records) by walking `apt-cache pkgnames kali-tools-` and
    reading each `kali-tools-*` metapackage's deps. **Parrot has no `kali-tools-*` packages**, so
    zero `G` records are emitted.
  - The uncategorized-fallback loop (`for (pkg in desc.keys) { ... }`) only assigns a package to
    the `STANDARD` category if it is in the hardcoded `STANDARD_TOOLS` set or in `explicit`.
    **`explicit` is always empty on apt chroots** — `KALI_INDEX` never emits any `E` records (only
    `G`/`D`/`B`). So on Parrot the *only* tools that survive into `cats` are the ~90 names in
    `STANDARD_TOOLS`. Everything else (has a description + a binary, but no group) is dropped.
  - `installableCategories()` has the same fork: `else -> "apt-cache pkgnames kali-tools- | sort"`
    → empty on Parrot.

**Fix (parameterize the apt metapackage prefix per chroot):** Parrot's tool metapackages are
`parrot-tools-<category>` (not `kali-tools-*`). Observed category names from the Parrot `lory`
mirror pool: `automotive, cloud, forensics, full, infogathering, maintain, password, postexploit,
pwn, reporting, reversing, sniff, vuln, web, wireless`. **Verify the exact names on the live
chroot** before hardcoding — mount Parrot and run `apt-cache pkgnames parrot-tools-` (and
`apt-cache search parrot-tools`); older Parrot used a `parrot-meta-*` scheme.

Suggested approach:
1. Give `Chroot` an apt metapackage prefix, e.g. `val toolMetaPrefix: String?` = `"kali-tools-"`
   for KALI, `"parrot-tools-"` for PARROT, `null` otherwise.
2. Split `KALI_INDEX` into a function that takes the prefix, so the `for m in $(apt-cache pkgnames
   <prefix>)` loop and the `c=${m#<prefix>}` strip both use it. Parrot then gets real `G` records.
3. In `installableCategories()`, use the prefix for the apt case instead of the literal
   `kali-tools-`.
4. Independently of Parrot: consider emitting `E` (explicit-install) records in the apt index too
   (`apt-mark showmanual`) so the uncategorized-tool fallback works on apt chroots the way it does
   on pacman/apk. Low risk, improves Kali coverage as well.

Files: `Chroots.kt` (`Chroot` enum, `KALI_INDEX`, `indexTools`, `installableCategories`). No UI
change needed — `ToolsScreen` in `Screens.kt` groups by `tool.categories` and will render Parrot
categories automatically once the index produces them. After a code change the on-device cache
(`filesData/tools-v2-parrot.tsv`) must be rebuilt via the **Re-index** button (or bump the cache
version `tools-v2-` → `tools-v3-` in `AppModel.cacheFile()` to force it).

---

## Bug 2 — Red Team role has limited tooling

**Symptom:** In the **Quick** tab → **Red Teamer** role → open a target, each step (Recon / Scan /
Web / Access / Crack / Discover) offers only one to three tools.

**Root cause:** This is by design, not a lookup failure — the per-step tool lists are a small
curated map.

- `src/org/froggerpro/ryuheart/red/RedSteps.kt`
  - `tools(type, step)` returns a hand-picked `listOfNotNull(...)` per `(TargetType, Step)` pair.
    Most pairs list 1–3 tools, e.g. `IP + RECON` → just `whois`; `DOMAIN + RECON` → 4 tools.
  - Tools are pulled from the `Role` enum lists by **exact title match** via
    `role(Role.X, "Exact Title")`; a title typo would silently drop a tool (`listOfNotNull`). I
    checked every referenced title against `Roles.kt` — they all currently match, so nothing is
    being dropped. The sparseness is simply that the map is small.
  - `TargetScreen` in `red/RedBoard.kt` (~line 259) renders exactly what `RedSteps.tools()`
    returns, one `RoleToolCard` each.

**Fix (expand the curated map):** Add more tools per `(type, step)` in `RedSteps.tools()`. Sources
to pull from, all already defined:
- `Roles.kt` role tool lists — especially `Role.NETWORK`, `Role.WEB`, `Role.OSINT`,
  `Role.BUGBOUNTY`, `Role.CLOUD_API` — referenced by exact title with `role(Role.X, "…")`.
- `RedSteps.EXTRA` — tools reshaped to use only the vars RedCommand exports (TARGET, URL, DOMAIN,
  WORKSPACE). **Important constraint:** a Red step must not reference a role tool whose command
  reads an unset required var (e.g. `${HASHFILE:?}` / `${WORDLIST:?}` / `${APK:?}`), or the step
  aborts. That is exactly why the CRACK/WEB-wordlist entries live in `EXTRA` with sane defaults
  (`/usr/share/wordlists/rockyou.txt`, `$WORKSPACE/hashes.txt`). Any newly added tool must either
  only use the four exported vars or be added to `EXTRA` with defaults.

Reasonable additions to consider (verify each tool's command uses only exported vars or add an
`EXTRA` wrapper):
- `URL + WEB`: `Role.CLOUD_API` "Nuclei API templates", "API headers & CORS"; `Role.OSINT` "Web
  fingerprint".
- `IP/CIDR + SCAN`: add a UDP/top-ports variant and a service-enum tool as `EXTRA` entries.
- `DOMAIN + RECON`: `Role.OSINT` "theHarvester", "Amass (passive)", "Cert transparency (crt.sh)".
- `URL + ACCESS`: keep Burp/ZAP (GUI) but add a non-GUI content/param discovery as `EXTRA`.

Keep each step focused — the engagement model (`red/`) parses nmap XML and auto-suggests follow-up
targets, so Scan is intentionally lean. Decide with the user how much to broaden before editing.

Files: `red/RedSteps.kt` (map + `EXTRA`). `RedCommand.build()` in `red/RedCommand.kt` wraps each
tool with the export + `tee` to the engagement workspace; new tools flow through it unchanged.

---

## Build / verify

```bash
cd /mnt/frogger/FroggerPro && unset -f grep && source build/envsetup.sh && croot && m RyuHeart
```

(Add `RyuHeartStandalone` if the standalone variant is touched.) The repo note warns that Claude
Code's `!` shell wraps `grep` with ugrep — the `unset -f grep` prefix matters. On-device, push the
updated APK or reflash; then **Re-index** the Parrot chroot and open Tools to confirm category
headers appear, and open a Red Team target to confirm the expanded step lists.

Reference for Parrot metapackage names (raw mirror file index, names inferred from filenames —
confirm on the chroot): https://mirrors.mit.edu/parrot/pool/main/p/parrot-tools
