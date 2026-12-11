# Ryū KaeruOS handoff (2026-11-23, 20:50)

Full background: `RYU_KAERUOS_SUMMARY.md` (what exists), `KAERU_OS_BRANDING.md` (branding),
`KAERU_SECURITY_OS_ARCHITECTURE.md` (security OS suite), `FROGGERPRO_BUILD_ROADMAP.md` (history),
`TERMUX_X11_FORK_PLAN.md`.

## Right now

- **2026-11-23 20:49 build (`RyuKaeruOS-0.1-20261124-FroggerPro.zip`, 4.6 GB):** Built cleanly,
  passed `flash-lineage.sh --check` and `finish-chroots.sh check-ota`.
- **UI soft-reboot crash fixed (caught from live dropbox + `dmesg`):**
  - Under Enforcing SELinux, `hal_power_stats_default` was denied reading
    `/sys/module/qcom_stats/{rpmh_stats/nt_master_stats,soc_sleep/nt_rpmh_stats}`, returning
    `EX_ILLEGAL_STATE` on every 1% battery drop and crashing `system_server`.
  - Fixed at the root in `sepolicy/vendor/genfs_contexts` + `frogger_runtime_fixes.te`
    (`vendor_frogger_power_stats_sysfs`, plus `vendor_hal_charge_default` write access for
    `scenario_fcc`), and guarded `PowerStatsHALWrapper.java` (`patches/0017`) against runtime
    exceptions from the HAL.
  - Also trimmed whitespace in `FroggerSystemUIOverlay/res/values/config.xml` so `QSHost` parses
    the first (`internet`) and last (`battery`) tiles cleanly.
- **First-boot homescreen layout (`FroggerLauncherOverlay`):**
  - Static RRO targeting `com.android.launcher3` (`res/xml/default_workspace_5x5.xml`) sets the
    exact 5×5 layout on first boot: Digital Clock centered over the emblem (`0,1` `5×1`), bottom
    row (`Kaeru Files`, `Kaeru OSINT`, `Kaeru Privacy`, `Kaeru Recon`, `KernelSU-Next`), and dock
    (`Molly FOSS`, `Fossify Messages`, `Chroots` centered, `F-Droid`, `Cromite`).
  - `MollyFOSS.apk` prioritized first in `apps.list` so both Molly and KernelSU-Next finish
    installing during SetupWizard before Launcher3 creates `launcher.db`.
- **Device tree & ROM debloat (~400 MB trimmed):**
  - Removed `prebuilts/working-6.6.139/` (212 MB; moved the two used module lists into
    `configs/kernel/{system,vendor}-modules.load`), `working-kernel.mk`, `recovery-aera.img.*`
    backup (94 MB), unused `prebuilts/dtbo.img` (50 MB), `prebuilts/dtb/` (16 MB), duplicate
    `branding/bootanimation.zip` (9.6 MB), `init_boot.img` (8 MB), `Images/`, `prebuilts/camera/`,
    dead BlissLauncher permission XML, `full_FroggerPro.mk`, and 7 stray kernel `.bak`/`Androidbp`
    files.
  - Replaced duplicate stock Lineage apps via `overrides:`: `KaeruCromite` → `Jelly`/`Browser2`,
    `KaeruFossifyGallery` → `Glimpse`/`Gallery2`, `KaeruFossifyMessages` → `messaging` (and
    dropped `FroggerMessagingOverlay`). Added `<monochrome>` Material You Themed Icon layers to
    all 4 Kaeru native apps.
- **Boot animation hang root causes fixed:**
  1. Reverted 4 non-GKI kernel configs in `FroggerPro.config` (`CONFIG_INIT_ON_FREE_DEFAULT_ON`,
     `CONFIG_RANDOMIZE_KSTACK_OFFSET_DEFAULT`, `CONFIG_SECURITY_YAMA`, `CONFIG_SECURITY_LANDLOCK`)
     that altered `CONFIG_LSM` order ahead of SELinux / KernelSU-Next hooks and conflicted with GKI
     6.6 Qualcomm `sm7750` DMA/KGSL. Runtime sysctl hardening remains in `kaeru-mode boot-init`.
  2. Split the 19 prebuilt privacy/comms/recon APKs in `prebuilts/privacy/` via
     `frogger-build/fetch-privacy-apps.sh --regenerate`:
     - **10 clean APKs** (`Cromite`, `FossifyMessages`, `FossifyGallery`, `GrapheneCamera`,
       `WiFiAnalyzer`, `AirGuard`, `Aegis`, `URLCheck`, `GPSTest`, `Obtainium`) stay in
       `/product/app/` with zero `skip_preprocessed_apk_checks`.
     - **9 compressed-`.so` / `sharedUserId` APKs** (`Orbot`, `TorBrowser`, `ProtonVPN`,
       `MollyFOSS`, `SimpleXChat`, `Dolphy`, `PCAPdroid`, `KeePassDX`, `AppManager`) moved from
       read-only `/product/app/` to `/product/etc/kaeru-apps/` and installed into `/data/app`
       post-boot by `kaeru-preinstall-apps.sh` (`init.kaeru-apps.rc`, `seclabel u:r:ksu:s0`),
       so Android extracts their native libraries properly and never touches them during Direct Boot.
  3. Added preflight guards to `flash-lineage.sh --check` that fail on non-GKI kernel security
     configs or unextracted compressed-`.so` APKs on read-only partitions.
- **Native Ryū KaeruOS app suite in `/system_ext/app/`:** `RyuHeart` (with OS Posture bar,
  Security Settings, Dark/Wireless/Hardened QS tiles), `KaeruFiles` (zero `INTERNET`), `KaeruOSINT`
  (fixed `traceUrl` loop break + `LaunchedEffect` intent handling), `KaeruRecon` (hardened Wi-Fi
  item keys), and `KaeruPrivacyAudit` (zero `INTERNET`).
- **Sideload script fix:** `frogger-build/sideload-ota.sh` now waits up to 12 min for AERA recovery
  to return after `adb sideload` (4.6 GB A/B installs take ~7–8 min) before issuing `adb reboot`.
- **Previous baseline (2026-11-22 21:21):** Slot `a` booted cleanly with `sys.boot_completed=1`,
  no system_server crashes, `ro.kaeru.name=RyuKaeruOS`.
- Small cosmetic left: the default wallpaper still shows the art's square edge; reuse
  `_full_background()` from the boot animation in `art_wallpaper()` (`device/nothing/FroggerPro/branding/make-branding.py`).

- **Next ROM build carries (not on the phone yet):** edge-free default wallpaper; AERA with the Ryū
  wallpaper as its default background + still splash (`patches/aera/0005`); scrcpy/screen-record fix
  `debug.stagefright.c2inputsurface=-1` (device.mk; set by hand on the phone until reboot).
- Chroots app: removed my 18:25 `/data` copy that hid the ROM version (new icon now shows).

- **Chroots app (23:00):** new Recon tab (Domain/IP+TLS, EXIF, PhoneInfoga, Sockets, Ports, Audit;
  ported from ~/AndroidStudioProjects/RyuKaeruOS) and Packages → Problems → "Remove pacman lock" /
  "Fix dpkg". Installed on the phone as a /data update: after the next ROM flash run
  `adb shell pm uninstall-system-updates org.froggerpro.ryuheart` or the ROM copy stays hidden.
- **SELinux is Permissive because NetHunter's CompatCheckService runs `setenforce 0`** whenever it
  has root (KernelSU sulog, uid of com.offsec.nethunter). Not a ROM change.

- **Termux:X11 fork in the ROM (00:25, needs a ROM build):** `prebuilts/termux-x11/` +
  `PRODUCT_PACKAGES += FroggerTermuxX11`; status in `TERMUX_X11_FORK_PLAN.md`. Uninstall any GitHub
  Termux:X11 from the phone before flashing (different key).

- **Updates are sideloaded from now on:** `frogger-build/sideload-ota.sh` (preflight + check-ota,
  AERA `twrp sideload`, post-boot checks, removes a hand-installed Chroots update). Use
  `flash-lineage.sh` only for wipes or an unbootable phone.

- **Chroots Quick tab reworked into roles (Athena-style "Choose your Role" dropdown):** Red Teamer
  (favorites/GUI/recent/variables), Blue Teamer (phone check, live monitors, defensive tools),
  OSINT, Mobile, Cracker, Network, Web, Bug Bounty, Forensic, Malware — each a curated set that
  runs in the chosen chroot and offers to install a missing tool. New vars APK/HASHFILE/FILE/
  YARA_RULES. Built OK; not yet installed/tested on the phone. Files: Roles.kt, Blue.kt.

## Next steps, in order

1. (Done: `--check` passed, flashed, booted.)
2. (Done) Flash: `cd /mnt/frogger/FroggerPro &&` `frogger-build/flash-lineage.sh` (add `--with-chroots` only if /data was wiped;
   the existing Kali/BlackArch images are kept otherwise).
3. Confirm boot: `adb shell getprop sys.boot_completed` → `1`, and
   `adb logcat -b crash -d` has no `FATAL EXCEPTION IN SYSTEM PROCESS`.
4. `frogger-build/finish-chroots.sh check-ota` → OTA carries AERA recovery.
5. `frogger-build/finish-chroots.sh recovery` → puts AERA (with the Ryū splash) on the active slot;
   test with `adb reboot recovery`.
6. Test on the phone (all untested so far): phone call / VoLTE (IMS registers?), quick
   fingerprint tap, vibration, KernelSU-Next manager present, F-Droid + NetHunter Store install
   without prompts, full-screen boot animation, Chroots app terminal above keyboard.

## Fixed today (in the tree)

| Problem | Fix |
|---|---|
| Boot loop on the 20:24 build: F-Droid/NetHunter privapp allowlists installed without `.xml`, Android ignored them, system_server refused to start | `filename_from_src: true` in `prebuilts/fdroid/Android.bp` and `prebuilts/nethunter-store/Android.bp`; new preflight check in `flash-lineage.sh` |
| Boot animation didn't update (Lineage's rule copies `TARGET_BOOTANIMATION` by path, untracked) | `make-branding.py` publishes a content-named `bootanimation-<hash>.zip` (fixed zip timestamps, so same art = same name); `BoardConfig.mk` picks it with `$(wildcard)` |
| Animation only 1100x1100 in the middle | Full screen: art at full width blended into a backdrop built from its edges, embers up the whole screen, heat glow from the bottom. Frames 945x2100 stretched to 1260x2800 (~476 MB textures in the loop) |
| Recovery branding | AERA rebuilt with the Ryū KaeruOS splash (`patches/aera/0004`, `/mnt/frogger/aera-16.0/build-froggerpro.sh` applies it); installed as `prebuilts/recovery-aera.img` (97.3 MB of 100 MB) |
| `brunch` "can't find device" when run from Claude Code's `!` prompt | That shell wraps `grep` (ugrep, skips git-ignored files). Prefix `unset -f grep &&`, or use your own terminal |

## Rules learned (keep)

- Build command: `cd /mnt/frogger/FroggerPro && unset -f grep && export USE_CCACHE=1 && export CCACHE_EXEC=/usr/bin/ccache && source build/envsetup.sh && ccache -M 100G && croot && brunch FroggerPro`
- "Trying dependencies-only mode on a non-existing device tree?" is a harmless note, not the error.
- Don't run `make-branding.py` or the AERA build while a ROM build runs (stale paths / RAM).
- `prebuilt_etc` permission XMLs need `filename_from_src: true`.
- Never leave `Android.bp` copies outside their module dirs (Soong scans everything).
- Validate sepolicy per partition.

## Later

- (Done 2026-11-23: Termux:X11 fork, see above.)
- About phone: "Ryū KaeruOS 0.1 (based on LineageOS 24.0)"; an update feed for the Updater.
- Setup wizard art; licence/NOTICE housekeeping before sharing builds.
- `harden-host.sh` (prepared, not run).
- Housekeeping: 19 old `prebuilts/recovery-aera.img.*` backups (~1.8 GB) could move to `/mnt/backup`;
  old zip names in `out/target/product/FroggerPro/` are hardlinks to the same file, only
  `RyuKaeruOS-*` is meaningful.
