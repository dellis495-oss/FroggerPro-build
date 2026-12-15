# Ryū KaeruOS — Security OS Architecture Blueprint

> Target: Nothing Phone (4a) Pro (`FroggerPro`, `sm7750`, custom `msm-6.6.143` kernel)  
> Base: LineageOS 24.0 (Android 17) + KernelSU-Next + Dual Chroots (Kali + BlackArch) + Hardened `FroggerTermuxX11` + AERA Recovery

---

## 1. Design Philosophy: Security OS vs. "ROM + Pentest App"

A real security OS enforces posture at **every layer of the stack** (kernel, firewall, radios, storage compartments, Android framework, and recovery), not only inside a single app UI.

Ryū KaeruOS combines four proven models into one cohesive mobile architecture:
1. **System-Wide Security Postures** — One atomic control plane (`kaeru-mode`) flips kernel sysctls, firewall guards, radios, storage isolation, and SELinux together.
2. **Tails / Whonix-Style Amnesia & Anonymity (`Dark / Ghost`)** — RAM-only `tmpfs` workspaces, `overlayfs` amnesic chroots (zero writes to persistent ext4 images, no `/mnt/sdcard` bind), fail-closed Tor/VPN `iptables`/`ip6tables` kill-switch (zero IPv6 leaks), and one-tap **Burn / Panic**.
3. **GrapheneOS-Style Daily / Travel Hardening (`Hardened`)** — Enforcing SELinux, zero ADB surface, strict encrypted DNS, inbound firewall, USB-C data lockdown while locked, and idle reboot to BFU.
4. **Athena OS / Qubes-Style Role & Compartment Separation (`Ops`, `Lab`, `RF`)** — Dedicated operating modes and curated role workflows tailored to the exact mission (Red, Blue, Dark, OSINT, Mobile, Wireless/RF, Hardware/USB, Cloud/API, Forensic, Malware, Network, Web, Bug Bounty, Cracker).

---

## 2. Layered System Architecture

```mermaid
flowchart TB
    subgraph UX["1. Control Surfaces (User-Facing)"]
        QS["Quick Settings Tiles\n(Dark, Hardened, Blue, OSINT, Mobile, Wireless, Shell)"]
        APP["RyuHeart Console\n(OS Posture Bar + 14 Roles + Burn Panic)"]
        SET["Ryū KaeruOS Settings\n(Future: SystemUI & Framework toggles)"]
        GLYPH["Nothing Glyph Hardware Cues\n(Active Guard / Tor / Permissive Warning)"]
    end

    subgraph CTRL["2. Security Control Plane (/system_ext/bin/kaeru-mode)"]
        KM["kaeru-mode Engine\n(nsenter -t 1 -m · u:r:ksu:s0)"]
        INIT["init.kaeru-security.rc\n(Boot Hardening + Amnesic Cleanup)"]
        STATE["/data/local/kaeru/\nmode · guard · dark-tmp · dark-overlay"]
    end

    subgraph NET["3. Network & Radio Enforcement"]
        FW["iptables / ip6tables Chains\nKAERU_HARDENED_IN\nKAERU_DARK_OUT (Tor/VPN Fail-Closed)\nKAERU_AIRGAP_IN/OUT"]
        RAD["Radio & Interface Controls\nADB · BT · NFC · Location · Airplane\nPrivate DNS · Proxy · MAC Rand · Monitor"]
        TOR["Chroot Tor Daemon\nRAM /tmp/tor-data · SOCKS 9050\nControlPort 9051 (NEWNYM)"]
    end

    subgraph STOR["4. Compartmentalized Storage & Execution"]
        PERS["Persistent Chroots\n/data/local/chroots/{kali,blackarch}.img"]
        OVL["Amnesic RAM Overlay Chroot\noverlayfs(lower=chroot, upper=tmpfs)\nNo /mnt/sdcard · HISTFILE=/dev/null"]
        NS["Per-Command Airgap\nunshare -n (empty netns)"]
        X11["Hardened FroggerTermuxX11\nSignature-locked Binder · Chroot /tmp socket"]
    end

    subgraph KERN["5. Kernel, Hardware & Recovery Foundation"]
        K["msm-6.6.143 Source Kernel\nOVERLAY_FS · NF_TABLES/IPTABLES · DM_CRYPT\nUSB ConfigFS (HID/RNDIS/ECM/MassStorage)\nExternal USB Wi-Fi Drivers"]
        SEL["SELinux Enforcing +\nselinux-switch (password-gated)"]
        AERA["AERA Recovery Plugins\nkaeru-chroots · kaeru-hwcheck · kaeru-rescue"]
    end

    UX --> KM
    INIT --> KM
    KM --> STATE
    KM --> FW
    KM --> RAD
    KM --> TOR
    KM --> OVL
    PERS --> OVL
    APP --> NS
    APP --> X11
    FW --> K
    OVL --> K
    KM --> SEL
    AERA --> PERS
```

---

## 3. The Five System-Wide OS Postures (`kaeru-mode`)

| Mode | Trigger / Objective | SELinux & Kernel | Network & Firewall | Radios & USB | Storage & Trace Policy |
|---|---|---|---|---|---|
| **`ops`** | Normal authorized testing & daily dev | Enforcing (user-controlled) + baseline sysctls | Guards cleared | User-controlled | Persistent Kali/BlackArch images + normal Recent history |
| **`hardened`** | Travel, border, public Wi-Fi, daily carry | Forced **Enforcing** + hardened sysctls | `KAERU_HARDENED_IN` (drops unsolicited inbound v4/v6), keeps the configured Private DNS policy, HTTP proxy cleared, ARP flushed | ADB (USB/Wi-Fi/TCP) off, Wi-Fi/BLE background scanning off | Dark overlays wiped; optional `--unmount-chroots` |
| **`dark`** | Deep web analysis & anonymity | Forced **Enforcing** + hardened sysctls | **`KAERU_DARK_OUT` kill-switch** (allows IPv4 loopback, VPN `tun+`/`wg+`, DHCP and Tor UIDs. The carrier compatibility switch also allows IPv6 link upkeep and IMS traffic); RAM-only Tor daemon with `NEWNYM` circuit rotation | ADB, Bluetooth, NFC, Location, Wi-Fi/BLE scanning off; proxy cleared; ARP flushed | 512 MiB RAM `tmpfs` (`/data/local/kaeru/dark-tmp`); optional RAM `overlayfs` chroot with **no `/mnt/sdcard`**; app suppresses `Store.recent` + `HISTFILE=/dev/null` |
| **`lab`** | Malware triage, forensics, APK reversing | Enforcing + baseline sysctls | Optional **`KAERU_AIRGAP_IN/OUT`** (drops all non-loopback v4/v6) + per-command `unshare -n` | User-controlled (ADB/proxy toggles in Mobile role) | Dedicated `/storage/emulated/0/Download/kaeru-lab` workspace |
| **`rf`** | Passive wireless, BLE, & SDR recon | Enforcing + baseline sysctls | Guards cleared | Phone radios silent (Airplane + BT/NFC/Location off); USB OTG powered for external Wi-Fi (`wlan1`) / SDR | Normal chroots; external adapter monitor & MAC-randomization helpers |

### Amnesic & Panic Guarantees (`kaeru-mode burn` & `boot-init`)
* **Manual Panic (`burn`):** Stops Tor + Termux:X11 servers, terminates processes inside dark overlays, unmounts and wipes `dark-tmp` and `dark-overlay` `tmpfs` mounts, clears Android clipboard + `RyuHeart` recent history + sensitive target variables, enforces SELinux, transitions into `hardened --unmount-chroots`, and locks the screen.
* **Crash / Battery-Pull Recovery (`boot-init`):** `init.kaeru-security.rc` runs on every boot, guarantees any leftover dark state is wiped, reapplies baseline kernel sysctls (`kptr_restrict=2`, `dmesg_restrict=1`, `unprivileged_bpf_disabled=1`, `kexec_load_disabled=1`, `dev.tty.legacy_tiocsti=0`, `vm.unprivileged_userfaultfd=0`, `rp_filter=1`, `accept_redirects=0`; any that fail are listed as `sysctl_failed=` in `kaeru-mode status`; `yama.ptrace_scope` is not available because YAMA is not built on GKI 6.6), and transitions a prior `dark` posture cleanly into `hardened`.
* **SELinux guard (`kaeru_selinux_guard`):** keeps the "enforcing, permissive only behind the password" decision true at runtime. `selinux-switch permissive` records the boot_id in `/data/adb/selinux-switch/permissive-boot`; any other switch to Permissive (e.g. NetHunter's CompatCheckService `setenforce 0`) is reverted within 5 s, logged to `/data/local/kaeru/selinux-guard.log`, and reported once per boot (notification + Glyph `warn` cue).
* **SetupWizard posture (`setup-apply`):** applied once per `/data` (root-only marker `/data/local/kaeru/setup-applied`); later `sys.kaeru.setup_apply` triggers are ignored, so a system-UID app cannot re-apply a weaker posture.

---

## 4. Implementation Status (All Core Layers In Tree)

| Layer | Components Built | Location |
|---|---|---|
| **Kernel Hardening** | Preserves GKI 6.6 `sm7750` LSM/DMA compatibility (`OVERLAY_FS`, `DM_CRYPT`, `NF_TABLES`, USB ConfigFS); runtime sysctl hardening (`kptr_restrict`, `dmesg_restrict`, `unprivileged_bpf_disabled`, `rp_filter`, `accept_redirects`) applied by `kaeru-mode boot-init` | `device/nothing/FroggerPro-kernel/.../FroggerPro.config` |
| **System Security Suite** | `kaeru-mode`, `kaeru-vault` (LUKS2), `kaeru-bfu` (BFU auto-reboot + lock-screen USB lockdown), `kaeru-compartment` (Qubes-style Android users), `kaeru-glyph` (13×13 LED cues), `init.kaeru-security.rc` | `device/nothing/FroggerPro/security-modes/` |
| **Native Settings & Quick Settings** | **Ryū KaeruOS Security Center** dynamically injected into **Settings → Security** & **Settings → Privacy** (`IA_SETTINGS`); default QS tiles include Mic/Camera kill switches, VPN, Hardened, Dark, Blue | `apps/RyuHeart/src/.../SecuritySettingsActivity.kt`, `overlay/FroggerSystemUIOverlay/`, `overlay/FroggerFrameworkOverlay/` |
| **AERA Recovery Security** | **`kaeru-security.aerap`** Host API 2 native plugin: offline SHA-256 verification of `boot`/`init_boot`/`vendor_boot`/`dtbo`/`vbmeta`, vault list, forced Hardened boot, Dark scrub | `frogger-build/aera-plugins/kaeru-security/main.cpp` |
| **Privacy App Pipeline & Release Hygiene** | Verified upstream fetcher for Orbot, Cromite, Tor Browser & ProtonVPN (`prebuilts/privacy/`), `KAERU_RELEASE_HARDEN=true` ADB-key gate, `flash-lineage.sh` security preflight, OTA JSON generator | `frogger-build/fetch-privacy-apps.sh`, `frogger-build/generate-ota-feed.sh`, `device.mk` |
