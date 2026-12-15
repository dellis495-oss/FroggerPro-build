#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Configure multi-layer network & host protection on Athena OS (Arch-based):
#   1. Snort 2.9 passive IDS on ALL interfaces (physical + dynamic VPN via snort@<iface>)
#   2. Suricata 6.0 passive IDS on ALL interfaces (suricata@<iface> + daily suricata-update.timer)
#      + NetworkManager dispatcher hook for dynamic VPN tunnels (proton0, wg*, tun*)
#   3. Fail2Ban with UFW stealth blocking (sshd + ufw-portscan)
#   4. Encrypted DNS via systemd-resolved (ProtonVPN-safe DoT + DNSSEC, no LLMNR/mDNS)
#   5. OpenSnitch outbound application firewall (opensnitchd + GUI autostart)
#   6. USBGuard with safeguards for YubiKey + FroggerPro Android ADB/Fastboot/EDL
#
# Usage:
#   frogger-build/setup-network-protection.sh                  # interactive (asks per step)
#   frogger-build/setup-network-protection.sh --yes            # run all steps without prompting
#   frogger-build/setup-network-protection.sh --ids-only --yes # only apply Snort+Suricata all-traffic IDS
#   frogger-build/setup-network-protection.sh --dry-run        # preview actions without changing anything
#
# Run as your normal user; privileged steps invoke sudo.
# Host-specific serials, CIDRs, and USB IDs are loaded from
# ${FROGGER_HOST_CONF:-$SCRIPT_DIR/host.local.conf} (or /etc/frogger-host.conf).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOST_CONF="${FROGGER_HOST_CONF:-$SCRIPT_DIR/host.local.conf}"
if [ ! -f "$HOST_CONF" ] && [ -f /etc/frogger-host.conf ]; then
    HOST_CONF="/etc/frogger-host.conf"
fi
if [ -f "$HOST_CONF" ]; then
    # shellcheck disable=SC1090
    source "$HOST_CONF"
fi

DRY=0
AUTO_YES=0
IDS_ONLY=0
for arg in "$@"; do
    case "$arg" in
        --dry-run)  DRY=1 ;;
        --yes|-y)   AUTO_YES=1 ;;
        --ids-only) IDS_ONLY=1 ;;
        -h|--help)
            sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) echo "Unknown option: $arg" >&2; exit 1 ;;
    esac
done

STAMP=$(date +%Y%m%d-%H%M%S)
PRIMARY_IFACE="${IDS_IFACE:-eno1}"
HOME_NET_CIDR="${IDS_HOME_NET:-[192.168.1.0/24,10.2.0.0/16]}"
F2B_IGNOREIP="${F2B_IGNOREIP:-127.0.0.1/8 ::1}"
TARGET_USER="${DESKTOP_USER:-${SUDO_USER:-$USER}}"
WIRED_CONN="${NM_WIRED_CONN:-Wired connection 1}"
FROGGER_SERIAL="${FROGGER_SERIAL:-}"
YUBIKEY_SERIAL="${YUBIKEY_SERIAL:-}"
USBGUARD_REQUIRED_IDS="${USBGUARD_REQUIRED_IDS:-}"

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
info() { printf '  %s\n' "$*"; }
warn() { printf '  \033[1;33mWARN:\033[0m %s\n' "$*"; }
run()  { echo "  + $*"; [ "$DRY" -eq 1 ] || "$@"; }
skip() { echo "  skipped"; }
ask() {
    if [ "$DRY" -eq 1 ]; then
        echo "  (dry run)"
        return 0
    fi
    if [ "$AUTO_YES" -eq 1 ]; then
        return 0
    fi
    local a
    read -r -p "  Apply this step? [Y/n] " a
    [[ -z "$a" || "$a" =~ ^[Yy]$ ]]
}

# Detect currently active physical + VPN interfaces (excluding loopback, dummy killswitch, bridges)
detect_active_ifaces() {
    ip -o link show | awk -F': ' '{print $2}' | cut -d@ -f1 | while read -r dev; do
        case "$dev" in
            lo|pvpnksintrf*|docker*|veth*|virbr*|br-*) continue ;;
            eno*|enp*|eth*|wl*|proton*|wg*|tun*)
                if ip -o -4 addr show dev "$dev" 2>/dev/null | grep >/dev/null 'inet '; then
                    echo "$dev"
                fi
                ;;
        esac
    done
}

if [ "$DRY" -eq 0 ]; then
    info "Authenticating sudo once up front..."
    sudo -v
fi

# -----------------------------------------------------------------------------
# 1. Snort 2.9 Passive IDS (All Traffic: physical + VPN)
# -----------------------------------------------------------------------------
say "1. Configure Snort 2.9 passive IDS (per-interface logs on physical + VPN)"
info "Fixes Arch DAQ path (/usr/lib/daq), sets HOME_NET=${HOME_NET_CIDR}, uses -k none"
info "for NIC/WireGuard compatibility, isolates logs to /var/log/snort/<iface>/,"
info "validates with 'snort -T', and starts snort@<iface> on all active interfaces."

if ask; then
    if [ "$DRY" -eq 0 ]; then
        if [ ! -f /etc/snort/snort.conf.orig ]; then
            sudo cp -a /etc/snort/snort.conf /etc/snort/snort.conf.orig
        else
            sudo cp -a /etc/snort/snort.conf "/etc/snort/snort.conf.bak-$STAMP"
        fi

        sudo touch /etc/snort/rules/white_list.rules /etc/snort/rules/black_list.rules
        if [ ! -f /etc/snort/rules/local.rules ]; then
            sudo tee /etc/snort/rules/local.rules >/dev/null <<'EOF'
# Local custom Snort rules (SIDs >= 1000000)
# Example: alert icmp any any -> $HOME_NET any (msg:"LOCAL ICMP Ping Detected"; itype:8; sid:1000001; rev:1;)
EOF
        fi

        sudo python3 - "$HOME_NET_CIDR" <<'PYEOF'
import glob, os, sys

home_net = sys.argv[1]
with open('/etc/snort/snort.conf.orig') as f:
    src = f.read()

replacements = [
    ('ipvar HOME_NET any', f'ipvar HOME_NET {home_net}'),
    ('ipvar EXTERNAL_NET any', 'ipvar EXTERNAL_NET !$HOME_NET'),
    ('var RULE_PATH ../rules', 'var RULE_PATH /etc/snort/rules'),
    ('var SO_RULE_PATH ../so_rules', 'var SO_RULE_PATH /etc/snort/so_rules'),
    ('var PREPROC_RULE_PATH ../preproc_rules', 'var PREPROC_RULE_PATH /etc/snort/preproc_rules'),
    ('var WHITE_LIST_PATH ../rules', 'var WHITE_LIST_PATH /etc/snort/rules'),
    ('var BLACK_LIST_PATH ../rules', 'var BLACK_LIST_PATH /etc/snort/rules'),
    ('# config daq: <type>', 'config daq: pcap'),
    ('# config daq_dir: <dir>', 'config daq_dir: /usr/lib/daq'),
    ('dynamicdetection directory /usr/lib/snort_dynamicrules', '# dynamicdetection directory /usr/lib/snort_dynamicrules'),
    ('preprocessor normalize_ip4', '# preprocessor normalize_ip4'),
    ('preprocessor normalize_tcp: ips ecn stream', '# preprocessor normalize_tcp: ips ecn stream'),
    ('preprocessor normalize_icmp4', '# preprocessor normalize_icmp4'),
    ('preprocessor normalize_ip6', '# preprocessor normalize_ip6'),
    ('preprocessor normalize_icmp6', '# preprocessor normalize_icmp6'),
    ('iis_unicode_map unicode.map 1252', 'iis_unicode_map /etc/snort/unicode.map 1252'),
    ('include classification.config', 'include /etc/snort/classification.config'),
    ('include reference.config', 'include /etc/snort/reference.config'),
]
for old, new in replacements:
    src = src.replace(old, new)

idx = src.index('# site specific rules')
head = src[:idx]

skip = {
    'local.rules', 'white_list.rules', 'black_list.rules',
    'emerging-deleted.rules', 'emerging-policy.rules', 'emerging-info.rules',
    'emerging-chat.rules', 'emerging-games.rules', 'emerging-inappropriate.rules',
}
rules = sorted(glob.glob('/etc/snort/rules/*.rules'))
lines = [
    '# site specific rules',
    'include $RULE_PATH/local.rules',
    '',
    '# Installed Emerging Threats & threat-intel rules (passive IDS)',
]
for r in rules:
    base = os.path.basename(r)
    if base in ('local.rules', 'white_list.rules', 'black_list.rules'):
        continue
    if base in skip:
        lines.append(f'# include $RULE_PATH/{base}')
    else:
        lines.append(f'include $RULE_PATH/{base}')
lines += ['', 'include /etc/snort/threshold.conf', '']

with open('/etc/snort/snort.conf', 'w') as f:
    f.write(head + '\n'.join(lines))
PYEOF

        sudo mkdir -p /var/log/snort /etc/systemd/system/snort@.service.d
        sudo chown -R snort:snort /var/log/snort
        sudo chmod 750 /var/log/snort

        sudo tee /etc/systemd/system/snort@.service.d/override.conf >/dev/null <<'EOF'
[Unit]
After=network-online.target
Wants=network-online.target

[Service]
ExecStartPre=
ExecStartPre=/usr/sbin/ip link show dev %I
ExecStartPre=/usr/bin/install -d -o snort -g snort -m 0750 /var/log/snort/%I
ExecStart=
ExecStart=/usr/bin/snort -A fast -b -p -k none -u snort -g snort -l /var/log/snort/%I -c /etc/snort/snort.conf -i %I
Restart=on-failure
RestartSec=5s
EOF

        sudo tee /etc/logrotate.d/snort >/dev/null <<'EOF'
/var/log/snort/*/alert /var/log/snort/*/snort.log.* /var/log/snort/alert /var/log/snort/snort.log.* {
    weekly
    rotate 4
    missingok
    notifempty
    compress
    delaycompress
    sharedscripts
    postrotate
        for u in $(systemctl list-units --type=service --state=active --no-legend 'snort@*.service' | awk '{print $1}'); do
            systemctl try-reload-or-restart "$u" >/dev/null 2>&1 || true
        done
    endscript
}
EOF

        info "Validating Snort configuration on ${PRIMARY_IFACE}..."
        SNORT_LOG=$(mktemp)
        # SC2024: the redirect writes a user-owned mktemp file; sudo is only needed for snort itself.
        # shellcheck disable=SC2024
        sudo snort -T -k none -c /etc/snort/snort.conf -i "$PRIMARY_IFACE" >"$SNORT_LOG" 2>&1 || {
            tail -n 30 "$SNORT_LOG" >&2
            rm -f "$SNORT_LOG"
            exit 1
        }
        info "Snort validation passed!"
        sudo systemctl daemon-reload
        sudo systemctl enable "snort@${PRIMARY_IFACE}.service"
        for dev in $(detect_active_ifaces); do
            info "Starting snort@${dev}.service..."
            sudo systemctl restart "snort@${dev}.service"
        done
    fi
else
    skip
fi

# -----------------------------------------------------------------------------
# 2. Suricata 6.0 Passive IDS (All Traffic: templated suricata@<iface> + NM hook)
# -----------------------------------------------------------------------------
say "2. Configure Suricata 6.0 passive IDS (physical + dynamic VPN via NM dispatcher)"
info "Sets HOME_NET=${HOME_NET_CIDR}, af-packet for ${PRIMARY_IFACE} and VPN (proton0/default"
info "with checksum-checks: no), migrates to templated suricata@<iface>.service,"
info "installs NetworkManager dispatcher for dynamic VPN/NIC monitoring, and daily updates."

if ask; then
    if [ "$DRY" -eq 0 ]; then
        if [ ! -f /etc/suricata/suricata.yaml.orig ]; then
            sudo cp -a /etc/suricata/suricata.yaml /etc/suricata/suricata.yaml.orig
        else
            sudo cp -a /etc/suricata/suricata.yaml "/etc/suricata/suricata.yaml.bak-$STAMP"
        fi

        sudo touch /etc/suricata/threshold.config
        sudo chmod 0644 /etc/suricata/threshold.config
        sudo mkdir -p /var/lib/suricata/rules /var/log/suricata

        sudo python3 - "$PRIMARY_IFACE" "$HOME_NET_CIDR" <<'PYEOF'
import re, sys

iface, home_net = sys.argv[1], sys.argv[2]
with open('/etc/suricata/suricata.yaml.orig') as f:
    text = f.read()

text = re.sub(
    r'(^\s*HOME_NET:\s*).*$',
    rf'\1"{home_net}"',
    text,
    count=1,
    flags=re.MULTILINE,
)

# Replace the default af-packet section cleanly with per-interface configs
# (physical NIC + proton0 WireGuard tunnel + fallback default for wg*/tun*/eno2)
af_block = f"""af-packet:
  - interface: {iface}
    cluster-id: 99
    cluster-type: cluster_flow
    defrag: yes
    use-mmap: yes
    tpacket-v3: yes
    checksum-checks: auto
  - interface: proton0
    cluster-id: 100
    cluster-type: cluster_flow
    defrag: yes
    use-mmap: yes
    tpacket-v3: yes
    checksum-checks: no
  - interface: default
    # Overridden per-interface in suricata@.service via --set af-packet.2.cluster-id=<hash>
    # so concurrent dynamic interfaces (e.g. wg0 + wlan0) never collide on the same AF_PACKET fanout ID.
    cluster-id: 101
    cluster-type: cluster_flow
    defrag: yes
    use-mmap: yes
    tpacket-v3: yes
    checksum-checks: no
"""

text, n = re.subn(
    r'^af-packet:\n.*?(?=^\s*# Cross platform libpcap capture support)',
    af_block + '\n',
    text,
    count=1,
    flags=re.MULTILINE | re.DOTALL,
)
if n != 1:
    raise RuntimeError("Failed to locate af-packet block in suricata.yaml")

with open('/etc/suricata/suricata.yaml', 'w') as f:
    f.write(text)
PYEOF

        info "Updating Suricata Emerging Threats Open rules (suricata-update)..."
        if ! sudo suricata-update --no-test; then
            warn "suricata-update could not reach the network; keeping existing rules."
            sudo touch /var/lib/suricata/rules/suricata.rules
        fi

        # Retire single-interface suricata.service if it was previously created
        if systemctl list-unit-files suricata.service --no-legend 2>/dev/null | grep >/dev/null suricata.service; then
            sudo systemctl disable --now suricata.service 2>/dev/null || true
            sudo rm -f /etc/systemd/system/suricata.service
        fi

        sudo tee /etc/systemd/system/suricata@.service >/dev/null <<'EOF'
[Unit]
Description=Suricata Intrusion Detection System (%I)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStartPre=/usr/sbin/ip link show dev %I
ExecStartPre=/usr/bin/mkdir -p /var/log/suricata/%I
ExecStartPre=/usr/bin/rm -f /run/suricata-%I.pid
ExecStart=/usr/bin/bash -c 'cid=$((200 + ($(printf "%s" "$1" | cksum | awk "{print \$1}") % 60000))); exec /usr/bin/suricata -c /etc/suricata/suricata.yaml --af-packet="$1" --set "af-packet.2.cluster-id=${cid}" -l "/var/log/suricata/$1" --pidfile "/run/suricata-$1.pid"' _ %I
ExecReload=/usr/bin/kill -USR2 $MAINPID
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
EOF

        sudo tee /etc/systemd/system/suricata-update.service >/dev/null <<'EOF'
[Unit]
Description=Update Suricata IDS rules
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/bin/suricata-update
ExecStartPost=/usr/bin/bash -c 'for u in $(systemctl list-units --type=service --state=active --no-legend "suricata@*.service" | awk "{print \$1}"); do systemctl reload "$u"; done'
EOF

        sudo tee /etc/systemd/system/suricata-update.timer >/dev/null <<'EOF'
[Unit]
Description=Daily Suricata IDS rule update

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF

        sudo tee /etc/logrotate.d/suricata >/dev/null <<'EOF'
/var/log/suricata/*/*.log /var/log/suricata/*/*.json /var/log/suricata/*.log /var/log/suricata/*.json {
    daily
    rotate 7
    maxsize 100M
    missingok
    notifempty
    compress
    delaycompress
    sharedscripts
    postrotate
        for pidfile in /run/suricata-*.pid /run/suricata.pid; do
            [ -f "$pidfile" ] && /usr/bin/kill -HUP "$(cat "$pidfile")" 2>/dev/null || true
        done
    endscript
}
EOF

        # NetworkManager dispatcher to automatically attach/detach Snort & Suricata on VPN/NIC changes
        sudo tee /etc/NetworkManager/dispatcher.d/90-ids-all-traffic >/dev/null <<'EOF'
#!/usr/bin/env bash
# Dynamically start/stop passive Snort + Suricata IDS on active physical & VPN interfaces.
IFACE="${1:-}"
ACTION="${2:-}"

# Skip loopback, ProtonVPN dummy kill-switch, and container/VM virtual bridges
case "$IFACE" in
    ""|lo|pvpnksintrf*|docker*|veth*|virbr*|br-*)
        exit 0
        ;;
    eno*|enp*|eth*|wl*|proton*|wg*|tun*)
        ;;
    *)
        exit 0
        ;;
esac

case "$ACTION" in
    up|vpn-up)
        systemctl start --no-block "suricata@${IFACE}.service" "snort@${IFACE}.service" 2>/dev/null || true
        ;;
    down|vpn-down)
        systemctl stop --no-block "suricata@${IFACE}.service" "snort@${IFACE}.service" 2>/dev/null || true
        ;;
esac
EOF
        sudo chown root:root /etc/NetworkManager/dispatcher.d/90-ids-all-traffic
        sudo chmod 0755 /etc/NetworkManager/dispatcher.d/90-ids-all-traffic

        info "Validating Suricata configuration..."
        SURICATA_LOG=$(mktemp)
        # shellcheck disable=SC2024
        sudo suricata -T -c /etc/suricata/suricata.yaml >"$SURICATA_LOG" 2>&1 || {
            tail -n 30 "$SURICATA_LOG" >&2
            rm -f "$SURICATA_LOG"
            exit 1
        }
        info "Suricata validation passed!"
        sudo systemctl daemon-reload
        sudo systemctl enable "suricata@${PRIMARY_IFACE}.service" suricata-update.timer
        sudo systemctl start suricata-update.timer
        for dev in $(detect_active_ifaces); do
            info "Starting suricata@${dev}.service..."
            sudo systemctl restart "suricata@${dev}.service"
        done
    fi
else
    skip
fi

if [ "$IDS_ONLY" -eq 0 ]; then
# -----------------------------------------------------------------------------
# 3. Fail2Ban (UFW stealth ban + port-scan jail)
# -----------------------------------------------------------------------------
say "3. Configure Fail2Ban with UFW stealth blocking"
info "Configures systemd backend, UFW deny + socket kill, ignores LAN/VPN subnets,"
info "and enables sshd + ufw-portscan jails. (IDS remains strictly passive.)"

if ask; then
    if [ "$DRY" -eq 0 ]; then
        sudo tee /etc/fail2ban/filter.d/ufw-portscan.conf >/dev/null <<'EOF'
[Definition]
failregex = ^.*\[UFW BLOCK\].*SRC=<HOST>.*$
ignoreregex =
EOF

        sudo tee /etc/fail2ban/jail.local >/dev/null <<EOF
[DEFAULT]
backend = systemd
banaction = ufw[blocktype=deny, kill-mode=ss]
banaction_allports = ufw[blocktype=deny, kill-mode=ss]
ignoreip = ${F2B_IGNOREIP}
bantime = 1h
bantime.increment = true
bantime.maxtime = 1w
findtime = 10m
maxretry = 5

[sshd]
enabled = true
maxretry = 3
bantime = 24h

[ufw-portscan]
enabled = true
filter = ufw-portscan
journalmatch = _TRANSPORT=kernel
maxretry = 10
findtime = 5m
bantime = 2h
EOF

        info "Validating Fail2Ban configuration..."
        sudo fail2ban-client -t
        sudo systemctl enable --now fail2ban.service
    fi
else
    skip
fi

# -----------------------------------------------------------------------------
# 4. Encrypted DNS (systemd-resolved, ProtonVPN-safe)
# -----------------------------------------------------------------------------
say "4. Configure encrypted DNS via systemd-resolved (ProtonVPN-safe)"
info "Enables DNSOverTLS=opportunistic + DNSSEC=allow-downgrade, disables LLMNR & mDNS,"
info "sets Quad9 DoT on '${WIRED_CONN}' for off-VPN use, and avoids global DNS= so"
info "ProtonVPN's in-tunnel DNS (10.2.0.1) keeps working with zero DNS leaks."

if ask; then
    if [ "$DRY" -eq 0 ]; then
        sudo mkdir -p /etc/systemd/resolved.conf.d /etc/NetworkManager/conf.d

        sudo tee /etc/systemd/resolved.conf.d/10-hardening.conf >/dev/null <<'EOF'
[Resolve]
# Do NOT set global DNS= here so ProtonVPN's per-link tunnel DNS (10.2.0.1)
# remains exclusive when VPN is connected (no parallel DNS leaks).
FallbackDNS=9.9.9.9#dns.quad9.net 149.112.112.112#dns.quad9.net 2620:fe::fe#dns.quad9.net 1.1.1.1#one.one.one.one
DNSOverTLS=opportunistic
DNSSEC=allow-downgrade
LLMNR=no
MulticastDNS=no
Cache=yes
EOF

        sudo tee /etc/NetworkManager/conf.d/10-dns-resolved.conf >/dev/null <<'EOF'
[main]
dns=systemd-resolved
EOF

        if nmcli -t -f NAME con show | grep >/dev/null -Fx "$WIRED_CONN"; then
            sudo nmcli con modify "$WIRED_CONN" \
                ipv4.ignore-auto-dns yes \
                ipv4.dns "9.9.9.9 149.112.112.112" \
                ipv6.ignore-auto-dns yes \
                ipv6.dns "2620:fe::fe 2620:fe::9" \
                connection.dns-over-tls 1
        else
            warn "NetworkManager connection '${WIRED_CONN}' not found; skipping per-connection Quad9 DNS."
        fi

        sudo systemctl enable --now systemd-resolved.service
        if [ -f /etc/resolv.conf ] && [ ! -L /etc/resolv.conf ]; then
            sudo cp -a /etc/resolv.conf "/etc/resolv.conf.bak-$STAMP"
        fi
        sudo ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
        sudo systemctl reload NetworkManager.service || sudo systemctl restart NetworkManager.service
        sleep 2
        info "Verifying DNS resolution..."
        resolvectl status | head -n 25
        getent hosts archlinux.org | head -n 2 || warn "DNS lookup check failed — check ProtonVPN/NetworkManager status."
    fi
else
    skip
fi

# -----------------------------------------------------------------------------
# 5. OpenSnitch Outbound Application Firewall
# -----------------------------------------------------------------------------
say "5. Install and enable OpenSnitch outbound application firewall"
info "Installs opensnitch + python-pyasn, enables opensnitchd.service, and ensures"
info "opensnitch-ui autostarts in KDE Plasma."

if ask; then
    if [ "$DRY" -eq 0 ]; then
        sudo pacman -S --needed --noconfirm opensnitch python-pyasn
        sudo systemctl enable --now opensnitchd.service

        if [ ! -f /etc/xdg/autostart/opensnitch_ui.desktop ]; then
            mkdir -p "$HOME/.config/autostart"
            cat > "$HOME/.config/autostart/opensnitch_ui.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=OpenSnitch UI
Comment=Application firewall GUI
Exec=opensnitch-ui --background
Icon=opensnitch-ui
Terminal=false
Categories=System;Security;
X-GNOME-Autostart-enabled=true
EOF
        fi
        info "Start the GUI immediately in your desktop session with: opensnitch-ui --background &"
    fi
else
    skip
fi

# -----------------------------------------------------------------------------
# 6. USBGuard (preserving current peripherals, YubiKey, and FroggerPro Android)
# -----------------------------------------------------------------------------
say "6. Configure USBGuard (preserving Keyboard, Mouse, YubiKey, and FroggerPro)"
info "Generates policy from all currently attached USB devices, appends explicit"
info "allow rules for FroggerPro (FROGGER_SERIAL + Android ADB/Fastboot/Nothing/"
info "Qualcomm EDL) and YubiKey (YUBIKEY_SERIAL), grants '${TARGET_USER}' IPC access."

if ask; then
    if [ "$DRY" -eq 0 ]; then
        if [ -z "$FROGGER_SERIAL" ] || [ "$FROGGER_SERIAL" = "REPLACE_WITH_PHONE_SERIAL" ]; then
            echo "ERROR: FROGGER_SERIAL is unset. Configure it in $SCRIPT_DIR/host.local.conf (see host.local.conf.example) or /etc/frogger-host.conf before enabling USBGuard." >&2
            exit 1
        fi
        if [ -f /etc/usbguard/rules.conf ]; then
            sudo cp -a /etc/usbguard/rules.conf "/etc/usbguard/rules.conf.bak-$STAMP"
        fi
        if [ -f /etc/usbguard/usbguard-daemon.conf ]; then
            sudo cp -a /etc/usbguard/usbguard-daemon.conf "/etc/usbguard/usbguard-daemon.conf.bak-$STAMP"
        fi

        TMP_RULES=$(mktemp)
        sudo usbguard generate-policy | tee "$TMP_RULES" >/dev/null
        cat >> "$TMP_RULES" <<EOF

# --- Persistent safeguards (FroggerPro Android development + YubiKey) ---
# Allow FroggerPro across ADB, Fastboot, Recovery, Sideload, and MTP modes
allow serial "${FROGGER_SERIAL}"
# Allow Google/Android ADB (ff:42:01) and Fastboot (ff:42:03) interfaces only (never HID)
allow id 18d1:* with-interface one-of { ff:42:01 ff:42:03 }
# Allow Nothing vendor ADB/Fastboot/MTP interfaces (never HID)
allow id 2970:* with-interface one-of { ff:42:01 ff:42:03 06:01:01 }
# Allow Qualcomm EDL 9008 flashing mode
allow id 05c6:9008
EOF
        if [ -n "$YUBIKEY_SERIAL" ] && [ "$YUBIKEY_SERIAL" != "REPLACE_WITH_YUBIKEY_SERIAL" ]; then
            cat >> "$TMP_RULES" <<EOF
# Allow configured YubiKey 4/5 across OTP/FIDO/CCID modes
allow id 1050:* serial "${YUBIKEY_SERIAL}"
EOF
        else
            warn "YUBIKEY_SERIAL not set in host.local.conf; skipping explicit YubiKey allow rule."
        fi

        if [ -n "$USBGUARD_REQUIRED_IDS" ]; then
            for req_id in $USBGUARD_REQUIRED_IDS; do
                if ! grep -Fq "$req_id" "$TMP_RULES"; then
                    warn "Expected USB device ID '$req_id' (from USBGUARD_REQUIRED_IDS) not found in generated USBGuard policy; check $TMP_RULES before enabling!"
                    exit 1
                fi
            done
        elif ! grep -q 'with-interface.*03:' "$TMP_RULES"; then
            warn "No HID keyboard/mouse device found in generated USBGuard policy (set USBGUARD_REQUIRED_IDS in host.local.conf); check $TMP_RULES before enabling!"
            exit 1
        fi

        sudo install -m 0600 -o root -g root "$TMP_RULES" /etc/usbguard/rules.conf
        rm -f "$TMP_RULES"

        sudo sed -i -E "s|^IPCAllowedUsers=.*|IPCAllowedUsers=root ${TARGET_USER}|" /etc/usbguard/usbguard-daemon.conf
        sudo sed -i -E "s|^IPCAllowedGroups=.*|IPCAllowedGroups=wheel|" /etc/usbguard/usbguard-daemon.conf

        sudo systemctl enable --now usbguard.service usbguard-dbus.service
    fi
else
    skip
fi
fi # end !IDS_ONLY

# -----------------------------------------------------------------------------
# Final Summary
# -----------------------------------------------------------------------------
say "Verification Summary"
if [ "$DRY" -eq 1 ]; then
    info "Dry run complete — nothing was modified."
else
    for svc in ufw suricata-update.timer fail2ban systemd-resolved opensnitchd usbguard apparmor; do
        printf '  %-24s %s\n' "$svc" "$(systemctl is-active "$svc" 2>/dev/null || true)"
    done
    for u in $(systemctl list-units --type=service --all --no-legend 'snort@*.service' 'suricata@*.service' | awk '{print $1}'); do
        printf '  %-24s %s\n' "$u" "$(systemctl is-active "$u" 2>/dev/null || true)"
    done
    echo
    info "Run 'frogger-build/net-sec-status.sh' anytime to view alerts, bans, DNS, and USB devices."
fi
