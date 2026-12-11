# Sandboxed Google Play for Ryū KaeruOS: porting scope

*2026-12-08 · scoping only: no code changed, nothing built · tree: `lineage-24.0` (BUILD_ID `CP2A.260605.016`)*

## TL;DR

- **The port is feasible.** GrapheneOS's `17` branch of `platform_frameworks_base` sits on the **same AOSP commit** as our LineageOS frameworks/base (`94b4c163b7`, "Merge cherrypicks … into 26Q2-release"). The gmscompat code can be taken with `git format-patch` from GrapheneOS and applied on top of Lineage's 418 commits, without porting it across Android versions.
- **gmscompat itself is not the hard part. Its dependencies are.** The main commit is 7,824 lines (126 files) and depends on GrapheneOS-only framework infrastructure that Lineage lacks: `GosPackageState`, `android.ext.*` (`PackageId`, `AppInfoExt`), `PackageHooks` / `pm/ext`, ExtSettings and the AppSwitch base. That adds roughly 3.5k lines.
- **Conflicts are limited.** 18 of the 126 files are also changed by Lineage. Only `ActivityStarter.java`, `Settings.java`, `PackageManager.java`, `DownloadManager.java` and `SystemServer.java` carry Lineage hunks big enough to need hand-merging. None of our own patches 0001–0033 touch gmscompat files.
- **Effort: about 13–21 working days** to a usable `FROGGER_GAPPS=sandboxed` build, then **about 1–2 days a month** to keep it current. **Revised to about 9–15 days after the conflict trial (§7):** 37 commits, 4 conflicting picks, 11 small hunks. **Phases 0–4 done as of 2026-12-09 (§9):** 64 patches, Java/Kotlin compile-checked, waiting on the first `m` build and device test.
- **Side benefit:** sandboxed mode needs no writable `/product` and no `vbmeta --flags 3`. It keeps EROFS and full AVB, so the AUDIT R7 relock path stays open. Today's `sideload` mode closes it.
- **Play Integrity barely changes.** Neither our current privileged GApps nor a sandboxed setup passes `MEETS_DEVICE_INTEGRITY` on a non-certified device. The real trade is privilege, not integrity (§5).

> **Path correction.** The brief says `frogger-build/patches/`. The series actually lives at the **tree root**: `lineage-24.0/patches/0001…0033-*.patch` plus `patches/apply-patches.sh` and `patches/aera/`. It applies from the tree root with `patch -p1` and `a/frameworks/base/...`-style paths. This report uses that location.

---

## 1. Inventory: what GrapheneOS ships

Sources read: GitHub `GrapheneOS/*` repos, branch **`17`**. There is also a `17-qpr2` branch, but `17` is the one matching our `CP2A` base. The "Size" column is lines added/removed.

### 1a. `platform_frameworks_base`

GrapheneOS keeps **552 commits** on top of AOSP. The gmscompat-related ones:

| Commit | What | Size |
|---|---|---|
| `ce631ecf96` **gmscompat: add compatibility layer for unprivileged GMS** | Squashed main commit: 126 files (55 new, 71 modified) | **+7,780 / −44** |
| ↳ `core/java/com/android/internal/gmscompat/**` | `GmsHooks` (748), `PlayStoreHooks` (475), `GmsCompatApp` (330, the binder link to the GmsCompat app), `StubDef` (293), `GmsCompatConfig` (238), `flags/*` (Gservices/Phenotype overrides, ~440), `sysservice/GmcPackageManager` (702), `GmcUserManager`, `GmcTelephonyManager`, `dynamite/GmsDynamiteClientHooks` (108), `fileservice/*` (~310), `gcarriersettings/*`, the AIDL interfaces `IGms2Gca` / `IGca2Gms` / `IClientOfGmsCore2Gca` | ~5,000 |
| ↳ `core/java/android/app/compat/gms/*` | `GmsCompat` (374, per-process enable and eligibility), `GmsModuleHooks` (132), `GmsUtils` | ~545 |
| ↳ client-side hooks in AOSP classes | `ContextImpl` (+182), `Activity` (+53), `ContentResolver` (+61), `PackageInstaller` (+71), `Settings` (+64), `SystemServiceRegistry` (+45), `Binder` / `BinderProxy` / `BinderDef` / `HybridBinder` (~220), `ActivityThread`, `LoadedApk`, `Instrumentation`, `PendingIntent`, `Service`, `AppOpsManager`, `NotificationManager`, `LocationManager`, `AudioRecord`, `TelephonyManager`, `MediaProjection`, … | ~1,300 |
| ↳ system_server hooks | `pm/ext/GmsCoreHooks` (117), `GmsCompatPkgParsingHooks` (76), `GsfParsingHooks` (67), `PlayStoreHooks`, `AndroidAutoHooks` (149), `GCarrierSettingsHooks`; plus small changes to `PackageInstallerSession` (+65), `LegacyPermissionManagerService` (+18), `ActivityStarter` (+9), `ActivityManagerService` (+5), `AppsFilterImpl` (+5), `SystemServer` (+2) | ~560 |
| Follow-ups since the last squash (2026-07 → 2026-10) | 14 `gmscompat:` commits: RPC → service bindings (`b75a554f7f`), OOM-adj and freezer fixes, FGS types, Play Store install dialogs, the IThirdPartyPayService crash, and others | ~1–600 |
| `35c592d840` / `8c65822a38` | Play Store source-stamp check and pairip bypass (optional) | small |

**Prerequisite GrapheneOS infrastructure.** gmscompat does not compile without these:

| Commit | What | Size |
|---|---|---|
| `92237d7768` gosps | `GosPackageState`: per-app persistent GrapheneOS state (37 files) | +2,025 |
| `4e2e1b45a7` extsettings | `android.ext.settings` helper classes (11 files) | +673 |
| `4e8c036fae` | `AppSwitch` base for per-app switches (`AswBlockPlayIntegrityApi` builds on it) | ~300 (est.) |
| `2e27682d05` + `34c2ff0be8` | `PackageHooks` / `PackageHooksRegistry` and the PMS hook points | +190 / +93 |
| `android.ext.{PackageId, AppInfoExt, AppInfoExtFlag, KnownSystemPackages}` + `pm/ext/PackageExt[Init]` | Package-identity layer. **This is where Google's signing certs are pinned** (§3c) | ~700 (est.) |
| `ActivityThreadHooks`, `ae04aec5f5` (`UPDATE_AND_INVALIDATE_PERMISSION_STATE`), `6d7b15abad` `ContentResolver.getContext()`, `94220f895f`, `4f71ec42cc` | Small plumbing | ~200 |

### 1b. Other repos

| Repo | Commits | Size | Notes |
|---|---|---|---|
| `platform_libcore` | `12d32f399a` Dynamite modules (+124/−8, 9 files: `DelegateLastClassLoader`, `DexPathList`, `IoBridge`, `File`, `ZipFile`, `libcore_io_Linux.cpp`, `UnixFileSystem_md.c`, `UnixNativeDispatcher.c`), `be4788555d` IoBridge.open hook (+19/−6), `cf133d4436` Arrays.asList hook (+12), `ffe148abed` fixup | ~170 | Ships inside the **ART APEX**. We build it from source (`com.android.art` is in `out/soong/.intermediates`). |
| `platform_bionic` | `5d122e2c2d` linker: open zip by fd path (+11/−5, `linker/linker.cpp`), `e93ce48518` fixup | ~20 | Needed so Dynamite native libs load from a GmsCore fd. |
| `platform_packages_modules_Connectivity` | `a6e7928585` ConnectivityManager hook (+5), stubs for NearbyManager, `NetworkStatsManager.queryDetailsForUidTag`, `NsdManager.registerService` | ~60 | Tethering APEX, built from source here. |
| `platform_packages_modules_Permission` | `b67105ff77` restart GMS on permission grant (+15, `KotlinUtils.kt`), `5e19d6afd4` | ~25 | Permission APEX, built from source. |
| `platform_packages_modules_AppSearch` | `4a8ffaab44` allow GmsCompat to use SafeParcel code (visibility) | ~5 | `:framework-appsearch-safeparcel-sources` **does not exist** in our tree; this commit provides it. |
| `platform_build` | `7d30fd72b1` add GmsCompat to `handheld_system.mk` (+1), `f040dcf2f6` `gmscompat_lib` key in `sign_target_files_apks.py` (+1), `726e8b2575` dev key | ~3 | We would do this in `device.mk` instead (§3b). |
| `platform_packages_apps_Settings` | `995d9becd3` per-app Play Integrity API settings (+172) | 172 | Optional. |
| `platform_system_sepolicy` | `10d292a135` *disable* the unused `gmscore_app` domain, `974b79b5da` | ~20 | GrapheneOS has **no** gmscompat-specific SELinux domain: GMS runs as `untrusted_app`. |
| **`platform_packages_apps_GmsCompat`** | Whole repo: 140 files, ~690 KB (77 `src/`, 26 `lib/`, 46 Java, 24 Kotlin, 28 AIDL) | ~15k | Three artifacts: **`GmsCompat`** (`app.grapheneos.gmscompat`: UI, notifications, the system_server-side broker), **`GmsCompatLib`** (`app.grapheneos.gmscompat.lib`, signed `gmscompat_lib`, loaded into every GMS-client process by `GmsCompatLib.init()`), **`GmsCompatConfig`** (`app.grapheneos.gmscompat.config`, a gradle-built config-holder APK carrying the TOML-like `gmscompat_config` of stubs and flag overrides; currently at version 179). |

GmsCompat app dependencies check: `kotlinx_serialization_core`, `kotlin-serialize-compiler-plugin`, `androidx.navigation_*-ktx` 2.10.0-alpha03, `SettingsLibCategory` and `safeparcel-annotation-processor` all exist in our tree. Only the safeparcel **sources** filegroup is missing (the AppSearch row above). The manifest also uses `app.grapheneos.logviewer.SHOW_ERROR_REPORT`, GrapheneOS's LogViewer app, which we don't have. Stub it out or drop the crash-report intent.

---

## 2. Per-component port estimate

Method: `git diff --name-only 94b4c163b7df HEAD` in our frameworks/base (Lineage delta: 418 commits, 803 files, +28.8k/−3.2k), intersected with the gmscompat file list. Our own patches 0017, 0026, 0027, 0031 and 0032 touch frameworks/base; **none overlap** the gmscompat files.

| # | Component | Overlap with Lineage (Lineage +/− in that file) | Conflict risk | Size | Why |
|---|---|---|---|---|---|
| A | **GrapheneOS infra** (gosps, ext, PackageHooks, PackageExt/PackageId, AppSwitch base) | Mostly new files. PMS / parsing hook points touch `PackageManagerService` (Lineage 9/6), `ParsingPackageUtils` (no Lineage change) and `ApplicationInfo` / `PackageState` | Medium | **L** | ~3.5k lines and ~8 commits that must be picked as a coherent subset. gosps carries features we don't want (Storage/Contact Scopes); trim them or take them as dead code. Trimming is the main effort risk. |
| B | **gmscompat main** (`ce631ecf96`) | 18 files: `ActivityStarter` 47/27 · `Settings` 64/1 · `DownloadManager` 40/0 · `PackageManager` 39/0 · `SystemServer` 23/0 · `Binder` 19/6 · `ApplicationPackageManager` 15/2 · `DisplayManagerGlobal` 14/0 · `UpdateEngine` 11/0 · `PackageManagerService` 9/6 · `core/res/AndroidManifest.xml` 8/5 · `module-lib-current.txt` 7/0 · `ActivityManager` 6/0 · `AppsFilterImpl` 2/0 · `ContextImpl`, `LoadedApk`, `AMS`, `services/core/Android.bp` 1/1 each | Medium-low | **M** | Same AOSP base, so most hunks apply verbatim. Expect 5–8 hand-merged hunks, mostly additive Lineage blocks beside additive GrapheneOS blocks. Running `m api-stubs-docs-non-updatable-update-current-api` regenerates `system-current.txt` / `module-lib-current.txt` (a build step; the maintainer runs it). |
| C | **gmscompat follow-ups** (14 commits, Jul–Oct 2026) | Same files as B | Low | **S** | Pick on top of B in order. |
| D | **libcore** (4 commits) | Lineage has ~1 non-Google commit in libcore. Our patch 0025 touches `art/`, not libcore | Low | **S** | Hooks into `File` / `IoBridge` / `DexPathList`. Rebuilds the ART APEX. |
| E | **bionic linker** (2 commits) | `linker/linker.cpp` has no Lineage change. Patches 0022–0024 touch `libc/`, not `linker/` | Low | **S** | 16 lines. |
| F | **Connectivity / Permission / AppSearch** | Lineage: ~9 / 3 / 0 commits in those modules, none on the touched files | Low | **S** | ~90 lines across three APEXes. |
| G | **build / signing** | n/a | Low | **S** | New `gmscompat_lib` key, plus `PRODUCT_PACKAGES` in our makefiles (§3). |
| H | **GmsCompat app + Lib + Config** | New project, added via local manifest | Low (code) / Medium (deps) | **M** | Builds against `platform_apis`. Work items: LogViewer stub, safeparcel filegroup, our own build and signing of the config holder (the gradle project, or an `android_app` wrapper). |
| I | **SELinux** | Our 0028 touches `genfs_contexts` / `property_contexts` only | Low | **S** | Nothing new needed: unprivileged GMS is `untrusted_app`. Optionally drop the `gmscore_app` seapp lines (`seapp_contexts:205-208`, `isPrivApp=true`), which stop matching anyway. Verify the `persist.gmscompat_*` props have contexts. |
| J | **Settings: per-app Play Integrity toggle** | `packages/apps/Settings` (Lineage-modified) | Medium | **S/M** | Optional; skip in v1. |
| K | **Interaction with our exploit-protection patch 0026** | `Zygote.java` is not touched by gmscompat | — | **S** | **Behavioural risk** *(corrected in §9f: `restrict_dcl` makes code outside `/system` run without its compiled OAT files, a performance hit rather than breakage; sandboxed builds exempt GmsCore, Play Store and GSF through `persist.kaeru.dcl_exempt_pkgs`)*. ~~`persist.kaeru.restrict_dcl=true` would break GmsCore's Chimera/Dynamite loading and every client that loads Dynamite modules. GmsCore and Play Store need `dcl=normal` entries in `/data/system/kaeru_exploit_prot.list`, or a built-in allowlist keyed on the pinned-cert `PackageId` rather than the package name.~~ |

---

## 3. ROM integration

### 3a. Patch series

The current series is 33 single-commit `patch -p1` files applied from the tree root. gmscompat is about 40 upstream commits and more than 12k lines across 8 projects. Two options:

1. **Keep the series format (recommended for consistency).** Number from **0034**, one file per project and layer, each generated by `git format-patch` from a working branch and squashed per project. Paths are rewritten to `a/<project>/…`, as the existing patches already do:
   - `0034-frameworks-gos-ext-infra.patch` (component A)
   - `0035-frameworks-gmscompat.patch` (B + C)
   - `0036-libcore-gmscompat-dynamite.patch` (D)
   - `0037-bionic-linker-zip-fd-paths.patch` (E)
   - `0038-connectivity-gmscompat-stubs.patch`, `0039-permission-gmscompat-restart.patch`, `0040-appsearch-safeparcel-visibility.patch` (F)
   - `0041-zygote-dcl-allow-pinned-gms.patch` (K, if built-in)

   `apply-patches.sh` works as-is: new files apply fine with `patch -p1`, and its reverse-dry-run makes the series idempotent. One caveat: a 0035 failure after a `repo sync` now means resolving an 8k-line patch by hand. Keep the per-commit branch so it can be re-squashed rather than hand-edited.
2. **Fork the projects** (`frameworks/base`, `libcore`, `bionic`) in a local manifest pointing at a KaeruOS branch. Rebasing becomes plain `git rebase`, but this breaks from how the ROM works today. Reconsider if upkeep (§4) turns out heavy.

`packages/apps/GmsCompat` should come in through `.repo/local_manifests/` pinned to a commit, not as a patch: it's a whole new project.

**Note:** the patch series always applies, whatever `FROGGER_GAPPS` is set to. ~~gmscompat stays dormant unless a package with a pinned Google cert is installed, so `none` builds are unaffected at runtime.~~ **Corrected in §8d:** the client-side layer calls `GmsCompatLib.init()` in every app that carries the Play-services client library, so the framework patches must ship together with the `GmsCompatLib` package, in every build mode. The same holds for `sideload` builds, with one condition: GrapheneOS disables the layer for **privileged** GMS (`GmsCompat.isEnabledFor(packageId, isPrivileged)`), so privileged NikGapps installs keep their current behaviour. Expect a few KB of dex growth in `framework.jar` and `services.jar`. **Resolved in §9c:** patch 0074 makes the framework skip gmscompat when `GmsCompatLib` is missing, so the framework patches no longer need the lib in non-sandboxed builds.

### 3b. A `FROGGER_GAPPS ?= sandboxed` mode

Today the selector lives in **`BoardConfig.mk:296-325`**, with validation, the ext4 headroom for `sideload` and the `vbmeta --flags 3` at `:503`, and in **`lineage_FroggerPro.mk:22-26`** (`gms` → `WITH_GMS`). `device.mk` has nothing GApps-specific beyond `FroggerSafetyCenterOverlay` (`:443`). Proposed changes:

```make
# BoardConfig.mk: accept the new value
$(if $(filter-out none sideload gms sandboxed,$(FROGGER_GAPPS)),\
    $(error Invalid FROGGER_GAPPS=…; expected none, sideload, gms, or sandboxed))
# sandboxed falls through to the EROFS branch (no reserved headroom, no --flags 3)

# device.mk
ifeq ($(FROGGER_GAPPS),sandboxed)
PRODUCT_PACKAGES += GmsCompat GmsCompatLib GmsCompatConfig
# keep FroggerSafetyCenterOverlay (GmsCore still posts AdvancedProtection)
endif
```

- **No GApps zip at all.** The user installs GmsCore, GSF (no longer required on 17), and the Play Store as **regular user apps**. GrapheneOS gets them from its own App Store mirror. We would either point users at Google's APKs (they must carry the pinned Google cert, §3c) or mirror them on our F-Droid/R2 repo (`publish-fdroid-r2.sh`). Mirroring Google's APKs raises licence and redistribution questions; check before doing it.
- `sandboxed` and `sideload` are **mutually exclusive**. A sandboxed build stays EROFS with full AVB and cannot take a GApps zip.
- Consider whether GmsCompat belongs in **every** build (as GrapheneOS ships it), with `sandboxed` only as the documented default. That turns it into a runtime choice and avoids another build variant. It costs about 3 APKs in `/system_ext` or `/product`.

### 3c. Signing and cert pinning

1. **Google certs are pinned in system_server.** `PackageExtInit.getPackageId()` gives a package its `PackageId` (GMS_CORE, PLAY_STORE, G_SEARCH_APP, …) only when its signing certificate SHA-256 is one of three Google certs (the "bd32" 2020 RSA cert plus the two 2008 MD5withRSA certs) **and** its versionCode meets a floor (GmsCore ≥ `21_00_00_000`). All gmscompat behaviour is keyed on `PackageId`, never on package name alone. A re-signed or patched GmsCore (microG, Vanced-style builds) is treated as an ordinary app. Take this code verbatim.
2. **`gmscompat_lib` key.** `GmsCompatLib` is `certificate: "gmscompat_lib"` and is loaded into **every** GMS-client app process with `CONTEXT_INCLUDE_CODE | CONTEXT_IGNORE_SECURITY`. Its integrity rests entirely on being a system package. We need a new key pair `vendor/lineage-priv/keys/gmscompat_lib.{pk8,x509.pem}` (made with `make_key.sh`, kept with the other private keys) and an entry in `keys.mk`. For `sign_target_files_apks` flows, also add GrapheneOS's one-line key mapping (`f040dcf2f6`). Never ship the dev variant (`726e8b2575`) on user builds.
3. **The config holder is updated over the air.** GrapheneOS pushes `app.grapheneos.gmscompat.config` through its App Store roughly every 2 weeks (version 179 as of 2026-11-09). It is a system-app update, so PackageManager requires **our** signature. GrapheneOS's builds will not install on our devices. We must build, sign (with `releasekey` or a dedicated key) and publish our own config-holder updates, for example through the existing OTA or F-Droid pipeline. This is the main ongoing chore (§4).
4. **GmsCompat app** has no `certificate:` line, so it gets our `releasekey`. It needs `UPDATE_AND_INVALIDATE_PERMISSION_STATE`, a signature permission added by prerequisite `ae04aec5f5`. It is fine as-is.
5. **Interaction with Play's own self-update.** Play Store and GmsCore self-update as normal apps through the `PackageInstaller` hooks (`PackageInstallerSession` +65, `PlayStoreHooks`). The cert pin carries over across updates.

---

## 4. Upkeep

**How often GrapheneOS changes it** (branch `17`, 2026):

- **Framework squash.** `ce631ecf96` is re-squashed at each major rebase. The previous squash points listed in its message are 2025-02, 2025-06, 2025-08, 2026-03 and 2026-07: **about every 3–5 months.** Between squashes there are about 2–10 `gmscompat:` follow-ups a month (14 between July and October 2026).
- **libcore / bionic / Connectivity.** About one or two commits per quarter.
- **GmsCompat app repo.** 100 commits from 2026-02-04 to 2026-11-10, about **10 a month**, peaking at 23 in October. Much of that is config-holder bumps and toolchain updates.
- **Config holder.** A new version **about every 2 weeks**.

**What breaks when Play Services updates.** GmsCore ships about weekly, with server-side Phenotype flags flipping in between. A typical failure is a new code path that calls a privileged API. On unprivileged GMS that means a `SecurityException`, which crashes the module and sends a GmsCompat notification. It is fixed by a new `StubDef` entry or flag override in `gmscompat_config`, with no OS rebuild, which is exactly why the config holder exists. Less often, GmsCore needs a framework hook. Examples from 2026: the IThirdPartyPayService crash, foreground-service types, and the freezer fix. Those need an OS update. Major Android QPRs also tend to need a fresh rebase of B and C.

**Our cost.** Re-sync the config holder about twice a month (an hour to diff upstream `gmscompat_config`, bump, sign and publish). Pick framework follow-ups monthly with the security patch release (half a day to a day). Rebase onto GrapheneOS's new squash at each Lineage QPR bump (2–4 days). **Overall about 1–2 days a month.** The process is mechanical as long as GrapheneOS and Lineage stay on the same AOSP drops. If Lineage lags or leads by a QPR, the rebase costs more.

---

## 5. Alternatives

| Option | What it is | Privilege | Play Integrity (Nothing 4a Pro, custom ROM) |
|---|---|---|---|
| **Today: privileged GApps** (`sideload`, NikGapps-omni) | GmsCore, GSF and Play as `/product/priv-app`, `gmscore_app` domain | Full: privileged permissions, can't revoke location and the like | Bootloader unlocked, AVB `--flags 3` → `MEETS_BASIC_INTEGRITY` at best. Since Google moved verdicts to hardware attestation, an unlocked or self-signed boot fails `DEVICE`, and `STRONG` is never possible. Spoofing (PIF-style props) is cat-and-mouse and ill-suited to a "security OS". |
| **Sandboxed (this report)** | Play as `untrusted_app` user apps plus gmscompat shims | Same as any app; every permission revocable | **About the same as today**: `BASIC` at most, never `DEVICE`/`STRONG` (not a Google-certified build). Relocking with our AVB key (yellow state, R7) doesn't help Play Integrity, but apps that use the **Android hardware attestation API directly** can allowlist our key, as banks do for GrapheneOS. Optionally port GrapheneOS's per-app "block Play Integrity API" switch (J). |
| **LineageOS-for-microG style** | microG GmsCore (open-source re-implementation) as priv-app, plus a **signature-spoofing** framework patch (~100–200 lines in `PackageManagerService` / permission code, restricted to `org.microg.gms`) | microG is privileged, but it is small and auditable | **No real Play Integrity.** microG's DroidGuard emulation can sometimes get `BASIC` for SafetyNet-era checks; apps that need `DEVICE` fail. FCM push, maps tiles and location work. Paid Play apps and some Google sign-ins are flaky. |

> **Correction (from the trial, §7):** LineageOS 24.0 **already ships** microG signature spoofing: `frameworks/base` `198fa72864` "Allow signature spoofing for microG Companion/Services", now in `core/java/com/android/internal/content/MicrogUtils.java`. It only spoofs for `com.google.android.gms` / `com.android.vending` signed with the real microG key, and **only on debuggable builds** (`MicrogUtils.isDebuggable()`). On our `user` build it is off. The microG option is therefore a small patch lifting the `isDebuggable()` gate behind a build flag (about 0.5 day), not a 100–200-line spoofing patch. The estimate below is too high.

**As a stop-gap**, microG is the quickest de-Googled option: about 2–4 days to write the spoofing patch as `0034`, wire a `FROGGER_GAPPS=microg` prebuilt, and test. It doesn't give users real Play Services, though, and LineageOS-for-microG's patches target their own builds, not 24.0 directly. On reflection the better interim step is probably **nothing new**: ship today's `sideload` mode, put the sandboxed port on the roadmap, and skip a microG detour that users would later have to migrate away from.

---

## 6. Recommendation

**Do it in phases, taking the code from GrapheneOS's `17` branch while both trees share the `94b4c163b7` base.** Every phase ends with a build and a flash run by the maintainer; nothing here starts a build.

| Phase | Work | Effort |
|---|---|---|
| **0. Setup** | Local branches of frameworks/base, libcore, bionic, Connectivity, Permission and AppSearch. Add GrapheneOS remotes (`git fetch` only). `make_key.sh gmscompat_lib`. Local manifest entry for `packages/apps/GmsCompat`. | 0.5 d |
| **1. GrapheneOS infra (A)** | Cherry-pick gosps, extsettings, AppSwitch base, PackageHooks, PackageExt/PackageId/AppInfoExt and the plumbing commits. Trim or stub the Storage/Contact Scopes parts. Get `framework` and `services` compiling (`m framework services` when the maintainer runs it). Our Kotlin typecheck shortcut does not cover framework Java. | **4–6 d** |
| **2. gmscompat framework (B + C)** | Pick `ce631ecf96` and the 14 follow-ups. Hand-merge about 5–8 hunks (ActivityStarter, Settings, PackageManager, DownloadManager, SystemServer). Regenerate API txt files. | **3–5 d** |
| **3. Modules (D–F, I)** | libcore and bionic dynamite pieces, Connectivity/Permission/AppSearch stubs, seapp_contexts tidy-up, prop contexts. | 1–2 d |
| **4. App and integration (G, H, K)** | GmsCompat, Lib and Config build. LogViewer stub. Config holder as a Soong `android_app` built from `gmscompat_config`. The `FROGGER_GAPPS=sandboxed` makefile mode. DCL allowlist for pinned GMS in 0026. Export patches 0034–0041. | 2–3 d |
| **5. Device bring-up and test** | Clean flash, install GmsCore + Play as user apps, sign-in, FCM push, Play install/update, location, Dynamite clients (Maps SDK apps), backup, a banking app, Android Auto (optional). Run with `restrict_dcl` on and off. Check RyuHeart flows, since GMS no longer has implicit privileged access. | **3–5 d** |
| **Total to v1** | | **about 13–21 d** |
| Ongoing | Config-holder re-sync twice a month, monthly framework follow-ups, rebase at each QPR | **about 1–2 d/month** |

**Main risks**

1. **Trimming the infrastructure (phase 1).** gosps and ext are designed for GrapheneOS's whole feature set. Pulling them in partially is where most of the unknown effort lies. Mitigation: take them whole first, then trim.
2. **Drift between Lineage and GrapheneOS.** The shared AOSP base is the whole cost advantage. If Lineage 24.0 moves to a new QPR before GrapheneOS does, or the reverse, the next rebase becomes a real port. Plan rebases around matching AOSP tags.
3. **Owning the config holder.** We can't reuse GrapheneOS's signed config updates. If we stop shipping them, GmsCore regressions turn into crash notifications for users. This needs someone assigned to it.
4. **Our hardening vs. GMS.** `restrict_dcl` in patch 0026, hardened_malloc (0021/0022, which GrapheneOS also runs, so it's low risk) and the tier-2 sepolicy (0028) are untested with unprivileged GMS.
5. **User expectations about Play Integrity.** Sandboxing improves privacy and control, not attestation. Document it clearly.
6. **Redistribution.** Don't mirror Google APKs without checking the terms. Point users at the Play-signed APK sources and let the cert pin enforce authenticity.
7. **Licensing and credit.** GrapheneOS code is Apache-2.0/MIT. Keep authorship (`git format-patch` preserves `From:`) and add a credits line in Settings, as patch 0020 does for contributors.

**Suggested next step:** phase 0 plus a one-day spike. Pick A and B onto a throwaway frameworks/base branch and count the real conflicts. That firms up the phase 1–2 estimate before committing to the rest.

---

## 7. Trial results (2026-12-09)

*Phase 0, minus `make_key.sh`, plus the conflict spike. No build, no keys, nothing committed or pushed.*

### 7a. What was run, and a change of method

- **Remotes.** Added remote `grapheneos` (with `--no-tags`) to `frameworks/base`, `libcore` and `bionic`. Fetched only `+refs/heads/17:refs/remotes/grapheneos/17`. Fetched tips: frameworks/base `15b24f01adaf`, libcore `2804897a144`, bionic `e93ce4851`.
- **No worktrees.** Creating `git worktree add -b gmscompat-trial …` was **refused by this session's permission guard**, twice. I did not work around it with a clone.
  - Every pick was simulated instead with **`git merge-tree --write-tree --merge-base <pick>^ <current-tree> <pick>`**. This is the same three-way merge `git cherry-pick` performs, but it runs in memory and chains tree to tree. No branch, index, worktree or checkout is touched.
  - The only side effect: unreferenced loose objects in each project's object store, which `git gc` prunes.
  - Main checkouts afterwards: unchanged (frameworks/base HEAD `a50a09ec6066`, 7 dirty files from our patch series; libcore `4ebfb391ee0`, clean; bionic `ff3bb0415`, 8 dirty files). No branches. One worktree each (the original).
- **Placement note.** The suggested worktree path `../frameworks-base-gmscompat-trial` would sit inside `frameworks/`. Soong would pick up its `Android.bp` files and break the next build with duplicate modules. Any future real worktree must live **outside** the source tree, e.g. `/home/reaper/frogger/gmscompat-trial/`.
- **How picks were chosen.** The 19 `gmscompat:` commits on GrapheneOS `17` give **B**. **A** is the dependency closure: any file a pick modifies that doesn't exist at our base pulls in the GrapheneOS commit that created it, recursively. That gave 9 infra commits (pass 1/2).
  - Pass 3 added 9 commits that only showed up as context conflicts but are real code dependencies: `c35f173a11` special runtime permissions, `2e27682d05` PackageHooks, `52a143cb64` ContentProvider redirect, `3b6c22da25` missing-Gservices guard, `6d7b15abad` `ContentResolver.getContext()`, `445380e2c8`, `803788883f`, `4f71ec42cc`, `927469654d`.
- **Artefacts.** Scripts, pick lists and per-pass JSON results are in the shared notes folder: `~/.config/Claude/side-session-notes/local_f7ede3ae-…/gmscompat-trial/`.

### 7b. Counts (frameworks/base, onto Lineage HEAD `a50a09ec6066`)

| Pass | Pick set | Clean | Auto-merged | Conflict | Notes |
|---|---|---|---|---|---|
| 1: strict skip-on-conflict (as briefed) | 28 (A 9 + B 19) | 3 | 5 | **20** | **The cascade makes this misleading.** `4e2e1b45a7` extsettings conflicts only in `core/api/system-current.txt` (a generated API file). Skipping it removes `ExtSettings.java`, which knocks out `38e9327d88`, which knocks out `92237d7768` and `ce631ecf96`, and then 16 follow-ups that modify files `ce631ecf96` would have created. Of the 20, **16 are "needs an earlier skipped commit"**, not real conflicts. |
| 2: record, then carry on with the GrapheneOS side of conflicting hunks (`-X theirs`) | 28 | 15 | 8 | 5 | 13 hunks; 2 from Lineage |
| **3: pass 2 plus 9 semantic predecessors** | **37** | **18** | **15** | **4** | **11 hunks in 9 files; 2 hunks from Lineage changes, 9 from GrapheneOS commits we don't take** |

Pass 3 ends with the merged tree `9d633e4d3c`: **220 files, +13,632 / −99 against our HEAD.** The pick set itself is +14,296 / −813.

Most notably, every one of the 18 Lineage-modified files flagged in §2 (`ActivityStarter`, `Settings`, `PackageManager`, `DownloadManager`, `SystemServer`, `Binder`, …) **merged automatically**, except `AppsFilterImpl`.

### 7c. Conflict table (pass 3)

| Pick | File | Hunks | Cause | What it is | Effort |
|---|---|---|---|---|---|
| `927469654d` first-party app source | `core/java/android/util/PackageUtils.java` | 1 | GrapheneOS predecessor not taken | GOS adds `isSystemPackage()` / `filterNonSystemPackages()` helpers next to an absent earlier GOS block. Take theirs. | trivial |
| `ce631ecf96` gmscompat core | `core/java/android/app/ActivityThreadHooks.java` | 1 | Storage Scopes (`c3783c2c35`), not taken | Import of `StorageScopesAppHooks`. Drop that line. | trivial |
| 〃 | `core/java/android/app/WallpaperManager.java` | 2 | Storage Scopes, not taken | GmsCompat fallback block next to a Storage Scopes block. Keep the GmsCompat part, drop the Storage Scopes part. | trivial |
| 〃 | `core/java/android/content/pm/AppPermissionUtils.java` | 1 | Storage Scopes, not taken | Imports. Drop `StorageScopesAppHooks`. | trivial |
| 〃 | `services/core/java/com/android/server/pm/AppsFilterImpl.java` | 1 | **Lineage** (`MicrogUtils.isMicrogSigned`) | Force-queryable condition: Lineage `isForceQueryable() && isMicrogSigned()` vs GOS `isGmsApp`. Keep both (`\|\|`). | small |
| 〃 | `services/core/java/com/android/server/pm/ext/PackageHooksRegistry.java` | 2 | eUICC/Pixel GOS commits not taken | `switch` cases: drop the `EuiccSupportPixel` / `EuiccGoogle` cases, keep `Gsf`, `GCarrierSettings`, `AndroidAuto`, `GmsCore`. | trivial |
| `836955e8b7` dev test packages | `core/java/android/ext/PackageId.java` | 1 | `e1ef271515` (system keyboard), not taken | Constants. Keep the `GMSCOMPAT_TEST_PACKAGE_*` ids, drop `SYSTEM_KEYBOARD`. | trivial |
| 〃 | `services/core/java/com/android/server/pm/AppsFilterImpl.java` | 1 | **Lineage** (+ the line resolved above) | `isEnabledFor()` signature change. Re-apply on top of the merged line from `ce631ecf96`. | small |
| `b75a554f7f` RPC → bindings | `services/core/java/com/android/server/pm/ext/PackageHooksRegistry.java` | 1 | Pixel Camera Services / Pixel Health GOS commits, not taken | `switch` cases. Drop the Pixel cases. | trivial |

**Verdict: no big conflicts.** All 11 hunks are 1–14 lines (imports, `switch` cases, constants, one `||` condition). Resolving them by hand is under half a day.

### 7d. Gaps the conflict count doesn't show

Found by scanning the merged tree for imports with no source file. Generated classes (aconfig `Flags`, `FrameworkStatsLog`, protos, APEX classes) were filtered out as noise.

1. **`com.android.internal.app.StorageScopesAppHooks`** is imported by `ActivityThreadHooks` and `AppPermissionUtils`. Delete the references; Storage Scopes is out of scope.
2. **`com.android.server.os.nano.AppCompatProtos`** is used by `services/.../ext/AppCompatConf.java` and `pm/ext/PackageExt.java`. `38e9327d88` adds `:app_compat_config_proto-src` to `proto/Android.bp` and an `AppCompatConfig` lib to `services/Android.bp`. Both come from **another GrapheneOS project not in our tree** (its AppCompatConfig repo). Either add that project to the local manifest, or stub `AppCompatConf` so it returns "no per-app compat config". This is a new item for phase 1, about 0.5–1 day.
3. **API files.** `core/api/system-current.txt` and `module-lib-current.txt` conflicts were taken from GrapheneOS. They must be regenerated with the API-update target, run by the maintainer, because the first `m` will otherwise fail on API lint.
4. Anything else only a compile will show. The trial checks textual merge and imports, not types or method signatures. 220 files touched means expect a few more compile fixes in phase 1–2.

### 7e. libcore and bionic

| Project | Base relation | Picks | Result |
|---|---|---|---|
| libcore (our HEAD = merge-base with GOS `17`, 0 local commits) | GOS is 14 commits ahead | `12d32f399a` Dynamite, `cf133d4436` Arrays.asList hook, `be4788555d` IoBridge.open hook, `ffe148abed` fixup | **4/4 auto-merged, 0 conflicts** (context from other GOS commits, merged automatically) |
| bionic (2 local commits ahead of the merge-base) | GOS is 56 commits ahead | `5d122e2c2d` linker zip-by-fd, `e93ce48518` fixup | **2/2 clean** |

Our bionic patches 0022–0024 (applied in the working tree) touch `libc/` only, so they don't interact with `linker/linker.cpp`.

### 7f. Revised phase 1–2 estimate

| Phase | Was (§6) | Now | Why |
|---|---|---|---|
| 1. GrapheneOS infra (A, now 18 commits) | 4–6 d | **2–3 d** | Infra applies with 1 trivial conflict. The remaining work is the AppCompatConfig proto/module (0.5–1 d), Storage Scopes stripping, API regeneration, and first-compile fixes. |
| 2. gmscompat framework (B, 19 commits) | 3–5 d | **1.5–3 d** | 10 trivial hunks plus 2 small Lineage hunks (`AppsFilterImpl`, where the microG force-queryable check sits alongside gmscompat's). Compile and fix loop. |
| 3. Modules (libcore/bionic part) | 1–2 d | **0.5–1 d** | libcore and bionic apply cleanly. Connectivity, Permission and AppSearch are not trialled yet. |
| **Total to v1 (phases 0–5)** | 13–21 d | **about 9–15 d** | Phases 4–5 are unchanged (2–3 d and 3–5 d). |

The main remaining risk has moved from merge conflicts to **compile closure**: hidden type dependencies on GrapheneOS commits outside the 37. Only the maintainer's first `m framework services` will show those.

### 7g. Trial leftovers and how to remove them

No worktrees or branches were created, so there is nothing to `git worktree remove` or `git branch -D`. To undo the trial completely (remote, its fetched refs, and the unreferenced objects), run from the tree root:

```bash
cd /home/reaper/frogger/android/lineage-24.0 && for r in frameworks/base libcore bionic; do git -C "$r" remote remove grapheneos; done
```

Optionally prune the unreferenced loose objects afterwards. `git gc` would also do this on its own after the default two-week expiry:

```bash
cd /home/reaper/frogger/android/lineage-24.0 && for r in frameworks/base libcore bionic; do git -C "$r" gc --prune=now --quiet; done
```

If a real cherry-pick worktree is wanted later (for phase 1 itself), the user has to allow it, since this session's guard blocked it. Use a path **outside** the source tree:

```bash
git -C /home/reaper/frogger/android/lineage-24.0/frameworks/base worktree add -b gmscompat-trial /home/reaper/frogger/gmscompat-trial/frameworks-base HEAD
```

Removal:

```bash
git -C /home/reaper/frogger/android/lineage-24.0/frameworks/base worktree remove /home/reaper/frogger/gmscompat-trial/frameworks-base && git -C /home/reaper/frogger/android/lineage-24.0/frameworks/base branch -D gmscompat-trial
```

---

## 8. Port progress (2026-12-09)

*Phases 0–2 and the libcore/bionic part of phase 3 are done. **Not compiled, not flashed.** Nothing pushed, no keys made, nothing committed in the main checkouts or in frogger-build.*

### 8a. Where things are

| Project | Worktree (branch `gmscompat-port`) | Base commit | Port commits | Exported as |
|---|---|---|---|---|
| frameworks/base | `/home/reaper/frogger/gmscompat-port/frameworks-base` | `caf9fd06fade` "frogger patch series base" = Lineage HEAD `a50a09ec6066` + our patches 0017/0026/0027/0031/0032 | 40 (`caf9fd06fade..7e7a6cd693b4`) | `patches-gmscompat/0034–0073` |
| libcore | `/home/reaper/frogger/gmscompat-port/libcore` | `4ebfb391ee0` (none of our patches touch libcore) | 4 (`..c548fa2f0f2`) | `0074–0077` |
| bionic | `/home/reaper/frogger/gmscompat-port/bionic` | `7fbc57f16` "frogger patch series base" = HEAD `ff3bb0415` + 0022/0023/0024 | 2 (`..ad24325e7`) | `0078–0079` |

- **Base commits.** Each base was made by applying our patches with `patch -p1 --forward`, after a dry run, exactly as `apply-patches.sh` does. The result is byte-identical to the main checkouts' current working-tree state.
- **Port commits.** 37 of the frameworks/base commits plus all libcore and bionic ones are `git cherry-pick -x`: GrapheneOS authorship kept, `(cherry picked from commit …)` trailer present. Committer identity is the frogger-build one, passed per command (no git config written).
- **Export.** 46 patches in `frogger-build/patches-gmscompat/`, with a README giving order, apply loop and patch list. `apply-patches.sh` does not see that folder.
- **Verification.** In a scratch copy of every touched file at the base state, all 46 patches apply in order with `patch -p1 --forward`, **no fuzz**. The result is **byte-identical** to the three port branches.

### 8b. What's applied (frameworks/base)

- **0034–0050: GrapheneOS infrastructure, 17 commits.** The 9 closure commits from §7 plus the 8 found in pass 3 (all but `52a143cb64`, which lands at 0052).
- **0051: gmscompat core** (`ce631ecf96`).
- **0052: ContentProvider redirect** (`52a143cb64`).
- **0053–0070: the 18 gmscompat follow-ups.**
- **Three additions found by the gap scan:**
  - **0071** `4e8c036fae` AppSwitch base class (175 lines, one new file). `AswBlockPlayIntegrityApi` extends it, and the phase-4 GmsCompat app will use it.
  - **0072** **KaeruOS stub of `AppCompatConf`**: see 8c.
  - **0073** `d33693e15e` `BinderWrapper`. `HybridBinder` (from 0051) extends it.

Total: 221 files, **+13,679 / −98** against the base.

### 8c. How each conflict was resolved

| Patch | Upstream | File | Resolution |
|---|---|---|---|
| 0040 | `927469654d` | `core/java/android/util/PackageUtils.java` | Kept only this commit's own `getFirstPartyAppSourcePackageName()`. Dropped the `isSystemPackage()` / `filterNonSystemPackages*()` helpers, which belong to an unported predecessor. **Added `import android.content.Context;`**, which upstream got from that predecessor. |
| 0051 | `ce631ecf96` | `core/java/android/app/ActivityThreadHooks.java` | Kept the `GmsHooks` import, dropped `StorageScopesAppHooks`. |
| 0051 | 〃 | `core/java/android/content/pm/AppPermissionUtils.java` | Same. |
| 0051 | 〃 | `core/java/android/app/WallpaperManager.java` (2 hunks) | Kept the `GmsCompat.isEnabled()` default-wallpaper fallbacks, dropped the Storage Scopes fallbacks. |
| 0051 | 〃 | `services/core/java/com/android/server/pm/AppsFilterImpl.java` | **Kept both checks:** Lineage `\|\| (newPkg.isForceQueryable() && isMicrogSigned(newPkg))` then gmscompat `\|\| isGmsApp`. |
| 0051 | 〃 | `services/core/java/com/android/server/pm/ext/PackageHooksRegistry.java` (2 hunks) | Kept the `GsfParsingHooks`, `GCarrierSettingsHooks`, `AndroidAutoHooks` and `GmsCoreHooks` cases. Dropped `EuiccSupportPixel` / `EuiccGoogle` (Pixel-only, not ported). |
| 0060 | `836955e8b7` | `core/java/android/ext/PackageId.java` | Kept `GMSCOMPAT_TEST_PACKAGE_1..3`. Dropped `SYSTEM_KEYBOARD` (unported `e1ef271515`, unused). |
| 0060 | 〃 | `AppsFilterImpl.java` | Took upstream's new `isEnabledFor(packageId, isPrivileged)` line. That conflict was against 0051's own line, not Lineage's; the microG check is untouched. |
| 0061 | `b75a554f7f` | `AppPermissionUtils.java` | Added the `GmsCompatConfig` import only. Dropped the `ContactScopes` / `StorageScopesAppHooks` imports. |
| 0061 | 〃 | `PackageHooksRegistry.java` | `getHooks()` switch is left with only `default`. As upstream does, GMS_CORE, G_CARRIER_SETTINGS and ANDROID_AUTO move into `GmsCompatPackageHooks.maybeGet()`; the Euicc and Pixel cases are dropped. |

That's 11 conflict hunks plus 1 extra import, matching the §7c forecast. libcore (4) and bionic (2) picked with no conflicts.

### 8d. Gap handling and known risks

**Gaps closed**

- **Storage Scopes / Contact Scopes.** Every code reference was dropped in the resolutions above. A grep for them over all 221 port files now finds only `GosPackageState` data setters (`setStorageScopes` / `setContactScopes` byte fields, harmless) and their `system-current.txt` lines.
- **`AppCompatConf` stubbed (0072), by choice.** The GrapheneOS AppCompatConfig project (`:app_compat_config_proto-src` plus the `app.grapheneos.AppCompatConfig` config-holder APK) was **not** added.
  - `AppCompatConf` keeps its API, but `init()` only logs and `get()` always returns null: "no per-app compat config".
  - A nested `AppCompatConf.CompatConfig` (one field, `compatChanges`) replaces the proto type in `PackageExt`.
  - The `:app_compat_config_proto-src` entry in `proto/Android.bp` and the `"AppCompatConfig"` entry in `services/Android.bp` `required:` are removed.
  - Effect: `AppInfoExt` never carries compat-change bits. That only matters for GrapheneOS's hardening-relaxation configs, which we don't use.
- **Unresolved-symbol scan**, three checks:
  1. Imports in all 221 port files, against every source file in the worktree: nothing unresolved in `android.ext`, `com.android.internal.gmscompat`, `server.ext`, `pm.ext` or GosPackageState. What remains is annotations and generated classes from other modules.
  2. Every class added anywhere on GrapheneOS `17` that is absent here, grepped in our added lines: found `BinderWrapper`, now picked (0073). Rerun: none.
  3. `R.string/bool/array/integer` references in added lines: all 3 exist.
  - The GrapheneOS staging resource ranges (`public-ext.xml`, top `0x…f000` of each AOSP staging block) don't collide with anything Lineage defines.

**Known compile risks**, which only `m` will show:

1. **Method-level dependencies** on unported GrapheneOS commits. The scans see classes, not methods or signatures. Expect a few "cannot find symbol" errors in `framework-minus-apex` and `services`. Fix each by porting the one method, or picking the commit and re-exporting.
2. **API files.** GrapheneOS's additions to `core/api/system-current.txt`, `module-lib-current.txt`, `test-current.txt` and libcore's `api/module-lib-current.txt` came in with the picks. Lineage-side ordering or flag differences will fail `checkapi` until `m update-api` runs. Its output must be captured as a new patch (0080) so the series stays reproducible.
3. **Kotlin permission service.** Special runtime permissions (0049) edits `services/permission/.../AppIdPermissionPolicy.kt` and `PermissionService.kt`. Lineage changes there aren't covered by the trial.
4. **Lint / hidden-API.** New `@SystemApi` / `@hide` surface can trip Metalava lint or the hidden-API flags in `services` and `framework`. Usually fixed by `update-api` or by adding entries to `lint-baseline.xml`.
5. **Semantic, not compile.** `ActivityStarter`, `Settings`, `PackageManagerService` and `SystemServer` merged automatically next to Lineage changes. They compile-merge, but their behaviour is unreviewed.

**Runtime risk, important.** `GmsCompat.maybeEnable()` (0051) calls `GmsCompatLib.init()` in **every app process that has `com.google.android.gms.version` metadata**, which is most Play-library apps, whether or not Play is installed. `init()` throws `IllegalStateException` when `app.grapheneos.gmscompat.lib` isn't installed.

**Superseded by §9c (patch 0074): builds with the whole series are safe to flash in every mode.** ~~So: do not flash a build containing 0034–0073 until phase 4 adds `GmsCompatLib` (and `GmsCompat`) to `PRODUCT_PACKAGES`, in every `FROGGER_GAPPS` mode.** Compile-checking is safe. (Alternative: a small KaeruOS guard that skips client compat when the lib package is missing, to decide in phase 4.)~~

Also still open from §2: the `restrict_dcl` interaction with patch 0026. *(Handled in §9f.)*

### 8e. First compile check (to run by hand)

> **Superseded by §9h**, which has the current patch range (0034–0097), the GmsCompat placement step and the API patch number (0099, since 0080 is now taken).

Applying the patches changes the main checkouts, so this is the maintainer's step. From a fresh shell:

1. Apply 0034–0079 on top of the existing series. Run `patches/apply-patches.sh` first if it isn't already applied.

```bash
cd /home/reaper/frogger/android/lineage-24.0 && for p in frogger-build/patches-gmscompat/00*.patch; do patch -p1 --forward --dry-run -s < "$p" >/dev/null && patch -p1 --forward -s < "$p" && echo "APPLIED $(basename "$p")" || { echo "FAILED $(basename "$p")"; break; }; done
```

2. Snapshot the API files **after** step 1. The patches already change `core/api/*.txt`, so `git diff` against HEAD would copy those changes into 0080 a second time:

```bash
cd /home/reaper/frogger/android/lineage-24.0 && rm -rf /tmp/api-before && mkdir -p /tmp/api-before && cp -a --parents frameworks/base/core/api libcore/api /tmp/api-before/
```

3. Set up the environment as CLAUDE.md does, minus `brunch`, then regenerate the API files. `update-api` rewrites `frameworks/base/core/api/*.txt` and `libcore/api/*.txt`.

```bash
cd /home/reaper/frogger/android/lineage-24.0 && export USE_CCACHE=1 CCACHE_EXEC=/usr/bin/ccache RELEASE=RELEASE && source build/envsetup.sh && breakfast FroggerPro user && m update-api
```

4. Compile-check the changed Java and native code without a full image: framework and system_server, libcore's Java libraries, and the bionic linker.

```bash
cd /home/reaper/frogger/android/lineage-24.0 && source build/envsetup.sh && breakfast FroggerPro user && m framework-minus-apex services core-oj core-libart linker
```

5. Capture **only** the `update-api` changes as the next patch, by diffing against the step-2 snapshot:

```bash
cd /home/reaper/frogger/android/lineage-24.0 && { cd /tmp/api-before && diff -ruN frameworks/base/core/api /home/reaper/frogger/android/lineage-24.0/frameworks/base/core/api; diff -ruN libcore/api /home/reaper/frogger/android/lineage-24.0/libcore/api; } | sed -E -e 's#^--- #--- a/#' -e 's#^\+\+\+ /home/reaper/frogger/android/lineage-24.0/#+++ b/#' > /home/reaper/frogger/android/lineage-24.0/frogger-build/patches-gmscompat/0080-api-update-after-gmscompat.patch
```

(Reviewed by the main session: the original step 4 used `git diff` against HEAD, which would have duplicated the API hunks the patches already carry.)

If step 4 fails, the compile errors go back into the port worktrees as fix-up commits, and the patches are re-exported. To undo the main-tree changes, run the step-1 loop in reverse order with `patch -p1 -R`.

### 8f. User actions not done here

- **Signing key for phase 4:**

Done 2026-12-08: `gmscompat_lib` exists (4096-bit, subject `O=ReapinOnline, CN=Reaps`, matching releasekey). Don't use `make_key.sh` for it: that wrapper hard-codes the Android sample subject.

  `keys.mk` sets `PRODUCT_DEFAULT_DEV_CERTIFICATE` to this directory, so `certificate: "gmscompat_lib"` resolves here.
- **Phase 4, next round:** the GmsCompat, GmsCompatLib and config-holder apps, the `FROGGER_GAPPS=sandboxed` mode, and the decision on the GmsCompatLib-missing guard. The rest of phase 3 also remains: the Connectivity, Permission and AppSearch picks.
- **Revised remaining effort:** compile-fix loop about 1–2 days, phase 3 remainder about 0.5 day, phase 4 about 2–3 days, phase 5 about 3–5 days.

---

## 9. Phase 4: apps, sandboxed mode, compile check (2026-12-09)

Nothing was built with `m`, nothing pushed, no keys made, no Google APKs downloaded, and the main checkouts under `lineage-24.0/` and `patches/` were not touched. All work is on the port branches and in `frogger-build/patches-gmscompat/`.

### 9a. Where things are now

| What | Where | State |
|---|---|---|
| frameworks/base | worktree `gmscompat-port`, base `caf9fd06fade` | HEAD `49520feb02e3`, 56 commits → patches **0034–0089** |
| libcore | worktree `gmscompat-port`, base `4ebfb391ee0` | HEAD `c548fa2f0f2`, 4 commits → **0090–0093** |
| bionic | worktree `gmscompat-port`, base `7fbc57f16` | HEAD `ad24325e7`, 2 commits → **0094–0095** |
| packages/modules/AppSearch | patch only (GrapheneOS `4a8ffaab44`) | **0096** |
| device/nothing/FroggerPro | patch only | **0097**, `FROGGER_GAPPS=sandboxed` |
| GmsCompat app | `/home/reaper/frogger/gmscompat-port/GmsCompat`, branch `kaeru-17` | upstream `17` @ `dfa825d` (2026-11-09) + 2 KaeruOS commits |

The libcore, bionic and AppSearch patches were renumbered from 0074–0082 because frameworks/base grew (§9e). Verified: all 64 patches apply in order with `patch -p1`, no fuzz and no offsets, and frameworks/base, libcore and bionic come out byte-identical to the branches.

### 9b. GmsCompat app (`kaeru-17`)

- **Package names stay `app.grapheneos.gmscompat*`.** The framework hard-codes them (`GmsCompatApp.PKG_NAME`, `GmsCompatLib.PACKAGE_NAME`, `ConfigUpdateReceiver.CONFIG_HOLDER_PACKAGE`). Renaming them means patching both sides for no user-visible gain.
- **Certificates:** upstream's are kept. `GmsCompatLib` uses `certificate: "gmscompat_lib"`, which resolves to the 2026-12-08 key in `vendor/lineage-priv/keys/` through `PRODUCT_DEFAULT_DEV_CERTIFICATE`. `GmsCompat` and `GmsCompatConfig` use the default (release) key. Nothing in the framework pins the config holder's or the app's certificate. They are system apps, so a user-installed APK with the same name and another key can't replace them.
- **`9d6fc30` (GrapheneOS-only module removed):** the crash notification opened `android.ext.LogViewerApp`, which KaeruOS doesn't have. It now opens a share sheet (`ACTION_SEND`) carrying the config version, package and stack trace, and points to `github.com/dellis495-oss/RyuKaeruOS-FroggerPro/issues`. The import and the logviewer `uses-permission` are gone. The grapheneos.org usage-guide link stays.
- **`1019ccd` (config holder as a Soong `android_app`):** described in §9d.
- **Module dependencies all exist in the tree**, once 0096 is applied: `kotlinx_serialization_core`, `kotlin-serialize-compiler-plugin`, the androidx navigation/preference libs, the SettingsLib modules, `safeparcel-annotation-processor`, `framework-appsearch-safeparcel-sources` and `appsearch_flags_java_exported_lib`.
- **Placement:** `patches-gmscompat/place-gmscompat.sh` clones `kaeru-17` from the local clone into `packages/apps/GmsCompat` (no network). `--remove` takes it out. `gmscompat.xml.template` is the local-manifest version, for after `kaeru-17` is pushed to a fork. Not applied; no fork exists yet.

### 9c. Missing-lib guard: which builds are safe to flash

Patch **0074** (`f7c9659ed1cb`): `GmsCompatLib.isInstalled()` checks for `app.grapheneos.gmscompat.lib` as a system package, and `tryInit()` returns false instead of throwing.

- **GMS processes:** if the lib is missing, `GmsCompat.maybeEnable()` logs `GmsCompatLib is missing, not enabling GmsCompat for <process>` and leaves gmscompat off.
- **Client apps** (anything with the Play-services client library): if the lib is missing, client compat is switched off for that process.
- The other callers of `GmsCompatLib.get()` (`ContextImpl`, `BinderProxy`) already handle null. The one in `GmsHooks` only runs inside an enabled GMS process.

**Result: a build with the whole series is safe to flash in every `FROGGER_GAPPS` mode.** The §3a/§8d warning ("don't flash until phase 4") no longer applies.

- `sideload` and `gms` builds: privileged GMS turns gmscompat off by design (`isEnabledFor(…, isPrivileged)`), and with no lib installed the client side stays off too. Behaviour should match today.
- `none` builds: same as above, no Google code anywhere.
- `sandboxed` builds: need the GmsCompat placement and 0097, otherwise the lib isn't in the image and sandboxed Play simply won't work. That fails safe, with no crash.

"Safe" here means no known crash path. The automatic merges listed in §8d item 5 (`ActivityStarter`, `Settings`, `PackageManagerService`, `SystemServer`) still have unreviewed behaviour. The first flash should be a build you can roll back from.

### 9d. Config holder and who refreshes it

GrapheneOS ships its config (`gmscompat_config`, a text file of flags, stubs and hook rules) in a separate config-holder APK and updates it through its own app repository. KaeruOS devices can't use that APK: it's signed with GrapheneOS's key and named the same as our system app.

- **Build (`1019ccd`):** `GmsCompatConfig` is an `android_app` in the root `Android.bp`.
  - `manifest: config-holder/soong/AndroidManifest.xml` sets package `app.grapheneos.gmscompat.config`, `hasCode=false` and versionCode **179**, matching upstream's Gradle `versionCode`.
  - The `gmscompat_config` file goes in as a `java_resources` root entry, where `GmsCompatConfigParser` reads it from the APK (`ZipFile.getEntry("gmscompat_config")`).
  - Soong only packages `java_resources` when the module has a dex jar, so a one-class `Placeholder.java` is compiled in. Optimize and dex_preopt are off.
  - `GmsCompat` lists it in `required:`, and 0097 adds it to `PRODUCT_PACKAGES` as well.
- **Who:** the ROM maintainer.
- **When:** twice a month, before each ROM release, and whenever a Play services update breaks something on the device.
- **How:**

  ```bash
  /home/reaper/frogger/android/lineage-24.0/frogger-build/patches-gmscompat/resync-gmscompat-config.sh
  ```

  1. Fetches GrapheneOS `17` and prints the new upstream commits.
  2. Prints a `diff --stat` of any upstream change **outside** the config. Those need a look, because app code may rely on framework changes the port doesn't have.
  3. Rebases the KaeruOS commits of `kaeru-17` onto upstream.
  4. Copies the Gradle versionCode into the Soong manifest and commits the bump.
  5. It doesn't push or build. Afterwards, run `place-gmscompat.sh` (or `repo sync`) and rebuild.
- **Reaching devices:** config changes only reach phones in the next OTA. There is no out-of-band channel. A versionCode bump is needed so PackageManager sees the new APK as an update. The script keeps the two versionCodes in step.

### 9e. Compile check (javac/kotlinc, no `m`)

**Method.** The prebuilt `javac` (JDK 21) and `external/kotlinc` (2.2.0) were run against the jars from the last build (`out/`, 2026-12-05). The classpath and `--system` modules were copied from the real `framework-minus-apex` and `services.core.unboosted` rules in the ninja files. Inputs:

- Every Java file the port changes or adds: 154 in framework, 58 in services, 6 in libcore.
- AIDL stubs regenerated with `out/host/linux-x86/bin/aidl`.
- The patched libcore classes, layered into `java.base` with `--patch-module`.
- Annotation-processor outputs (`UserManagerCache`, `SystemFeaturesMetadata`) taken from the last build.
- Copies of the generated `android.Manifest`, `com.android.internal.R` and `android.os.Flags`, with the new permissions, the 2 new resource IDs and `isDevBuild()` added. These stand in for what `aapt2` and `aconfig` will generate from the patched XML.

**Gaps it found, now fixed on the branch and re-exported:**

| Missing | Fix | Patch |
|---|---|---|
| `Bundle.toStringDeep()` (used in 4 gmscompat files) | pick `e8593514a6e3` | 0076 |
| `ApplicationErrorReport.applicationInfo` (`GmsHooks`) | KaeruOS commit: field and parcelling only. GrapheneOS adds it in its LogViewer commit, which we don't take | 0077 |
| `@Protected` / `KnownSystemPackage` on one ExtSettings key | KaeruOS commit: annotation dropped. It belongs to GrapheneOS's SettingsProvider restriction (`e87c93a265e3`), not ported, and the setting is unused now that AppCompatConf is a stub | 0078 |
| `READ_DEVICE_SERIAL_NUMBER` and the five Android Auto restricted permissions (`AndroidAutoHooks`) | pick `8ac155916914`, `9098eca59062`, `32d6f90a8ea1`, `e3475a6f9a45`, `a5d3c64a8556`, `179e246d8404` | 0079–0084 |
| `PackageManagerService.getContext()` | pick `94220f895f2d` | 0085 |
| `android.os.Flags.isDevBuild()` | pick `2bbf28680d4d` (`is_dev_build` aconfig flag, fixed read-only, defaults to off) | 0086 |
| `PermissionManager.updatePermissionStateAndInvalidateCache` | pick `ae04aec5f56d` | 0087 |
| `ParsingPackage.getLongVersionCode()`, `PackageParsingHooks.addProcesses` | pick `6474689e34b2`, `c6e63c32c803` (known-packages fixups) | 0088–0089 |

All eleven picks applied cleanly. The new permission commits are additive: `getSerial()` only gains an extra allow path for holders of `READ_DEVICE_SERIAL_NUMBER`.

**Result:**

- framework: 0 errors.
- services (core, companion, usb, `SystemServer`): 0 errors.
- libcore: 0 errors.
- the whole `services/permission` Kotlin module (71 files): 0 errors.

**What only `m` will show:**

1. **Resources and manifests.** `aapt2` has to accept the new `config_ext.xml`, `public-ext.xml`, `AndroidManifest.xml` permissions and `packages/Shell` changes. The check stood in for them by hand.
2. **API files.** `checkapi` fails until `m update-api` runs. Capture that diff as **0099** (0098 is the UnflaggedApi lint baseline) (§9h step 3).
3. **Metalava, lint, hidden-API** on the new `@SystemApi`/`@hide` surface.
4. **The GmsCompat app itself** wasn't compiled. That needs `aapt2`-generated `R` classes, the SafeParcel annotation processor and the Kotlin serialization plugin. Its framework imports were checked against the patched sources: all present.
5. **The config holder's Soong form:** confirm that `GmsCompatConfig.apk` contains a top-level `gmscompat_config` entry (`unzip -l`).
6. **bionic** (C++ linker change) and the libcore native files: not compiled.
7. **Tests:** the 3 changed files under `services/tests` weren't compiled and aren't in a user build.
8. **jarjar and dex:** `jarjar-rules.txt` in the app, and dex limits in `framework.jar`.

### 9f. `FROGGER_GAPPS=sandboxed` (patch 0097) and the DCL allowlist

- **`BoardConfig.mk`:** `sandboxed` joins the accepted values (`none sideload gms sandboxed`) and the comment block. It falls through the same branch as `none`: EROFS and full AVB, with no writable `/product` and no `vbmeta --flags 3`.
- **`device.mk`**, after the `FroggerSafetyCenterOverlay` block:

  ```make
  ifeq ($(FROGGER_GAPPS),sandboxed)
  PRODUCT_PACKAGES += GmsCompat GmsCompatLib GmsCompatConfig
  PRODUCT_SYSTEM_PROPERTIES += persist.kaeru.dcl_exempt_pkgs=com.google.android.gms,com.android.vending,com.google.android.gsf
  endif
  ```

- **`lineage_FroggerPro.mk`:** comment only.
- **Byte-for-byte for the other modes:** every new line is inside the `ifeq`, or is the extra word in the validation list. `none`, `sideload` and `gms` builds get the same product variables as before.
- **DCL allowlist (patch 0075, `502c7da45295`):** Zygote now reads `persist.kaeru.dcl_exempt_pkgs`, a comma-separated list, and leaves those packages out of `restrict_dcl`.
  - It uses `persist.kaeru.*` because that prefix already has a property context (`system_prop`). A `ro.kaeru.*` name would have fallen to `default_prop`.
  - Empty, the default in other modes, means no exemptions.
  - A per-package `dcl=strict` line in `/data/system/kaeru_exploit_prot.list` still wins, because that file is read afterwards.
- **Correction to §2 row K:** `restrict_dcl` sets `ONLY_USE_SYSTEM_OAT_FILES`. ART then ignores compiled OAT files outside `/system`, so the code runs interpreted or JIT-compiled. That's a **performance** hit, not a crash. With `persist.kaeru.disable_jit` also on, it would mean pure interpretation, which is very slow for GmsCore. The exemption fixes the speed for the three Google packages. Dynamite clients (ordinary apps loading Maps and similar modules) stay restricted unless the user exempts them. That's a deliberate hardening trade-off.
- **Exemption is by package name, not by pinned certificate.** It's safe because only the real Google-signed packages can hold those names once installed, and gmscompat itself already checks the cert (`PackageId`). It does mean a package with that name signed by someone else would also be exempt from strict DCL, which is a speed exemption, not a privilege grant.

### 9g. Phase 3 remainder, still open

Done: libcore, bionic and AppSearch. **Not done:** the Connectivity and Permission-module picks (§2 row F). Without them, sandboxed Play should still run. What's missing is GrapheneOS's GMS-specific stubs in those modules, so expect rough edges such as network-related permission prompts and the Permission controller's restart handling. Do these after the first device test shows which ones actually matter.

### 9h. Next build and flash commands

Order: the main series, then **0034–0096**, then **GmsCompat placement**, then **0097**. All of this changes the main checkouts, so it's the maintainer's step. Run it from a fresh shell.

1. Apply 0034–0096 (run `patches/apply-patches.sh` first if it isn't already applied):

```bash
cd /home/reaper/frogger/android/lineage-24.0 && for p in frogger-build/patches-gmscompat/00{34..96}-*.patch; do patch -p1 --forward --dry-run -s < "$p" >/dev/null && patch -p1 --forward -s < "$p" && echo "APPLIED $(basename "$p")" || { echo "FAILED $(basename "$p")"; break; }; done
```

2. Place GmsCompat, then apply the makefile patch:

```bash
/home/reaper/frogger/android/lineage-24.0/frogger-build/patches-gmscompat/place-gmscompat.sh
```

```bash
cd /home/reaper/frogger/android/lineage-24.0 && patch -p1 --forward < frogger-build/patches-gmscompat/0097-device-FroggerPro-add-FROGGER_GAPPS-sandboxed-mode.patch
```

3. Snapshot the API files, regenerate them, and save any difference as the next free patch number (on 2026-12-08 it was empty: no API changes beyond the patches). These are the same steps as §8e 2–5, with the new number:

```bash
cd /home/reaper/frogger/android/lineage-24.0 && rm -rf /tmp/api-before && mkdir -p /tmp/api-before && cp -a --parents frameworks/base/core/api libcore/api /tmp/api-before/
```

```bash
cd /home/reaper/frogger/android/lineage-24.0 && export USE_CCACHE=1 CCACHE_EXEC=/usr/bin/ccache RELEASE=RELEASE FROGGER_RECOVERY=aera FROGGER_GAPPS=sandboxed && source build/envsetup.sh && breakfast FroggerPro user && m update-api
```

```bash
cd /home/reaper/frogger/android/lineage-24.0 && { cd /tmp/api-before && diff -ruN frameworks/base/core/api /home/reaper/frogger/android/lineage-24.0/frameworks/base/core/api; diff -ruN libcore/api /home/reaper/frogger/android/lineage-24.0/libcore/api; } | sed -E -e 's#^--- #--- a/#' -e 's#^\+\+\+ /home/reaper/frogger/android/lineage-24.0/#+++ b/#' > /home/reaper/frogger/android/lineage-24.0/frogger-build/patches-gmscompat/0099-api-update-after-gmscompat.patch
```

4. Compile check without a full image, in the same shell:

```bash
m framework-minus-apex services core-oj core-libart linker GmsCompat GmsCompatLib GmsCompatConfig
```

Errors go back to the port branches as fix-up commits, followed by a re-export.

5. Full build, using the CLAUDE.md environment with the GApps mode set to `sandboxed`. Use `FROGGER_GAPPS=sideload` instead to build today's flavour with the new framework.

```bash
export USE_CCACHE=1 && export CCACHE_EXEC=/usr/bin/ccache && export RELEASE=RELEASE && export FROGGER_RECOVERY=aera && export FROGGER_GAPPS=sandboxed && ccache -M 50G && source build/envsetup.sh && croot && brunch FroggerPro user
```

6. **Flash.**
   - **Same mode as the phone now has** (for example a `sideload` build over `sideload`): the normal OTA path keeps `/data`:

     ```bash
     /home/reaper/frogger/android/lineage-24.0/frogger-build/sideload-ota.sh
     ```

   - **Switching the phone from `sideload` or `gms` to `sandboxed`:** back up first, then flash by fastboot with a wipe. The privileged GmsCore and Play data from NikGapps don't carry over cleanly to user-installed, sandboxed copies, and the vbmeta flags change.

     ```bash
     /home/reaper/frogger/android/lineage-24.0/frogger-build/flash-lineage.sh --check
     ```

     ```bash
     /home/reaper/frogger/android/lineage-24.0/frogger-build/flash-lineage.sh --wipe
     ```

   After boot, install GmsCore, GSF and Play Store as ordinary user apps from a source you trust. This report doesn't fetch them.
   - **Checks:** `adb logcat -s GmsCompat GmsCompatLib`, a Google sign-in, FCM push, a Play install and update, location, and a Maps-SDK app (Dynamite). Then the phase 5 list in §6.

**Which build to flash first.** The lower-risk route is a `sideload` build with the full series, flashed as an OTA. It tests the merged framework with today's privileged GApps, where gmscompat stays off, and keeps your data. Once that is stable, move to a `sandboxed` build with a wiped flash.

### 9i. Remaining effort

- First `m` loop: about 0.5–1 day. The javac/kotlinc check removed the symbol errors, but `aapt2`, `update-api` and lint are still unchecked.
- Connectivity and Permission picks: about 0.5 day.
- Phase 5 device bring-up and test: about 3–5 days.

## 10. First device boot (2026-12-08, sandboxed build of 02:47)

- Booted fine. GmsCompat, GmsCompatLib (signed `gmscompat_lib`) and GmsCompatConfig are installed in `/system/app`. No Google apps are preinstalled; SELinux is enforcing.
- **Bug found:** `com.google.android.euicc` crash-looped every 30 s with `NoSuchMethodError: ActivityManager.clearCachedService()`. ART blocks hidden-API calls from GmsCompatLib's code, which runs inside the client app's process, so **every app that uses Play libraries** would crash the same way at start.
- **Cause:** the §1 inventory missed GrapheneOS's `platform_art`.
- **Fix:** patches 0103–0105 add three GrapheneOS ART commits:
  - `131dd0fe4e` treats `/system/app/GmsCompatLib/GmsCompatLib.apk` as platform domain for hidden APIs.
  - `55a4cbfd1c` plus fixup `6a459adafb` load DEX files from a file descriptor, which the ported libcore Dynamite code needs.
- **Other GrapheneOS repos with gmscompat commits, not ported:**
  - `frameworks/opt/telephony`: SMS OTP broadcasts to GmsCore.
  - `packages/modules/Bluetooth`: shims and stubs.
  - `packages/modules/ConfigInfrastructure`: DeviceConfig hooks.
  - `packages/modules/Connectivity`.
  - `frameworks/native`: a `doDump` error string.

  These are module→framework hook calls (`GmsModuleHooks`). The GmsCompat app and lib don't call them, so their absence means `SecurityException` rough edges in specific GMS features, not startup crashes. Port them after testing on the device shows which ones matter.
