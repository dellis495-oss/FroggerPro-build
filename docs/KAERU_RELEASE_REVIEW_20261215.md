# FroggerPro release review · 15 December 2026

The attached Dec 13 CP2A.260605.016 release reports SELinux enforcing, green verified boot, flash locked, ro.debuggable=0 and Android patch level 2026-11-01. These are device reports, not independent attestation. Source contains local edits. Assistant is an updated system app. Source and installed code may differ.

## Release decisions

1. **High priority — Termux signing trust.** Both installed APKs match staged files and carry DEBUGGABLE. frogger-build/fetch-privacy-apps.sh lines 268–269 selects GitHub debug builds. The pins at privacy-app-pins.tsv lines 35–36 cannot establish publisher identity because [Termux documents a shared test key](https://github.com/termux/termux-app#github). This affects trust in future updates. No evidence here of malicious installation. Source both packages together from a verified private-key distribution such as F-Droid. Reject debuggable release inputs and verify both signer pins in CI. Plan backup and restore of Termux data before changing signing identity. Test migration on a spare device first.
2. **Release hygiene.** The unused privacy/Dolphy.apk has no pin or entry in privacy.mk, Android.bp or apps.list. Keep it out of distribution. The installed KaeruDolphy is a separate source module. Check the patch level against the intended release baseline before shipping.
3. **Launcher backup scope.** Installed launcher allows backup and cross-version restore. launcher3/res/xml/backupscheme.xml includes layout databases and Launcher preferences. Verify restore with non-sensitive test data. No disclosure established. The debug attribute at launcher3/AndroidManifest.xml line 39 is absent from installed package flags.

## First-party coverage

Checked installed package flags for Assistant, Dolphy, Files, Glyph, Keyboard, Launcher, OSINT, PrivacyAudit and RyuHeart. None showed DEBUGGABLE. Only Launcher showed ALLOW_BACKUP. Recon was source-only (device.mk lines 154–158). Common is a library. RyuHeart/AndroidManifest.xml disables backup and cleartext traffic, defines a signature permission at lines 7–8 and applies it to both bridge activities and provider reads at lines 318–336. Manifest declarations alone cannot establish runtime authorization. No active probes, full code-path review, root tooling tests, dependency CVE review or instrumentation tests were performed.

Host runners passed for Assistant (7), Common (2), Keyboard (4) and Launcher (7). These counts are PASS lines.

## Prebuilt inventory

All 26 pinned staged privacy APKs verified with apksigner and matched package names via aapt. Match means identical base APK SHA-256. All five different base APKs and the separately updated WiFiAnalyzer verified against expected signing pins. WiFiAnalyzer's identical base digest is compatible with an update to splits. Splits were not compared. Absent means no path returned for the current user.

App | Package | Installed base
---|---|---
Aegis | com.beemdevelopment.aegis | Match
AirGuard | de.seemoo.at_tracking_detection.release | Match
AppManager | io.github.muntashirakon.AppManager | Match
Cromite | org.cromite.cromite | Absent
FirefoxFocus | org.mozilla.focus | Match
FossifyGallery | org.fossify.gallery | Match
FossifyMessages | org.fossify.messages | Match
GPSTest | com.android.gpstest.osmdroid | Absent
GrapheneApps | app.grapheneos.apps | Match
GrapheneCamera | app.grapheneos.camera | Match
KeePassDX | com.kunzisoft.keepass.libre | Match
MollyFOSS | im.molly.app | Different
NetHunter | com.offsec.nethunter | Match
NetHunterKeX | com.offsec.nethunter.kex | Match
NetHunterTerminal | com.offsec.nhterm | Match
Obtainium | dev.imranr.obtainium | Match
Orbot | org.torproject.android | Different
PCAPdroid | com.emanuelef.remote_capture | Match
ProtonVPN | ch.protonvpn.android | Different
QRieux | net.hilson.qrieux | Match
SimpleXChat | chat.simplex.app | Different
Termux | com.termux | Match
TermuxAPI | com.termux.api | Match
TorBrowser | org.torproject.torbrowser | Different
URLCheck | com.trianguloy.urlchecker | Match
WiFiAnalyzer | com.vrem.wifianalyzer | Match

## Performance

Launcher reported 7 janky frames in 15 before tuning. This sample is insufficient for a speed claim. Launcher and Keyboard were selectively compiled from speed-profile to speed with pm compile -m speed, confirmed by pm art dump. This uses extra storage and may be replaced by updates or subsequent optimization. RyuHeart remained speed-profile. No reboot, flash, data reset or ROM configuration changes. For a meaningful comparison, repeat identical home transitions and typing workloads on both compiler settings and compare frame percentiles and launch times.

## Follow-up source and live checks

All nine active first-party base APKs had SHA-256 matches in out/target/product/FroggerPro-out/system_ext. This includes the updated Assistant. Local build outputs can predate working-tree changes. KernelSU returned UID 0 for an identity check. The application launches ran as ordinary Android apps. No installed froggerpro instrumentation runner was listed. Initial package-only intents failed to resolve. Explicit MAIN/LAUNCHER component starts then returned OK for each screen below.

App | Launch state | Total time (ms) | PSS (KiB) | Janky / total frames
---|---|---:|---:|---:
Assistant | Cold | 283 | 44396 | 1 / 2
Files | Cold | 305 | 75755 | 2 / 5
Privacy Audit | Cold | 368 | 143498 | 3 / 51
Glyph | Hot | 68 | 57171 | 2 / 2
RyuHeart | Hot | 170 | 64779 | 9 / 155
OSINT | Cold | 356 | 68955 | 1 / 4
Dolphy | Cold | 331 | 54230 | 1 / 2

One launch per screen. Frames are cumulative process counters. Existing Launcher counters were 52/814 janky, p95 27 ms. Keyboard had 9/18, too little to characterize typing. No matching first-party am_crash or am_anr events appeared in the available events buffer. No claim of sustained performance improvement or full feature coverage.

### Tests and release checks

- The live KaeruLauncher check-terminal-window.sh passed protected panel entry and normal window restoration on Home. It checks window state, without taking screenshots.
- Keyboard package, launcher glue and launcher import checks passed. Launcher check-package.sh failed because overlay/FroggerLauncherOverlay still exists locally. Its manifest targets com.android.launcher3, device.mk omits it and the live overlay list did not contain org.lineageos.overlay.frogger.launcher. Preserve the local directory pending ownership review. Later assertions in the failing script are unconfirmed.
- Eleven additional JVM tests passed using current CryptoOps, KaeruRoot and DexScanner sources with Android SDK stubs. Temporary test copies omitted AndroidJUnit4 imports and runner annotations. All nine CryptoOpsTest methods and the first two PrivacyAuditTest methods ran. These cover stream round trips, wrong passwords, corruption, truncation, chunk reordering, file naming, JPEG metadata removal, quoting and DEX recognition. No Android instrumentation or real user files were used.

### Source review priorities

Paths below are relative to device/nothing/FroggerPro/apps, with package directories omitted.

1. PrivacyAuditEngine.kt lines 117–142 loops through packages without a cancellation checkpoint. DexScanner.kt lines 21–63 compiles a regex per ZIP entry and copies a growable buffer into another byte array for each DEX, up to 96 MiB per entry. Add cancellation between packages, reuse the regex and avoid duplicate buffers for known sizes while preserving limits. Measure peak heap on a test fixture. Deep scan was not benchmarked. The startup PSS sample alone does not establish a leak.
2. KaeruDolphy MainActivity.kt lines 247–252 calls synchronous vault initialization and reads in a Compose effect. FlipperVault.kt lines 106 and 224–233 perform filesystem work. Move disk work off the UI thread and publish results on Main. Recheck startup with a populated test vault.
3. KaeruFiles MainActivity.kt lines 363–398 loads directories on IO but repeatedly lowercases names in sort comparisons. Cache sort keys per listing and debounce deep search. FileOps.searchRecursive already checks cancellation per directory and caps hits at 250.
4. KaeruKeyboard ClipWatcher.kt lines 26–41 converts clipboard content to text before passing sensitivity and password state to history. Check those flags before conversion to minimize unnecessary handling. Screen-off and stop clear the history. No real clipboard data was collected.
5. RyuHeart StatusProvider.kt lines 49–145 coalesces concurrent refreshes with a five-second cache and a four-second caller wait. Launcher KaeruPanel.kt lines 68–83 requests status every three seconds while composed. RyuBridge.kt lines 35–45 uses IO. Measure refresh latency before changing the timeout. No UI-thread stall established.
6. KaeruAssistant MainActivity.kt lines 55–85 keeps a mutable message list for the screen lifetime. Check memory growth with a long synthetic conversation. KaeruOSINT MainActivity.kt lines 1015–1034 saves notes on IO after a debounce and again on disposal. Verify final save ordering with synthetic edits. Glyph MainActivity.kt lines 226–248 memoizes grid counts. Recon was limited to source inspection. Common KaeruWindow.kt applies overlay and obscured-touch controls to the main screens inspected.

These are targeted observations and proposed changes. No application source, release signing, or phone security settings were changed. Uncovered areas include privileged operations, destructive workflows, third-party internals, exhaustive data-flow analysis, on-device instrumentation, and long-duration battery or thermal tests.
