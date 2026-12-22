# Sandboxed Google Play (gmscompat) port: patches 0034–0106

**Status:** phases 0–4 of `../SANDBOXED_PLAY_SCOPE.md` (§8 and §9 there).
**Java and Kotlin compile-checked with `javac`/`kotlinc` against the last
build's jars (§9e). Not built with `m` yet.** These patches are deliberately
kept out of `patches/`, so `patches/apply-patches.sh` does not pick them up.

- **Source:** GrapheneOS branch `17`, applied with `git cherry-pick -x`. Each
  picked patch keeps its GrapheneOS author and its `(cherry picked from commit …)`
  line. Commits titled "Ryū KaeruOS: …" or "ext: …"/"zygote: …"/"gmscompat: don't
  crash…" by Reaps are local.
- **Port branch:** `gmscompat-port` in the worktrees under
  `/home/reaper/frogger/gmscompat-port/{frameworks-base,libcore,bionic}`.
  The GmsCompat app is branch `kaeru-17` of
  `/home/reaper/frogger/gmscompat-port/GmsCompat`.
- **Base:** the main checkouts *with `patches/0001–0033` already applied*.

## What is in the series

| Patches | Project | What |
|---|---|---|
| 0034–0050 | frameworks/base | GrapheneOS infra: resource ID ranges, ExtSettings, system_server ext helpers, PMS hooks, AppBindArgs, SettingsIntents, known-package handling (PackageId/AppInfoExt/PackageExt), GosPackageState, PackageHooks, self-permission spoofing, special runtime permissions, missing-Gservices guard, small API helpers |
| 0051 | frameworks/base | **gmscompat core** (`ce631ecf96`, about 7.8k lines) |
| 0052 | frameworks/base | ContentProvider redirection (needed by 0061) |
| 0053–0070 | frameworks/base | gmscompat follow-ups, 2026-02 → 2026-10 |
| 0071 | frameworks/base | AppSwitch base class (needed by `AswBlockPlayIntegrityApi`) |
| 0072 | frameworks/base | **KaeruOS:** stub `AppCompatConf`, drop the AppCompatConfig build references |
| 0073 | frameworks/base | BinderWrapper (needed by `HybridBinder`) |
| 0074 | frameworks/base | **KaeruOS:** don't crash when GmsCompatLib isn't installed (missing-lib guard) |
| 0075 | frameworks/base | **KaeruOS:** `persist.kaeru.dcl_exempt_pkgs` exempts listed packages from strict DCL (patch 0026) |
| 0076–0089 | frameworks/base | Gaps found by the compile check (§9e): `Bundle.toStringDeep()`, `ApplicationErrorReport.applicationInfo` (KaeruOS, field only), drop `@Protected` (KaeruOS), the Android Auto restricted permission definitions, `READ_DEVICE_SERIAL_NUMBER`, `PackageManagerService.getContext()`, `is_dev_build` aconfig flag, `updatePermissionStateAndInvalidateCache`, two known-packages fixups |
| 0090–0093 | libcore | Dynamite module support, Arrays.asList and IoBridge.open hooks, fixup |
| 0094–0095 | bionic | linker: open zip files by fd path, plus fixup |
| 0096 | packages/modules/AppSearch | SafeParcel sources and processor visible to the GmsCompat app (GrapheneOS `4a8ffaab44`) |
| 0097 | device/nothing/FroggerPro | `FROGGER_GAPPS=sandboxed` mode |
| 0098 | frameworks/base | Lint baselines: UnflaggedApi entries for the GrapheneOS APIs (system 180, module-lib 8). If `m update-api` hits more, run `python3 -I frogger-build/patches-gmscompat/baseline-unflagged-api.py` from the tree root and re-export 0098. |
| 0099 | frameworks/base | `PackageManagerNative.onDeniedSpecialRuntimePermissionOp` no-op (AIDL method from the ported special-runtime-permission commit; GrapheneOS notification `814d776c8bb3` not ported). `m update-api` produced no further API changes. |
| 0100 | system/tools/aidl | Java transaction-code constants `public` (GrapheneOS `95b6587a`) |
| 0101 | system/tools/aidl | `Stub.Proxy` classes `public`, non-final, protected ctor/`mRemote` so GmsCompatLib can subclass them (GrapheneOS `6e43dfbf`) |
| 0102 | frameworks/base | `LocationRequest`/`LastLocationRequest.Builder.setCoarse()` and coarsening in `LocationProviderManager`, used by the GmsCompat location service (GrapheneOS `138e17945358`, `@hide`) |
| 0103 | art | Load DEX files from a file descriptor, for GMS Dynamite modules (GrapheneOS `55a4cbfd1c`) |
| 0104 | art | fixup of 0103 (GrapheneOS `6a459adafb`) |
| 0105 | art | Treat code from `/system/app/GmsCompatLib/` as platform domain for hidden APIs (GrapheneOS `131dd0fe4e`). Without it every app using Play libraries crashes at start with `NoSuchMethodError` (seen first on `com.google.android.euicc`). |
| 0106 | frameworks/base | Fix to 0074: `GmsCompatLib.isInstalled()` queries `IPackageManager` directly. Using `ctx.getPackageManager()` cached a plain `ApplicationPackageManager` on the app context before GmsCompat was enabled, so GMS apps never got `GmcPackageManager`. The Play Store crashed with `MATCH_ANY_USER flag requires INTERACT_ACROSS_USERS`. |
| 0107 | packages/modules/StatsD | Null-check `getIStatsManagerServiceLocked()` in `StatsManager` and throw `StatsUnavailableException` (matching `removeConfig()`) instead of an uncaught `NullPointerException`. Stops `com.google.android.gms` `AnomalyConfigIntentOperation` from crashing on every boot before Phenotype overrides take effect. |
| 0108 | frameworks/base | **KaeruOS:** fix to 0026 and 0075. Exploit protection overrides and exemptions match the package name from system_server, not the process name, which an app can choose itself (`android:process`). Apply after 0075. |

The order matters inside each project. The projects are independent of each other.

## Apply order (from the tree root, after `patches/apply-patches.sh`)

1. **Framework and module patches 0034–0096.** Each patch uses
   `a/<project>/…` paths, like the main series:

   ```bash
   cd /home/reaper/frogger/android/lineage-24.0 && for p in frogger-build/patches-gmscompat/00{34..96}-*.patch; do patch -p1 --forward --dry-run -s < "$p" >/dev/null && patch -p1 --forward -s < "$p" && echo "APPLIED $(basename "$p")" || { echo "FAILED $(basename "$p")"; break; }; done
   ```

   These are safe on their own in every `FROGGER_GAPPS` mode: with 0074, a
   build without GmsCompatLib simply never turns gmscompat on (§9c).

2. **GmsCompat placement.** Puts the app at `packages/apps/GmsCompat`:

   ```bash
   /home/reaper/frogger/android/lineage-24.0/frogger-build/patches-gmscompat/place-gmscompat.sh
   ```

   It clones branch `kaeru-17` from the local port clone (no network).
   `place-gmscompat.sh --remove` takes it out again. Once `kaeru-17` is pushed
   to a fork, use `gmscompat.xml.template` as `.repo/local_manifests/gmscompat.xml`
   instead (the script refuses to run when that manifest is present).
   Only needed for `sandboxed` builds; harmless in the others, since nothing
   adds its modules to `PRODUCT_PACKAGES`.

3. **Makefile patch 0097** (`device/nothing/FroggerPro`):

   ```bash
   cd /home/reaper/frogger/android/lineage-24.0 && patch -p1 --forward < frogger-build/patches-gmscompat/0097-device-FroggerPro-add-FROGGER_GAPPS-sandboxed-mode.patch
   ```

   Made against the `device/nothing/FroggerPro` **working tree of 2026-12-09**,
   whose `device.mk` has uncommitted changes from elsewhere. If those change,
   the hunk may need `--fuzz` or a hand edit. Every added line sits inside
   `ifeq ($(FROGGER_GAPPS),sandboxed)` or the validation list, so `none`,
   `sideload` and `gms` builds produce the same product variables as before.

Verified on 2026-12-09: all 64 patches apply in order with `patch -p1`, no fuzz
and no offsets. frameworks/base, libcore and bionic come out byte-identical to the
port branches.

To revert, run the same loops in reverse order with `patch -p1 -R`, then
`place-gmscompat.sh --remove`.

## Other files here

- `place-gmscompat.sh`: step 2 above.
- `gmscompat.xml.template`: local-manifest form of step 2, for after a fork exists.
- `resync-gmscompat-config.sh`: twice-monthly refresh of the gmscompat config
  from GrapheneOS (rebases `kaeru-17` on upstream `17` and keeps the Soong
  config holder's versionCode in step). See §9d of the scope report.

## Signing

`vendor/lineage-priv/keys/gmscompat_lib` exists (4096-bit, subject
`O=ReapinOnline, CN=Reaps`, matching releasekey; made 2026-12-08). Don't
regenerate it, and don't use `make_key.sh`: that wrapper hard-codes the Android
sample subject. GmsCompatLib is signed with it; GmsCompat and GmsCompatConfig use
the default (release) key.

## Patch list
```
0034-frameworks-base-define-resource-ID-ranges-for-GrapheneOS-framework-r.patch
0035-frameworks-base-add-getContext-method-to-ContentResolver.patch
0036-frameworks-base-add-BaseBundle.get-Boolean2-Number-methods.patch
0037-frameworks-base-make-Context.getUser-part-of-system-API.patch
0038-frameworks-base-add-constants-for-some-system-package-names.patch
0039-frameworks-base-extsettings-add-a-set-of-helper-classes-for-defining.patch
0040-frameworks-base-define-package-name-of-first-party-app-source.patch
0041-frameworks-base-add-helpers-for-system_server-extensions.patch
0042-frameworks-base-add-hooks-for-modifying-PackageManagerService-behavi.patch
0043-frameworks-base-AppBindArgs-infrastructure-for-passing-extra-args-to.patch
0044-frameworks-base-add-helper-class-for-launching-non-standard-Settings.patch
0045-frameworks-base-infrastructure-for-custom-handling-of-known-packages.patch
0046-frameworks-base-gosps-support-for-per-app-GrapheneOS-specific-persis.patch
0047-frameworks-base-PackageHooks-infrastructure-for-per-package-hooks-in.patch
0048-frameworks-base-infrastructure-for-spoofing-self-permission-checks.patch
0049-frameworks-base-infrastructure-for-special-runtime-permissions.patch
0050-frameworks-base-don-t-crash-apps-that-depend-on-missing-Gservices-pr.patch
0051-frameworks-base-gmscompat-add-compatibility-layer-for-unprivileged-G.patch
0052-frameworks-base-support-redirecting-ContentProvider-calls-to-another.patch
0053-frameworks-base-temporary-gmscompat-add-TODO-for-USE_ICC_AUTH-for-RC.patch
0054-frameworks-base-gmscompat-retain-RPC-provider-connection-for-OOM-adj.patch
0055-frameworks-base-gmscompat-mark-all-FIDO-activities-as-opaque.patch
0056-frameworks-base-gmscompat-prevent-GmsCore-from-being-frozen-by-the-c.patch
0057-frameworks-base-gmscompat-switch-privSettingsPutStrings-to-StringPar.patch
0058-frameworks-base-gmscompat-notify-about-missing-POST_NOTIFICATIONS-on.patch
0059-frameworks-base-gmscompat-fix-PackageInstaller.installPackageArchive.patch
0060-frameworks-base-gmscompat-improve-support-for-dev-build-only-test-pa.patch
0061-frameworks-base-gmscompat-switch-from-RpcProvider-to-service-binding.patch
0062-frameworks-base-gmscompat-include-ServiceConnection-ID-in-debug-logs.patch
0063-frameworks-base-gmscompat-improve-handling-of-Play-Store-install-con.patch
0064-frameworks-base-gmscompat-add-missing-unbindService-in-SynchronousSe.patch
0065-frameworks-base-gmscompat-don-t-exit-on-binder-failure-of-UncaughtEx.patch
0066-frameworks-base-gmscompat-fix-handling-of-foreground-service-types.patch
0067-frameworks-base-gmscompat-add-missing-declaration-of-gmscompat-proce.patch
0068-frameworks-base-gmscompat-add-debug-build-option-to-bypass-installer.patch
0069-frameworks-base-gmscompat-fix-an-IThirdPartyPayService-GmsCore-crash.patch
0070-frameworks-base-Revert-gmscompat-mark-all-FIDO-activities-as-opaque.patch
0071-frameworks-base-add-base-class-for-complex-per-app-switches.patch
0072-frameworks-base-ext-stub-AppCompatConf-no-per-app-compat-config.patch
0073-frameworks-base-add-BinderWrapper.patch
0074-frameworks-base-gmscompat-don-t-crash-when-GmsCompatLib-isn-t-instal.patch
0075-frameworks-base-zygote-let-the-build-exempt-packages-from-strict-DCL.patch
0076-frameworks-base-add-Bundle.toStringDeep.patch
0077-frameworks-base-Ry-KaeruOS-add-ApplicationErrorReport.applicationInf.patch
0078-frameworks-base-Ry-KaeruOS-drop-Protected-from-ALLOW_DISABLING_HARDE.patch
0079-frameworks-base-define-READ_DEVICE_SERIAL_NUMBER-permission-for-Buil.patch
0080-frameworks-base-aauto-define-ASSOCIATE_COMPANION_DEVICES_RESTRICTED-.patch
0081-frameworks-base-aauto-define-a-restricted-version-of-the-MANAGE_USB-.patch
0082-frameworks-base-aauto-add-definition-of-restricted-BLUETOOTH_PRIVILE.patch
0083-frameworks-base-aauto-add-definition-of-restricted-WIFI_PRIVILEGED-p.patch
0084-frameworks-base-aauto-add-definition-of-restricted-READ_PRIVILEGED_P.patch
0085-frameworks-base-add-getter-for-PackageManagerService.mContext.patch
0086-frameworks-base-add-is_dev_build-aconfig-flag.patch
0087-frameworks-base-add-method-for-updating-and-invalidating-package-sta.patch
0088-frameworks-base-fixup-infrastructure-for-custom-handling-of-known-pa.patch
0089-frameworks-base-fixup-infrastructure-for-custom-handling-of-known-pa.patch
0090-libcore-gmscompat-support-for-Dynamite-modules.patch
0091-libcore-gmscompat-add-Arrays.asList-hook.patch
0092-libcore-gmscompat-add-hook-for-interception-of-IoBridge.open.patch
0093-libcore-fixup-gmscompat-support-for-Dynamite-modules.patch
0094-bionic-gmscompat-linker-Add-support-for-opening-zip-files-b.patch
0095-bionic-fixup-gmscompat-linker-Add-support-for-opening-zip-f.patch
0096-packages-modules-AppSearch-allow-GmsCompat-app-to-use-SafeParcel-code.patch
0097-device-FroggerPro-add-FROGGER_GAPPS-sandboxed-mode.patch
```
