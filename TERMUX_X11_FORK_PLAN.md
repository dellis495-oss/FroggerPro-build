# Termux:X11 fork for FroggerPro: plan (2026-11-22)

Goal: ship our own build of Termux:X11 in the ROM, signed with our key and hardened, so the
Chroots app's graphical tools (Quick tab, `frogger-build/pending/chroots-app-quick-access-20261122.patch`)
work without installing an APK from GitHub and without weakening SELinux.

Upstream: https://github.com/termux/termux-x11 (GPL-3.0), checked at master 3bf4324 (2026-11-15).

## Why fork (findings from reading upstream)

| Finding | Risk | Fork change |
|---|---|---|
| Release APKs are signed with `lorie-app/testkey_untrusted.jks`; keystore and password are in the repo | Anyone can sign an "update" that installs over it | Sign with our own key in the ROM; a GitHub APK can then never replace it |
| `LorieApp$Receiver` (`com.termux.x11.CmdEntryPoint.ACTION_START`) is exported and takes the X server's Binder from **any** sender | Any app can hand the viewer a fake display (spoofing) | Guard the receiver with a signature permission; uid 0 (our root X server) still passes |
| `LoriePreferences$Receiver` (`CHANGE_PREFERENCE`) is exported | Any app can change its settings | Same signature permission |
| `INTERNET` permission in the app | Probably unused by the viewer (the X server runs in the root `app_process`) | Remove if testing shows nothing breaks |
| Upstream chroot guide says `setenforce 0` | Turns SELinux off for the whole phone | Not needed on this ROM, see below |

**SELinux:** KernelSU-Next already lets every domain use the root domain's fds, unix sockets,
memfds and binder (`KernelSU-Next/kernel/selinux/rules.c` lines 138-163: `domain -> ksu`
`fd use`, `unix_stream_socket read/write/connectto`, `memfd_file`, `binder *`), and `ksu`
itself is permissive. The viewer gets the X connection as a `ParcelFileDescriptor` over the root
server's Binder (`CmdEntryPoint.getXConnection()`), which is exactly that path. So the plan is
**no new SELinux rules**, only confirmed by `dmesg | grep avc` on the first run. A dedicated
app domain (Phase 5) is optional tightening, not a requirement.

## Build approach

Build **outside Soong** with upstream's own Gradle + NDK + CMake, and import the APK into the
ROM as a prebuilt that Soong re-signs. Porting to Soong isn't worth it: the native part builds
16 X.org/freedesktop submodules (xserver, libx11, xkbcomp, pixman, libepoxy, ...) via CMake.

- Source tree: `/mnt/frogger/termux-x11-frogger`, **outside** `/mnt/frogger/FroggerPro`.
  A source tree inside the Lineage tree breaks Soong (the `aera-16.0` "already defined" failure, 2026-11-21).
- Branch `frogger` on top of upstream master; each change below is its own commit, so rebasing
  on new nightlies stays easy.

## Phase 0: host prerequisites (Athena OS)

- JDK 17 or newer: use `prebuilts/jdk/jdk21/linux-x86` (`JAVA_HOME`). The system JDK 27 may be
  newer than Gradle 9.9 supports.
- Android SDK at `/opt/android-sdk` has build-tools, cmdline-tools and platform-tools only. Add:
  `sdkmanager "ndk;29.0.14206865" "platforms;android-34" "cmake;<version from CMake error or AGP default>"`
  (the NDK version is pinned in `lorie/version.gradle`).
- Network: Gradle (AGP 9.3.1, Gradle 9.9.1 wrapper, Google/Maven Central/JitPack) and the git
  submodules (gitlab.freedesktop.org, GitHub). About 5-10 GB in total. `/mnt/frogger` has
  216 GB free.
- Run builds under `frogger-build/mem-limit.sh`, and not at the same time as a ROM build.

## Phase 1: reproduce upstream unmodified

1. `git clone https://github.com/termux/termux-x11 /mnt/frogger/termux-x11-frogger`,
   `git submodule update --init --recursive --depth 1`, record the commit.
2. `./gradlew :lorie-app:assembleStandaloneRelease` (only the standalone flavor; we don't need
   the sharedUid flavor or the Termux companion package).
3. Install it on the phone by hand and test it with the Chroots app (Quick → Graphical tools →
   Termux:X11). This proves the root `app_process ... CmdEntryPoint` path and the
   no-new-SELinux-rules claim before anything is changed.

## Phase 2: fork changes (one commit each)

1. **Signing:** stop using the committed test keystore for release; build unsigned
   (`signingConfig null` for release) and let Soong sign it.
2. **Lock the receivers:** declare
   `<permission android:name="com.termux.x11.permission.CONTROL" android:protectionLevel="signature" />`
   and set `android:permission` on `LorieApp$Receiver` and `LoriePreferences$Receiver`.
   Check: the root X server's broadcast (uid 0) still arrives; `am broadcast ... ACTION_STOP`
   from root still works.
3. **INTERNET:** remove it, then test display, keyboard, clipboard and preferences. Put it back
   only if something needs it, and write down what.
4. **Defaults for this phone** (6.83" 1260x2800, `ro.sf.lcd_density=480`): touchscreen mode,
   extra-keys bar on, fullscreen, a DPI that makes Burp/Wireshark usable (start at 240), set via
   the preference defaults. The user can still change all of them.
5. **Identity:** keep package `com.termux.x11` and class `com.termux.x11.CmdEntryPoint`, so the
   Chroots app, upstream docs and `am` commands keep working. versionName gets a `-frogger` suffix.

## Phase 3: ROM integration (device tree)

- `device/nothing/FroggerPro/prebuilts/termux-x11/`: the APK, `SOURCE.md` (fork URL + commit,
  required for GPLv3 distribution, like FroggerChroots' termux note) and `Android.bp`:

      android_app_import {
          name: "FroggerTermuxX11",
          apk: "termux-x11-frogger.apk",
          certificate: "frogger_x11",   // new key, see below
          system_ext_specific: true,
          privileged: false,
      }

  plus `PRODUCT_PACKAGES += FroggerTermuxX11` in `device.mk`.
- **Key:** a dedicated `frogger_x11` key (created like the others into `.android-certs`, then
  `import-android-certs.sh` → `vendor/lineage-priv/keys`), not platform or releasekey: a
  separate key limits damage if it ever leaks, and Phase 5 can key SELinux on it.
- The Chroots app needs no change: `pm path com.termux.x11` finds the system_ext copy and the
  Quick tab picks Termux:X11 as its default display.

## Phase 4: test on the phone

- Each chroot opens its own Termux:X11 window (`-tag blackarch` / `-tag kali`); Burp, Wireshark,
  Firefox and xterm run with keyboard, touch, clipboard and rotation working.
- `dmesg | grep avc` while connecting: expect nothing for `com.termux.x11` ↔ `ksu`.
- Spoof test: a throwaway app sending `ACTION_START` / `CHANGE_PREFERENCE` is rejected.
- The upstream GitHub APK cannot be installed over it (signature mismatch).
- Unmounting a chroot from the Chroots app stops its X server first.

## Phase 5 (optional): own SELinux domain

Give the viewer its own domain instead of `untrusted_app`: a `mac_permissions.xml` signer entry
for the `frogger_x11` certificate → `seinfo=frogger_x11`, and in `seapp_contexts`
`user=_app seinfo=frogger_x11 name=com.termux.x11 domain=frogger_x11_app type=app_data_file levelFrom=all`,
with `frogger_x11_app` built from `untrusted_app`'s rules minus network. Only worth doing once
Phase 4 is stable.

## Updating later

Rebase `frogger` on upstream master, rebuild, test, replace the APK in
`prebuilts/termux-x11/`, update `SOURCE.md`. About monthly, or when upstream fixes something we need.

## Order and effort

1. Now: nothing. Wait until the current ROM build boots and the two pending patches are
   applied and tested.
2. Phase 0-1: about an hour, mostly downloads and the first native build.
3. Phase 2-3: a few hours, plus a ROM rebuild.
4. Phase 4: one test session on the phone.

## Decisions for you

- Dedicated `frogger_x11` key (recommended) or reuse releasekey.
- Publish the fork (e.g. a GitHub repo). If the ROM is shared with anyone, GPLv3 requires
  offering this source; if it stays on your own phone, local is enough.

## Downloaded (2026-11-22)

- Source: `/mnt/frogger/termux-x11-frogger`, upstream master `a00942e build(deps): bump gradle-wrapper from 9.9.0 to 9.9.1` (depth 1).
- Submodules (16, all checked out, depth 1):
  - `bzip2` 6a8690fc8d26
  - `libepoxy` c84bc9459357
  - `libfontenc` 780d1f6f192a
  - `libtirpc` 5ca4ca92f629
  - `libx11` b8d5a7046a98
  - `libxau` a9c65683e68b
  - `libxcvt` dd8631c61465
  - `libxdmcp` 1192d3bc4073
  - `libxfont` 975cc6526e89
  - `libxkbfile` 42e5dedd7fd3
  - `libxshmfence` 89f064748554
  - `libxtrans` cf05ba4a10c9
  - `pixman` 9cc163c9da0f
  - `xkbcomp` 2c7789785981
  - `xorgproto` 6d3907b6d5dc
  - `xserver` 7dbd8d0dd192
- SDK components go to `/mnt/frogger/android-sdk-x11` (user-owned; `/opt/android-sdk` is root-owned). License acceptance is yours, via sdkmanager.

## Status (2026-11-23, 00:25)

- Phases 0-3 done. Fork: branch `frogger`, one commit on upstream `a00942e`. SDK: `~/Android/Sdk`
  (NDK 29.0.14206865 + android-34 added), JDK `/opt/android-studio/jbr`.
- Key: the ROM release key (your choice), not a separate `frogger_x11` key.
- ROM module `FroggerTermuxX11` (`prebuilts/termux-x11/`): `default_dev_cert`, not `preprocessed`
  (Soong treats preprocessed as presigned and ships it unsigned). Verified: signed 72e5ea5b (same as
  Chroots), libXlorie.so stored + aligned, classes.dex kept.
- Next: one ROM build, flash, Phase 4 tests on the phone.
