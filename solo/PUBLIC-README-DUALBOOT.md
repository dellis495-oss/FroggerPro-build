# RyuKaeru NetHunter Pro for Nothing Phone (4a) Pro (FroggerPro)

Kali NetHunter Pro @DESKTOP@, next to Android (dual boot).
**Test release.** This exact image has not been confirmed on a phone yet. Read all of this page before you start.

> **Emergency calls such as 911 or 112 are untested.** Do not rely on this phone for them. Keep
> another working phone with you.

## Calls and mobile data

* **Calls and mobile data** worked with a physical SIM on our test phone and carrier, with the solo
  version of this system. Other carriers may differ.
* **eSIM** is untested.
* **SIM changes**: restart the phone after you insert or move a SIM.

## What it does to your phone

* **The first time only: `repartition.sh` erases every app, photo and file on the phone** to make room
  for Linux. Android storage goes from 224 GiB to 169 GiB.
* **Replaces the Linux system on the `ryu_linux` partition and every file in it.** Back up first.
* The installer writes the start-up images of slot B. It does not touch slot A, `super` or `userdata`,
  so later Linux updates keep Android and its data.
* The first start **encrypts Linux** with a passphrase you choose on the phone (at least 12
  characters). Nobody can recover a forgotten one. The image itself holds no key or passphrase.

## You need

* A Nothing Phone (4a) Pro with an **unlocked bootloader** and the original partition table, or the
  55 GiB `ryu_linux` partition from an earlier install. Other storage sizes are refused.
* **Ryu KaeruOS 1.0.7 or newer running from slot A.** Its recovery is needed to make the partition.
  Stock recovery cannot do it. In bootloader mode, `fastboot getvar current-slot` must say `a`. If
  Android runs from slot B, stop: Linux replaces slot B.
* A Linux computer with `fastboot`, `adb`, `python3` and `openssl`.
* A charged battery and a good USB cable.

## Install

1. If the download has several parts, join them: `cat NAME.tar.zst.part* > NAME.tar.zst`
2. Unpack: `tar --zstd -xf NAME.tar.zst` and open the new folder.
3. Check the files: `./install.sh .`
4. Put the phone in bootloader mode: `adb reboot bootloader`
5. **First time only. Back up, then make the Linux partition:** `./repartition.sh --make`
   This **erases the phone**. It saves the old partition table in this folder, writes the new one,
   checks it, and returns to bootloader mode. If it stops, read its message before you do anything
   else, and do not restart the phone if it says to leave it on.
6. Install Linux: `./install.sh . --flash`

The installer asks you to choose a password. There is no default one: without this step the
Linux user stays locked. The password goes only into your copy of the image, so do not share the
folder after that. The first start makes new device keys, reads your phone's own sensor
calibration, and copies the firmware files for sound, sensors, vibration and Bluetooth from the
Android system in slot A. The image does not contain those files, so keep Android in slot A.

This phone's bootloader has sometimes dropped parts of large writes. If slot A has a recovery
that gives `adb root`, run `./install.sh . --verify` from there before the first start, and
`--repair` if parts differ. Stock recovery cannot do this check.

## The first start

1. Connect the charger. The phone asks for a **new passphrase**, twice, then encrypts all of Linux.
   This covers about 30 GB and takes a while. It continues after an interruption.
2. Later starts ask for that passphrase, then the lock screen asks for the password from step 6.

* The user is `@USER@`. Servers, SSH included, are off until you start them.
* The image has the basic NetHunter tools. To add more, use `sudo apt install`, for example
  `kali-linux-default` (many GB, use Wi-Fi).

## Switch systems

In Linux, open **Boot Android** from the app list. In bootloader mode: `fastboot set_active a` for
Android or `fastboot set_active b` for Linux, then `fastboot reboot`.

Do not sideload a ROM or take an in-app update in Android while Linux is installed. Both install to
the other slot and replace the Linux boot images.

## Remove Linux and get the space back

In bootloader mode: `./repartition.sh --undo`. This **erases Android and Linux** and restores the original
layout. Android then starts as a new phone.

## Source

Kernel (GPL-2.0): https://github.com/dellis495-oss/android_kernel_msm-6.6_nothing_sm7750
at the commit in the kernel version (`PRODUCT.txt`, after `-g`). Kali packages come unmodified from
https://kali.download/kali and their sources from the same place. Firmware files belong to
Qualcomm and Nothing.

Only use the security tools on systems you own or have permission to test.
