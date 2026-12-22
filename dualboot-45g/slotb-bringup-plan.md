# Slot b (NetHunter Pro) hardware bring-up: phase 1 plan (no changes made)

Written 2026-12-17. Sources: offline read of the exact root now on sda14 (`build/root.img`, byte-identical),
`nethunter-ryu/customize.sh` and `packages`, `ryu-linux/README.md`. **The live inventory over SSH is still pending**
(port 22 is closed until `sudo systemctl enable --now ssh`), so every "status" below is inferred from what the image contains.

Kernel: downstream `6.6.143-4k-ryu` (Android GKI + vendor_dlkm modules). This means Qualcomm's Android-style
drivers (cnss2/qca_cld3 Wi-Fi, AudioReach audio, CamX camera). Mainline Linux userspace for these is partial at best.

## What the image already has
- Firmware in /usr/lib/firmware: GPU (gen7/gen8 sqe/gmu/zap), CAMERA_ICP*, evass, vpu*, goodixfp, haptics, aw882xx amp,
  focaltech touch, st54l NFC, regulatory.db, `qca6750/` and `wlan/` (runtime symlinks), plus `qcom/` (empty in the image).
- Services enabled: NetworkManager, msm-firmware-loader(+unpack), pd-mapper (with a FroggerPro drop-in path),
  froggerpro-wifi, ryu-adsp, seatd, regenerate-ssh-host-keys. froggerpro-display-setup exists.
- Packages (915): phosh, squeekboard, pipewire+wireplumber, bluez, network-manager, wpasupplicant, upower, feedbackd,
  protection-domain-mapper, nethunter, kali-linux-core.
- /etc/modules-load.d/modules.conf is **empty**. It relies on udev modalias, plus the 145 modules the initramfs loads early.
- msm-firmware-loader picks the **active slot**, so on b it mounts `modem_b`, `dsp_b`, `bluetooth_b`.
  `vendor_b` is an empty logical partition (only `_a` logicals exist in super), so nothing comes from vendor on b.

## Per subsystem
| Subsystem | Likely status | Root cause / gap | Fix |
|---|---|---|---|
| Display/touch | Working (Phosh came up) | none known | Confirm touch and rotation live |
| USB net | Working (172.16.42.1) | none | — |
| Charging/battery | Probably works | ryu-adsp starts ADSP and waits for battery | Check `upower -d` live |
| Wi-Fi (QCA6750/WPSS) | Unknown | froggerpro-wifi-init links firmware from modem_b/a; wpss remoteproc + cnss2 + `tqftpserv` (WPSS fetches files over QRTR TFTP) | Install **tqftpserv** (+ qrtr-tools for `qrtr-lookup`); check `/sys/class/remoteproc/*wpss*` state; firmware from modem_a if _b differs |
| Bluetooth | Unknown | hci_uart/btqca needs `qca/` files from `bluetooth_b`/vendor | Copy `msbtfw*/msnv*` from bluetooth_a into `/usr/lib/firmware/qca/`; `rfkill`/`bluetoothctl` |
| Modem: data/SMS/calls | Not working (missing userspace) | **rmtfs, tqftpserv, ModemManager** not installed; no calls/chatty/callaudiod | Install rmtfs (needs `/dev/qcom_rmtfs_mem*` + modemst partitions), tqftpserv, modemmanager (QMI over QRTR), libqmi-utils; then gnome-calls/chatty. Call **audio** depends on audio below |
| Audio | Not working | Downstream AudioReach/gecko needs Android's AGM/PAL HAL; no alsa-ucm-conf/alsa-utils | First `aplay -l` live. If no usable ALSA cards: hard (port AGM or run Android audio HAL via a container). Low priority |
| Sensors | Not working | Sensors sit behind the SSC/ADSP and the Android sensors HAL; no hexagonrpcd / iio-sensor-proxy | hexagonrpcd + libssc needs device ACDB/registry files from vendor_a; medium–hard |
| GPS | Not working | Modem LOC over QMI; no geoclue/gpsd | After the modem works: ModemManager location → geoclue-2.0 |
| Cameras | Not working | CamX/Spectra is Android-HAL only; no libcamera support on the downstream kernel | Realistically out of scope (USB camera instead) |
| Suspend | Unknown | Downstream kernels often block s2idle on rpmh/wakelocks | Test `systemctl suspend` live; check `/sys/power/wakeup_count`, `/d/wakeup_sources` |
| NFC/fingerprint | Not working | st54l/goodix need Android HALs | Out of scope |

## Firmware-on-slot-b gap (check first)
modem_b, dsp_b and bluetooth_b were flashed from the stock C5.0-260902-1559 restore. Android on slot a uses `_a`, from a newer build.
If live `dmesg` shows remoteproc load failures, point msm-firmware-loader at `_a`
(`FW_PARTITIONS`, or by linking /run/msm-firmware-loader/mnt/* to `_a`), or `dd` `_a` → `_b` for modem/dsp/bluetooth.
Copying `_a` → `_b` is a partition write, so it needs an explicit go.

## Live inventory to run once SSH is on (read-only)
`uname -a; lsmod; dmesg | grep -iE "firmware|remoteproc|qrtr|ath|cnss|wlan|bluetooth|hci|snd|adsp|cdsp|modem|mss|failed|error"`,
`for r in /sys/class/remoteproc/*; do echo $r $(cat $r/name $r/firmware $r/state); done`, `systemctl --failed`,
`ip -br link; rfkill list; aplay -l; nmcli dev; ls /dev/block/by-partlabel; ls /run/msm-firmware-loader/*`.

## Proposed order (after go)
1. Live inventory → finalise this table.
2. Remoteprocs + firmware source (_a vs _b) → Wi-Fi (tqftpserv) → Bluetooth.
3. Modem: rmtfs + tqftpserv + ModemManager → data/SMS → calls (calls/chatty/callaudiod).
4. Charging/suspend checks.
5. Audio/sensors/GPS investigation (harder, downstream-HAL bound).
Package installs need network on b: Wi-Fi, or USB NAT from the PC (`172.16.42.2` forwarding), or apt from a local mirror.

## Live status, round 1 (2026-12-17, NetHunter Pro on slot b)

Checked live over SSH and confirmed after a clean reboot unless marked otherwise.

| Subsystem | Status | What changed on the phone |
|---|---|---|
| Wi-Fi | Works | none (already up) |
| Console (GNOME Console) | Fixed: top 3 rows were under the status bar | `~/.config/gtk-4.0/gtk.css` + `/etc/skel/.config/gtk-4.0/gtk.css`: `vte-terminal { padding-top: 60px; }` |
| Modem: radio | Works: T-Mobile LTE + 5G NR, registered | rmtfs drop-in (`-r -P`, uio), udev `65-froggerpro-rmtfs.rules`, `ryu-modem.service`, `/etc/modules-load.d/froggerpro-modem.conf` (ipanetm), udev `77-froggerpro-mm-ipa.rules`, tqftpserv drop-in + `/lib/firmware/modem_pr` symlink (MCFG) |
| Modem: SMS/calls signalling | MM reports messaging support; not yet tested end to end | gnome-calls / chatty installed |
| Modem: mobile data | Fails: ModemManager can't drive the downstream IPA netdev (`Unsupported QMI kernel driver for net/rmnet_ipa0`) | NM connection `mobile-data` (APN wholesale), autoconnect off |
| Bluetooth | UART + firmware ready; no hci0 | `/etc/modules-load.d/froggerpro-bt.conf`, `/usr/lib/firmware/qca/msbtfw12.*`, `msnv12.bin`. Needs a serdev child node in boot_b DTB (kernel has no OF overlay support) |
| Audio | No sound card yet: rx-macro now probes, machine driver still defers | `/etc/modules-load.d/froggerpro-audio.conf` |
| Phosh favorites | Override pointed at old schema `sm.puri.phosh` | added `[mobi.phosh.shell]` to `99_ryukaeru.gschema.override` (backup in /root) |
| SSH | Enabled at boot for bring-up | remove with `systemctl disable --now ssh` and `/etc/sudoers.d/90-bringup` when done |

Do not stop/start the MSS remoteproc by hand once `ipanetm` is loaded: it rebooted the phone twice (IPA SSR path).

## Live status, round 2 (2026-12-17)

| Subsystem | Status | What changed on the phone |
|---|---|---|
| Audio | Sound card `kera-qrd-snd-card` registers at boot (37 DAI links, 316 mixer controls). Playback not tested: the PCMs are AudioReach back ends that need an ADSP graph (Android AGM/PAL) | `froggerpro-audio.conf` += `stub_dlkm`, `wcd9378_slave_dlkm`, `btfm_slim_codec` (the card waited on the stub codec, the WCD9378 soundwire slaves and the BT-FM codec) |
| Sensors | Work: accelerometer, proximity, light, compass via SSC; iio-sensor-proxy sees all four (auto-rotate / auto-brightness inputs) | `libssc-bin`; `/var/lib/droid-juicer/sensors` (vendor/etc/sensors from the Android build + a copy of persist/sensors); `hexagonrpcd.service.d/froggerpro.conf` (secure ADSP node, starts in sysinit so the ADSP finds its registry while booting); udev `59-froggerpro-ssc.rules` |
| Mobile data | Not working. `ip link ... type rmnet` works on top of `rmnet_ipa0` with `rmnet_core`, but WDA set-data-format and WDS start-network return InvalidOperation | Needs a netmgrd-style setup: DPM open-port with the IPA WAN pipe numbers, rmnet_ipa0 ingress/egress ioctls, then WDA/WDS. Nothing left configured |
| Bluetooth | Chip powers on through `/dev/btpower` and answers HCI Reset on ttyHS0. Plain H4 attach without patch/NVM is unusable | Built `bt-dtb/vendor_boot_b-bt.img` (adds `bluetooth { compatible = "qcom,wcn6750-bt"; }` under `qcom,qup_uart@a94000` in base DTBs 0-5). Staged (disabled) `ryu-bt.service` + `/usr/libexec/ryu-btpower`. Not flashed |

Rollback for vendor_boot_b: `backup-gpt-slotb-20261217/vendor_boot_b.img` (sha256 ddd9b70c…, equal to the live partition before any change).

## Round 3 notes (2026-12-17)

### Mobile data (IPA, downstream)
Worked out the netmgrd sequence; `/usr/local/sbin/ryu-mobile-data` (on the phone, check-by-default, stages):
1. `GET_EP_PAIR` on rmnet_ipa0 (ext ioctl 0x10): consumer pipe 2, producer pipe 24, iface id 1.
2. QMI DPM open-port: hw-data ep embedded, iface 1, rx 2, tx 24 (succeeds; WDA then works).
3. QMI WDA set-data-format: raw-ip, QMAP up/down, endpoint embedded/1.
4. rmnet_ipa0 ext ioctls: SET_EGRESS (MAP), SET_INGRESS (MAP), ADD_MUX_CHANNEL (mux 1, rmnet_data0).
5. `ip link add link rmnet_ipa0 name rmnet_data0 type rmnet mux_id 1` (rmnet_core).
6. QMI WDS bind-mux-data-port (mux 1) + start-network (APN wholesale): the call connects and returns a public IPv4, gateway, DNS, MTU 1436.

First downlink packet hit `kernel BUG at skbuff.h:2690` after `ipahal ... unsupported Status Opcode 0x0`. Source (dataipa rmnet_ipa.c `handle3_ingress_format`): with `NETIF_F_GRO_HW` on rmnet_ipa0 the RX pipe becomes `IPA_CLIENT_APPS_WAN_COAL_CONS` (status/coalescing). Helper now runs `ethtool -K rmnet_ipa0 rx-gro-hw off` before the ingress ioctl. Not retested yet.

The crashes ran slot b out of A/B retries and the bootloader fell back to slot a. Before more crash-prone tests: add a slot b "mark successful" service (qbootctl -m) once Linux is up.

### Audio playback
The card registers, but its PCMs are AudioReach back ends. Playback needs AGM (graph manager) + ACDB (`vendor/etc/acdbdata/kera_qrd/QRD_kera_acdb_cal.acdb`) + audioadsprpcd. The Android build has the bionic libs (libagm, libgsl, libpal*) and the ACDB, but no agmplay test tool, and no AGM/PAL source in this tree. Options: run the Android vendor audio stack under bionic's linker in a chroot (needs binder-less agm use plus `/dev/adsprpc-smd`-style access for audioadsprpcd), or port an upstream AudioReach topology (not available for kera). Large; not started.

### Round 3 results (2026-12-17, afternoon)
- **Slot b retry budget**: `ryu-mark-boot-successful.service` (enabled) runs `qbootctl -m` 20 s after multi-user, so test crashes no longer drop the phone back to slot a.
- **Mobile data works** (manual start): `ryu-mobile-data up` → ping 1.1.1.1 and HTTPS over T-Mobile (public IP 172.56.x). Real fix was `INGRESS_FORMAT_AGG_DATA` (1<<5) on the ingress ioctl, not GRO: without it the WAN_CONS handler parses every buffer as an IPA status packet and BUG()s. Cellular is a fallback default route (metric 700, Wi-Fi 600) with a source rule (table 700) for strict rp_filter. Measured ~13-14 KB/s, which looks like a 128 kbps throttled plan rather than a driver limit (not compared with Android yet). `ryu-mobile-data.service` installed, **disabled** (autoconnect off). Copies of the helper and unit are in this folder.
- **vendor_boot_b**: written from slot b Linux with dd, read-back sha256 `86b6b49a…` = image. Slot b boots; DT has `/soc/.../qcom,qup_uart@a94000/bluetooth`.
- **Bluetooth**: hci_qca binds (`hci0`), reads the chip (product 0x15, SOC 0x40140120, ROM 0x102), switches to 3.2 Mbps and downloads the patch, then times out at random points (patch or NVM). Version reads at 115200 are always clean, so the UART link at 3.2 Mbps is the suspect. Keeping the UART out of runtime PM (power/control=on) made RX worse and was removed. The `.mbn` patch is parked in `qca/unused/` (the `.tlv` path got further). `ryu-bt.service` → `/usr/libexec/ryu-bt-attach` (btpower on, msm_geni_serial, rebind). Next test: `bt-dtb/vendor_boot_b-bt-1m.img` (same node, max-speed 1000000, sha256 `588ccbcc…`). Not written.
- **Audio playback**: assessment only (see round 3 notes above).

### Round 4 results (2026-12-17, evening)
- **vendor_boot_b**: `bt-dtb/vendor_boot_b-bt-1m.img` written from slot b Linux (owner card 16:00:49Z), read-back sha256 `588ccbcc…` = image. Rollback copies: `bt-dtb/vendor_boot_b-bt.img` (`86b6b49a…`, 3.2 Mbps) and `backup-gpt-slotb-20261217/vendor_boot_b.img` (`ddd9b70c…`, no BT node).
- **Bluetooth works from boot.** Root cause of the timeouts was the GENI UART runtime PM, not the baud rate: at the default 150 ms autosuspend the port drops HCI responses between commands. `ryu-bt-attach` sets `autosuspend_delay_ms` to 1 h before hci_qca setup and keeps it while BT is on; `ryu-bt-detach` (ExecStop) unbinds hci_qca, powers off and restores 150 ms. Public address comes from the modem (QMI DMS `--dms-get-mac-address=bt`, stored byte-reversed) and is set with `btmgmt public-addr` (retried up to 2 min while the modem starts). Verified after reboot: hci0 UP RUNNING `2C:BE:EE:E0:47:CE`, `bluetoothctl power on` OK, BR/EDR + LE scan finds ~45 devices. Trade-off: the UART wakeup source stays active while BT is on, so deep sleep needs `systemctl stop ryu-bt`. Copies of both scripts are in this folder.
- **Battery/charging**: `/sys/class/power_supply/battery` (capacity, status, voltage, current, temp, health), `usb` (SDP/DCP/CDP/PD), `wireless`, ucsi PD source. UPower reports them. Charging at 100% on USB CDP.
- **Suspend**: `mem_sleep` = `s2idle [deep]`, rtc-pm8xxx wakealarm writable. Not tested: USB (ssusb) and the charger hold wakeup sources while plugged in, so a real suspend test needs the cable out (and BT stopped).
- **Audio (in progress)**: built AudioReach from source on the phone into `~ryu/ar/prefix` (graphservices with dma-buf shmem + msm_audio_ion, graphmgr/AGM without IPC, tinyalsa plugin, agmplay). Config in `~ryu/ar/etc` (card-defs, backend_conf with MI2S-LPAIF-RX-PRIMARY 2ch/32-bit, ACDB `QRD_kera_acdb_cal.acdb` + `.qwsp` from the Android build). AGM opens GPR on `/dev/aud_pasthru_adsp`, SPF answers, ACDB loads. Speaker graph (DEVICERX SPEAKER 0xA2000001, DEVICEPP MBDRC 0xAC000002, STREAMRX PCM_DEEP_BUFFER 0xA1000001, MI2S primary, two aw882xx amps) fails in SPF graph open because the DSP's dynamic modules (`dsp_b/adsp/*.so.1`) can't be fetched: Android serves them with audioadsprpcd. Debian's hexagonrpcd 0.4.0 attaches to the ADSP root PD but exits on the first extended-method call; upstream master (built in `~ryu/ar/prefix/bin/hexagonrpcd`) handles extended methods but has not been run yet. Local GSL patch: dynamic-module load failure is a warning. Sources: `audioreach/` in this folder (shallow clones).
- **Audio, follow-up**: upstream hexagonrpcd (owner-approved run, as root on `/dev/fastrpc-adsp-secure`, root dir `~ryu/ar/dsproot` with `vendor/dsp` → `dsp_b`) attached to the ADSP root PD, then exited on extended method 36 of apps_std = `apps_std_fopen_with_env_fd` (zero-copy module open). Local patch in `~ryu/ar/hexagonrpc/hexagonrpcd/listener.c`: on an unsupported method, answer with the error (AEE_EUNSUPPORTED) and keep serving, so the DSP can fall back to `apps_std_fopen_with_env` (method 19, implemented). Rebuilt, not run yet.
- **Audio, follow-up 2**: the patched server stays up but gets no requests: the SPF dynamic modules are loaded by the ADSP's *static audio PD* (`msm/adsp/audio_pd`), not the root PD. Android's `adsprpcd audiopd` creates/attaches it with `FASTRPC_IOCTL_INIT_CREATE_STATIC` name `audiopd`, memlen 3 MiB (quic/fastrpc `fastrpc_apps_user.c`). Added `-a` to hexagonrpcd for exactly that (`audioreach/hexagonrpcd-audiopd-patch.py`), built in `~ryu/ar/prefix/bin/hexagonrpcd`. Next run: stop the root-PD test instance, start `hexagonrpcd -a -f /dev/fastrpc-adsp-secure -d adsp -R ~ryu/ar/dsproot/`, play the tone.
- **Audio, follow-up 3: first playback on slot b.** With `~ryu/ar/dsproot/dsp` → `dsp_b` (hexagonrpcd serves `$ADSP_LIBRARY_PATH` from `<root>/dsp/adsp/`) and the audio-PD server restarted (owner-approved), `agmplay` opened the speaker graph and played the 3 s 1 kHz tone: "Playing sample: 2 ch, 48000 hz, 32 bit", graph_start ret 0, both aw882xx amps `start_pa: start success` at 949.2 s and stopped at 952.1 s. Not yet confirmed by ear. Remaining noise: the boot-up dynamic-module load still reports SPF status 1 (some modules, e.g. testsig, not present), DLS buffer waits time out (data logging, not the PCM path), no calibration for some subgraphs. Everything still runs from `~ryu/ar` and is started by hand: no service, no PipeWire/ALSA integration yet.

### Round 5: system-wide audio
Kit: `slotb-audio/` in this folder.
- `build-slotb-audio.sh` (runs as ryu on the phone) builds pristine AudioReach sources + hexagonrpc into `~ryu/ar/stage` with prefix `/usr/local`: graph services (dma-buf shmem, GSL dynamic-module load non-fatal), kvh2xml, graph manager with **D-Bus IPC** (`--with-ipc_dbus`; the help text wrongly says `--with-dbus`) and the **ALSA `agm` plugin**, agmplay/agmcap, `ryu-agm-route`, hexagonrpcd with `-a` (static audio PD) + keep-serving patch. Needs libasound2-dev, libdbus-1-dev, android-libcutils-dev, meson.
- `ryu-agm-route` (source in `audioreach/ryu-agm-route.c`): does agmplay's mixer setup (backend media config, device/stream/devicepp metadata, connect, PCM converter, MFC) and exits; with AGM as a service the route stays in the server.
- Services: `ryu-audiopd` (hexagonrpcd -a, root `/var/lib/ryu-audio/dsproot`: `dsp` → `dsp_b`, `acdb` → `/etc/acdbdata`), `ryu-agm` (agm_server, Type=dbus `org.Qti.AgmService`, policy: root owns, group audio calls), `ryu-audio-route` (aw882xx Music + Enable, speaker route PCM100 → MI2S-LPAIF-RX-PRIMARY, keys 0xA2000001/0xAC000002/0xA1000001, 2 ch 48 kHz 32-bit).
- ALSA: `/etc/alsa/conf.d/60-ryu-agm.conf` defines `pcm.ryu_speaker` (type agm, card 100, device 100). PipeWire: `/etc/pipewire/pipewire.conf.d/60-ryu-speaker.conf` adds sink `ryu_speaker` (S32LE, 2 ch, 48 kHz, no mmap).
- `install-slotb-audio.sh`: check by default, `--apply` as root installs `/usr/local`, configs (`/etc/card-defs.xml`, `/etc/backend_conf.xml` with MI2S primary 2 ch/32-bit, `/etc/acdbdata/`), adds ryu to group audio, enables and starts the three units. Check mode passes on the phone.

### Black screen on slot b (found during round 5)
- Cause: systemd 262 logind rejects Phosh's PAM session: `CreateSession: InvalidParameter "VTNr"` (seat0 has VTs, and `phosh.service.d/froggerpro.conf` clears the TTY, so no VT number is sent). Phosh therefore had no logind session. When the last other login (SSH) ended, logind stopped `user@1000` after ~10 s; `phosh.service` `Requires=user@1000.service`, so Phosh stopped too. phoc ignores SIGTERM, so the stop took 90 s and ended "failed"; OnFailure started getty@tty1. The panel itself blanks and wakes fine (DPMS off/on x3 via Mutter DisplayConfig PowerSaveMode: DSI power off/on, backlight back).
- Fix (live on slot b; copy in `slotb-phosh/logind-session.conf`): `/etc/systemd/system/phosh.service.d/logind-session.conf` with `Environment=XDG_VTNR=1` (tty1 is the foreground VT seatd runs phoc on; VT 7 gave an inactive session) and `TimeoutStopSec=8`; `loginctl enable-linger ryu` as a backstop. Result: seat0 session Active=yes, Phosh survives SSH logouts.
- Also fixed: my first `install-slotb-audio.sh` used `cp -a dir/. /etc/`, which made `/etc`, `/usr/local` and their audio subfolders `ryu:ryu 775` (383 files ryu-owned). Restored to root:root 755/644; the installer now installs file by file as root.
- To port into the nethunter-ryu image: the phosh drop-in and linger.

### Upside-down screen (auto-rotate)
- Once Phosh had a real session, auto-rotate followed the SSC accelerometer, which had no mount matrix: upright read "bottom-up" and the panel turned 180 degrees.
- Fix (live; copy in `slotb-sensors/61-froggerpro-accel-mount.rules`): `ENV{ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"` on `fastrpc-adsp-secure` (the SSC udev device), iio-sensor-proxy restarted. Owner rotation test logged: upright = normal, left side = right-up, right side = left-up (all correct). Auto-rotate re-enabled.
- To port into the nethunter-ryu image: this rule.

### Audio: ALSA plugin format bug
- PipeWire playback failed at prepare: `configure_output_media_format: wrong bitwidth 0`. The AGM ALSA plugin copies `io->format` (ALSA enum) into the AGM media format; only S16_LE coincides, S32_LE (10) became a codec id. `build-slotb-audio.sh` now patches in an ALSA-to-AGM mapping (S16_LE/S24_LE/S24_3LE/S32_LE) and drops U8.

### Audio: AGM hung 90 s on stop (ATS thread)
`agm_server` started the ATS (calibration tool) TCP server thread unconditionally; on stop the
main thread joined it while it sat in `accept()`, so every restart took 90 s and AGM stopped
answering D-Bus (PipeWire's `AgmSessionOpen` timed out). Build patch 7: ATS only when
`AGM_ENABLE_ATS` is set; `ryu-agm.service` has `TimeoutStopSec=5`. Restart is now instant.

### Audio: microphone, earpiece, output switch
- Mic: WCD9378 amic 1+3 (`amic_1_3`, ADC vol 6), `CODEC_DMA-LPAIF_RXTX-TX-3` 2 ch 48k 16 bit
  (`backend_conf.xml` TX-3 set to ch=2), AGM PCM101, handset-mic + PCM_RECORD keys. PipeWire
  source "Microphone" (`61-ryu-mic.conf`). Verified: records the speaker's 1 kHz tone.
- Earpiece: `ryu-audio-output earpiece|speaker` re-routes PCM100 (HANDSET 0xA2000004, amp 0x34
  Receiver profile, 0x35 off) or back to the speaker. Graph alias 566.

### Audio: voice calls
- `ryu-voice` (audioreach/ryu-voice.c, built with the kit): the Android PAL voice session
  without PAL. Hostless AGM PCM106 (was VOICEMMODE1p) -> MI2S primary, PCM108 (VOICEMMODE1c)
  <- TX-3, VCPM told VSID VOICEMMODE1 (0x11C05000), 48k mono 16 bit. SIGUSR1 earpiece,
  SIGUSR2 speaker, SIGTERM ends and returns media to the speaker.
- `card-defs.xml`: PCM106/PCM108 renamed from VOICEMMODE1p/1c so the agmmixer helpers find
  their `PCMn` controls (copy in `slotb-audio/conf/`). The installer checks this.
- Key sets come from the kera ACDB itself (not PAL's xml): RX = VOICE_CALL_RX + device +
  DEVICEPP_RX_VOICE_DEFAULT + STREAMPP_RX_DEFAULT (0xAF000001) + VSID_DEFAULT (aliases 632
  handset, 272 speaker). TX = handset mic + DEVICEPP_TX_VOICE_FLUENCE_SMECNS 0xAD000008 +
  VOICE_CALL_TX + VSID (alias 223). Fluence Endfire (0xAD000009) and every Speaker_Mic voice TX
  graph fail on the DSP with AR_ENOMEMORY, so speakerphone also uses the handset mic.
- `ryu-call-audio` (user unit, D-Bus activated, `/usr/local/share/dbus-1/services`): replaces
  callaudiod on `org.mobian_project.CallAudio`. gnome-calls' SelectMode starts/stops ryu-voice,
  EnableSpeaker switches it live, MuteMic flips AMIC1/AMIC3 mixer switches. It also watches
  ModemManager calls (dialing/ringing-out/active/held/waiting) and enters call mode itself.
- Verified without a call: graphs open and start on both outputs, live switching, mute, and the
  PipeWire speaker plays again afterwards. Not verified: real call audio both ways (needs the
  owner to place or take a call; I place none).

### Audio: headset
No 3.5 mm jack. USB-C digital headsets use `snd_usb_audio` (module present) and appear in
PipeWire as their own card; untested while USB is used for SSH. USB-C analog (accessory mode)
headsets would need the WCD headset path (`CODEC_DMA-LPAIF_RXTX-RX-0`, amic2): not done.
