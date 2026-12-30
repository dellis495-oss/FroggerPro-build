# FroggerPro RyuKaeru NetHunter Pro (Kali Rolling ARM64 + Phosh)

Builds a full **Kali NetHunter Pro** Slot B dual-boot image alongside **RyuKaeru Android (Slot A)** using the working FroggerPro `6.6.143-4k-ryu` kernel, hardware services, Phosh/seatd display drop-ins, and signed AVB boot chain. The existing `debian-ryu` target remains untouched.

| Command | Effect |
| --- | --- |
| `frogger-build/combined-build-only.sh --nethunter` | Print the NetHunter Pro plan |
| `frogger-build/combined-build-only.sh --nethunter --check` | Read-only preflight (inputs, hashes, UUIDs, GPT, Android sizes) |
| `frogger-build/combined-build-only.sh --nethunter --build --reuse-android` | Build NetHunter Pro using existing Android images |
| `frogger-build/combined-build-only.sh --nethunter --build` | Build user OTA, standalone apps, and NetHunter Pro in sequence |
| `frogger-build/flash-dualboot-clean.sh --nethunter --check` | Offline dual-boot preflight for latest NetHunter Pro bundle |
| `frogger-build/flash-dualboot-clean.sh --nethunter --flash` | Flash Android (Slot A) + NetHunter Pro (Slot B) |

## Plain NetHunter Pro

Add `--plain` for stock NetHunter Pro: user and hostname `kali`, Kali's own name, look and login
text. It leaves out RyuHeart, KaeruOSINT, RyuKaeru Tools, the artwork, the hardening settings and the
Android switch. Hardware support stays, and some of its services keep internal `ryu-` names. Meant for
the solo image (`solo/build-solo.py`). The password is still chosen at build time, never upstream's `1234`.

## What is included

* **Base OS**: Kali Rolling (`kali-rolling`, `arm64`) bootstrapped unprivileged via `mmdebstrap --mode=unshare` using `kali-nethunter-pro/kali-archive-keyring.gpg`.
* **NetHunter Pro mobile apps** (from the pinned `fossfrog` repo at `Pin-Priority: 100`): `nethunter`, `hijacker`, `kalitorify`, `network-scanner`, plus the NetHunter Pro Squeekboard terminal keyboard layout (`us.yaml`).
* **Slim image**: about 1,070 packages and 2.4 GiB. It has the phone interface, hardware support, `kali-linux-core`, the NetHunter apps and the explicit tools in `packages`: `aircrack-ng`, `hcxdumptool`, `wifite`, `nmap`, `tshark`, `hydra`, `sqlmap`, `ffuf`, `responder`, `impacket-scripts` and the rest.
* **Everyday apps**: Firefox with its phone layout, Calculator, Clocks, Contacts, an image viewer and a PDF viewer. `ryu-layout` sorts launchers into folders and splits Kali's own menu sections (about 560 launchers with the full toolset) into Recon, Web, Wireless, Passwords and so on.
* **Vibration**: `ryu-haptics` offers the RT6010 motor to feedbackd as a force-feedback device. `sudo /usr/libexec/ryu-haptics --test` gives one short buzz. That buzz was felt on the phone on 2026-12-22; calls and notifications through feedbackd are not tested yet.
* **CPU speed**: the kernel command line starts every CPU in `performance`. `ryu-cpu-governor` switches to
  `walt`, as Android does, once the desktop starts. For full speed all the time, put `GOVERNOR=performance` in
  `/etc/default/ryu-cpu-governor`. Tested on the phone: about 0.45 GHz when idle, full speed under load.
* **X11 apps**: Xwayland is included, for Kali tools that have no Wayland support (Java and older toolkits).
* **App store and containers**: the pinned kernel (`-4k-ns-ryu`) has user and PID namespaces and the pids cgroup, so the App store button opens GNOME Software with Flathub, and podman isolates processes. Checked on the phone 2026-12-23: podman with and without root, and Flatseal from Flathub. With an older kernel the build falls back by itself: GNOME Software is hidden, the button installs Kali packages, and podman shares the host PID namespace.
* **Full Kali toolset, on the phone**: RyuHeart → Packages → Everything adds `kali-linux-nethunter` and `kali-linux-everything` (`tools/packages`; about 2,800 packages and 30 GiB, which took over an hour to set up under emulation on the PC). It runs in `kali-full-tools.service`, and continues after a restart. Nothing is asked or installed at startup. The plain image has no RyuHeart, so it has a **Full Kali tools** launcher instead. `kali-full-tools status` shows progress. Servers (sshd, Apache, Samba, MariaDB, Docker, CUPS and more, listed in `SERVER_UNITS` in `customize.sh`) stay disabled. LightDM stays masked and Phosh remains the only session. `/usr/share/ryu-enabled-units.txt` lists what starts at boot.
* **FroggerPro hardware & RyuKaeru suite**: `6.6.167-rc1-4k-ns-ryu` modules + firmware, `msm-firmware-loader`, `froggerpro-wifi`, `ryu-adsp`, `qbootctl`, `froggerpro-switch-android` (Slot A switcher), `RyuHeart` (`ryu-control`), `KaeruOSINT`, and `RyuKaeru Tools`.
* **Security defaults**: interactive `ryu` (UID 1000) password or `RYU_PASSWORD_HASH_FILE`, locked `root`, `ssh.service` disabled by default (enable with `sudo systemctl enable --now ssh` when needed), and scoped DEB822 apt sources (`kali.sources` and `fossfrog.sources`).

## Inputs and limits

* `KALI_NH_PRO` defaults to `kali-nethunter-pro` next to the `android` folder, wherever the drive is mounted. Used read-only for `kali-archive-keyring.gpg` and `kali-motd`.
* `KAERU_KEYBOARD` defaults to `kaeru-keyboard/stage-arm64` next to `android`. Verified by `SHA256SUMS` and registered as `Phosh-OSK` (priority 50) in RyuKaeru builds, with `phosh-osk-stevia` (priority 30) as crash fallback and `--plain` OSK.
* `RYU_GESTURES` defaults to `ryu-gestures/stage-arm64` next to `android`. Verified by `SHA256SUMS` and enabled for every user in RyuKaeru builds: side-edge back, bottom-bar app switch and three-finger screenshot. RyuHeart > Hardware > Gestures turns them off.
* Needs the 55 GiB `ryu_linux` layout: the full toolset does not fit the 2,869 MiB `--layout=super` root. The build enforces at least 256 MiB free in the root.
* mmdebstrap builds the root in `RYU_BOOTSTRAP_TMP` (default `/var/tmp`, disk-backed; it needs 16 GiB free). A tmpfs `/tmp` is too small, and the namespace's sub-UID must be able to write the directory.
* Output lands in `frogger-build/local-builds/RyuKaeru-FroggerPro-<run>/nethunter/` so `--debian`, `--nethunter`, and `--alpine` never collide.

### Phone session and power

Phosh uses VT 1 on seat0. The ryu user manager persists across USB SSH
disconnects. LightDM should remain disabled while phosh.service owns the display.
The screen turns off and locks after 2 minutes without use. It does not dim first, and the
phone does not suspend on AC or battery. The disk stays unlocked until the phone is turned
off. Per-user settings override image defaults.
The lock does not wait for the screen to go off, so a failed screen-off still locks. Phosh has no
setting that locks when idle but leaves the screen on. If the display ever crashes when it goes
off, `gsettings set org.gnome.desktop.session idle-delay 0` stops both; then lock by hand with
`loginctl lock-session`, which leaves the screen on. `slotb-crypt/phone-test.sh` has a check.
Automatic brightness is off because the light sensor reads 0 lux, which held the screen near 12%.

To distinguish a reboot from a shell restart, compare the boot ID in
`/proc/sys/kernel/random/boot_id` and `systemctl show phosh -p NRestarts`.
For a previous reboot, correlate `sudo journalctl -b -1 -u systemd-logind`
with `sudo journalctl -b -1 -t sudo -t sshd-session` by timestamp and session.

### Charging screen

Plugging USB into a phone that is off makes the bootloader start slot b with
`androidboot.mode=charger`. `ryu-charger-generator` then boots to `ryu-charger.target`
(battery level only) instead of the desktop. Hold power for 1.5 s to start Linux, press it
briefly to light the screen; unplugging powers the phone off after 10 s. If the screen or the
charger readings fail, the desktop starts. A restart asked for by Linux skips the charging
screen. Turn it off with `sudo touch /etc/ryu-charger.disabled`.

### If the phone reboots by itself

Before reflashing, run `dualboot-45g/slotb-reboot-report.sh` on the PC. It copies the logs
(read-only) and shows which boots were asked for and which died. `ryu-adsp-recovery.service`
is installed but off: enable it only if a log shows an ADSP crash.

### Mobile app grid

Phosh starts the per-user ryu-layout.service at login. It applies the initial
layout once and tracks launcher changes through Gio.AppInfoMonitor. It checks
again at login and includes Flatpak export directories. Existing manual moves
and loose launchers are preserved on incremental updates. Apps without recognized
metadata go into Other. Restoring the original grid pauses sorting until Organize
apps is selected. RyuHeart → App folders shows the service and folder contents. RyuKaeru Tools →
Settings → Organize apps reclassifies installed launchers and replaces manual
folder edits. Restore original grid reinstates the saved grid, filter and window
scaling settings. Favorites stay independent. The backup is in
`$XDG_STATE_HOME/ryukaeru/before-folders.json` (normally under ~/.local/state).
Check coverage as the phone user with `ryu-layout verify`.

Home → App store searches and installs Kali packages while the kernel has no user namespaces.
With a kernel that has them (`RYU_CONTAINER_NS=1 ryu-linux/build-ryu-kernel.sh`) the same button
opens GNOME Software with Flathub. The Android launcher requires confirmation.

### The Kaeru apps

`apps/` holds the Linux versions of the **16 Kaeru apps** (Python, GTK 4, libadwaita), shared by RyuHeart NetHunter and Ryu
Arch. `customize.sh` stages them with `apps/install.sh`. Plain NetHunter gets Kaeru Camera only (`--camera`).
See [`WAVE3_WAVE4_ADDONS.md`](WAVE3_WAVE4_ADDONS.md) for the full Wave 3 & Wave 4 reference (duress vaults,
Shamir `KSS1`, air-gapped `KQR1`/`KQA1`, PCAP leak audit, `.kcase`, clipboard/backup bridges, and Ryu Recovery 2/2.5).

* **KaeruFiles**: home page with storage, kinds and recent files; browse as a list or grid, search, archives, trash,
  duplicates, storage, photo metadata removal. `.kaeru` encrypted files use the Android app's format (KAERUENC1 to 3).
  Vaults are LUKS2 containers in `/var/lib/kaeru-vaults`, opened through `kaeru-vault`, which asks for the login
  password. They are not Android vaults. On dual boot it also opens the vault shared with Android and sends files
  through it (see below).
* **Crybaby** (`kaeru-assistant`): chat with a GGUF model on the phone (`llama-completion`), or directly over HTTPS with
  any OpenAI-compatible cloud or local API (OpenAI, OpenRouter, Gemini, Ollama, custom) with tool calls disabled. No
  model or API key is baked into the image; Setup in the app configures them. Chats are not saved unless "Keep chats"
  is on.
* **Kaeru Camera**: all four lenses, photos and video. `camera/make-parts.sh` builds its picture library from source and
  its sensor table from this phone's vendor files. The table is private: public images make it on the phone at first
  start (`ryu-camera-table.service`).
* **Kaeru QR**: scan with the camera or from a picture, and make codes.
* **Kaeru Privacy**: checks what the system exposes and how to fix it.

Try them on a running phone without a flash, as the phone user: `sh apps/install.sh --user` (undo: `--user --remove`).
That copy has no vaults, encryption needs `python3-cryptography`, and the camera needs the two parts above.
Tests: `python3 -m pytest nethunter-ryu/apps/tests`.

### Dual boot: Android button, file sending

* **Restart into Android** in quick settings opens `ryu-android-confirm`, which asks first. On Phosh it is a small module
  built from `quick-setting/` with clang (`ryu-android` in `mobi.phosh.shell.plugins quick-settings`); on Plasma Mobile it
  is a QML package in `arch-ryu/look/plasma`. `solo/build-solo.py` removes both from solo images.
* **Send to Android** in KaeruFiles copies files to `inbox/android` in the shared encrypted vault (`ryu-shared`).
  Android's "Send to Linux" puts files in `inbox/linux`. Neither side writes anything while the vault is locked. The
  vault is created in RyuHeart on Android.

### Glyph lights

`ryu-glyph.service` lights the back for incoming calls, texts and the charger. It only learns from ModemManager that a
call or text arrived, never who it is from. RyuHeart > Hardware turns it off. Not yet tried on the phone.

See the [RyuHeart mobile guide](RyuHeart.md) for terminal sessions, backups and package management.

## Hardware kits (modem, Bluetooth, audio, sensors)

Brought up live on slot b on 2026-12-17 (`dualboot-45g/slotb-bringup-plan.md`) and ported here:

* `hw/rootfs/`: tracked config and scripts: rmtfs/tqftpserv/hexagonrpcd drop-ins, udev rules, `ryu-modem`,
  `ryu-bt-attach`/`-detach`/`ryu-btpower`, `ryu-mobile-data` (installed, **disabled**; set `RYU_APN=` in
  `/etc/default/ryu-mobile-data` first, there is no default), AudioReach configs (`card-defs.xml`,
  `backend_conf.xml`, ALSA/PipeWire/WirePlumber/D-Bus),
  `ryu-agm`/`ryu-audiopd`/`ryu-call-audio` units, `ryu-mark-boot-successful`.
* `ryu-ims-data` (installed, **disabled**, experimental): the modem runs the calling software itself but asks the
  OS for the carrier's `ims` data connection (QMI service 770). This service answers and opens it on its own channel
  (`rmnet_data1`) through `RYU_LINK=ims ryu-mobile-data`. No call has been made with it yet.
* `local-builds/slotb-hw/` (private, never in git): the AudioReach build from
  `dualboot-45g/slotb-audio/build-slotb-audio.sh`, kera_qrd ACDB, WCN6750 BT patch/NVM and the SSC sensor data
  including **this phone's persist calibration**. Stage it before a build:

```bash
frogger-build/nethunter-ryu/stage-slotb-hw.sh --pull   # slot b booted, USB SSH reachable; read-only on the phone
frogger-build/nethunter-ryu/stage-slotb-hw.sh          # offline check (also run by inputs.sh)
```

## 55 GiB `ryu_linux` layout (default for `--nethunter`)

`combined-build-only.sh --nethunter` builds for the `ryu_linux` partition (sda14). Slot b used 45 GiB from
2026-12-17; the layout is now 55 GiB (room for `kali-linux-everything`), which needs the one-time grow in
`dualboot-45g/grow-55g/README.md` (wipes userdata). `--layout=super` keeps the old 2,869 MiB `ryu_rootfs` in super.
`ryu_linux_layout.py` is the only place the size lives (`--bytes`); it writes `ryu_linux.img` (nested GPT:
480 MiB `pmOS_boot` `70478245-…`, 54.5 GiB `pmOS_root` `2898a9c9-…`), its 64 MiB chunk sums and `ryu_linux.simg`;
`pack-boot-images.sh` puts those UUIDs on the boot command line and the pinned Bluetooth DTB
(`dualboot-45g/bt-dtb/dtb.slow`) in `vendor_boot`. `flash-dualboot-clean.sh` then builds super with Android only,
checks the phone's `ryu_linux` is 55 GiB, and flashes the sparse image. Afterwards, from Android:

```bash
frogger-build/verify-ryu-linux.sh <bundle>            # read-only, chunk by chunk
frogger-build/verify-ryu-linux.sh <bundle> --repair   # rewrite only mismatched chunks
```
