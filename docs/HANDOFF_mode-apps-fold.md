# Handoff — fold standalone mode apps into RyuHeart

**Updated:** 2026-11-30. Running under tight weekly usage; one build batched at the end to conserve.

## Pattern (per app, mirrors Red/Blue)
1. `cp` the app's `ic_launcher_foreground.xml` → `apps/RyuHeart/res/drawable/ic_<name>_foreground.xml`
2. `ic_<name>_background.xml` (themed solid) + `res/mipmap-anydpi-v26/ic_<name>.xml` adaptive icon
3. Manifest: `<!-- <name>-alias:begin/end -->` activity-alias `.<Name>Launcher` → `.MainActivity`, MAIN/LAUNCHER
4. `Android.bp`: add `-e '/<name>-alias:begin/,/<name>-alias:end/d'` to ryuheart_standalone_manifest genrule
5. `AppModel.handleIntent`: `.<Name>Launcher` → `role.value = Role.<X>; tab = QUICK; return`
6. `strings.xml`: `<name>_launcher` label
7. `device.mk`: drop the package from the PRODUCT_PACKAGES mode-apps line
8. Retire: `git mv apps/<App>` → `frogger-build/pending/retired-apps/<App>`, `Android.bp`→`.disabled`

## Status
- [x] RED  — folded earlier (`.RedTeamLauncher` → Role.RED). committed.
- [x] BLUE — folded (`.BlueTeamLauncher` → Role.BLUE). committed eafe25f / d8d1493.
- [x] DARK (KaeruDarkTor → Role.DARK, `.DarkTorLauncher`) — folded & committed (24a91c0 / 821e0af).
- [x] RF   (KaeruRF → Role.WIRELESS, `.RfLauncher`) — folded & committed (24a91c0 / 821e0af).
      Verified: ROM RyuHeart.apk exposes Red/Blue/DarkTor/Rf; standalone strips all four.
- [x] LAB  (KaeruLab → Role.LAB, `.LabLauncher`) — folded & committed (e4b3b60 / ce6cc54).
      Role.LAB board: container card (create-lab) + AirgapQuickCard + analysis tools. Dark board
      gained a "New Dark container" control. device.mk mode-apps line removed (all five folded).
      Verified: ROM exposes Red/Blue/DarkTor/Rf/Lab launchers; standalone strips all five.

**ALL FIVE MODE APPS FOLDED.** KaeruRedTeam/BlueTeam/DarkTor/RF/Lab retired to pending/retired-apps.

## Build/verify
Batched at end: `m RyuHeart RyuHeartStandalone` then aapt2-check both manifests
(ROM must list every *Launcher; standalone must strip them all).

## Commit plan
Device tree: one commit for DARK, one for RF (or combined). frogger-build: archive each retired app.

## Remaining — decision-gated, NOT budget-gated
1. **Parrot wizard credit** — written & build-verified (LineageSetupWizard.apk), but uncommitted.
   That repo (packages/apps/SetupWizard) is detached-HEAD with the Kaeru branding applied as a
   dirty working tree (patches/0019-setupwizard-ryu-kaeru-branding-and-credits.patch). Persist the
   Parrot credit by folding it into patch 0019, or commit however that patch normally lands.
   Files: res/values/strings.xml, res/values/colors.xml, res/values-night/colors.xml,
   res/layout/kaeru_credits_activity.xml (kaeru_credit_parrot_*).
