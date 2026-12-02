#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Quick read-only dashboard for all network & host security layers (physical + VPN).
set -euo pipefail

hdr() { printf '\n\033[1;36m=== %s ===\033[0m\n' "$*"; }

hdr "Core Security Services"
for svc in ufw apparmor suricata-update.timer fail2ban systemd-resolved opensnitchd usbguard netsec-alertd proton.VPN NetworkManager-dispatcher; do
    state=$(systemctl is-active "$svc" 2>/dev/null || echo "inactive")
    en=$(systemctl is-enabled "$svc" 2>/dev/null || echo "disabled")
    printf '  %-28s active=%-10s enabled=%s\n' "$svc" "$state" "$en"
done

hdr "Active IDS Instances (All Interfaces)"
systemctl list-units --type=service --all --no-legend 'snort@*.service' 'suricata@*.service' | \
    awk '{printf "  %-28s load=%-8s active=%-10s sub=%s\n", $1, $2, $3, $4}' || true

hdr "UFW Status"
sudo ufw status verbose 2>/dev/null || echo "  (run with sudo for UFW details)"

hdr "Snort Alerts (last 10 per interface)"
found_snort=0
for f in /var/log/snort/*/alert /var/log/snort/alert; do
    if sudo test -s "$f" 2>/dev/null; then
        echo "  --- $f ---"
        sudo tail -n 10 "$f" | sed 's/^/  /'
        found_snort=1
    fi
done
[ "$found_snort" -eq 1 ] || echo "  (no Snort alerts logged yet)"

hdr "Suricata Alerts (last 10 per interface)"
found_suri=0
for f in /var/log/suricata/*/fast.log /var/log/suricata/fast.log; do
    if sudo test -s "$f" 2>/dev/null; then
        echo "  --- $f ---"
        sudo tail -n 10 "$f" | sed 's/^/  /'
        found_suri=1
    fi
done
[ "$found_suri" -eq 1 ] || echo "  (no Suricata alerts logged yet)"

hdr "Fail2Ban Jails"
if systemctl is-active --quiet fail2ban; then
    sudo fail2ban-client status
    for j in sshd ufw-portscan; do
        sudo fail2ban-client status "$j" 2>/dev/null | sed 's/^/  /' || true
    done
else
    echo "  fail2ban inactive"
fi

hdr "Encrypted DNS (systemd-resolved)"
if systemctl is-active --quiet systemd-resolved; then
    resolvectl status | sed -n '1,35p'
else
    echo "  systemd-resolved inactive (/etc/resolv.conf):"
    cat /etc/resolv.conf
fi

hdr "USBGuard Devices"
if systemctl is-active --quiet usbguard; then
    usbguard list-devices 2>/dev/null || sudo usbguard list-devices
else
    echo "  usbguard inactive"
fi
