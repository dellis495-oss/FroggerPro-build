# FroggerPro — Custom Pentest ROM Build Roadmap

## 📍 CURRENT STATUS (2026-11-22 17:00) — read this first

Release-key ROM boots cleanly (Glyph APKs re-signed with platform key; system_server stable).
Applied in tree, in the build running now: SELinux runtime fixes, Chroots app Quick tab
(Termux:X11/VNC GUI, favorites, share, tile), KernelSU-Next manager auto-install (ksunext/),
voice/VoLTE (missing libSurfaceUtil_jni/libimsmedia_jni, IMS overlay, VoLTE props),
fingerprint (config_ignoreUdfpsVote: no 144 Hz on touch), and patches/0013 so OTAs carry AERA.
Details: frogger-build/pending/README.md.

**Finish with `frogger-build/finish-chroots.sh`:** BlackArch image done (16:50). Remaining, in order:
`kali` → `apps` → `verify` → `online` (phone on internet) → `recovery` (AERA back on the
active slot; Lineage recovery came from the earlier OTA) → `check-ota` after the build.
Then test: phone call (IMS registers?), quick fingerprint tap, vibration, KSU manager present.
Termux:X11 fork plan: frogger-build/TERMUX_X11_FORK_PLAN.md (source in /mnt/frogger/termux-x11-frogger).

---

## 📍 PREVIOUS STATUS (2026-11-21) — read this first

**Signing: moving to the new key set (user decision, "certain issues" with the old one).**
- Key source: `~/.android-certs`, generated 2026-11-21 11:09, password-protected (PBE-SHA1-3DES).
  The previous set (2026-11-19/20, releasekey `f2410c20…`) is in the desktop Trash and is **retired**.
- Inline signing via `vendor/lineage-priv/keys` (LineageOS template): `keys.mk` (78 overrides),
  generated `Android.bp`, and `import-android-certs.sh`, which decrypts `~/.android-certs` into
  unencrypted **PKCS#8** keys (mode 600) and generates the 7 keys that set lacks
  (`cts_uicc_2021`, TelecomUi, Telecom resources, FederatedCompute, 2× Health Connect, AppSearch APK).
  `releasekey` = `testkey` in this set (symlinks kept).
- KernelSU-Next now trusts the new releasekey: `KSU_NEXT_MANAGER_HASH` = `72e5ea5b…3458dce`, size `0x3fe`
  (unchanged). Needs a `boot` rebuild; the old manager APK (`f2410c20…`) will stop being trusted.
- **Switching test-key → release-key ROM needs a data wipe.** Back up `/data/local/chroots/{kali,blackarch}.img` first.

**Next steps (in order):**
1. ✅ Keys re-imported as PKCS#8 (12:39).
2. ✅ KernelSU manager re-signed v2-only with the new releasekey (signer `72e5ea5b…`) →
   `frogger-build/ksunext/KernelSU_Next_33553-releasekey-20261121.apk`. The old `-releasekey.apk` (`f2410c20…`) is for old kernels only.
3. Pull both chroot images to the host with `frogger-build/pull-chroots.sh ~/FroggerPro-backup/chroots-20261121`
   (phone booted to Android; unmounts both chroots, sparse copy, SHA-256 phone vs host, `e2fsck -n`, remounts Kali).
4. Release-signed ROM build started 2026-11-21 (`frogger-build/build-rom-release-20261121.log`, includes the media encoder fix + new KSU hash) via `frogger-build/mem-limit.sh`;
   check the log for `KernelSU-Next Manager signature hash: 72e5ea5b…`.
5. `flash-lineage.sh --check`, then flash **with wipe** (user approval), install the new manager, restore chroots.

**Still open from earlier:** `com.qti.phone` crash / eSIM, `awinic_haptic` not built, dtbo partition size check,
Phase 1 (git + local manifest), Phase 3 (NetHunter kernel features), Phase 6.

---

## 📍 PREVIOUS STATUS (2026-11-19 14:15) — superseded by the block above

**Phone:** stock Nothing OS C5.0-261021-1625 on slot `b`, clean-wiped, Magisk-patched `init_boot`,
`su` works (rooted stock for inspection only). Bootloader unlocked. A/B with virtual A/B.

**Build:** `m bacon` running, started 14:03. A test-key build is in progress: `vendor/lineage-priv` →
`/mnt/frogger/lineage-priv.disabled`, `vendor/extra` → `/mnt/frogger/vendor-extra.disabled`. An
earlier test-key run (`frogger-build/build-testkeys.log`) was terminated at 44% at 14:03.

**Do NOT flash anything in `out/` built before patch 0010 (13:27).** It has no
`vendor_ramdisk/lib/modules/modules.load.recovery`, so recovery/fastbootd boots with no display/USB/PMIC
and drops to the bootloader after ~20s. The 12:56 flash failed for exactly this reason
(`Failed to boot into userspace fastboot`, `frogger-build/flash-20261119_1256.log`).

**Next steps:**
1. When the build finishes: `frogger-build/flash-lineage.sh --check`. It must print a
   `modules.load.recovery: ~315 modules incl. msm_drm, dwc3-msm` line.
2. `frogger-build/flash-lineage.sh --debug --wipe` (logical partitions go in as one `lpmake`
   `super.img` from the bootloader; no recovery dependency).
3. Confirm recovery + fastbootd come up, then first Android boot over adb (debug vendor_boot).
4. Verify on device: display (dvdd_en fix), touch (FT3683G), audio, sensors, Wi-Fi
   (`/dev/wlan`), NFC/eSIM, mobile data/calls (`com.qti.phone` crash?), camera (Oct blobs, V2 HAL).
5. Re-enable release signing: move `lineage-priv` back (**not** `vendor/extra`: it has no NFC key).

**Open issues / unverified:**
- `com.qti.phone` crash, possibly behind the eSIM failure. The Oct `qcrilmsgtunnel.apk` may fix it.
- Wi-Fi `WLAN_CTRL_NAME=wlan` fix and NFC `libnfc-nci.conf` fix are in the tree but untested on device.
- `awinic_haptic` (vibration) not built; `cnss2`/`rmnet_*` were built but not loaded in the 11:xx build.
- `BOARD_DTBOIMG_PARTITION_SIZE` is still `52428800` (BoardConfig.mk:167). The "→ 50331648" fix
  below was **never applied**. The factory `dtbo.img` is 50331648, but earlier 50 MiB images flashed
  and booted, so check `fastboot getvar partition-size:dtbo_a` before changing it.
- **AERA recovery from source:** tree at `/mnt/frogger/aera-16.0` (`aera-16.0` manifest, depth 1,
  413 projects + `.repo/local_manifests/froggerpro.xml` for `vendor/qcom/opensource/{vibrator,commonsys-intf/display}`).
  Build with `/mnt/frogger/aera-16.0/build-froggerpro.sh [--install]` (not while `m bacon` runs).
  `--install` replaces `prebuilts/recovery-aera.img` (keeps a timestamped backup); `bootimg.mk` then
  overlays the 6.6.143 modules on top.
- Phase 1 (git/local manifest) is still not done. A `repo sync` would silently revert patches 0001–0010.

---

## ✅ Build Audit & Bootloader Fixes Applied (2026-11-19, morning — superseded by status above)

Kernel rebased to **Linux 6.6.143** (`msm-6.6`, `FROGGER_KERNEL_PROFILE := source`). All previously
deferred modules now build from source and land in `vendor_dlkm/lib/modules/modules.load` with
**zero missing modules** (`gsim`, `ipam`, `ipanetm`, `btfm_slim_codec`, `hdcp_qseecom_dlkm`,
`spcom`, `spss_utils`, `msm-eva`, `goodix_fp`, `stm_nfc_i2c`, `stm_st54se_gpio`, `qca_cld3_qca6750`,
`focaltech_fts`, `msm_drm`, `leds-aw20144`).

**Critical fixes applied 2026-11-19 (ready for rebuild — build NOT yet re-run):**
1. **Bootloader hang fixed (`scripts/Makefile.lib` + `merge_dtbs.py`, patches 0005–0006):** Techpack
   and board `.dtbo` targets were compiled without `dtc -@` (no `/__symbols__`), leaving `kera.dtb`
   missing 38 techpack symbols (`sde_cesta`, `sde_dp`, `mdss_mdp`, `adsp_loader`, `cam_cci0`, etc.)
   and causing ABL `ufdt_apply_overlay` to hard-fail on `kera-qrd-wcn7750-ufs4-overlay`. `merge_dtbs.py`
   had also swallowed all 367 validation failures by omitting `future.result()`. Both are now fixed.
2. **Platform modules split fixed (`configs/kernel/source-early-modules.mk` + `kernel-modules.mk`):**
   First-stage `vendor_boot` ramdisk now stays at the minimal 128-module stock boot list (+ `ipclite.ko`,
   matching factory's 122-module `vendor_boot`) so display/touch/remoteproc/PCIe drivers aren't loaded
   before `/vendor` mounts (which hung on the Nothing logo); the remaining 187 stock platform modules
   (I2C/SPI/UART/PMIC/AMOLED/remoteproc/QRTR/PCIe/`cfg80211`/`mac80211`) are now appended to
   `BOARD_VENDOR_KERNEL_MODULES_LOAD` (`vendor_dlkm`) for `vendor_modprobe.sh` after `/vendor` mounts.
   Recovery retains `SOURCE_EARLY_MODULES`.
3. **Prebuilt AERA `recovery.img` AVB signing fixed (`bootimg.mk`):** Added `avbtool add_hash_footer`
   when `BOARD_AVB_ENABLE=true` so `recovery.img` matches the `vbmeta.img` recovery chain descriptor.
4. **`BoardConfig.mk` cleanup:** Removed duplicate `AB_OTA_PARTITIONS += vbmeta vbmeta_system vbmeta_vendor`.
   *(The `BOARD_DTBOIMG_PARTITION_SIZE` 52428800 → 50331648 change was NOT applied; see status.)*
5. **Patches synced (`patches/`):** Removed obsolete `0003` (fixed upstream in 6.6.143 `qcacld-3.0/Kbuild:1286`),
   added `0005` (`merge_dtbs.py`), `0006` (`scripts/Makefile.lib`), `0007` (`vendor/lineage` `envsetup.sh` +
   `clean_headers.sh`). `./patches/apply-patches.sh` passes cleanly (`0 failed`).

**Next:** rebuild (`m -j8 bacon` or `m -j8 vendorbootimage dtboimage recoveryimage vbmetaimage`) and flash.

---

## ✅✅ GREEN — FIRST FROM-SOURCE BUILD (2026-11-16 21:09)

`out/target/product/FroggerPro/lineage-24.0-20261117-UNOFFICIAL-FroggerPro.zip` (3.8G, valid OTA
package) — the first FroggerPro ROM ever built from **kernel source** (not the `working` prebuilt
profile). `#### build completed successfully ####`. Kernel + full audio stack + display + glyph +
touch + modem all build from source. **Deferred, non-essential (via `ALLOW_MISSING`):** HDCP
(external-display DRM), IPA accel (`gsim`/`ipam`/`ipanetm`), `btfm_slim` (SLIMbus BT audio — SoundWire
BT path is enabled). **Next:** flash & boot-test (Phase 0 checklist); regenerate patch 0004 to match
final kernel.mk; then this source kernel is the foundation for NetHunter (Phase 3).



**Target:** Nothing Phone · codename `FroggerPro` · SoC `sm7750` · kernel `msm-6.6`
**Base:** LineageOS 24.0 (Android 17) · build backend: SISO · target: `lineage_FroggerPro` (`bacon`)
**Goal:** LineageOS + Kali NetHunter layer + BlackArch chroot

> Mental model: **NetHunter and BlackArch are not base OSes.** NetHunter is a *layer*
> (custom kernel + root + app + Kali chroot). BlackArch is just an *ARM64 chroot* with the
> blackarch repos added. You are building LineageOS, then stacking these on top:
>
> ```
> LineageOS 24 (FroggerPro)
>    └─ root (KernelSU-Next)
>         └─ NetHunter kernel patches   ← the real integration work lives here
>         └─ NetHunter app layer (app / store / KeX)
>              └─ Kali chroot (ARM64 rootfs on userdata)
>              └─ BlackArch chroot (ARM64 rootfs + blackarch strap)
> ```

---

## 🔑 Key realization (2026-11-16): source profile is pioneering work

The external drive's **working** FroggerPro tree (which built /e/OS 4.4.2, EvolutionX, crDroid,
PhotonMod, AERA) has `FROGGER_KERNEL_PROFILE ?= working` — i.e. **every shipped ROM used the
prebuilt kernel + modules, never a from-source kernel.** The `source` profile has never produced a
complete build; that's the frontier we're on, and it's the right foundation for NetHunter (a source
kernel you can patch). So the working tree offers no from-source HDCP fix — it never hit that path.

**Audio + display now BUILD from source** (full `sunauto.conf` + `gki_sundisp.conf` sets). The last
blocker is an HDCP symvers desync: `hdcp1_*`/`hdcp2_*` ARE exported in the built
`hdcp_qseecom_dlkm.ko` (confirmed via `nm`) but didn't propagate into display's modpost — stale/out-
of-order `Module.symvers` from incremental builds. Fix in flight: clean kernel rebuild (build-11) so
all symvers regenerate consistent. Fallback if it persists: disable HDCP in the display config
(`msm_drm` then stops referencing the symbols) — non-essential (external-display content protection).

Config reference saved to `/mnt/frogger/frogger-drive-ref/` (working BoardConfig + configs/kernel).

---

## 📋 Full module audit (2026-11-16) — "check everything remaining"

Cross-referenced the device's complete load list (464 modules) against what the source build
produces. A clean build (build-6) reported **45 missing**, now all accounted for:
- **~40 = the whole QC audio DLKM stack** (codecs wcd938x/939x/9378, wsa883x/884x, soundwire,
  lpass macros, q6 DSP, spf_core, machine_dlkm, hdmi…). Root cause: Lineage's generic flow never
  sources audio-kernel's per-SoC `config/*.conf`, so NONE were set. Piecemeal enabling 3 codecs
  caused `ld.lld: duplicate symbol slave_rxport/txport` (incoherent subset). **Fix:** injected the
  full coherent set from `config/sunauto.conf` (47 configs incl. `SND_SOC_SUN` machine variant)
  into `BOARD_KERNEL_EXTRA_MAKE_FLAGS` + `KCFLAGS` for the `msm_ext_display.h` cross-module include.
- `msm_drm` (display) → `DRM_MSM=m` ✓ · `btfm_slim_codec` → `BTFM_SLIM=m` ✓ · `smem-mailbox` is
  unconditional (`obj-m`) · `gsim`/`ipam`/`ipanetm` (IPA) deferred (6.6 `ipa_wdi3.h` port) via `ALLOW_MISSING`.
- In-tree kernel modules (~355) build from defconfig and were never the problem.

So the remaining gap is now **only the deferred IPA trio**; everything else has source + config.
Build cycles ~40 min (full kernel) or ~4 min (module-only incremental).

---

## ▶️ RESUME HERE (paused 2026-11-16 for a reboot)

Display/audio configs are applied in BoardConfig (`DRM_MSM`, `SND_SOC_TFA98XX/AW882XX/QMP`,
`BTFM_SLIM`). Last build (42 min, source profile) got **much** further — audio-kernel now compiles
its codecs — then failed on a **cross-module include**:
`audio-kernel/asoc/codecs/msm_hdmi_codec_rx.c:15: fatal error: 'msm_ext_display.h' file not found`.
The header lives at `mm-drivers/msm_ext_display/include/msm_ext_display.h`; Lineage's generic
ext-module flow doesn't wire that cross-module `-I`. **Next step:** inject the include path (e.g.
`KCFLAGS=-I<abspath>/mm-drivers/msm_ext_display/include` via `BOARD_KERNEL_EXTRA_MAKE_FLAGS`), or
disable the HDMI codec if the device has no HDMI audio. Expect possibly more cross-module header
fixes for audio, then `DRM_MSM` (display) still to be reached. Build cycles are now ~40 min.
**Resume build:** `source build/envsetup.sh && brunch FroggerPro`

---

## ⏳ Autonomous session note (2026-11-16, while you were out)

You prefer **from scratch** (source profile) — I briefly tried the `working` prebuilt profile,
then stopped it and went back to source per your preference. No files were left changed by that
detour. Here's what the source-profile wall actually was and the fix:

**Root cause of the 7 missing modules** (`focaltech_fts`, `btfmcodec`, `btpower`,
`radio-i2c-rtc6226-qca`, `gsim`/`ipam`/`ipanetm`): they're Qualcomm **external modules** whose
`CONFIG_*` flags Qualcomm's own build injects via `BT_SELECT` (Android.mk) / bazel `config_opt`.
LineageOS's generic `TARGET_KERNEL_EXT_MODULES` flow (`make -C … M=<mod>`) doesn't run that — it
builds against the kernel `.config`, where these flags are unset (and `MSM_TOUCH`/`TOUCH_FOCALTECH`
have **no Kconfig entry at all**, so a defconfig fragment can't set them). So the modules never built.

**Fix:** added a device hook `BOARD_KERNEL_EXTRA_MAKE_FLAGS` to `KERNEL_MAKE_FLAGS` (patch 0004),
set in BoardConfig (source branch) to pass the 7 modules' configs on the ext-module **make line**
(`CONFIG_MSM_BT_POWER=m CONFIG_BTFM_CODEC=m CONFIG_I2C_RTC6226_QCA=m CONFIG_MSM_TOUCH=m
CONFIG_TOUCH_FOCALTECH=y CONFIG_GSI=m CONFIG_IPA3=m`) — the same override mechanism QC uses.

**Where it stands after a clean rebuild (the honest picture):** a *truly clean* source build
revealed that the source profile has never produced a full module set — the original build's
display/audio modules came from the **working (prebuilt)** profile, not source. So completing a
100%-from-source build is a real device bring-up: every device ext-module needs its CONFIG wired
into the make-line (the `BOARD_KERNEL_EXTRA_MAKE_FLAGS` hook is built and proven), and the big
ones (display, audio, IPA) will likely need 6.6 source ports too. This part leans on device
knowledge (which audio codecs, display config) that you (the kernel's author) have.

**Done from source now:** kernel compiles; patches 0001–0003 fix real source bugs; the config
hook builds `focaltech_fts` (touch), `btpower`, `btfmcodec`, `radio-i2c-rtc6226-qca`.

**Remaining module → CONFIG map** (add to `BOARD_KERNEL_EXTRA_MAKE_FLAGS`, same as the 5 already there):
| Module | Config | Notes |
|---|---|---|
| `msm_drm` (display, BOOT) | `CONFIG_DRM_MSM=m` | large — may need 6.6 port |
| `aw882xx_dlkm` (audio) | `CONFIG_SND_SOC_AW882XX=m` | audio codec |
| `tfa98xx_dlkm` (audio) | `CONFIG_SND_SOC_TFA98XX=m`? | config gate not confirmed |
| `qmp_dlkm` (audio) | `CONFIG_SND_SOC_*` (qmp1000) | gate not confirmed |
| `btfm_slim_codec` | `CONFIG_BTFM_SLIM=m` | |
| `smem-mailbox` | (gate not found) | data-kernel |
| `gsim`/`ipam`/`ipanetm` (IPA) | `CONFIG_GSI=m CONFIG_IPA3=m` + `DATAIPADRVTOP=…` | compiles but fails on `ipa_wdi3.h:1107` (6.6 port) |

`BOARD_KERNEL_MODULES_LOAD_ALLOW_MISSING := true` covers vendor-list misses; **boot** modules
(`msm_drm`, `focaltech_fts`) must actually build. The `working` profile stays as the known-good
fallback. `patches/0004` needs regen to match the final kernel.mk (the ext-only scoping edit).

---

## Decisions to lock BEFORE Phase 2 (they ripple through everything)

- [x] **Root solution:** **KernelSU-Next** (decided 2026-11-20), built into the msm-6.6 kernel
- [x] **SELinux policy:** **ship enforcing, switchable to permissive behind a password** (decided 2026-11-20)
- [x] **Chroot storage:** **one ext4 image file per chroot on `/data`, loop-mounted** (decided 2026-11-20)
      → *never bake multi-GB rootfs into `system.img`*
- [x] **A/B or A-only slots** confirmed for this device (affects boot/flash steps): **A/B, virtual A/B** (super 9663676416, groups `qualcomm_dynamic_partitions_{a,b}`)

---

## Phase 0 — Get a clean vanilla LineageOS booting (DO THIS FIRST)

Do not integrate anything until stock LOS boots and is stable.

- [x] Full source synced, device tree present (`device/nothing/FroggerPro`), vendor blobs build
- [x] **Build blocker fixed:** `-Werror=range-loop-construct` in the qcom audio HAL
      — `const auto cp` → `const auto& cp` at
      `hardware/qcom-caf/sm8750/audio/primary-hal/hal/core/Module.cpp:691`
- [ ] Resume the build after the current run errors out:
      ```bash
      source build/envsetup.sh && brunch FroggerPro
      ```
      (Incremental — rebuilds only `Module.o` → `libaudiocorehal.qti` → `vendor.img` → zip)
- [x] Build completes, produces `out/target/product/FroggerPro/lineage-*.zip`
- [x] Rebuild after 2026-11-19 DTB `-@` / early-modules / recovery AVB fixes
- [x] Past bootloader → past Lineage logo (QRTR 0008, sound card 0009/btfm_slim_codec) → Android UI reached (11:51)
- [x] Display dark → dvdd_en load-order fix (in tree); touch → FT3683G driver (working, chip 0x5672)
- [x] NFC ANR loop (stole window focus) → `libnfc-nci.conf` added (in tree, untested)
- [ ] Flash a build with patch 0010 (recovery module list); confirm recovery + fastbootd
- [ ] Flash to device, **confirm it boots to setup**
- [ ] Sanity check: WiFi, mobile data, calls, camera, fingerprint, Glyph (Nothing-specific) all work
- [ ] Device stable for normal use for a day before layering anything on

---

## Phase 1 — Make your fixes durable (version control)

Your `.repo/local_manifests/` is empty and modified trees (`hardware/qcom-caf`, `device/nothing/*`,
kernel) are **not tracked** — a `repo sync` will silently revert fixes like the Module.cpp one above.

- [x] Create a `patches/` directory with the audio HAL fix captured as a `.patch` + an apply script
      (`patches/0001-qcom-audio-hal-fix-range-loop-construct.patch`, run `./patches/apply-patches.sh` after every sync)
- [ ] `git init` the specific trees you modify (`hardware/qcom-caf/...`, kernel, device tree) and commit
- [ ] Write a `local_manifest.xml` pinning your device/kernel/vendor repos to fixed revisions
- [ ] Document every out-of-tree change in this file's **Change Log** section at the bottom

---

## Phase 2 — Root

- [x] KernelSU-Next wired into the kernel source (2026-11-20, see Change Log); **not built yet**
- [ ] Build `boot.img`, check the build log prints `-- KernelSU-Next version: 33553` (not the fallback `1`)
- [ ] Install the KernelSU-Next manager matching that version. **Staying on `dev` (decided 2026-11-20)**,
      currently `v3.4.2-198-g7ccf6147`: use a dev/CI manager build from the same commit range, not the
      v3.4.2 release APK. A `git pull` in `KernelSU-Next/` changes the version, so update the manager with it
- [x] SELinux switch written (2026-11-20): `device/nothing/FroggerPro/selinux-switch/`, installed to
      `/system_ext/bin/selinux-switch`. Syntax-checked only, **not built or run on device**
- [ ] On device: `su -c selinux-switch set-password`, then `permissive` (asks for it), `enforcing`, `status`;
      reboot and confirm it comes back Enforcing. Any app granted root can still `setenforce` directly,
      so root grants are the real gate
- [ ] Choose root (see Decisions above) and integrate:
  - **KernelSU:** add the KernelSU driver to the kernel tree, enable in defconfig, build boot.img
  - **Magisk:** patch the built `boot.img` with the Magisk app, or bake via addon.d
- [ ] Flash, confirm root (e.g. `su` in adb shell / root manager app lists itself)
- [ ] Verify SafetyNet/Play Integrity stance matches your intent (pentest device usually doesn't care)

---

## Phase 3 — NetHunter kernel (the core integration)

All the pentest capability lives in the kernel. Patch
`device/nothing/FroggerPro-kernel/android_kernel_msm-6.6_nothing_sm7750`.

- [ ] **WiFi injection / monitor mode** — mac80211 injection enabled
- [ ] **External adapter drivers** (as loadable modules): RTL8812AU / RTL8814AU / RTL8188EUS / RT2800USB, etc.
- [ ] **USB gadget (ConfigFS)** for HID attacks, BadUSB, Ethernet:
  - `CONFIG_USB_CONFIGFS_F_HID`, `F_RNDIS`, `F_ECM`, `F_ACM` (CDC), `F_MASS_STORAGE`
- [ ] **Netfilter / nf_tables** extra modules enabled
- [ ] **CONFIG_WIRELESS** extras, cfg80211 vendor cmds
- [ ] Rebuild `boot.img` (much of the above is already upstream in 6.6 — mostly enabling configs
      + a few out-of-tree wifi modules)
- [ ] Flash, then **verify on-device:**
  - [ ] `airmon-ng` / `iw` can set an interface to monitor mode
  - [ ] Packet injection works (`aireplay-ng --test`)
  - [ ] USB gadget modes enumerate on a host (HID keystroke injection test)

---

## Phase 4 — NetHunter app layer

- [ ] Install the generic NetHunter installer zip, **or** build a device-specific NetHunter for FroggerPro
- [ ] NetHunter app + NetHunter Store + NetHunter-KeX installed
- [ ] App launches, reports kernel features green (monitor mode, HID, etc.)

---

## Phase 5 — Chroots (Kali, then BlackArch)

- [ ] **Kali** ARM64 rootfs deployed via the NetHunter app (`Chroot Manager`), mounted from `/data`
- [ ] Kali chroot boots (`bootkali`), VNC/terminal reachable, `apt update` works
- [ ] **BlackArch** ARM64 chroot alongside Kali (plan below, mapped out 2026-11-20)
- [ ] Both chroots coexist without clobbering each other's mounts

### BlackArch plan (2026-11-20)

**Facts this rests on (checked 2026-11-20):**
- BlackArch has a real **aarch64 binary repo** (`blackarch.org/blackarch/blackarch/os/aarch64/`, updated
  2026-11-16, ~3000 package files by listing estimate) and says it supports the Arch Linux ARM aarch64
  platforms. So no compiling on the phone.
- Base rootfs: `http://os.archlinuxarm.org/os/ArchLinuxARM-aarch64-latest.tar.gz` (829 MB, 2026-08-05) with
  `.md5` and `.sig` next to it.
- `strap.sh` check from blackarch.org/downloads: `echo d338a4bb95d9e09f97508da68ac9e17d963b85f6 strap.sh | sha1sum -c`
  (re-read the page at install time; the sum changes when strap.sh does).
- Kernel (our 6.6.143 config): loop, ext4, tmpfs, FUSE, SysV IPC, POSIX mqueue, binfmt_misc, seccomp = **y**.
  `CONFIG_SECURITY_LANDLOCK` and `CONFIG_USER_NS` are **not set**.
- NetHunter's installer owns `/data/local/nhsystem` (Kali in `kali-arm64`, symlink `kalifs`) and on reinstall
  finds any `kali-*` dir there and unmounts/kills whatever uses it.

**Layout (chroot decision = one ext4 image per chroot):**
- `/data/local/chroots/blackarch.img`: sparse ext4 image, start at 32 GB (grows later, see below)
- `/data/local/chroots/blackarch/`: mount point
- `/data/local/chroots/ba-*.sh`: scripts, source in `frogger-build/blackarch/` (written 2026-11-20,
  shellcheck clean, **not run on the phone yet**; later baked into the ROM, Phase 6):
  `ba-common.sh` (settings, overridable via `BA_DIR`/`BA_IMG`/`BA_MNT`/`BA_SDCARD`/`BA_DNS_FALLBACK`),
  `ba-create.sh <tarball> [size]` (steps 2-3 + Android groups), `ba-mount.sh` (step 4, idempotent, writes DNS),
  `ba-enter.sh [cmd...]`, `ba-umount.sh [--force]`. Each re-runs itself in init's mount namespace
  (`nsenter -t 1 -m`), since su may give a private one whose mounts vanish with the session.
  Push: `adb push frogger-build/blackarch/. /data/local/tmp/ba/`, then as root copy into `/data/local/chroots/`
- Kept **outside** `/data/local/nhsystem` and never named `kali-*`, so NetHunter installs/updates never touch it.
  Kali can later move into `/data/local/chroots/kali.img` the same way (the NetHunter app expects its own path,
  so that needs a symlink or bind at `nhsystem/kali-arm64`).

**Steps:**
1. [ ] Space check on the phone: `df -h /data`. 32 GB image + Kali full rootfs (~10+ GB unpacked) must fit
   with room to spare.
2. [ ] Create the image on the phone as root: `truncate -s 32G blackarch.img`, `mke2fs -t ext4 -L blackarch blackarch.img`
   (Android ships `mke2fs`), `mount -o loop,noatime blackarch.img blackarch/`.
3. [ ] Download the ALARM tarball + `.md5` on the PC, check the md5 (and the `.sig` with the ALARM key if gpg
   is set up), `adb push` it, extract as root with NetHunter's busybox: `tar -xzpf ... -C blackarch/`
   (no bsdtar on Android; file capabilities such as `ping`'s are lost: reinstall `iputils` inside once pacman works).
4. [ ] `ba-mount.sh`: loop-mount the image (if not mounted), bind `/dev`, `/dev/pts`, `/proc`, `/sys`; tmpfs on
   `/tmp` and `/run`; optional bind `/sdcard` → `/mnt/sdcard`; write `/etc/resolv.conf` from the phone's DNS
   (`getprop net.dns1` is empty on modern Android: use a fixed resolver or read it from `dumpsys connectivity`).
   Idempotent: every mount checked with `mountpoint -q` first. `ba-enter.sh` = `chroot ... /usr/bin/env -i HOME=/root TERM=$TERM PATH=... /bin/bash -l`.
   `ba-umount.sh` = reverse order, `umount -l` fallback, then the loop device.
5. [ ] Inside, first boot: `pacman-key --init && pacman-key --populate archlinuxarm`; remove the ALARM kernel/firmware
   packages that make no sense in a chroot (`linux-aarch64`, `linux-firmware`); `pacman -Syu`.
6. [ ] pacman sandbox (no Landlock on this kernel): first try `pacman -Syu` as is. If it errors on the sandbox or
   the `alpm` download user can't reach the network, set `DisableSandbox` in `/etc/pacman.conf` (keep the rest).
7. [ ] Android network groups: non-root users in the chroot need Android's inet group to open sockets. Add
   `groupadd -g 3003 aid_inet && groupadd -g 3004 aid_net_raw` and put the chroot user (and `alpm`, if the
   download user is kept) in them. Root in the chroot is unaffected.
8. [ ] BlackArch: download `strap.sh`, check its sha1 against the downloads page, run it, then
   `pacman -Sgg | grep blackarch | cut -d' ' -f1 | sort -u` to list categories.
9. [ ] Install **by category**, not the whole `blackarch` group (thousands of packages; far beyond 32 GB and many
   are x86-only or GUI): start with `blackarch-wireless`, `blackarch-scanner`, `blackarch-recon`,
   `blackarch-webapp`, `blackarch-exploitation`, `blackarch-cracker`, `blackarch-sniffer`, `blackarch-bluetooth`.
   Check each with `pacman -Sp --print-format '%s' <group> | awk '{s+=$1} END {print s/2^30 " GiB"}'` first.
10. [ ] Coexistence test: Kali (`bootkali` from the NetHunter app) and BlackArch entered at the same time;
    unmount one and confirm the other's `/dev`, `/proc`, `/sys` binds survive; reinstall the NetHunter zip and
    confirm `/data/local/chroots` is untouched.
11. [ ] Hardware passthrough: external Wi-Fi adapter (RTL88XXAU / ath9k_htc) visible in both chroots,
    `airmon-ng`/monitor mode from BlackArch; HID gadget stays a NetHunter-app function.

**Grow the image later (no data loss):** unmount the chroot binds, `truncate -s 64G blackarch.img`,
`losetup -c /dev/block/loopN`, `resize2fs /dev/block/loopN`. Shrinking needs the image unmounted and `e2fsck` first.

**Known limits on this kernel:** no `USER_NS`, so anything that builds its own sandbox or container (`bwrap`,
podman/docker rootless, Chromium's sandbox) fails inside the chroot. Adding `CONFIG_USER_NS=y` is a kernel
config change if it's ever needed.

---

## Phase 6 — Bake-in defaults & hardening

- [ ] Prebuilt APKs baked into ROM: NetHunter app, NetHunter Store, Termux, F-Droid
- [ ] **ProtonVPN APK** (NOT the `.deb` in the repo root — that's a Debian package for the *chroot*)
- [ ] Decide final SELinux posture (revisit Phase-2 decision; move toward enforcing + sepolicy if feasible)
- [ ] Full-disk encryption posture decided (pentest devices often disable or weaken — know the tradeoff)
- [ ] Final signed build, documented flash procedure

---

## Key paths

| What | Path |
|---|---|
| Device tree | `device/nothing/FroggerPro/` |
| Kernel tree | `device/nothing/FroggerPro-kernel/android_kernel_msm-6.6_nothing_sm7750/` |
| Audio HAL (patched) | `hardware/qcom-caf/sm8750/audio/primary-hal/hal/core/Module.cpp` |
| Build output | `out/target/product/FroggerPro/` |
| Lineage makefile | `device/nothing/FroggerPro/lineage_FroggerPro.mk` |

## Build host notes

- 24 cores / 30 GB RAM / 31 GB swap. Build uses 26 local SISO jobs — **tight on RAM** (already deep in swap).
- If you hit non-deterministic/weird link failures, suspect an OOM-kill first: lower parallelism
  (`m -j18 bacon`) or add zram before blaming the tree.
- Resume an interrupted/failed build incrementally — ninja/SISO state persists; just re-run `brunch FroggerPro`.

---

## Change Log (record every out-of-tree modification here)

| Date | File | Change | Why |
|---|---|---|---|
| 2026-11-16 | `hardware/qcom-caf/sm8750/audio/primary-hal/hal/core/Module.cpp:691` | `const auto cp` → `const auto& cp` | `-Werror=range-loop-construct` with clang-r596125; loop copied a `pair<int,set<int>>` (captured in `patches/0001-...`) |
| 2026-11-16 | `device/nothing/FroggerPro/BoardConfig.mk` + `vendor/lineage/config/BoardConfigLineage.mk` (patch 0002) | Add video-driver dir to the RW allowlist via a `DEVICE_SRC_DIR_RW_ALLOWLIST` hook (abspath) | qcom video-driver writes in-tree symlinks + generated header during kernel-module build; RO source sandbox rejects it. Must be an **absolute** path, and appended through Lineage's allowlist (its `:=` at config.mk:502 runs after the device BoardConfig and would clobber a direct set). `IS_WRITABLE := true` was wrong — it conflicts with Lineage's allowlist. Requires a full reconfigure (`brunch`), not a bare ninja resume |
| 2026-11-16 | `.../configs/vendor/FroggerPro.config` | Added mac80211 base + external USB Wi-Fi drivers (ath9k_htc, rtl8xxxu, rt2800usb, mt76*), RNDIS gadget, commented `CONFIG_KSU` | NetHunter external-adapter support + staged KernelSU (keep kernel tree under git) |
| 2026-11-16 | `.../wlan/qcacld-3.0/Kbuild:1287` (patch 0003) | Gate `wlan_cfg80211_ftm.o` on `CONFIG_NL80211_TESTMODE` instead of the stale make var `QCA_WIFI_FTM_NL80211` | Pre-existing qcacld ordering bug: make var computed before kernel config loads → `n` → FTM def compiled out while HDD caller compiled in → `wlan_cfg80211_ftm_testmode_cmd/_rx_event` undefined at modpost. NOT caused by the config additions (resolved .config had testmode=y) |
| 2026-11-16 | `device/nothing/FroggerPro/BoardConfig.mk` | `BOARD_KERNEL_MODULES_LOAD_ALLOW_MISSING := true` | Vendor module load list (from working-6.6.139 prebuilt) names 4 modules this source config doesn't build: `radio-i2c-rtc6226-qca` (FM) + IPA aux `gsim`/`ipam`/`ipanetm`. Core rmnet/IPA built fine. **Superseded** by the ext-module config injection below (now building them properly) |
| 2026-11-16 | `vendor/lineage/build/tasks/kernel.mk` (patch 0004) + `device/nothing/FroggerPro/BoardConfig.mk` | `KERNEL_MAKE_FLAGS += $(BOARD_KERNEL_EXTRA_MAKE_FLAGS)`; set the 7 QC ext-module `CONFIG_*` flags | QC ext modules (bt-kernel, touch-drivers, dataipa) get configs from QC's `BT_SELECT`/bazel `config_opt`, which Lineage's generic ext-module flow doesn't run; some have no kernel Kconfig entry. Inject on the make line instead. Builds `btpower`/`btfmcodec`/radio/`focaltech_fts`/gsi/ipa from source |
| 2026-11-19 | `.../scripts/Makefile.lib:381` (patch 0006) | Add `DTC_FLAGS += $(if $(filter %.dtbo, $@), -@)` | Techpack and board `.dtbo`s built without `-@` emitted no `/__symbols__`, leaving `kera.dtb` missing 38 symbols (`sde_cesta`, `sde_dp`, `mdss_mdp`, `adsp_loader`, `cam_cci0`, etc.) and `fdtoverlaymerge` unable to resolve `fsa4480`/`pm8550_gpios` — caused ABL `ufdt_apply_overlay` failure and bootloader hang |
| 2026-11-19 | `vendor/lineage/build/tools/merge_dtbs.py:586` (patch 0005) | Call `future.result()` in `as_completed(futures)` validation loop | Previously swallowed all 367 `ufdt_apply_overlay` `CalledProcessError` failures, allowing broken `dtb.img`/`dtbo.img` to pass the build silently |
| 2026-11-19 | `device/nothing/FroggerPro/configs/kernel/source-early-modules.mk` | Append `SOURCE_EARLY_MODULES` to `BOARD_VENDOR_RAMDISK_KERNEL_MODULES_LOAD` and sync `BOARD_RECOVERY_KERNEL_MODULES_LOAD` | Restores 145 orphaned platform modules (`i2c-msm-geni`, `spi-msm-geni`, `msm_geni_serial`, `pinctrl-spmi-gpio`, `qcom-amoled-regulator`, `qrtr-smd`, `pci-msm-drv`, etc.) into `modules.load` without dropping `zsmalloc`/`zram`/`nothing_writeback_kmsg` |
| 2026-11-19 | `device/nothing/FroggerPro/bootimg.mk` | Sign prebuilt AERA `recovery.img` with `avbtool add_hash_footer` when `BOARD_AVB_ENABLE=true` | Previously `cp -f` produced an unsigned `recovery.img` despite `vbmeta.img` chaining `recovery` |
| 2026-11-19 | `.../net/qrtr/ns.c:94` (patch 0008) | `QRTR_NS_MAX_LOOKUPS` 64 → 1024 | Hang on **Lineage boot animation**: the 6.6.143 merge (`c566814c4a5e`) added a *global* 64-lookup cap in the QRTR name service; sm7750 exceeds it (`qrtr: ctrl_cmd_new_lookup(): QRTR client node exceeds max lookup limit!`), so the QTI sensors HAL never finds its SSC services → `android.hardware.sensors.ISensors/default` never registers → `sensorservice` never starts → system_server main thread blocks forever. Diagnosed by flashing `vendor_boot-debug.img` (adb unauthenticated during boot). `qrtr.ko` loads from `vendor_boot` first stage |
| 2026-11-19 | `.../audio-kernel/asoc/Kbuild` (patch 0009) | Add `MACHINE_OBJS += sun.o` + `obj-$(CONFIG_SND_SOC_SUN) += machine_dlkm.o` | Second boot-animation stall (after 0008): Kbuild had no SUN machine rules, so `machine_dlkm.ko` was never rebuilt for 6.6.143 (only a stale 6.6.127 copy in `KERNEL_OBJ`), `ALLOW_MISSING` silently dropped it, no sound card registered, QTI audio HAL looped in `wait_for_snd_card_to_online`, audioserver never published. Mirrors QC `audio_modules.bzl` |
| 2026-11-19 | `device/nothing/FroggerPro/kernel-modules.mk:405` | Load `qti-fixed-regulator.ko` before `msm_drm.ko` | **No display (panel unpowered).** Panel's `dvdd_en` has no `dvdd_en-supply` phandle (stock DT is the same); `regulator_get` finds it via the by-name fallback (`regulator_lookup_by_name`, core.c:2067), which only works if the `qti-reg-fixed-voltage` driver already registered it. Ours only added that module via the stock-list tail, after `msm_drm` → dummy supply → `regulator_late_cleanup` disabled `dvdd_en` (GPIO 108) ~32s. Verified on rooted stock: `dvdd_en` enabled, consumer `soc:qcom,dsi-display-primary-dvdd_en`, stock load order fixed-reg #72 < msm_drm #251. `vci`/`vddio` are RPMh LDOs by phandle (probe defers), so unaffected. Stock reference dump: `frogger-build/stock-ref-20261119/` |
| 2026-11-19 | `vendor/nothing/FroggerPro` (re-extracted) + `proprietary-files.txt` + `configs/stock-audio-core.json` | Blobs updated 2609021559 → **2610211625** (FroggerPro_C5.0-261021-1625, the stock now on the phone) | Source: `/home/tek/Downloads/flash_20261119_075913` unpacked to `/mnt/frogger/stock-dump-261021` with prebuilt `fsck.erofs`; `bash device/nothing/FroggerPro/extract-files.sh /mnt/frogger/stock-dump-261021`. 181 blobs changed (mostly camera; also `libar-pal`, `qcrilmsgtunnel.apk`, `libqcrilNr`, radio-config, keymint/strongbox, fingerprint, vibrator). List edits: `vendor.noth.hardware.camera-V1-ndk` → `-V2-ndk`; dropped `KmInstallKeybox`, `sarconfig*.json`, `libesesbprovision`, `libsbprovision` (gone from stock). `libar-pal.so` sha256 bumped (same 3,211 exports). Sep backup: `/mnt/frogger/blob-backup-2609021559` |
| 2026-11-19 | `vendor/lineage/build/tasks/kernel.mk` (patch 0010) + `configs/kernel/source-early-modules.mk` | Write `vendor_ramdisk/lib/modules/modules.load.recovery` from `SOURCE_EARLY_MODULES` via `BOARD_VENDOR_RAMDISK_RECOVERY_MODULES_LOAD_LINEAGE` | **Recovery/fastbootd dead** (reboots to bootloader ~20s). The AERA recovery is prebuilt, ramdisk only, with 6 modules (6.6.92) and no load list, so `BOARD_RECOVERY_KERNEL_MODULES_LOAD` never shipped; after the vendor_boot trim to 128 modules recovery mode had no display/USB/PMIC. Stock ships a 309-entry `modules.load.recovery`; SOURCE_EARLY_MODULES (315) covers all of it. Preflight now requires >=300 entries incl. msm_drm/dwc3-msm |
| 2026-11-19 | `frogger-build/flash-lineage.sh` | Logical partitions flashed as one `lpmake` sparse `super.img` from the bootloader (layout copied from super_empty: 9663676416, 3 metadata slots, virtual_ab, groups `qualcomm_dynamic_partitions_{a,b}` 9659482112) | No dependency on recovery/fastbootd for installs |
| 2026-11-19 | `vendor/lineage-priv` → `/mnt/frogger/lineage-priv.disabled`, `vendor/extra` → `/mnt/frogger/vendor-extra.disabled` | Test-key build | User request to rule out signing. `vendor/extra/product.mk` overrode the default cert with an incomplete set (no nfc key → NfcNciApex build failure). keys.mk app overrides must use Soong module names |
| 2026-11-19 | `device/nothing/FroggerPro/BoardConfig.mk` + `patches/` | Remove duplicate `AB_OTA_PARTITIONS` line 458; remove obsolete `patches/0003`; add `patches/0005-0007`. (**Not applied:** `BOARD_DTBOIMG_PARTITION_SIZE` is still `52428800`) | Clean up duplicate OTA partition entries, fix `apply-patches.sh` drift on 6.6.143, and preserve `vendor/lineage` `envsetup.sh`/`clean_headers.sh` edits |
| 2026-11-19 | `device/nothing/FroggerPro/BoardConfig.mk:77` | Add `CONFIG_SLIM_BTFM_CODEC=m` to `BOARD_KERNEL_EXTRA_MAKE_FLAGS` | `btfm_slim_codec.ko` was never built from source → sound card deferred forever → audio HAL never registered → system_server watchdog loop on the Lineage logo |
| 2026-11-19 | `.../touch-drivers/focaltech_ft3683g/` (new) + `touch-drivers/Kbuild` | Nothing's FocalTech V4.2 FT3683G SPI driver, copied from `NothingOSS/android_kernel_msm-6.6_nothing_sm8735` (`touch-drivers/focaltech_tp`), still output as `focaltech_fts.ko` | QC's generic `focaltech_touch` can't read the chip ID (-5). Nothing left this driver out of the 4a Pro source drop. Also set `FTS_AUTO_UPGRADE_EN 0` in the generic driver's `focaltech_config.h:223` (it would flash QC's placeholder firmware) |
| 2026-11-19 | `.../wlan/qcacld-3.0/Makefile:32` | `KBUILD_OPTIONS += WLAN_CTRL_NAME?=wlan` | Driver never created `/dev/wlan` (Wi-Fi HAL: `Failed to access driver state control param`). QC's Android.mk passes it, Lineage's flow doesn't |
| 2026-11-19 | `vendor/nothing/FroggerPro` (`libnfc-nci.conf`) | Ship stock `/vendor/etc/libnfc-nci.conf` | `st_getcplc` aborted (`config_path != ""`) → NFC HAL never started → NFC app ANR'd 17× and stole window focus (display flicker, touch seemingly dead). Stock config also sets 5 SE endpoints (eSIM on ST54L) |
| 2026-11-19 | `vendor/qcom/opensource/audio-hal/st-hal-ar/` (`SharedMemoryWrapper.cpp:25,31`, `SoundTriggerHw.cpp:98`) | Fix format strings (`%s … fd %d`, `%zu`) | Real format-string bugs found in the build-warning audit |
| 2026-11-19 | `device/nothing/FroggerPro/framework_compatibility_matrix.xml` + `vintf/device_framework_matrix.xml` | `INtCamService` version `1` → `1-2` | Oct camera service registers V2 (matches stock matrix) |
| 2026-11-19 | `vendor/nothing/FroggerPro/proprietary-files.txt` | Add `libextensionpluginmodule.so` | New dependency of the Oct camera stack (`libchifeature2`, `com.qti.chi.override`) |
| 2026-11-19 | `device/nothing/FroggerPro/kernel-modules.mk:408` | Restore the dropped space: `msm_drm.ko frpc-adsprpc.ko` | Load-order edit merged the two names into one nonexistent module; ALLOW_MISSING hid it and both loaded last from the stock tail |
| 2026-11-19 | `lineage-priv/keys/keys.mk` | Restored 79 `PRODUCT_CERTIFICATE_OVERRIDES` (APEX names + app module names) | Had been trimmed at 12:09, leaving all 37 APEXes on AOSP test keys. Trimmed copy: `/mnt/frogger/blob-backup-2609021559/keys.mk.1209-trimmed` |
| 2026-11-19 | `device/nothing/FroggerPro/bootimg.mk` + `flash-lineage.sh` | Recovery rule appends an lz4 newc segment to the prebuilt AERA ramdisk with `lib/modules/{atmel_mxt_ts,gpu_dump_skip_cdev,haptic,hapticdrv,qts,ft3683g}.ko` built from our kernel (`ft3683g.ko` = our `focaltech_fts`), then AVB-signs as before. Preflight parses all segments and fails unless the winning copy of every recovery `lib/modules/*.ko` matches the kernel vermagic | AERA ships those modules for 6.6.92/6.6.127, but recovery runs our 6.6.143 `boot.img` kernel, so haptics and the touch fallback failed. Also, because the recovery ramdisk unpacks over vendor_ramdisk, AERA's stale `qts`/`hapticdrv`/`gpu_dump_skip_cdev` were **overwriting** the 6.6.143 copies that `modules.load.recovery` (0010) loads. The overlay copies are byte-identical to vendor_ramdisk's. AERA source tree: `android_device_nothing_froggerpro-AERA` (branch `aera-16.0`, needs the AERA/TWRP manifest; it can't build inside the Lineage tree) |
| 2026-11-19 | `frogger-build/flash-lineage.sh` | `--check` preflight: regulator-before-msm_drm, no tail placement, every listed module packaged, 6.6.143 vermagic, qrtr in vendor_boot, `modules.load.recovery` ≥300 entries | Catch the load-list and recovery failures before flashing |
| 2026-11-19 | `configs/kernel/recovery-modules.load` (new) + `source-early-modules.mk` | Recovery load list = stock vendor_boot `modules.load.recovery` order (349) filtered to our ramdisk (314) | With the dependency-order list (315, `qcom_q6v5_pas` at #25, 6 non-stock extras) recovery still returned to the bootloader: first-stage init treats any module load failure as fatal. pstore does not survive on this ABL, so stock order is the evidence-based choice |
| 2026-11-19 | `lineage_FroggerPro.mk` | `PRODUCT_MODEL := A069P` (was FroggerPro) | **Camera provider SIGILL** in `libmorpho_video_stabilizer.so` `MorphoVideoStabilizer_init` (EIS/GME node) on every camera open; stock resolves `ro.product.model=A069P` and the Morpho/Nothing camera libs are licensed to it. The crash loop made the screen flicker while Aperture retried |
| 2026-11-19 | `configs/props/display-stock.mk` (new, included from device.mk) | 58 stock display/SurfaceFlinger/brightness vendor props | First boot sat at 60 Hz with no content-based refresh switching, no HDR/wide colour, AOSP brightness curve |
| 2026-11-19 | **First full boot** (15:09 test-key build) | Lineage 24 boots in ~1 min: display (dvdd_en on), touch, 35 sensors, audio card, Wi-Fi, BT, dual SIM + data, NFC, 2 cameras listed, fingerprint, SELinux enforcing | Logical partitions flashed as `lpmake` super.img from the bootloader |
| 2026-11-19 | `prebuilts/crdroid/vendor.nukisystems.nanoglyph.matrix-service` (binary patch, `.orig` kept) | Model checks "FroggerPro" (len 10) -> "A069P" (len 5) at 3 sites | After `PRODUCT_MODEL := A069P` the Glyph matrix HAL aborted `Unsupported model` in a loop (50 tombstones). Details in `prebuilts/crdroid/NANOGLYPH_A069P_PATCH.md`. Verified on device: running, IMatrixLeds + IRedLed registered; camera EIS also verified with A069P |

| 2026-11-19 | `device/nothing/FroggerPro/configs/props/display-stock.mk:12` | `ro.surface_flinger.set_idle_timer_ms` 1050 → 0 | **Whole-screen flicker/dimming while idle, stops on touch.** SurfaceFlinger idle timer dropped the panel 60→30 Hz after ~1 s idle; on the rm69260 BOE DSC panel every `send_refreshrate_cmd` runs the AOD brightness recovery (`recovery brightness … when exit aod`, 6864→6562→5872), which dims/flickers the screen. Touch boosts back to 60 Hz. dmesg showed a 30↔60 switch every ~5 s. Runtime test (idle props 0, min/peak refresh 60) cut switches but did not stop them; `resetprop` is not on the Lineage build, so `ro.*` needs a rebuild. **Unverified on device until a build made after 16:25 is flashed.** If it persists: fix the AOD brightness recovery in `msm_drm` `send_refreshrate_cmd` |
| 2026-11-19 | `.../wlan/platform/Makefile` (patch 0011) | Comment out `CONFIG_ICNSS2_DEBUG=y` / `CONFIG_CNSS2_DEBUG=y` | **Recovery kernel panic ~22s** (`kernel_panic,bug`; pstore kept it): AERA loads Wi-Fi, `icnss_setup_dms_mac` gets no DMS MAC with the modem down, `ICNSS_ASSERT` -> `BUG()`. Makefile defaults to debug when built without QC Android.mk; production `sun_gki_defconfig` has neither |
| 2026-11-20 | AERA tree `frameworks/native/libs/binder/IServiceManager.cpp` (`patches/aera/0001`, apply from `/mnt/frogger/aera-16.0` with `patch -p1`) | Recovery variant of `openDeclaredPassthroughHal()` now `dlopen`s `<interface>.<instance>.so` instead of returning `nullptr` | **Recovery crash loop, no display/touch** (Android itself fine). AERA's `GpuRenderer` dlopens the vendor Adreno EGL; it calls `GraphicBufferMapper` → Gralloc5 → `AServiceManager_openDeclaredPassthroughHal("mapper","qti")`, which the recovery libbinder hard-codes to `nullptr`; no HIDL mapper 4/3/2 on our vendor → `F GraphicBufferMapper: gralloc-mapper is missing`, SIGABRT ~1 s after each start, init restarts every 5 s, then reboot. Ramdisk `libbinder.so` = recovery variant (md5 7e0843d4…), `libui.so` = system variant (only one exists), so the fix has to be in libbinder. Recovery `LD_LIBRARY_PATH` includes `/vendor/lib64/hw`. Touch is not a separate bug: `runatboot.sh` loads `ft3683g`/`fts_ts`, which then suspends when the screen blanks. **Not built or tested yet.** Fallback if it fails: make `GpuRenderer::Initialize` return false (software LVGL) |
| 2026-11-20 | Kernel `drivers/Makefile`, `drivers/Kconfig`, `arch/arm64/configs/vendor/FroggerPro.config:75` | `obj-$(CONFIG_KSU) += kernelsu/`; `source "drivers/kernelsu/Kconfig"` before `endmenu`; `CONFIG_KSU=y` (debug off) | Phase 2 root = KernelSU-Next, built in. Same edits as KernelSU-Next `setup.sh`. `drivers/kernelsu` -> `../KernelSU-Next/kernel` (both untracked in the kernel git; KernelSU-Next is its own full-history repo on `dev`, 3553 commits → version 33553). Deps `KPROBES`/`EXT4_FS` are `=y`. **Not built yet** |
| 2026-11-20 | `device/nothing/FroggerPro/selinux-switch/` (new) + `device.mk` (`PRODUCT_PACKAGES += selinux-switch`) | Root-only `system_ext` binary: `status`, `set-password`, `permissive` (needs password), `enforcing` (no password). Password stored as `pbkdf2-sha256$600000$salt$key` (BoringSSL) in `/data/adb/selinux-switch/password`, root 0600; refuses the file if not root-owned 0600; 3 s delay after a wrong password; logs to logcat tag `selinux-switch` | SELinux decision: ship enforcing, switchable behind a password. Runtime-only, so every boot is enforcing (`CONFIG_SECURITY_SELINUX_DEVELOP=y`). Needs no sepolicy: runs in the `su` domain via KernelSU. Passed a `clang++ -fsyntax-only -Wall -Wextra -Werror` check against the tree's bionic/BoringSSL/libselinux headers. **Not built yet** |
| 2026-11-20 | AERA `bootable/recovery/aeraui/core/gpu_renderer.cpp` (`patches/aera/0002`) | `GpuRenderer::Initialize` returns false unless `ro.aera.gpu_renderer` is `true`/`1`, so the UI uses software LVGL straight into the DRM scanout buffers | Recovery still dark after the KernelSU flash: the flashed recovery still had the **unpatched** libbinder (md5 7e0843d4…) and aborted the same way. Software rendering avoids starting the Adreno EGL driver at all. `patches/aera/0001` (libbinder) stays in: harmless, needed only if the GPU path is turned back on |
| 2026-11-20 | `/mnt/frogger/aera-16.0/build-froggerpro.sh` | Fails with `STALE:` if `recovery.img` is older than the run; prints the ramdisk `libbinder.so` md5 | The 11-19 23:44 `--install` copied the 19:49 image: AERA `out/` shows no build activity after 19:49 (last `IServiceManager.o` 19:44, patch written 23:41). Cause not determined (`OUT_DIR` unset in a login shell) |
| 2026-11-20 | `/mnt/frogger/aera-16.0/build-froggerpro.sh` | Re-execs itself under `env -i` (keeps HOME, PATH=/usr/local/bin:/usr/bin:/bin, TERM, LANG, USER, LOGNAME, USE_CCACHE, CCACHE_EXEC, CCACHE_DIR, JOBS); logs every run to `aera-16.0/build-froggerpro.log` | AERA `out/dumpvars-*.log` (written by every `lunch`/`m`) was last touched 11-19 19:39, so **no AERA lunch or m ran** between 19:49 and 11-20 00:04, though the prebuilt was replaced at 20:11, 23:08 and 23:44. Exact cause not found; reproducing the user's chain (`source build/envsetup.sh && croot` in Lineage, then the script) resolves the AERA tree and `out/` correctly. The clean env + log + STALE guard make the next run self-contained and visible |
| 2026-11-20 | Decision | **AERA recovery stays on software rendering** until the Adreno driver's needs in recovery are understood. Turning the GPU path back on = set `ro.aera.gpu_renderer=true` in the recovery props; it then also relies on `patches/aera/0001` (libbinder) | User decision after research |
| 2026-11-20 | **Boot panics after "KernelSU flashed"** (`init_boot_b`) | Flashed the unpatched Lineage `init_boot.img` to slot b; boots clean (`reboot`), up 97 s | `kernel_panic,null` every boot ~25-40 s, with no `su` use. The KernelSU-Next manager had patched `init_boot` (LKM mode: `ksuinit` + its generic GKI `kernelsu.ko`, `no symbol version for module_layout`, taints kernel) onto the 22:36 kernel, which has **no** built-in KSU. Panic trace not captured (no adb root, shell not granted). Root must come from built-in `CONFIG_KSU=y`: `m bootimage` from the 00:15 kernel, flash `boot`, never use the manager's init_boot patch |
| 2026-11-20 | `init/init.frogger-lastkmsg.rc` → `/system_ext/etc/init/` (device.mk), `sepolicy/system_ext/private/frogger_lastkmsg.te` + `file_contexts` | Every boot at `post-fs-data`, init copies pstore `console-ramoops-0`, `dmesg-ramoops-0`, `pmsg-ramoops-0` + `ro.boot.bootreason` into `/data/misc/frogger_lastkmsg/boot-1-*` (rotates to boot-3); type `frogger_lastkmsg_file`, `adb shell` can read | During a panic loop there was no way to read pstore (needs root). In system_ext so it runs as `init` (vendor rc runs as `vendor_init`, which can't write `/data/misc`). `host_init_verifier` passes; policy compiled with checkpolicy against the last build's `sepolicy_neverallows.checkpolicy.conf` + these rules: no neverallow failures (forbidden-rule control fails as expected). **Not built yet** |
| 2026-11-20 | Decision | **No SUSFS.** Reviewed `susfs_guard_lkm` v2.3.0-gki (prebuilt for GKI 6.6.127, symbol CRCs stripped, patches LSM hook lists/kernel text at runtime): would load unchecked on our 6.6.143. If root hiding is ever wanted, build SUSFS into the kernel source instead of an LKM | User decision |
| 2026-11-20 | `kali-nethunter-installer`: `kernels/devices.yml` (`froggerpro-los`), `build.py` (`--seventeen/-17`), `kernels/seventeen/froggerpro-los/Image` (00:15 KSU kernel), `boot-patcher/tools/ak3-core.sh` `ab_slot()` | NetHunter zip `nethunter-20261120_014116-froggerpro-los-seventeen-kalifs_full.zip` (2.1 GB, full rootfs, flashes the KSU kernel). `ab_slot` now falls back to `/proc/bootconfig` then `getprop ro.boot.slot_suffix` | AnyKernel3 read the slot only from `/proc/cmdline`, which has none on this phone (Android 12+ bootconfig), so it would have flashed `boot_a` while slot `b` is active. `block`/`slot_device` in devices.yml are not used by this template. Regex tested with GNU sed only; **busybox test on the phone and the flash itself still pending**. The 01:35 zip has the bug: do not flash it. Flash only with nothing patched on init_boot |
| 2026-11-20 | **/data no longer unlocks** (both kernels) | Old `boot_b` restored from `frogger-build/backup-20261120/boot_b.img` (22:36 kernel); KSU kernel boot also saved there as `boot_b-ksu-after-flash.img` | Every Android boot: `vold: keystore2 Keystore createOperation returned service specific error: -33` (INVALID_KEY_BLOB) at 3.3 s → `mountFstab` fails → `init_user0` fails → `reboot,recovery` (`--reason=init_user0_failed`) at 8.3 s. Same on the old 22:36 kernel that booted fine earlier, so **not the KSU kernel**. Recovery can't unlock /data any more either (`Unable to decrypt metadata encryption`), though it did at ~07:33. Key files in `/metadata/vold/metadata_encryption/key` unchanged since before that. Ruled out: AVB (vbmeta_b flags 3), boot header patch level (both 17.0.0 / 2026-11), module load errors. **Most likely cause (not proven, 07:33 log lost):** AERA recovery's default props are `ro.build.version.release=99.87.36`, `ro.build.version.security_patch=2099-12-31`, vendor 2099-12-31 (`BoardConfig.mk:138` `PLATFORM_SECURITY_PATCH := 2099-12-31`); `keymint-qti` starts at 1.2 s, before prepdecrypt (`SETPATCH=false`) or the system-prop override, so recovery's KeyMint upgraded the rollback-resistant metadata key; the upgraded blob only lived in recovery RAM and the on-disk one is now invalid in the TEE. **Before recovery may unlock /data again: make AERA hand KeyMint the ROM's real version/patch (or skip decryption)**, or it will break the next /data too |
| 2026-11-20 | `fastboot -w` + `erase metadata`, then full `flash-lineage.sh` (no `--wipe`) of the 17:18 build to slot b (`frogger-build/flash-20261120_1753.log`) | **Boots.** KernelSU-Next kernel `#2 … 00:14:35` running, `/data` unlocks (fresh FBE keys), `fts_ts` registered as touchscreen, up 100+ s with no panic. `selinux-switch` and `init.frogger-lastkmsg.rc` present; `/data/misc/frogger_lastkmsg` created | Wiping `/data` fixed the `-33` key error (confirmed on the old kernel first, then reflashed). All old data is gone. **Do not let AERA recovery unlock /data** until its KeyMint gets the ROM's real version/patch (it boots claiming 99.87.36 / 2099-12-31) |
| 2026-11-20 | `KernelSU-Next/kernel/Kbuild` (uncommitted in that repo; `git pull` there will conflict) | `KSU_NEXT_MANAGER_SIZE` 0x3e6 → **0x3fe**, `KSU_NEXT_MANAGER_HASH` → **f2410c2072a6a5fbceb2663f120fea8cd902f42eeff1fdf824f629d831d15360** = DER size / SHA-256 of `~/.android-certs/releasekey.x509.pem` | User chose to sign the self-built dev manager with the LineageOS **releasekey**. The kernel only accepts a manager whose APK v2 cert matches these; it also rejects any signing-block entry other than v2 (+verity padding), so **sign v2-only, no v3**. `BOARD_KERNEL_EXTRA_MAKE_FLAGS` can't carry this: Lineage `kernel.mk` applies it to external modules only, and `TARGET_KERNEL_ADDITIONAL_FLAGS` is documented but not wired. Needs `lunch lineage_FroggerPro-cp2a-user && m bootimage` (current `out/` is the **user** variant), then flash `boot_b`. Check the build log prints `KernelSU-Next Manager signature hash: f2410c20…` |
| 2026-11-20 | Host toolchain for the manager | `~/Android/Sdk`: cmdline-tools 16111833 (sha1-verified), NDK 29.0.14206865, platforms;android-36, build-tools 36.1.0, cmake 3.22.1. JDK 21 at `~/.jdks/jdk-21.0.13.1+2` (sha256-verified). Rust stable 1.100 + `aarch64-linux-android`. `ksud` built with plain cargo + NDK clang (API 26) | Manager needs JDK 21, AGP 8.13.1, Gradle 9.2. Its `setup.sh` writes passwords into tracked `gradle.properties`; not used. An unused manager-only key also exists at `~/.android-keys/ksunext-froggerpro.p12` (made before the releasekey choice) |
| 2026-11-20 | `android_device_nothing_froggerpro-AERA/BoardConfig.mk` (Encryption block) | `PLATFORM_VERSION` 99.87.36 → **17**, `PLATFORM_SECURITY_PATCH` 2099-12-31 → **2026-11-01**, `VENDOR_SECURITY_PATCH` → **2026-04-05** (= ROM's `ro.build.version.release` / `ro.build.version.security_patch` / `ro.vendor.build.security_patch`); dropped the overridden `VENDOR_SECURITY_PATCH := 2021-08-01` | Fix for the /data wipe: recovery's `vendor.keymint-qti` starts on `vendor.sys.listeners.registered` (before `prepdecrypt`), so it always reports the build-time values. `prepdecrypt` SETPATCH can't help: it mounts `by-name/system`, which doesn't exist for logical partitions. Rule: recovery values must be **<= ROM's** (equal = no key upgrade; lower = recovery just can't unlock /data). **Keep in sync when the ROM's patch level changes.** Needs `build-froggerpro.sh --install` + `m recoveryimage` |
| 2026-11-20 | `frogger-build/flash-lineage.sh` preflight | Extracts `prop.default` from the recovery ramdisk (last newc copy wins) and fails if its release / security_patch / vendor security_patch exceed the ROM's `system/build.prop` / `vendor/build.prop` | Tested: current `out/recovery.img` (99.87.36 / 2099) fails, fixed values pass. Blocks flashing a recovery that would break /data again |
| 2026-11-20 | AERA tree `AndroidProducts.mk`, `aera_froggerpro.mk`, `vendorsetup.sh` + `/mnt/frogger/aera-16.0/build-froggerpro.sh` | Product renamed `twrp_froggerpro` → **`twrp_FroggerPro`** (lunch `twrp_FroggerPro-bp2a-eng`); `PRODUCT_DEVICE` stays `froggerpro`, so output stays `out/target/product/froggerpro/`; `vendorsetup.sh` matches old and new names | User request. Verified: lunch resolves, `PRODUCT_OUT` unchanged, build vars show `PLATFORM_VERSION=17`, `PLATFORM_SECURITY_PATCH=2026-11-01`, `VENDOR_SECURITY_PATCH=2026-04-05` |
| 2026-11-20 | `aera-16.0/cts/tests/tests/os/assets/platform_releases.txt` (+ `build-froggerpro.sh` step) | Added `17` (list was `14 15 16 99.87.36`); the build script now appends the device tree's `PLATFORM_VERSION` there if missing | AERA ckati failed after the version fix: `build/make/core/tasks/cts.mk:64: Could not find version "17" in CTS platform release file`. AERA's own snapshot (cts `b0dca604`) had added 99.87.36 the same way. Keeps `PLATFORM_VERSION_LAST_STABLE` = 17 so every `ro.<partition>.build.version.release` (sysprop.mk:81) says 17 |
| 2026-11-20 | **Root working (Phase 2)** | KernelSU-Next built-in, kernel `#3 … 18:11:42` (trusts releasekey 0x3fe / f2410c20…); manager `com.rifsxd.ksunext` 33553 built from the kernel's KernelSU-Next checkout, signed v2-only with `~/.android-certs/releasekey` (`frogger-build/ksunext/KernelSU_Next_33553-releasekey.apk`) | Manager Home shows **Working**; Superuser and Module tabs unlocked. A debug-signed build of the same APK was ignored by the kernel (no su), as expected. Official KernelSU-Next manager APKs will NOT be recognised by this kernel. `adb shell su` needs Shell granted in the manager's Superuser tab |
| 2026-11-20 | `overlay/FroggerFrameworkOverlay/res/values/device_config.xml` + `configs/props/display-stock.mk` | `config_defaultRefreshRate` 60 → **120**, `config_defaultPeakRefreshRate` 144 → **120**; `ro.surface_flinger.use_content_detection_for_refresh_rate` true → **false** (screen locked at 120 Hz) | **Fingerprint wouldn't enroll** (touch on sensor did nothing, screen flickered). Touch FOD events and goodix_fp worked, but `_sde_connector_update_finger_hbm_status`: "fps not equal 120, wait!" — Nothing's display driver only enters UDFPS local-HBM at exactly 120 fps, so the HAL never got UI-ready and timed out (error 3). The ROM capped at 60 Hz, and Android's UDFPS boost targets the panel max (144, modes 30/60/90/120/144). Verified on device with `settings put system min_refresh_rate/peak_refresh_rate 120`: enrollment works, template in `/data/vendor_de/0/fpdata`. ROM change **not built yet**; until then the phone relies on those user settings. Also: `hal_fingerprint_default` is denied setting `persist.vendor.overlay.fp_vendor` (cosmetic). Kernel has no `disp_param` sysfs (stock HAL references it; not needed for enroll) |
| 2026-11-20 | **NetHunter installed (Phase 4) + Kali chroot (Phase 5, Kali part)** | `nethunter-20261120_195142-froggerpro-los-seventeen-kalifs_full.zip` installed with `ksud module install` (log `frogger-build/nethunter-install-20261120.log`); module `nethunter` enabled. Chroot `/data/local/nhsystem/kali-arm64` (+ `kalifs` link), **Kali Rolling 2026.3**, 9.3 GB, aarch64, 1782 packages; nmap 7.99, aircrack-ng, sqlmap, msfconsole, python 3.14.7 run (hydra not included). Apps: NetHunter 2026.3, NetHunter Terminal 2025.4, KeX v5.2.5-1, Store 2019.3b + privileged ext | Installer skips its kernel flash under KernelSU (kernel #3 already running; zip's Image was swapped to #3 so a manual AnyKernel flash wouldn't drop the releasekey trust). Chroot is a plain directory, not the planned ext4 image (move later). Still to do on device: update NetHunter app from the Store, start the chroot from the app, `apt update` |
| 2026-11-20 | **BlackArch chroot (Phase 5)** on the phone | `/data/local/chroots/blackarch.img` (sparse ext4, grown 32 → 96 GB online with `truncate` + `losetup -c` + `resize2fs`), Arch Linux ARM aarch64 (tarball MD5 + GPG-verified, key 68B3537F39A313B3E574D06777193F152BDBE6A6), keyring populated, `linux-aarch64`/`linux-firmware` removed, `pacman -Syu` done, BlackArch `strap.sh` (sha1 d338a4bb… = downloads page) → `[blackarch]` repo ready (51 groups). Installing 1,557 of 1,624 tools from wireless/scanner/recon/webapp/exploitation/cracker/sniffer/bluetooth (67 unresolvable on aarch64; 8.26 GiB download), detached with a wakelock, log `/data/local/chroots/install.log` | Findings fixed in the tools: (1) loop mount I/O errors = SELinux: the loop driver reads as `u:r:kernel:s0`, denied on `system_data_file`; label the image `vold_data_file` (AOSP-allowed) until the ROM's `frogger_chroot_image_file` exists. KernelSU's `ksu` domain has mac_admin, so `chcon` to an undefined type "works" and leaves it unlabeled: pick the type by grepping `/system_ext/etc/selinux/system_ext_sepolicy.cil`. (2) pacman fails without Landlock: `DisableSandboxFilesystem`/`DisableSandboxSyscalls` (older: `DisableSandbox`). (3) Whole BlackArch groups fail on aarch64 (unresolvable deps): resolve per package (`ba-resolve`), install in batches of 100 with per-package retry (`ba-install`) |
| 2026-11-20 | **Chroot tooling baked into the ROM** (`device/nothing/FroggerPro/chroots/`, canonical copy; `frogger-build/blackarch/` mirrors it) | `sh_binary` → `/system_ext/bin/ba-{common,create,mount,enter,umount,resolve,install}.sh` + `frogger-chroot-firstboot.sh`; `init.frogger-chroot.rc` (mkdir `/data/local/chroots`, first-boot service at `sys.boot_completed=1`, `seclabel u:r:ksu:s0`); `sepolicy/system_ext/private/frogger_chroot.te` (`frogger_chroot_image_file`, `allow kernel … file { read write getattr }`) + file_contexts `/data/local/chroots/[^/]+\.img`; `device.mk` `PRODUCT_PACKAGES += frogger_chroot_firstboot` | First boot: if no image and `ArchLinuxARM-aarch64-latest.tar.gz` + `.md5` are in `/data/local/chroots/` or `Download/`, create the image, init the keyring, drop kernel packages (offline); network steps stay manual. `ksu` domain is allowed from init by KernelSU-Next's rules.c (`allow init ksu ALL ALL`). Checked: `host_init_verifier` ok, policy compiles with no neverallow failures, shellcheck clean. **Not built or tested on device yet** |
| 2026-11-20 | **Kali moved into an image** | `kali-to-image.sh` (detached): `/data/local/chroots/kali.img` (sparse ext4, 64 GB, 10 GB used, `vold_data_file`), `cp -a --preserve=motx`, verified 325,985 → 325,986 entries (+lost+found), 9.82 → 9.84 GB; loop-mounted at `/data/local/nhsystem/kali-arm64` (the NetHunter path; `kalifs` link unchanged). Original kept as `kali-arm64.old` until NetHunter is confirmed. Boot mount: KernelSU `/data/adb/post-fs-data.d/frogger-chroot-images.sh` → `chroot-image-mount.sh --boot` (steps aside once the ROM ships it); ROM: `chroots/chroot-image-mount.sh` sh_binary + `frogger_chroot_images` service on `vold.post_fs_data_done=1` (ksu domain) | Matches the "one ext4 image per chroot" decision. Kali verified from the image: Kali Rolling, nmap 7.99, 1782 packages. NetHunter app starts the chroot from the image (user-confirmed 2026-11-20). Still to check: reboot to confirm the boot mount (after the BlackArch install finishes); `kali-arm64.old` deleted 2026-11-20 (user-approved) |
| 2026-11-21 | **BlackArch tools installed** | `ba-install`: 1,557 resolvable tools from wireless/scanner/recon/webapp/exploitation/cracker/sniffer/bluetooth, 02:24 → 04:58 UTC (~12 min per batch of 100), wakelock released. **4,034 packages** in the chroot, 45 GB of the 96 GB image. **29 failed** (`frogger-build/blackarch-install-failed.txt`: 0d1n 0trace a2sv above abuse-ssl-bypass-waf bss btproxy-mitm conpass donpapi dorkme facebot imagejs impacket-ba krbjack linset patator pre2k pyrit shellcode-factory skul sourcemapper ssldump subjs udsim vncrack volana webanalyze whoxyrm zykeys) + 67 unresolvable on aarch64 | Verified running: nmap 7.993, aircrack-ng 1.7, hashcat 6.2.6, sqlmap 1.10.11, hydra 9.7, bettercap, nuclei, ffuf, kismet, reaver, crackmapexec, netexec, searchsploit, tshark, btlejack, masscan, subfinder, amass; impacket as `*.py`. Not available for aarch64 in BlackArch: john, metasploit, bluehydra (no package), responder (unresolvable) — all present in the Kali chroot. gobuster / wifite / hcxdumptool are in Arch Linux ARM's own repos (not BlackArch groups) |
| 2026-11-21 | BlackArch chroot: extra tools from Arch Linux ARM's own repos | `pacman -S --needed gobuster wifite hcxdumptool hcxtools` | User request. All four on PATH; hcxdumptool 8.0.0. (Not in any BlackArch group, so `ba-resolve`/`ba-install` won't pick them up on a fresh setup: install by name.) |
| 2026-11-21 | Reboot test: Kali image boot mount | KernelSU `post-fs-data.d/frogger-chroot-images.sh` → `chroot-image-mount.sh --boot`: "mounted /data/local/chroots/kali.img at /data/local/nhsystem/kali-arm64" (loop45); NetHunter starts Kali after reboot (user-confirmed) | Phase 5 done on device: Kali and BlackArch both live in ext4 images under `/data/local/chroots/`. BlackArch mounts on demand (`ba-enter.sh`). ROM build still pending for the baked-in versions (`/system_ext/bin/*`, `frogger_chroot_images` / `frogger_chroot_firstboot` services, `frogger_chroot_image_file` SELinux type) |
| 2026-11-21 | **Build + flash of everything from 2026-11-20** (AERA `build-aera-20261121.log`, ROM `build-rom-20261121.log`, flash `flash-20261121_0027.log`, no `--wipe`) | AERA recovery rebuilt (ro.build.version.release 17 / patch 2026-11-01 / vendor 2026-04-05); `lineage-24.0-20261121-UNOFFICIAL-FroggerPro.zip`; preflight passed incl. the new KeyMint-safe recovery check. On device: kernel #3 (releasekey trust), root (`u:r:ksu:s0`), /data intact, 120 Hz with content detection off, `frogger_chroot_images` mounted Kali (image now `frogger_chroot_image_file`), first-boot service ran (no-op: image exists), crash-log saver keeping boot-1..3, fingerprint enrollment kept | Not yet exercised: booting the new AERA recovery with /data (should now be KeyMint-safe; versions match the ROM), and the first-boot BlackArch creation on a fresh /data. The KernelSU `post-fs-data.d/frogger-chroot-images.sh` hook now steps aside (ROM tool present) and can be deleted |
| 2026-11-21 | **Chroots app** (`device/nothing/FroggerPro/apps/FroggerChroots/`, `org.froggerpro.chroots`, system_ext, GPLv3) | Kotlin + Compose; Termux terminal-emulator/terminal-view v0.118.3 + `libtermux` JNI; root via KernelSU `su` in init's mount namespace (`nsenter -t 1 -m`). Tabs: Chroots (status/mount/unmount/shell/update for BlackArch + Kali), Tools (category index: 1,548 BlackArch tools), Packages (pacman/apt, `ba-resolve`+`ba-install` categories), Terminal (tabs, extra keys, foreground service). R8 on with Termux keep rules: APK 5.4 MB. Status sizes read in KiB (mksh 32-bit arithmetic overflowed). `PRODUCT_PACKAGES += FroggerChroots` in device.mk | User request. Tested on device via `adb install -r` before ROM bake-in. `ba-common.sh` gained `CHROOT=blackarch|kali` profiles for the app (ROM copy of the scripts updates on next ROM build; app falls back to `/data/local/chroots`) |
| 2026-11-21 | Chroots app: tool descriptions + example command lines | tldr-pages v2.3 (English common+linux, 6,821 pages, CC BY 4.0, SHA-256 `d44b373c…826ba0`) packed into `assets/tldr/pages.tsv` by `tools/pack-tldr.py`; tool dialog shows summary, tap-to-use examples (placeholders → `<name>`), alias and subcommand pages (`netexec`→`nxc`, `nxc-smb`), and `--help`/`-h` read from the chroot for commands tldr doesn't cover (8 s kill timeout, stdin closed) | User request. Not covered by tldr: responder, bettercap, wifite, reaver, hcxdumptool (they get `--help` output) |
| 2026-11-21 | Build host: soong_build OOM kills → `frogger-build/mem-limit.sh` | Kernel global OOM killed soong_build at ~22 GB anon RSS (01:07, 01:15; host 30 GB RAM, zram + 50 GB swapfile). Wrapper runs a build in its own systemd user scope with `MemoryHigh=18G` (pushes the build to swap), `MemoryMax=24G` (only the build is killed past that); override with `MEM_HIGH=`/`MEM_MAX=` | User request. Use for ROM builds too: `frogger-build/mem-limit.sh bash -c 'source build/envsetup.sh; brunch FroggerPro user'` |
| 2026-11-21 | Chroots app fixes from device testing | Tools index gained a **standard** category: distro-repo security tools that are in no tool group (nmap, aircrack-ng, sqlmap, hashcat, hydra, … curated list) plus packages installed by name (`pacman -Qeq`, minus base packages); index cache renamed `tools-v2-*` so it rebuilds. Terminal `[exit N]` line now reports the command's code (was always 0). `ba-mount.sh` copies `ba-resolve`/`ba-install` into the chroot from next to itself **or** `/system_ext/bin` (category installs failed with `ba-resolve: command not found` when run from `/data/local/chroots`); helpers pushed to `/data/local/chroots` | Found while testing on device |
| 2026-11-21 | **Fixed (needs ROM build): no media encoders** (scrcpy fails: "Could not create default video encoder for h264", opus NAME_NOT_FOUND) | `dumpsys media.player`: one decoder (AAC from ApexCodecs), **zero encoders**, although both Codec2 HALs run (`media.hwcodec` = vendor-qti-media-c2-hal-1-0, `media.swcodec`) and `/vendor/etc/media_codecs_kera_v1.xml` lists c2.qti.avc/hevc encoders + google c2 includes. Not SELinux (system was Permissive at the time). Next: capture mediaserver / codec2 logs after restarting the media services | Also likely breaks camera video recording and screen recording |
| 2026-11-21 | **Root cause: no media encoders → `media.c2.hal.selection=aidl`** | Media services restarted (user-approved): `MediaCodecListGenerator` logged `Codec2Client: Available Codec2 services: "__ApexCodecs__"` only. A17 `IsCodec2AidlHalSelected()` (`frameworks/av/media/codec2/hal/common/HalSelection.cpp`) returns `media.c2.hal.selection == "aidl"`, default `"hidl"`; both Codec2 stores here are AIDL-only, so the HIDL lookup found nothing. Live test: `setprop media.c2.hal.selection aidl` + restart vendor-qti-media-c2-hal-1-0, media.swcodec, media → services `"default" "software" "__ApexCodecs__"`, 19 decoder / 14 encoder types (avc, hevc, opus, aac, vp8/9, av1, heic). Permanent: `PRODUCT_VENDOR_PROPERTIES += media.c2.hal.selection=aidl` in device.mk (`codec2_config_prop`, vendor config prop) | Live setprop is lost on reboot until the next ROM build + flash |
| 2026-11-21 | Chroots app verified on device + search ordering | Index 1,599 BlackArch tools (51 via "standard"). nmap dialog: tldr summary, examples with highlighted placeholders, tap → `nmap -v<1\|2\|3> <ip_or_hostname>` + "Replace the <placeholders>" hint, `--help` output panel; aircrack-ng: 28 command chips, • on those with tldr pages, airmon-ng examples switch correctly, CC BY credit shown. Search now lists exact package/command matches first under "best match" | Installed with `adb install -r`; ROM bake-in via `PRODUCT_PACKAGES += FroggerChroots` on next ROM build |
| 2026-11-21 | **AERA Wi-Fi fix: `qca_cld3_qca6750/` firmware links** | Recovery Wi-Fi broke after the 2026-11-21 ROM flash: AERA loads the installed ROM's `qca_cld3_qca6750.ko` (vendor_dlkm), and the source-built module requests `wlan/qca_cld/qca_cld3_qca6750/{WCNSS_qcom_cfg.ini,wlan_mac.bin}` where stock asked for `qca_cld/qca6750/` → `icnss2: Driver probe failed: -1`, no `wlan0`. Added symlinks `recovery/root/vendor/firmware/wlan/qca_cld/qca_cld3_qca6750/` → `/vendor/etc/wifi/qca6750/WCNSS_qcom_cfg.ini` (same content as the ROM's ini) and `/mnt/vendor/persist/qca6750/wlan_mac.bin` in `android_device_nothing_froggerpro-AERA` (`git add -N`, so build-froggerpro.sh's diff carries them; patch step verified on a fresh clone). Live test in recovery (links + module reload): `wlan0` in 12 s, FW ready, wpa_supplicant socket, scan found 66 networks | Needs an AERA rebuild + recovery flash. "Unable to get MAC from DMS" is a harmless 2 s fallback |
| 2026-11-21 | AERA rebuilt with the Wi-Fi links (`build-froggerpro.sh --install` via `mem-limit.sh`, 02:08) | `ramdisk-recovery.img` contains `vendor/firmware/wlan/qca_cld/qca_cld3_qca6750/{WCNSS_qcom_cfg.ini,wlan_mac.bin}`; installed as `device/nothing/FroggerPro/prebuilts/recovery-aera.img` (10:29) | Not flashed yet: next `m recoveryimage` + `flash-lineage.sh --check`, flash only on user approval |
| 2026-11-21 | **Flashed new AERA recovery** (recovery_b only; `flash-recovery-*.log`) | Backup of previous recovery_b: `frogger-build/backup-20261121/recovery_b.img` (sha256 e552bc70…). `m recoveryimage` 02:48 via mem-limit (hwloc "intersection without inclusion" host warnings harmless); `flash-lineage.sh --check` passed (17 / 2026-11-01 / 2026-04-05 = ROM, KeyMint-safe); packaged recovery.img (sha256 326203d4…) contains the qca_cld3_qca6750 links. `fastboot flash recovery_b` + `reboot recovery`: recovery in 20 s, wlan0 + FW ready ~34 s with no manual steps, wpa_supplicant socket, scan found 67 networks | Recovery Wi-Fi MAC is random per boot: `/mnt/vendor/persist/qca6750/wlan_mac.bin` doesn't exist and DMS (modem) isn't up in recovery. Harmless |
| 2026-11-21 | `vendor/lineage-priv/keys/` (template copied 11:59) + `Android.bp` (generated) + `import-android-certs.sh` (new) | 78 `android_app_certificate` override modules; script decrypts `~/.android-certs` (new set, 11:09) to unencrypted PKCS#8, maps `<apex>.pk8` → `<apex>.certificate.override.pk8`, generates the 7 missing keys, verifies each key against its cert and its PKCS#8 header | Build failed: template copied without running `keys.sh`, so all 78 `*.certificate.override` modules were undefined. **User moved to the new signing key set**. First import (12:19) wrote PKCS#1 (OpenSSL 4 `pkcs8` without `-topk8`), which `apksigner` rejects ("Not an RSA, EC, or DSA private key"); script fixed, needs a re-run |
| 2026-11-21 | `KernelSU-Next/kernel/Kbuild:195` (uncommitted in that repo) | `KSU_NEXT_MANAGER_HASH` f2410c20… → **72e5ea5ba5b2091a0c8cdeb4162cac41ee053aee2445c03475a29679c3458dce** (SHA-256 of the new `releasekey.x509.pem` DER); size stays 0x3fe (1022) | New signing. Takes effect with the next `boot` build; re-sign the manager with the new releasekey (v2-only) |
| 2026-11-21 | `frogger-build/ksunext/KernelSU_Next_33553-releasekey-20261121.apk` (new) + `frogger-build/pull-chroots.sh` (new) | Manager re-signed from `-unsigned-debugsig.apk`, v2 only, with `vendor/lineage-priv/keys/releasekey` (signer `72e5ea5b…` = new kernel hash). Chroot backup script: unmount, sparse adb stream, SHA-256 phone vs host, `e2fsck -n`, remount Kali | New signing; back up `/data/local/chroots` before the release-key flash, which needs a wipe |
| 2026-11-21 | AERA `bootable/recovery/twrp.cpp` `main()` (`patches/aera/0003`, apply from `/mnt/frogger/aera-16.0/bootable/recovery` with `patch -p1`) | Run `/system/bin/runatboot.sh` once before `gui_init()` | **Recovery touch dead (intermittent).** Driver fine: chip 0x5672, fw 27 = host (no upgrade), `fts_ts` = event5 reports touches. But `runatboot.sh` insmods `ft3683g.ko` at ~4.7 s from `process_recovery_mode()`, after `gui_init()` → `ev_init()` scanned `/dev/input` once (recovery started 1.2 s, opened event0-4 only; minuitwrp never rescans). Verified: `setprop ctl.restart recovery` → new recovery opens event5. Needs AERA rebuild (`build-froggerpro.sh --install`), `m recoveryimage`, flash recovery_b (user approval) |
| 2026-11-21 | Phone after the user's fresh flash + wipe of the release-key build | Lineage logo, then back to recovery, twice (also after `fastboot -w` + `erase metadata` from the bootloader). `/data` only has `recovery/` (no `/data/misc`), pstore and BCB empty | **Chroot images lost in the wipe** (never pulled; no host copy). Android fails before post-fs-data; cause unknown. Next: userdebug build + `vendorbootimage_debug`, `flash-lineage.sh --debug` for early adb/logcat |
| 2026-11-21 | `/mnt/frogger/aera-16.0/build-froggerpro.sh` (device tree sync) | Before `git apply`, delete the files the source tree's diff adds (`git diff --name-only --diff-filter=A`) | Rerun failed: `qca_cld3_qca6750/{WCNSS_qcom_cfg.ini,wlan_mac.bin}: already exists in working directory`. They are intent-to-add in the source tree; `git checkout -- .` left the previous run's copies as untracked files |
| 2026-11-21 | AERA rebuilt with `patches/aera/0003` (18:22) + `build-froggerpro.sh` guard | `prebuilts/recovery-aera.img` reinstalled (libbinder md5 ee70b5e0…). Guard now matches `$LOS/out/soong_ui` (old pattern `soong_ui.*FroggerPro/out` never matched: the path comes before the name) | The AERA build ran alongside the userdebug ROM build; global OOM at 18:20:37 killed R8 (`frameworks/base/services`, exit 137). ROM build needs a re-run (incremental) |
| 2026-11-21 | `device/nothing/FroggerPro/BoardConfig.mk` (after `TARGET_KERNEL_CONFIG`, source profile) | Opt-in `ifeq ($(NURA_KERNEL),true) TARGET_KERNEL_CONFIG += vendor/nura.config` | Separate private Nura kernel (DEVTMPFS, FHANDLE, `-4k-nura`), built by `nura/build-nura-kernel.sh` into `out-nura`. No effect on LineageOS builds (variable unset) |
| 2026-11-21 | `~/.config/pmbootstrap_v3.cfg` (backup `.bak-20261121`) | work → `/mnt/frogger/pmb-work`, aports → `nura/pmaports`, device `nothing-froggerpro` | pmbootstrap was using this tree as its work folder (`packages/` clash, `zap` risk) |
