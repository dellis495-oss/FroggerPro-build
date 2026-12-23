# RyuKaeru NetHunter Pro for Nothing Phone (4a) Pro (FroggerPro)

Kali NetHunter Pro with the Phosh phone desktop, running as the only system on the phone.
This is an early build. Read all of this page before you start.

> **Phone calls do not work, and that includes emergency calls such as 911 or 112.** Do not use
> this as your only phone. Keep another working phone with you.

## What does not work yet

* **Calls**: they stay on "Calling" and never connect. Carriers that carry calls over LTE need
  VoLTE, which this system does not have yet. Expect incoming calls to fail too.
* **Mobile data**: the switch in Settings does not work on this phone's modem. Use Wi-Fi.
* **SIM changes**: restart the phone after you insert or move a SIM.

## What it does to your phone

* **Erases every app, photo and file on the phone.** Back up first.
* Writes the start-up images of slot B and the `userdata` partition. Slot A, `super` and the
  partition table are not touched, so the stock system stays in slot A.
* The Linux system is **not encrypted**. Anyone who has the phone can read its files.

## You need

* A Nothing Phone (4a) Pro with an **unlocked bootloader** and its original partition table.
* A Linux computer with `fastboot`, `adb`, `python3` and `openssl`.
* A charged battery and a good USB cable.

## Install

1. If the download has several parts, join them: `cat NAME.tar.zst.part* > NAME.tar.zst`
2. Unpack: `tar --zstd -xf NAME.tar.zst` and open the new folder.
3. Check the files: `./install.sh .`
4. Put the phone in bootloader mode: `adb reboot bootloader`
5. Install: `./install.sh . --flash`

The installer asks you to choose a password. There is no default one: without this step the
Linux user stays locked. The password goes only into your copy of the image, so do not share the
folder after that. The first start makes new device keys, reads your phone's own sensor
calibration, and copies the firmware files for sound, sensors, vibration and Bluetooth from the
Android system in slot A. The image does not contain those files, so keep Android in slot A.

This phone's bootloader has sometimes dropped parts of large writes. If slot A has a recovery
that gives `adb root`, run `./install.sh . --verify` from there before the first start, and
`--repair` if parts differ. Stock recovery cannot do this check.

## After the first start

* The user is `ryu`. Servers, SSH included, are off until you start them.
* The image has the basic NetHunter tools. For the full Kali set, open
  **RyuHeart > Packages > Install everything** (about 10 GB to download, 42 GB free space needed).

## Go back to Android

In bootloader mode: `fastboot set_active a`, `fastboot -w`, `fastboot reboot`. This erases Linux.

## Source

Kernel (GPL-2.0): https://github.com/dellis495-oss/android_kernel_msm-6.6_nothing_sm7750
at the commit in the kernel version (`PRODUCT.txt`, after `-g`). Kali packages come unmodified from
https://kali.download/kali and their sources from the same place. Firmware files belong to
Qualcomm and Nothing.

Only use the security tools on systems you own or have permission to test.
