# NetHunter Pro 45 GiB partition: plan (NOTHING HERE HAS BEEN RUN)

Written 2026-12-17. Backups this relies on:
- `../backups/ryu-45g-20261217-003383663003343/` (yours: sda GPT, all A/B boot images, super.img, metadata.img, misc.img; every SHA256SUMS line verified OK on 2026-12-17)
- `backup-gpt-slotb-20261217/` (primary and backup GPT of every LUN sda–sdf, slot b boot images, by-name map)

## Layout (sda, 4096-byte sectors, 61,390,848 LBAs)
| | start | end | size |
|---|---|---|---|
| now: sda13 userdata | 2515528 | 61390842 | 224.59 GiB (last partition, 0 free after) |
| new: sda13 userdata | 2515528 | 49594111 | 179.59 GiB |
| new: sda14 ryu_linux | 49594112 | 61390591 | 45.00 GiB (1 MiB aligned, 251 spare sectors before the backup GPT) |

The new tables are already built: `work/primary.new` and `work/secondary.new`. CRCs check out on both, and the backup header sits at LBA 61390847.

## How slot b will find root (no initramfs change needed)
- `init_functions.sh` L358–430 (`mount_subpartitions`) scans every partition in /proc/diskstats and runs losetup -P on any partition with 2 sub-partitions. L448–468 (`find_partition`) uses `blkid --uuid`.
- `work/proposed.img` (45 GiB) has a nested GPT: p1 480M pmOS_boot, p2 44.5G root. Write it to sda14, and the existing init finds it.
- `work/new/boot.img` uses new UUIDs (`pmos_boot_uuid=70478245-…`, `pmos_root_uuid=2898a9c9-…`). The old ryu_rootfs inside super keeps the old UUIDs, so blkid finds only one match and nothing has to be renamed.
- Still to finish: `proposed.img` p2 has no filesystem yet, and `work/rootfs.img` still has the OLD UUID at 2.8 GiB. Fill p2 by running clone-check.sh's tune2fs + resize2fs steps on a fresh copy, or by `mkfs.ext4 -b 4096 -L pmOS_root -U 2898a9c9-…` then `rsync -aHAX`. p1 is the same with bootfs.img/`70478245-…`. Run e2fsck WITHOUT -n first, because the dumped root has an unreplayed journal (clone.log).

## Android side
- fstab.qcom userdata line has no `length=` and has `reservedsize=128M`, so it works at any size. metadata_encryption uses `wrappedkey_v0`.
- **Wipe route (your card choice):** after the GPT write, run `fastboot -w` (or format data in recovery). vold recreates dm-default-key + FBE at 179.59 GiB. This also undoes today's per-user debloat, so redo it (or build it into the ROM, below).
- **No-wipe route (what your work/ folder was testing):** shrink f2fs in place from Android first with F2FS_IOC_RESIZE_FS (`work/resize-android`, to 47,078,323 blocks; tested only on a scratch image). Untested on the real dm-default-key /data. If it fails mid-way, you are back to the wipe route.

## Order (NOT RUN)
1. Double-check the backups (done above). Keep the drive attached.
2. Boot somewhere userdata is not mounted: slot b (NetHunter never mounts it) or a recovery with adb root. The GPT is written with dd, not fastboot.
3. Copy `primary.new`, `secondary.new` and the current `primary.gpt` + `secondary.gpt` to the phone, then run `sh repartition.sh primary.new secondary.new primary.gpt secondary.gpt --yes`.
4. Reboot to bootloader → `fastboot -w` (wipe route).
5. Write the finished `proposed.img` to sda14 (`fastboot flash ryu_linux proposed.img` once the bootloader sees the new name, or `dd` from slot b).
6. `fastboot flash boot_b work/new/boot.img`. vbmeta_b is unchanged (boot is chained, and verified.log is OK).
7. Boot slot a and set up Android. Then `fastboot set_active b` to test NetHunter (`slot-retry-count:b` = 4).

Undo: write `backup-gpt-slotb-20261217/sda_gpt_primary.bin` to LBA 0 and `sda_gpt_backup_last5.bin` to LBA 61390843, flash the saved boot_b, then `fastboot -w`.

## Debloat in the ROM (for the next build; not edited)
Add these to `PRODUCT_PACKAGES` removal or overrides (e.g. a `LOCAL_OVERRIDES_PACKAGES` stub, or `PRODUCT_PACKAGES -=` in device.mk):
ExactCalculator, DeskClock, DeviceAsWebcam, PrintSpooler, HTMLViewer, DynamicSystemInstallationService,
ManagedProvisioning, AvatarPicker, WallpaperBackup, DisplayCutoutEmulationCorner/Double/Hole/Tall/Waterfall.
These are APEX modules (dropping them can break mainline deps; build-test first): com.android.adservices,
com.android.ondevicepersonalization (also carries federatedcompute), com.android.cellbroadcast,
com.android.healthfitness, com.android.uwb, com.android.devicelock. The CtsShim packages come from prebuilt apex shims; leave them.
