# Chroot security audit — 2026-12-12

Read-only audit of the RyuKaeruOS Linux chroots on the FroggerPro (BlackArch and Kali mounted;
Alpine and Parrot images present but not mounted), plus the `chroots/ba-*.sh` scripts and
RyuHeart's chroot code. Nothing was changed on the phone during this audit.

## Bottom line

A chroot here is a directory, not a boundary. Every chroot process runs as Android root, with
every capability, in KernelSU's unconfined SELinux domain, in the phone's own mount, network
and PID namespaces, with the phone's real `/dev` and a writable `/sys`. Any code that gets root
inside a chroot — a malicious or compromised package among the ~2,700 installed, a tool exploited
by a target you are testing, a bad AUR/source build — has full control of the phone: app data,
keys, partitions, kernel.

## Findings

| # | Finding | Evidence | Severity |
|---|---|---|---|
| 1 | Chroot root = phone root. No capability drop, no SELinux transition. | dbus/polkitd in chroot: `u:r:ksu:s0`, `CapEff 000001ffffffffff`; same `mnt`/`net`/`pid` namespace as init | Critical |
| 2 | Trivial escape paths, even without root exploits: `/proc/1/root` (host root filesystem via procfs), `mount`, `insmod`, `mknod`. | `/proc` is a full procfs; all caps kept | Critical |
| 3 | Phone's real `/dev` bind-mounted. Includes `/dev/block/by-name/*` (abl, boot, vbmeta, modem…, 234 block devices), kernel log, binder. A chroot process can overwrite boot partitions. | `ba-mount.sh`: `mount_once /dev -o bind /dev`; `ls dev/block` → 234 | Critical |
| 4 | `/sys` bind-mounted read-write (kernel tunables, device control, module params). | `mount_once /sys -o bind /sys`; mount is `rw` | High |
| 5 | All of shared storage (photos, documents, downloads, other apps' exported files) bound read-write at `/mnt/sdcard` in every chroot by default. | `BA_SDCARD=1`; fuse mount `rw` in both chroots | High |
| 6 | Locally built packages install unsigned as phone root (`LocalFileSigLevel = Optional`): RyuHeart's makepkg builds (shelly-aur), blackman from-source installs. Source comes from git/AUR at build time. | `pacman.conf` | High |
| 7 | pacman databases unsigned (`DatabaseOptional`) and Arch Linux ARM fetched over plain `http://`. Packages are still signature-checked (`SigLevel Required`), but a network attacker can freeze updates or serve stale package lists (keeping known-vulnerable versions installed). Kali apt is fine (`Signed-By` keyring; InRelease verified). | `pacman.conf`, `mirrorlist` | Medium |
| 8 | Tor SOCKS port 9050 on the shared loopback: any Android app can route through the user's Tor. Control port 9051 is cookie-authenticated (good). | `PROTOCOLINFO` → `COOKIE,SAFECOOKIE`; listener `127.0.0.1:9050` | Low–Medium |
| 9 | Root daemons left running after the desktop stops (system dbus-daemon, polkitd, upowerd) in BlackArch and Kali; Kill All does not stop them. | process list | Low |
| 10 | Root grants: 7 apps allowed (RyuHeart, Termux, Kaeru Files/Glyph/OSINT/PrivacyAudit/Dolphy). Each can enter every chroot. `app.buddy.assistant` (Buddy 2.7.1 from F-Droid, which runs Claude Code) is in the list but **denied** (`allow: 0`, modules unmounted): it runs Claude Code in its own proot Alpine as an ordinary app uid, with no root and no access to the chroots. Its optional "Phone commands" feature uses wireless-debugging adb (shell uid), currently off. KernelSU's `.allowlist` is world-readable, which leaks which apps have root. | KernelSU dmesg `load_allow_uid`; `/data/adb/ksu/.allowlist` (`-rw-r--r--`) | Review |

Not a problem (checked):
- No chroot service listens on a network interface. Only Tor, on localhost.
- The X display is a file socket under the root-only chroot directory. There is no abstract `@/tmp/.X11-unix` socket.
- Kali apt sources are signed. BlackArch, core, extra, alarm and aur packages need valid signatures.
- Both chroots have a root password set. This corrects RyuHeart's screensaver comment, which says root has no password.

## Implemented 2026-12-12 (steps 1–4; in source, needs a ROM build)

| Change | Where |
|---|---|
| `kaeru-chroot-exec` (C, `/system_ext/bin`): chroot, close inherited fds, optional UTS (`-u`) and loopback-only network namespace (`-n`), drop DAC_READ_SEARCH, LINUX_IMMUTABLE, IPC_OWNER, SYS_MODULE, SYS_RAWIO, SYS_CHROOT, SYS_PTRACE, SYS_PACCT, SYS_ADMIN, SYS_BOOT, SYS_TIME, MKNOD, AUDIT_CONTROL, MAC_*, SYSLOG, AUDIT_READ, PERFMON, BPF, CHECKPOINT_RESTORE from bounding+inheritable+ambient. `-P` = explicit full root. | `chroots/kaeru_chroot_exec.c`, `chroots/Android.bp` |
| Every entry goes through it: `ba_exec_in`/`ba_run_in` (ba-common), ba-enter (`BA_NETNS=1`, `BA_PRIVILEGED=1`), RyuHeart status/stop calls, Dark RAM overlay, Tor NEWNYM, exif-scrub. Falls back to plain chroot with a warning only on a ROM without the helper. | `chroots/ba-*.sh`, `Gui.kt`, `Chroots.kt`, `kaeru-mode.sh`, `kaeru-exif-scrub.sh` |
| Minimal `/dev` (tmpfs: null zero full random urandom tty ptmx net/tun, phone's pts). USB passthrough (`BA_DEV_HW=1`, default): `/dev/bus/usb`, ttyUSB/ttyACM, USB video only. No block devices, camera nodes, rfkill, binder, kmsg. Old full-/dev binds are replaced once the chroot has no processes. | `ba_mount_dev` |
| `/sys`, `/proc/sys`, `/proc/sysrq-trigger` read-only (applied live); `/proc/sys/net` writable for ip_forward. | `ba_mount_pseudo` |
| Storage: `download` by default (only `/mnt/sdcard/Download`), `full` / `none` per chroot via `/data/local/chroots/<chroot>.storage`. Applied live. exif-scrub binds just its target. | `ba-mount.sh`, `kaeru-exif-scrub.sh` |
| Airgapped role tools use `-n` from outside (root inside can no longer `unshare`); PRoot keeps in-proot `unshare`. | `AppModel.run(airgap)`, `Roles.kt` |
| kaeru-vault uses only the ROM's cryptsetup (chroot fallback removed: it ran a replaceable binary as full root with the passphrase). | `kaeru-vault.sh` |

Verified on the phone with a cross-compiled helper and the Alpine image: CapEff `00000018b5807dfb`;
`/proc/1/root`, `/proc/1/environ`, mknod, mount, nested chroot, `core_pattern` and `uevent_helper`
writes all denied; pacman (2,750 pkgs), ping, chown, `/dev/ptmx`, Download access work; `-n` has only
`lo` and no route out; the phone's own `/proc` and `/sys` untouched.

Still open: NET_ADMIN is kept (tools need it), so root in a chroot can change the phone's firewall
and routes; chroots share the phone's PID namespace (can signal/kill host processes); the
NetHunter app enters Kali with its own scripts, outside this helper. Steps 5–7 below remain.

## Hardening plan (ranked by risk removed per effort)

1. **Drop capabilities at chroot entry** (fixes 1, 2 and most of 3/4). A small static helper
   shipped in the ROM (`/system_ext/bin/kaeru-chroot-exec`, a `cc_binary` in the device tree)
   replaces `chroot` in `ba-enter.sh` and RyuHeart. It runs unshare(UTS), chroot, chdir, then removes
   from the bounding set: `SYS_MODULE, SYS_RAWIO, SYS_BOOT, MKNOD, SYS_ADMIN, SYS_PTRACE,
   MAC_ADMIN, MAC_OVERRIDE, SYS_TIME, SYSLOG, LINUX_IMMUTABLE, AUDIT_CONTROL, BPF, PERFMON`,
   then exec. Kept: `NET_ADMIN, NET_RAW, NET_BIND_SERVICE` (pentest tools), `CHOWN, DAC_*, FOWNER,
   SETUID/SETGID, KILL` (package managers). Without `SYS_PTRACE`, `/proc/1/root` is denied
   (ptrace_may_access fails against full-capability host processes). Without `SYS_ADMIN`/`MKNOD`,
   no remounts and no new device nodes. Must live in the ROM, not the chroot: a compromised chroot
   could replace its own `setpriv`.
   Cost: tools that mount inside the chroot (e.g. mounting images for forensics) need an explicit
   "privileged session" from RyuHeart.
2. **Minimal `/dev`** (fixes 3). Use a tmpfs holding only `null zero full random urandom tty ptmx`,
   plus `pts`, `shm`, `net/tun` and `fuse`. Hardware passthrough (`/dev/bus/usb` for SDR and Wi-Fi
   adapters, `ttyUSB*`, `ttyACM*`, `video*`) is an explicit per-chroot toggle. Raw block devices are
   never passed through.
3. **`/sys` read-only** (fixes 4). Bind, then `remount,ro,bind`. Wi-Fi monitor mode and similar
   use netlink, not sysfs writes.
4. **Scoped storage** (fixes 5). Default to binding `/sdcard/Chroots/<name>` (created on first mount)
   instead of all of shared storage. Full-storage access becomes an opt-in toggle per chroot.
5. **Package trust** (fixes 6, 7). Set `LocalFileSigLevel = Required` except for RyuHeart's own
   builds, which run in a throwaway build user and are installed with an explicit
   `--config` that allows local files. Switch the Arch Linux ARM mirror to HTTPS where the mirror
   supports it, or pin a known HTTPS mirror. Show the source of any AUR or source build before running it.
6. **SELinux domain for chroots** (defence in depth after 1–5). Add a `frogger_chroot` domain to the
   ROM's sepolicy, with KernelSU's root domain transitioning into it via the helper's exec. It gets
   file access only to chroot-labelled files, network, and the minimal device set. It gets no
   `/data/data`, no `block_device`, no `kmsg` and no module loading. This is the largest piece of
   work, and it is what makes a kernel bug inside the chroot hard to use.
7. **Housekeeping** (fixes 8–10).
   - Kill All also stops the chroot's system dbus, polkitd and upowerd.
   - Restrict Tor's 9050 to root and RyuHeart's uid with an `owner` match in the Kaeru firewall.
   - Review the root allowlist, especially `app.buddy.assistant` and Termux.
   - `chmod 600` KernelSU's allowlist.
