# FroggerPro RyuKaeru NetHunter Pro (Kali Rolling ARM64 + Phosh)

Builds a lean **Kali NetHunter Pro** Slot B dual-boot image alongside **RyuKaeru Android (Slot A)** using the working FroggerPro `6.6.143-4k-ryu` kernel, hardware services, Phosh/seatd display drop-ins, and signed AVB boot chain. The existing `debian-ryu` target remains untouched.

| Command | Effect |
| --- | --- |
| `frogger-build/combined-build-only.sh --nethunter` | Print the NetHunter Pro plan |
| `frogger-build/combined-build-only.sh --nethunter --check` | Read-only preflight (inputs, hashes, UUIDs, GPT, Android sizes) |
| `frogger-build/combined-build-only.sh --nethunter --build --reuse-android` | Build NetHunter Pro using existing Android images |
| `frogger-build/combined-build-only.sh --nethunter --build` | Build user OTA, standalone apps, and NetHunter Pro in sequence |
| `frogger-build/flash-dualboot-clean.sh --nethunter --check` | Offline dual-boot preflight for latest NetHunter Pro bundle |
| `frogger-build/flash-dualboot-clean.sh --nethunter --flash` | Flash Android (Slot A) + NetHunter Pro (Slot B) |

## What is included

* **Base OS**: Kali Rolling (`kali-rolling`, `arm64`) bootstrapped unprivileged via `mmdebstrap --mode=unshare` using `kali-nethunter-pro/kali-archive-keyring.gpg`.
* **NetHunter Pro mobile apps** (from the pinned `fossfrog` repo at `Pin-Priority: 100`): `nethunter`, `hijacker`, `kalitorify`, `network-scanner`, plus the NetHunter Pro Squeekboard terminal keyboard layout (`us.yaml`).
* **Lean pentest toolkit**: `kali-linux-core`, `aircrack-ng`, `hcxdumptool`, `hcxtools`, `mdk4`, `macchanger`, `wifite`, `reaver`, `bully`, `nmap`, `masscan`, `tcpdump`, `tshark`, `socat`, `netcat-traditional`, `hydra`, `sqlmap`, `ffuf`, `responder`, `impacket-scripts`, `python3-scapy`, `iw`, `wireless-tools`, `net-tools`, `iptables`, `git`.
* **FroggerPro hardware & RyuKaeru suite**: `6.6.143-4k-ryu` modules + firmware, `msm-firmware-loader`, `froggerpro-wifi`, `ryu-adsp`, `qbootctl`, `froggerpro-switch-android` (Slot A switcher), `RyuHeart` (`ryu-control`), `KaeruOSINT`, and `RyuKaeru Tools`.
* **Security defaults**: interactive `ryu` (UID 1000) password or `RYU_PASSWORD_HASH_FILE`, locked `root`, `ssh.service` disabled by default (enable with `sudo systemctl enable --now ssh` when needed), and scoped DEB822 apt sources (`kali.sources` and `fossfrog.sources`).

## Inputs and limits

* `KALI_NH_PRO` defaults to `/run/media/reaper/FroggerPro/kali-nethunter-pro` (sibling of `android`). Used read-only for `kali-archive-keyring.gpg`, Squeekboard terminal layout, and `kali-motd`.
* Fits inside the pinned 2,869 MiB `pmOS_root` partition inside Android `super`, enforcing at least 256 MiB free space at build time.
* Output lands in `frogger-build/local-builds/RyuKaeru-FroggerPro-<run>/nethunter/` so `--debian`, `--nethunter`, and `--alpine` never collide.

### Phone session and power

Phosh uses VT 1 on seat0. The ryu user manager persists across USB SSH
disconnects. LightDM should remain disabled while phosh.service owns the display.
The phone defaults to no idle dimming, blanking or automatic suspend on AC or
battery. Lock manually before leaving the phone unattended. These defaults
increase battery use with the display on. Per-user settings override image defaults.

To distinguish a reboot from a shell restart, compare the boot ID in
`/proc/sys/kernel/random/boot_id` and `systemctl show phosh -p NRestarts`.
For a previous reboot, correlate `sudo journalctl -b -1 -u systemd-logind`
with `sudo journalctl -b -1 -t sudo -t sshd-session` by timestamp and session.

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

Home → App store opens GNOME Software. Fresh builds include the Flatpak plugin
and the Flathub remote definition from https://dl.flathub.org/repo/flathub.flatpakrepo.
The compact incremental image offers installation of missing packages on first use.
The launcher asks before installing. The Android launcher requires confirmation.

### KaeruFiles and Kaeru Assistant

`apps/` holds the Linux versions of the two Android apps (Python, GTK 4, libadwaita). `customize.sh` stages them
with `apps/install.sh`; `packages` adds `python3-cryptography` and `llama.cpp-tools`.

* **KaeruFiles**: home page with storage, kinds and recent files; browse as a list or grid, search, archives, trash, duplicates, storage, photo metadata removal. `.kaeru` encrypted
  files use the Android app's format (KAERUENC1 to 3). Vaults are LUKS2 containers in `/var/lib/kaeru-vaults`, opened
  through `kaeru-vault`, which asks for the login password. They are not Android vaults.
* **Kaeru Assistant**: chat with a GGUF model on the phone (`llama-completion`), or directly over HTTPS with any
  OpenAI-compatible cloud or local API (OpenAI, OpenRouter, Gemini, Ollama, custom) with tool calls disabled. No model
  or API key is baked into the image; Setup in the app configures them. Chats are not saved unless "Keep chats" is on.

Try them on a running phone without a flash, as the phone user: `sh apps/install.sh --user` (undo: `--user --remove`).
That copy has no vaults, and encryption needs `python3-cryptography`. Tests: `python3 -m pytest nethunter-ryu/apps/tests`.

See the [RyuHeart mobile guide](RyuHeart.md) for terminal sessions, backups and package management.

## Hardware kits (modem, Bluetooth, audio, sensors)

Brought up live on slot b on 2026-12-17 (`dualboot-45g/slotb-bringup-plan.md`) and ported here:

* `hw/rootfs/`: tracked config and scripts: rmtfs/tqftpserv/hexagonrpcd drop-ins, udev rules, `ryu-modem`,
  `ryu-bt-attach`/`-detach`/`ryu-btpower`, `ryu-mobile-data` (installed, **disabled**; APN `RYU_APN`, default
  `wholesale`), AudioReach configs (`card-defs.xml`, `backend_conf.xml`, ALSA/PipeWire/WirePlumber/D-Bus),
  `ryu-agm`/`ryu-audiopd`/`ryu-call-audio` units, `ryu-mark-boot-successful`.
* `local-builds/slotb-hw/` (private, never in git): the AudioReach build from
  `dualboot-45g/slotb-audio/build-slotb-audio.sh`, kera_qrd ACDB, WCN6750 BT patch/NVM and the SSC sensor data
  including **this phone's persist calibration**. Stage it before a build:

```bash
frogger-build/nethunter-ryu/stage-slotb-hw.sh --pull   # slot b booted, USB SSH reachable; read-only on the phone
frogger-build/nethunter-ryu/stage-slotb-hw.sh          # offline check (also run by inputs.sh)
```

## 45 GiB `ryu_linux` layout (default for `--nethunter`)

`combined-build-only.sh --nethunter` now builds for the 45 GiB `ryu_linux` partition (sda14) slot b uses since
2026-12-17 (`--layout=super` keeps the old 2,869 MiB `ryu_rootfs` in super). `ryu_linux_layout.py` writes
`ryu_linux.img` (nested GPT: 480 MiB `pmOS_boot` `70478245-…`, 44.5 GiB `pmOS_root` `2898a9c9-…`), its 64 MiB
chunk sums and `ryu_linux.simg`; `pack-boot-images.sh` puts those UUIDs on the boot command line and the pinned
Bluetooth DTB (`dualboot-45g/bt-dtb/dtb.slow`) in `vendor_boot`. `flash-dualboot-clean.sh` then builds super with
Android only, checks the phone's `ryu_linux` is 45 GiB, and flashes the sparse image. Afterwards, from Android:

```bash
frogger-build/verify-ryu-linux.sh <bundle>            # read-only, chunk by chunk
frogger-build/verify-ryu-linux.sh <bundle> --repair   # rewrite only mismatched chunks
```
