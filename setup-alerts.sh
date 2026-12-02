#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Install and enable unified real-time security alerting (netsec-alertd.service):
#   - Watches Suricata (/var/log/suricata/*/eve.json), Snort (/var/log/snort/*/alert),
#     Fail2Ban (Ban/Unban), and USBGuard (blocked USB devices)
#   - Sends rate-limited, deduplicated KDE Plasma desktop notifications
#   - Writes unified logs (/var/log/netsec-alerts.log & .jsonl, readable by wheel group)
#   - Supports optional push webhooks (ntfy.sh, Discord, Slack, JSON) in /etc/netsec-alertd.conf
#
# Usage:
#   frogger-build/setup-alerts.sh            # install, enable, and send a live test alert
#   frogger-build/setup-alerts.sh --dry-run  # preview without modifying anything
set -euo pipefail

DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DAEMON_SRC="${SCRIPT_DIR}/netsec-alertd.py"
TARGET_USER="${SUDO_USER:-$USER}"

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
info() { printf '  %s\n' "$*"; }

[ -f "$DAEMON_SRC" ] || { echo "Missing ${DAEMON_SRC}" >&2; exit 1; }

say "Installing netsec-alertd real-time alerting daemon"
info "Daemon:  /usr/local/bin/netsec-alertd"
info "Config:  /etc/netsec-alertd.conf (desktop user: ${TARGET_USER})"
info "Logs:    /var/log/netsec-alerts.log and /var/log/netsec-alerts.jsonl (group wheel)"
info "Service: netsec-alertd.service"

if [ "$DRY" -eq 1 ]; then
    info "(dry run — nothing modified)"
    exit 0
fi

sudo -v
sudo install -m 0755 -o root -g root "$DAEMON_SRC" /usr/local/bin/netsec-alertd

if [ ! -f /etc/netsec-alertd.conf ]; then
    sudo tee /etc/netsec-alertd.conf >/dev/null <<EOF
# Configuration for netsec-alertd (unified Suricata + Snort + Fail2Ban + USBGuard alerts)
DESKTOP_USER=${TARGET_USER}

# Minimum severity to pop up on desktop:
#   1 = Critical only (Priority 1 IDS, Fail2Ban Ban, USBGuard Block)
#   2 = Critical + High/Medium (recommended)
#   3 = Everything (noisy!)
MIN_DESKTOP_SEVERITY=2

# Suppress Suricata internal stream/app-layer protocol anomaly SIDs (2200000-2299999) from popups
IGNORE_DECODER_NOISE=1

# Deduplicate identical alerts for N seconds & cap desktop popup bursts
COOLDOWN_SEC=120
MAX_NOTIFY_PER_MIN=10

# Unified alert logs (readable by 'wheel' group without sudo)
LOG_GROUP=wheel
LOG_FILE=/var/log/netsec-alerts.log
JSONL_FILE=/var/log/netsec-alerts.jsonl

# Optional phone/remote push alerts (uncomment one and run: sudo systemctl restart netsec-alertd)
# ntfy.sh (great for Android push): WEBHOOK_URL=https://ntfy.sh/your-secret-topic-name
# Discord:                          WEBHOOK_URL=https://discord.com/api/webhooks/...
# Slack:                            WEBHOOK_URL=https://hooks.slack.com/services/...
WEBHOOK_URL=
WEBHOOK_TOKEN=
WEBHOOK_MIN_SEVERITY=1
EOF
    sudo chmod 0640 /etc/netsec-alertd.conf
    sudo chown root:wheel /etc/netsec-alertd.conf
else
    info "Keeping existing /etc/netsec-alertd.conf"
fi

sudo touch /var/log/netsec-alerts.log /var/log/netsec-alerts.jsonl
sudo chown root:wheel /var/log/netsec-alerts.log /var/log/netsec-alerts.jsonl
sudo chmod 0640 /var/log/netsec-alerts.log /var/log/netsec-alerts.jsonl

sudo tee /etc/logrotate.d/netsec-alerts >/dev/null <<'EOF'
/var/log/netsec-alerts.log /var/log/netsec-alerts.jsonl {
    weekly
    rotate 8
    maxsize 50M
    missingok
    notifempty
    compress
    delaycompress
    copytruncate
}
EOF

sudo tee /etc/systemd/system/netsec-alertd.service >/dev/null <<'EOF'
[Unit]
Description=Unified Network & Host Security Alert Daemon (Suricata, Snort, Fail2Ban, USBGuard)
After=network-online.target fail2ban.service usbguard.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/bin/netsec-alertd
Restart=always
RestartSec=5s
NoNewPrivileges=false
ProtectSystem=strict
ReadWritePaths=/var/log /run/user

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now netsec-alertd.service

say "Testing live alert pipeline"
sudo /usr/local/bin/netsec-alertd --test
echo
printf '  netsec-alertd.service: %s\n' "$(systemctl is-active netsec-alertd.service || true)"
info "Watch live alerts anytime with: ${SCRIPT_DIR}/watch-alerts.sh"
