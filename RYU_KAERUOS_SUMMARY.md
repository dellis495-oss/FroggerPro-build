# Ryū KaeruOS: where things stand (2026-11-22, evening)

> **Latest state and next steps: `HANDOFF.md`** (21:10: phone boot-looping on the 20:24 build,
> fixed build in progress; the "Phone right now" line below is older).

**Ryū KaeruOS** ("dragon frog") is a pentest-focused Android ROM for the Nothing Phone (4a) Pro
(`FroggerPro`, Snapdragon 7 Gen 4 / sm7750), built from source on LineageOS 24.0 (Android 17)
with our own 6.6.143 kernel, KernelSU-Next root, and Kali + BlackArch chroots.

**Phone right now:** release-key build from 15:33 on slot `a`, booted and stable. Everything listed
as "in the tree" below arrives with the next full build + flash (no wipe needed: same keys).
**Latest zip:** `out/target/product/FroggerPro/KaeruOS-0.1-20261123-FroggerPro.zip` (19:11; still the
old name; the Ryū rename, new boot animation, terminal keyboard fix and `--with-chroots` came after it).

---

## 1. The ROM

| Area | State |
|---|---|
| Boot | Clean: system_server starts once, SELinux **enforcing**, release keys (new key set in `.android-certs`, linked from `~/.android-certs`) |
| Signing fix | GlyphBridge + HieroGlyph re-signed with the platform key (their AOSP test key caused the boot loop) |
| Verified working on the phone | Wi-Fi (scans ~70 networks), Bluetooth, NFC, SIM + LTE data, fingerprint + face HALs, 2 cameras, 35 sensors, audio, Focaltech touch, 120 Hz display, KernelSU hash |
| Voice / VoLTE | **Fixed in tree, untested.** Cause: `com.qti.phone` crash-looped (missing `libSurfaceUtil_jni` + `libimsmedia_jni`), no IMS service bound, VoLTE flags off. Libraries added, `FroggerTelephonyOverlay` binds `org.codeaurora.ims`, VoLTE/VT/WFC enabled for Spectrum (carrier id 2126) by `FroggerCarrierConfigOverlay` (`res/xml/vendor.xml`); the global `persist.dbg.*_avail_ovr` props were removed 2026-12-04 |
| Fingerprint speed | **Fixed in tree, untested.** UDFPS boost forced 144 Hz, where Nothing's panel can't light the sensor spot; `config_ignoreUdfpsVote` keeps 120 Hz |
| SELinux | Runtime denials fixed with narrow labels (camera node, vibrator `vibrator_nt`, haptic calibration, charger proc, wakeup sources, HieroGlyph data, fingerprint prop); validated per partition |
| Recovery | AERA (TWRP-based). OTAs now carry AERA too (`patches/0013`). **The phone's active slot currently has Lineage recovery** from an earlier OTA: `finish-chroots.sh recovery` puts AERA back |

## 2. Built-in apps

| App | What it does |
|---|---|
| **Chroots** (`apps/RyuHeart`, ours) | Chroot control, tool browser with offline tldr examples, packages, root terminal. New **Quick** tab: favorites (home-screen pins, long-press shortcuts), recent commands, variables (`$TARGET`, `$WORDLIST`...) with placeholder fill, graphical tools on **Termux:X11** (VNC fallback), Share-to-Chroots (one-tap nmap/whois/whatweb/sqlmap... for a shared URL/IP), Quick Settings "Chroot shell" tile (unlock first). Terminal now sits above the keyboard (installed on the phone as an update) |
| **KernelSU-Next manager** | Shipped in the ROM, auto-installed into `/data/app` after boot (the only place KernelSU accepts it); signature matches the kernel |
| **F-Droid** + Privileged Extension | Official F-Droid-signed builds; installs/updates without prompts |
| **NetHunter Store** + Privileged Extension | OffSec-signed; Kali/NetHunter apps without prompts |

## 3. Chroots

| | BlackArch | Kali |
|---|---|---|
| Image | `/data/local/chroots/blackarch.img` (32 GB sparse) | `/data/local/chroots/kali.img` (64 GB sparse) |
| Mounted at | `/data/local/chroots/blackarch` | `/data/local/nhsystem/kali-arm64` (NetHunter path, auto at boot) |
| Contents | Arch Linux ARM (GPG-verified tarball), pacman 7.1.0, 155 packages | Kali Rolling, apt 3.3.6, 1792 packages |
| Rebuild | `frogger-build/flash-lineage.sh --wipe --with-chroots` builds both over USB after boot (keeps existing images) | same |

Known: one BlackArch mirror (`ftp.halifax.rwth-aachen.de`) serves stale files; use
`rate-mirrors --save /etc/pacman.d/blackarch-mirrorlist blackarch`. Harmless `ttyname` warning in
chroot shells.

## 4. Branding (`device/nothing/FroggerPro/branding/`, notes in `KAERU_OS_BRANDING.md`)

- Master art `art/ryu-kaeruos-art-2000.jpg` (dragon ring, katana, dot-matrix frog, "Ryū KaeruOS").
- Full-screen boot animation from the art: fade-in, then a seamless 2 s loop with fire along the dragon
  ring, embers rising up the screen, heat glow from the bottom, a glint up the blade and a pulsing
  dragon eye (945x2100 frames stretched to 1260x2800, 30 fps, RGBA WebP).
- Default wallpaper, Chroots launcher icon; everything regenerates with `python3 device/nothing/FroggerPro/branding/make-branding.py`.
- Name: zip `RyuKaeruOS-<ver>-<date>-FroggerPro.zip` (`patches/0014`), "Ryū KaeruOS version" in
  About phone, "Ryū KaeruOS settings", Updater header; `ro.kaeru.name/version/base`.
- Privacy: Updater never calls download.lineageos.org; LineageOS stats can't upload.

## 5. Build system and tools

- Build: `export USE_CCACHE=1 && export CCACHE_EXEC=/usr/bin/ccache && source build/envsetup.sh && ccache -M 100G && croot && brunch FroggerPro`
- Out-of-tree fixes: `patches/0001`–`0014` (`./patches/apply-patches.sh` after any `repo sync`).
- `frogger-build/flash-lineage.sh [--check] [--wipe] [--debug] [--with-chroots]`: preflight + flash.
- `frogger-build/finish-chroots.sh chroots|blackarch|kali|apps|verify|online|recovery|check-ota`.
- Host (Athena OS): `/mnt/backup` backup drive (fstab), `frogger-build/harden-host.sh` (prepared).
- Never leave `Android.bp` copies under the tree (Soong scans everything).

## Fixed 20:50: boot loop from the stores

The 20:24 build crash-looped system_server: the F-Droid and NetHunter Store privapp allowlists were
installed without `.xml` (prebuilt_etc names files after the module), so Android ignored them. Fixed
with `filename_from_src: true`; `flash-lineage.sh --check` now fails on any non-.xml permission file.

## 6. Open items

1. Flash the next build and test: a phone call (IMS registers?), a quick fingerprint tap,
   vibration, KernelSU manager present, F-Droid/NetHunter Store silent installs, new boot animation.
2. Put AERA back on the active slot (`finish-chroots.sh recovery`).
3. Termux:X11 fork built into the ROM (`TERMUX_X11_FORK_PLAN.md`; source downloaded, NDK needs
   your SDK licence acceptance).
4. About phone value as "Ryū KaeruOS 0.1 (based on LineageOS 24.0)"; an update feed for the Updater.
5. Setup wizard art; licence/NOTICE housekeeping before sharing builds. (AERA splash: done 20:08, in `prebuilts/recovery-aera.img`, `patches/aera/0004`.)
