# LineageOS Dependency Inventory & Staged Migration Plan · FroggerPro · 15 December 2026

Complete inventory of remaining LineageOS dependencies across `device/nothing/FroggerPro`, `patches/`, and `frogger-build/`, organized by layer for staged replacement.

## 1. Dependency Inventory by Layer

### (a) Product, Build Makefiles & Kernel/DTB Tooling
- `device/nothing/FroggerPro/configs/base-lineage.mk:3-4`: inherits `vendor/lineage/config/common_full_phone.mk` and installs `FroggerLineageOverlay`, `FroggerLineageSettingsProviderOverlay`, `FroggerLineagePartsOverlay`, `FroggerUpdaterOverlay`.
- `device/nothing/FroggerPro/ryukaeruos_FroggerPro.mk:5,10-20,27,50-59`: sets `LINEAGE_BUILD`, `LINEAGE_BUILDTYPE`, `TARGET_UNOFFICIAL_BUILD_ID`, `LINEAGE_BUILD_DATE` (via `vendor/lineage/config/version.mk`), `ro.kaeru.base=LineageOS`, `ro.lineagelegal.url`.
- `device/nothing/FroggerPro/lineage_FroggerPro.mk`: legacy product makefile unreferenced by `AndroidProducts.mk` (can be retired once no scripts reference it).
- `device/nothing/FroggerPro/BoardConfig.mk`:
  - `:60-173,476`: source kernel & ext-module build relies on `vendor/lineage/build/tasks/kernel.mk` (`TARGET_KERNEL_*`, `BOARD_KERNEL_EXTRA_MAKE_FLAGS`).
  - `:250-264`: optional `FROGGER_RECOVERY=lineage` fallback (default is `orangefox` / `aera`).
  - `:271-278`: `TARGET_BOOTANIMATION` rule from `vendor/lineage`.
  - `:329`: `include device/lineage/sepolicy/libperfmgr/sepolicy.mk`.
  - `:490-495`: AVB key path `vendor/lineage-priv/keys/avb_rsa4096.pem`.
  - `:558-565`: `DEVICE_SRC_DIR_RW_ALLOWLIST` hook in `vendor/lineage/config/BoardConfigLineage.mk`.
- `device/nothing/FroggerPro/dt_image.mk:5,44`: calls `vendor/lineage/build/tools/merge_dtbs.py`.
- `device/nothing/FroggerPro/configs/kernel/source-early-modules.mk:20`: `BOARD_VENDOR_RAMDISK_RECOVERY_MODULES_LOAD_LINEAGE`.
- `device/nothing/FroggerPro/debloat/Android.bp:28-38`: overrides LineageOS apps (`AudioFX`, `Profiles`, `Backgrounds`, `Camelot`, `Etar`, `Recorder`, `Twelve`, `Aperture`).
- `vendor/lineage-priv/keys/keys.mk`: signing key & certificate override integration.
- Root patches targeting Lineage repos (`patches/0002`, `0004`, `0005`, `0007`, `0010`, `0014`, `0016`, `0019`, `0020`).

### (b) Overlays & Resources
- **4 Lineage-target RROs** (already isolated in `configs/base-lineage.mk`): `FroggerLineageOverlay` (`lineageos.platform`), `FroggerLineagePartsOverlay` (`org.lineageos.lineageparts`), `FroggerLineageSettingsProviderOverlay` (`org.lineageos.lineagesettings`), `FroggerUpdaterOverlay` (`org.lineageos.updater`).
- **7 AOSP-target RROs** still use `package="org.lineageos.overlay.frogger.*"` in their `AndroidManifest.xml`, and `FroggerSettingsOverlay/res/values*/strings.xml` overrides Lineage-added `lineagelicense_title`.
- `overlay/rebrand_locales.py:20-33`: scrapes `lineage-sdk` and `LineageParts` locale resources.

### (c) Device, Init, Hardware & Props
- **Already clean**: `init/`, `vintf/`, `configs/{audio,display,displayconfig,wifi,props}`, `stock-props.mk`, `fstab.qcom`, and `config.fs` have zero LineageOS runtime dependencies. (`crdroid-settings.mk` is only a legacy filename for Nothing Glyph/Face prebuilts.)

### (d) Recovery & OTA
- Default recovery (`orangefox` / `aera`) is already independent of Lineage recovery.
- ROM OTA uses `org.lineageos.updater` (overlaid by `FroggerUpdaterOverlay`) and LineageOS 24 Updater JSON emitted by `frogger-build/generate-ota-feed.sh` and `frogger-build/release.sh` (which also reads `ro.lineage.releasetype` / `ro.lineage.version` and runs `m bacon`).

### (e) SEPolicy
- `BoardConfig.mk:329` includes `device/lineage/sepolicy/libperfmgr/sepolicy.mk`.
- **Critical hidden dependency**: `device/nothing/FroggerPro/sepolicy/system_ext/private/property_contexts:2-3` maps `ro.kaeru.` to `custom_version_prop`, which is defined in `device/lineage/sepolicy/common/private/property.te:9` (with `get_prop` grants in `device/lineage/sepolicy/common/private/{crash_dump,recovery,shell,system_app,updater_app}.te`). Removing Lineage SEPolicy without defining `kaeru_version_prop` locally will fail policy compilation.

### (f) First-Party Apps
- **`KaeruLauncher`** (heaviest direct SDK dependency):
  - `launcher3/Android.bp:294` links `"org.lineageos.platform"`.
  - `TaskbarActivityContext.java:215,239-242`, `TaskbarManagerImpl.java:114,143-147`, and `SettingsCache.java:39,88-89,179-180` import `lineageos.providers.LineageSettings` (`ENABLE_TASKBAR`, `NAVIGATION_BAR_HINT`).
  - `KaeruDrawerPrefs.java:115,124,126` references `org.lineageos.{aperture,etar,audiofx}` package names (harmless static map).
  - `launcher3/src/com/android/launcher3/lineage/` uses only standard Android APIs (package name only).
- **`KaeruAssistant`**: Kotlin sources are 100% Lineage-free (enforced by `tests/check-source.py`). Only `res/values/strings.xml:5-6` references `org.lineageos.lineageparts.{PROFILES_SETTINGS,CHARGING_CONTROL_SETTINGS}`, both with standard Android `Settings` fallbacks.
- **`RyuHeart` & `FroggerChroots`**: `Recon.kt` reads `ro.lineage.version` only as a fallback display string after `ro.kaeru.name`/`ro.kaeru.version`.

## 2. Staged Replacement Plan (Low-Risk Order)

1. **Stage 1 — SEPolicy & Overlay Hygiene (zero behavior change)**
   - Define `kaeru_version_prop` locally in `device/nothing/FroggerPro/sepolicy/system_ext/private/` and grant read access to `system_app`, `shell`, `recovery`, `crash_dump`, and updater domains; stop relying on `custom_version_prop`.
   - Copy/vendor `libperfmgr` SEPolicy rules locally so `BoardConfig.mk:329` no longer includes `device/lineage/sepolicy/`.
   - Rename the 7 AOSP-target overlay package names from `org.lineageos.overlay.frogger.*` to `org.froggerpro.overlay.*` and retire unused `lineage_FroggerPro.mk`.
2. **Stage 2 — Decouple `KaeruLauncher` from `org.lineageos.platform`**
   - Replace `LineageSettings.System.{ENABLE_TASKBAR,NAVIGATION_BAR_HINT}` in `TaskbarActivityContext`, `TaskbarManagerImpl`, and `SettingsCache` with standard `Settings.Secure` / Launcher `LauncherPrefs` keys.
   - Remove `"org.lineageos.platform"` from `KaeruLauncher/launcher3/Android.bp:294`.
3. **Stage 3 — Move Signing Keys, Kernel/DTB Rules & Build Tasks into `vendor/kaeru/`**
   - Relocate `vendor/lineage-priv/keys/` to `vendor/kaeru-priv/keys/` (preserving exact release/AVB key material so OTA continuity is unbroken).
   - Extract the patched `kernel.mk`, `merge_dtbs.py`, `bootanimation` rule, and `bacon`-equivalent ROM zip task into `vendor/kaeru/build/`.
4. **Stage 4 — Replace `org.lineageos.updater` & `LineageParts`**
   - Replace `org.lineageos.updater` with a dedicated AOSP `UpdateEngine` client reading `https://ota.reapingonline.org/ryukaeruos/FroggerPro.json` (verifying `releasekey` payload signature) plus the verified per-app Kaeru APK updater already wired in `KaeruAssistant`.
   - Replace `base-lineage.mk` inheritance of `vendor/lineage/config/common_full_phone.mk` with `vendor/kaeru/config/common_phone.mk` inheriting directly from AOSP `build/make/target/product/`.
   - Update `KaeruAssistant/res/values/strings.xml` actions and drop the 4 Lineage-target overlays and `patches/{0002,0004,0005,0007,0010,0014,0016,0019,0020}`.
