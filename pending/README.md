# Pending device-tree changes: APPLIED 2026-11-22 15:05 (backup: frogger-build/backup-*-pre-pending/device-tree-touched.tgz)

> **Historical (marked 2026-12-22).** Everything here was applied on 2026-11-22. Do not apply it again.
> The paths and `brunch` command below are old.

Apply after a ROM build has booted cleanly, in this order, then rebuild once (brunch) and flash:

1. `device-sepolicy-runtime-fixes-20261122.patch` (device tree, `patch -p1`)
2. `chroots-app-quick-access-20261122.patch` (RyuHeart app, `patch -p1`)
3. `ksunext-manager-20261122/apply.sh` (copies `ksunext/` into the device tree, adds it to device.mk)

## device-sepolicy-runtime-fixes-20261122.patch
SELinux fixes for denials seen on the first release-key boot (2026-11-22,
`boot-diag-20261122-130813/logcat.txt`). Camera `/dev/nt_cam_dev`, Nothing camera HAL
props + ntfeature, face/lights `/mnt/vendor` search, Glyph `/sys/class/leds/red` search,
fingerprint `persist.vendor.overlay.fp_vendor`, `/dev/led_strips` ownership in the
NanoGlyph rc, and dontaudits for kmsg/debugfs/kernel firmware-mount DAC noise.

Checked 2026-11-22: compiles into the full neverallow-check policy from the 11-21 build
(`checkpolicy -M -c 30`, exit 0), and `checkfc` passes for file_contexts and property_contexts.

Apply AFTER the current build boots cleanly, then rebuild:

    cd /mnt/frogger/FroggerPro/device/nothing/FroggerPro
    patch -p1 --dry-run < ../../../frogger-build/pending/device-sepolicy-runtime-fixes-20261122.patch
    patch -p1 < ../../../frogger-build/pending/device-sepolicy-runtime-fixes-20261122.patch

Extended 2026-11-22 after the first clean boot (`boot-diag-20261122-145926-release`):
vibrator_nt -> `sysfs_leds` and `persist/haptic` -> `vendor_persist_haptics_file` (Qualcomm's
vibrator HAL policy already allows both; Nothing just uses different names), charger HAL
`/proc/charger`, four unlabeled wakeup sources -> `sysfs_wakeup`, HieroGlyph's own data dir
(it runs as the system UID now that it has the platform key; system_ext private policy),
dontaudits for face log.tag, PermissionController/QSPM and vold /mnt/product. Re-checked:
checkpolicy with all neverallows exit 0, checkfc OK.

Not policy problems (left as-is): `vendor_qtelephony` looking up `nothing.radio.ntphone`, which
nothing in this ROM registers (a missing Nothing component; check if voice stays out of service).
Not fixable in vendor policy: `st_getcplc` setting `persist.nfc_cfg.mode_name`
(non-vendor name, Treble neverallow) and `vendor_init` creating `/data/config` (factory
serial files under system data).

## chroots-app-quick-access-20261122.patch
RyuHeart app (`device/nothing/FroggerPro/apps/RyuHeart`): new **Quick** tab with
favorites (pin to home screen, long-press icon shortcuts), graphical tools on a per-chroot
display (**Termux:X11** by default, socket kept inside the chroot's /tmp, SELinux left
enforcing; **VNC** fallback on localhost with a password), recent commands, saved variables
exported into every run (`"$TARGET"`, `"$WORDLIST"`, ...) plus tldr-placeholder fill;
**Share to Chroots** for URLs/hosts/IPs (validated, single-quoted, nothing runs without a tap);
**Chroot shell** Quick Settings tile (unlock first). Favorite shortcuts are bound to a
per-install token so other apps cannot fire root commands.
Details in the app's README.md.

Checked 2026-11-22: Kotlin compiles with the 11-21 build's exact kotlinc + Compose plugin +
classpath (89 classes, 0 errors); manifest + resources link with aapt2; share parsing,
placeholder mapping and quoting tested on hostile inputs; generated display scripts pass
`bash --posix -n` (phone side) and `bash -n` (chroot side). NOT yet built by Soong (R8,
resource merge) or run on the phone.

Apply after the current build boots cleanly, then rebuild (or just `m RyuHeart`):

    cd /mnt/frogger/FroggerPro/device/nothing/FroggerPro/apps/RyuHeart
    patch -p1 --dry-run < ../../../../../frogger-build/pending/chroots-app-quick-access-20261122.patch
    patch -p1 < ../../../../../frogger-build/pending/chroots-app-quick-access-20261122.patch

On the phone afterwards: install Termux:X11 (`termux-x11-universal-release.apk`, GitHub
nightly; the Termux app is not needed), then Quick → Graphical tools → pick a chroot →
Setup… (openbox, xterm, font, xkb data) → tap a tool. First run: if the Termux:X11 window
stays empty, capture `adb shell su -c 'dmesg | grep avc'` so the exact SELinux rules can be
added to the sepolicy patch instead of disabling SELinux.

## ksunext-manager-20261122/
Ships the KernelSU-Next manager in the ROM. KernelSU-Next only accepts a manager under
`/data/app` (`kernel/manager/throne_tracker.c`), so it is not a system app: the APK goes to
`/system_ext/etc/froggerpro/KernelSU_Next.apk` (prebuilt_etc, byte-identical, v2 signature
with releasekey = `KSU_NEXT_MANAGER_HASH` 72e5ea5b...) and `frogger-ksunext-manager.sh`
(init service in the `ksu` domain on `sys.boot_completed=1`) runs `pm install -r` when the
ROM's APK differs from the last one installed. Removing the manager yourself is respected
until a ROM ships a different APK. Log: `/data/local/froggerpro/ksunext-manager.log`.
Checked: rc passes host_init_verifier, Android.bp passes bpfmt, script passes `bash --posix -n`.

    bash /mnt/frogger/FroggerPro/frogger-build/pending/ksunext-manager-20261122/apply.sh

## Voice / VoLTE fix: APPLIED 2026-11-22 (backup: frogger-build/backup-*-pre-voice/voice-touched.tgz)
Cause (`boot-diag-20261122-145926-release` + live phone): Spectrum Mobile (Verizon MVNO, no CS
voice) needs VoLTE, but (1) `/system_ext/priv-app/ims` loads `libSurfaceUtil_jni` and
`libimsmedia_jni`, which were never extracted, so `com.qti.phone` crash-looped (773x per boot,
`UnsatisfiedLinkError` in `com.qualcomm.ims.vt.ImsMedia`), (2) Telephony's
`config_ims_mmtel_package` was empty, so no ImsService was bound, (3) `config_device_volte/vt/
wfc_ims_available` were AOSP false and AOSP's Spectrum carrier config has no VoLTE.
Fix: both libs from stock (`vendor/nothing/FroggerPro`, Android.bp + vendor.mk +
proprietary-files.txt), `config_device_*_available=true` (FroggerFrameworkOverlay), new
`FroggerTelephonyOverlay` (`config_ims_mmtel_package=org.codeaurora.ims`),
`persist.dbg.{volte,vt,wfc}_avail_ovr=1`. Checked: deps and every platform symbol resolve in
this ROM, ELF NEEDED == shared_libs, bpfmt clean, both overlays link with aapt2.
On the phone afterwards: `logcat -b crash` has no com.qti.phone; Settings shows VoLTE;
`dumpsys telephony.registry | grep mVoiceRegState` becomes IN_SERVICE once IMS registers.
