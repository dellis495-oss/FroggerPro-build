# FroggerPro — Flash & Boot-Test Guide (first from-source build)

**Artifact:** `out/target/product/FroggerPro/lineage-24.0-20261117-UNOFFICIAL-FroggerPro.zip` (3.8G)
**Scheme:** A/B (`AB_OTA_UPDATER`), dynamic partitions, payload.bin OTA package.

> ⚠️ This is the **first kernel-from-source** FroggerPro build. Every ROM you've flashed before
> (/e/OS, EvolutionX, crDroid…) used the *prebuilt* kernel. So treat this like a brand-new ROM:
> back up first, and keep a known-good zip handy to roll back to.

---

## 0. Before you flash
- Charge > 50%, `adb` + `fastboot` (platform-tools) ready, bootloader already unlocked.
- **Rollback insurance:** a known-good zip is on the drive —
  `/run/media/.../out/target/product/FroggerPro/e-4.4.2-...zip` (or EvolutionX/crDroid). Copy one to
  your PC now so you can sideload it back if this boot-loops.
- Because it's A/B, the flash lands on the **inactive slot** — your current ROM stays on the other
  slot as an automatic fallback if the new one fails to boot.

## 1. Flash — recovery sideload (recommended)
```bash
adb reboot recovery          # or boot your LineageOS/TWInRP recovery
# In recovery: Apply Update → Apply from ADB
adb sideload out/target/product/FroggerPro/lineage-24.0-20261117-UNOFFICIAL-FroggerPro.zip
```
Dirty flash (over an existing LOS-based ROM) is fine for a boot test; for a clean result, factory
reset first. Reboot when it completes.

## 2. Flash — fastboot images (alternative / if sideload fails)
Individual images are in `out/target/product/FroggerPro/`: `boot.img dtbo.img vendor_boot.img
vendor_dlkm.img system_dlkm.img system.img vendor.img`. For A/B + dynamic partitions use fastbootd
for the logical ones:
```bash
fastboot flash boot boot.img
fastboot flash dtbo dtbo.img
fastboot flash vendor_boot vendor_boot.img
fastboot reboot fastboot        # enters fastbootd for logical partitions
fastboot flash system system.img
fastboot flash vendor vendor.img
fastboot flash vendor_dlkm vendor_dlkm.img
fastboot flash system_dlkm system_dlkm.img
fastboot reboot
```

## 3. Boot-test checklist — THE real validation
A green build can still boot-loop. First boot may take several minutes. Verify in order:
- [ ] **Boots to setup / launcher** (not stuck on logo — the kernel+modules actually loaded)
- [ ] **Display** fully works — brightness, rotation, 120Hz (our `msm_drm` + SDE + DSI from source)
- [ ] **Touch** responds (`focaltech_fts` from source)
- [ ] **Audio** — ringtone, speaker, headset/BT audio (the whole `sunauto` stack from source)
- [ ] **Glyph Matrix** lights up (`leds-aw20144`)
- [ ] **WiFi** connects, **mobile data** works, **calls/SMS** (modem: in-tree q6v5 + rmnet)
- [ ] **Camera**, **fingerprint**, **sensors**

### If it boot-loops
```bash
adb logcat -b all > boot.log            # if adb comes up
adb shell dmesg > dmesg.log             # kernel log — look for module load failures
# no adb? pull the last-boot kernel log from pstore after a forced reboot:
adb shell "cat /sys/fs/pstore/console-ramoops-0"
```
Send me `dmesg.log` and I'll trace it.

## 4. Known deferred (expected to be absent — not bugs)
- **HDCP** — external-display (HDMI/DP) content protection won't work. Internal display unaffected.
- **IPA accel** (`gsim`/`ipam`/`ipanetm`) — mobile data works via core rmnet; this is just
  offload/throughput optimization. Watch data perf; if degraded, we wire IPA properly next.
- **btfm_slim** — SLIMbus BT audio path; SoundWire BT (`lpass_bt_swr`) is enabled instead, so BT
  audio should still work. Flag it if BT audio misbehaves.

## 5. After a clean boot
This source kernel is the NetHunter foundation (roadmap Phase 3): wifi injection, USB gadgets,
KernelSU all patch *this* tree. We also have 3 deferred modules to revisit and `patch 0004`/the
device config to keep under git so `repo sync` can't erase the night's work.
