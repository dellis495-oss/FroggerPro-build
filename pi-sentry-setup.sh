#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# pi-sentry-setup.sh — turn a Raspberry Pi 5 (Raspberry Pi OS / Bookworm) into a LAN
# network sentry: a Squid forward proxy with ad/tracker domain filtering.
#
#   - LAN-only: refuses to proxy for anyone outside your local subnet (no open relay).
#   - Ad/tracker blocking at the proxy layer, HTTP *and* HTTPS (matches the CONNECT
#     hostname — no TLS interception, so no certificates to install on clients).
#   - Access logging for visibility.
#   - Weekly auto-refresh of the blocklist via a systemd timer.
#
# Point your LAN devices' HTTP/HTTPS proxy at  <pi-ip>:3128  to use it.
#
# Usage:   sudo ./pi-sentry-setup.sh
#   Override the detected LAN subnet:   sudo LAN_CIDR=192.168.1.0/24 ./pi-sentry-setup.sh
#   Use a lighter/different blocklist:  sudo BLOCKLIST_URL=https://... ./pi-sentry-setup.sh
set -euo pipefail

PROXY_PORT="${PROXY_PORT:-3128}"
# StevenBlack unified hosts (ads + trackers), ~150k domains. Swap for a lighter list if you like.
BLOCKLIST_URL="${BLOCKLIST_URL:-https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts}"
ACL_FILE="/etc/squid/ad-domains.acl"
CONF="/etc/squid/squid.conf"
REFRESH="/usr/local/sbin/pi-sentry-refresh"

# Pi-hole (DNS-layer blocking). INSTALL_PIHOLE=0 to skip it and do Squid only.
INSTALL_PIHOLE="${INSTALL_PIHOLE:-1}"
PIHOLE_DNS_1="${PIHOLE_DNS_1:-1.1.1.1}"      # upstream resolver (Cloudflare; try 9.9.9.9 for Quad9 malware-blocking)
PIHOLE_DNS_2="${PIHOLE_DNS_2:-1.0.0.1}"
PIHOLE_PW_FILE="/root/pi-sentry-pihole-password.txt"

if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo/root." >&2; exit 1; fi

# ---- 1. Work out the LAN subnet (so we only serve our own network) -----------------
if [ -z "${LAN_CIDR:-}" ]; then
    read -r IFACE _gw < <(ip route show default | awk '{print $5, $3; exit}')
    LAN_CIDR="$(ip -o -f inet addr show "${IFACE:-eth0}" 2>/dev/null \
        | awk '{print $4}' | head -n1)"
    # Normalise host address to a network address (e.g. 192.168.1.23/24 -> 192.168.1.0/24).
    if [ -n "$LAN_CIDR" ]; then
        LAN_CIDR="$(python3 - "$LAN_CIDR" <<'PY'
import ipaddress, sys
print(ipaddress.ip_interface(sys.argv[1]).network)
PY
)"
    fi
fi
[ -n "${LAN_CIDR:-}" ] || { echo "Could not detect LAN subnet; set LAN_CIDR=..." >&2; exit 1; }
# IFACE may be unset if LAN_CIDR was supplied by hand; fall back to the default route.
IFACE="${IFACE:-$(ip route show default | awk '{print $5; exit}')}"
echo "[*] Serving LAN: $LAN_CIDR   proxy port: $PROXY_PORT   iface: ${IFACE:-?}"

# ---- 2. Install Squid --------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y squid ca-certificates curl python3 >/dev/null
echo "[*] squid installed: $(squid -v | head -n1)"

# ---- 3. Blocklist refresh helper (download + convert hosts -> Squid dstdomain) -----
install -m 0755 /dev/stdin "$REFRESH" <<REFRESH_EOF
#!/usr/bin/env bash
# Rebuild the Squid ad/tracker blocklist and reload Squid.
set -euo pipefail
URL="\${1:-$BLOCKLIST_URL}"
OUT="$ACL_FILE"
TMP="\$(mktemp)"
trap 'rm -f "\$TMP"' EXIT
curl -fsSL "\$URL" \
  | awk '/^0\.0\.0\.0[ \t]/ {print \$2}' \
  | grep -vE '^(0\.0\.0\.0|localhost|localhost\.localdomain|local|broadcasthost)\$' \
  | sort -u > "\$TMP"
if [ ! -s "\$TMP" ]; then echo "blocklist download empty; keeping existing list" >&2; exit 1; fi
install -m 0644 "\$TMP" "\$OUT"
echo "\$(wc -l < "\$OUT") domains blocked"
if command -v squid >/dev/null; then squid -k reconfigure 2>/dev/null || systemctl reload squid || true; fi
REFRESH_EOF

echo "[*] Fetching blocklist..."
"$REFRESH" || { echo "First blocklist fetch failed; creating empty list so Squid still starts." >&2; : > "$ACL_FILE"; }

# ---- 4. Squid config ---------------------------------------------------------------
if [ -f "$CONF" ] && [ ! -f "$CONF.pi-sentry.bak" ]; then
    cp -a "$CONF" "$CONF.pi-sentry.bak"
    echo "[*] Backed up original config to $CONF.pi-sentry.bak"
fi

cat > "$CONF" <<CONF_EOF
# Managed by pi-sentry-setup.sh — edit with care (re-running the script overwrites this).
visible_hostname pi-sentry

# --- Who may use the proxy: this LAN only ---
acl localnet src $LAN_CIDR
acl SSL_ports port 443
acl Safe_ports port 80 21 443 70 210 1025-65535 280 488 591 777
acl CONNECT method CONNECT

# --- Ad/tracker blocklist (matches HTTP host and HTTPS CONNECT host) ---
acl ads dstdomain "$ACL_FILE"
http_access deny ads

# --- Standard safety rules ---
http_access deny !Safe_ports
http_access deny CONNECT !SSL_ports
http_access allow localhost manager
http_access deny manager
http_access allow localnet
http_access allow localhost
http_access deny all      # everything not explicitly allowed is refused

http_port $PROXY_PORT

# --- Modest on-disk cache + logging ---
cache_dir ufs /var/spool/squid 2048 16 256
access_log /var/log/squid/access.log squid
coredump_dir /var/spool/squid

# Don't leak the client's IP upstream; identify as a generic proxy.
forwarded_for delete
request_header_access From deny all
request_header_access Via deny all
CONF_EOF

# ---- 5. Validate, (re)build cache, start -------------------------------------------
echo "[*] Validating config..."
squid -k parse
if [ ! -d /var/spool/squid/00 ]; then
    systemctl stop squid 2>/dev/null || true
    squid -z 2>/dev/null || true
    sleep 2
fi
systemctl enable --now squid
systemctl reload squid 2>/dev/null || systemctl restart squid
echo "[*] Squid running."

# ---- 6. Weekly blocklist auto-refresh ----------------------------------------------
cat > /etc/systemd/system/pi-sentry-refresh.service <<'EOF'
[Unit]
Description=Refresh pi-sentry ad/tracker blocklist
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/pi-sentry-refresh
EOF
cat > /etc/systemd/system/pi-sentry-refresh.timer <<'EOF'
[Unit]
Description=Weekly pi-sentry blocklist refresh

[Timer]
OnCalendar=Sun 04:30
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now pi-sentry-refresh.timer

# ---- 7. Pi-hole (DNS-layer ad/tracker blocking, covers every device) ---------------
if [ "$INSTALL_PIHOLE" = "1" ]; then
    PI_CIDR="$(ip -o -f inet addr show "${IFACE:-eth0}" 2>/dev/null | awk '{print $4; exit}')"
    if command -v pihole >/dev/null 2>&1; then
        echo "[*] Pi-hole already installed; leaving it in place (update: sudo pihole -up)."
    else
        echo "[*] Installing Pi-hole on ${IFACE:-eth0} ($PI_CIDR) — upstream $PIHOLE_DNS_1 / $PIHOLE_DNS_2"
        # Admin password: use $PIHOLE_WEBPASSWORD if given, else generate one.
        PIHOLE_WEBPASSWORD="${PIHOLE_WEBPASSWORD:-$(head -c 12 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 14)}"
        # Pre-seed the installer so it runs unattended (no prompts).
        install -d -m 0755 /etc/pihole
        cat > /etc/pihole/setupVars.conf <<PH_EOF
PIHOLE_INTERFACE=${IFACE:-eth0}
IPV4_ADDRESS=$PI_CIDR
IPV6_ADDRESS=
PIHOLE_DNS_1=$PIHOLE_DNS_1
PIHOLE_DNS_2=$PIHOLE_DNS_2
QUERY_LOGGING=true
INSTALL_WEB_SERVER=true
INSTALL_WEB_INTERFACE=true
LIGHTTPD_ENABLED=true
CACHE_SIZE=10000
DNS_FQDN_REQUIRED=true
DNS_BOGUS_PRIV=true
DNSMASQ_LISTENING=local
BLOCKING_ENABLED=true
PH_EOF
        # Official installer, unattended. Reads the setupVars.conf above.
        curl -sSL https://install.pi-hole.net | PIHOLE_SKIP_OS_CHECK=true bash /dev/stdin --unattended
        # Set the web admin password (command name changed in Pi-hole v6).
        if pihole setpassword "$PIHOLE_WEBPASSWORD" 2>/dev/null \
            || pihole -a -p "$PIHOLE_WEBPASSWORD" 2>/dev/null; then
            umask 077; printf '%s\n' "$PIHOLE_WEBPASSWORD" > "$PIHOLE_PW_FILE"
            echo "[*] Pi-hole admin password saved to $PIHOLE_PW_FILE"
        else
            echo "[!] Could not set the admin password automatically — set it with: sudo pihole setpassword"
        fi
    fi
fi

# ---- Done --------------------------------------------------------------------------
PI_IP="$(hostname -I | awk '{print $1}')"
cat <<DONE

================================================================
 pi-sentry is up.
   Proxy address : ${PI_IP:-<pi-ip>}:$PROXY_PORT   (HTTP + HTTPS)
   Serving       : $LAN_CIDR
   Blocklist     : $(wc -l < "$ACL_FILE" 2>/dev/null || echo 0) domains  ($ACL_FILE)
   Refresh now   : sudo $REFRESH
   Live log      : sudo tail -f /var/log/squid/access.log
   Blocked hits  : grep TCP_DENIED /var/log/squid/access.log

 Point each LAN device's HTTP/HTTPS proxy at the address above,
 or push it via your router / DHCP option 252 (WPAD) for the whole LAN.

================================================================
DONE

if [ "$INSTALL_PIHOLE" = "1" ]; then
cat <<DONE2
 Pi-hole (DNS-layer blocking — covers every LAN device):
   Admin UI   : http://${PI_IP:-<pi-ip>}/admin
   LAN DNS    : point each device (or your router's DHCP) at ${PI_IP:-<pi-ip>}
   Password   : saved to $PIHOLE_PW_FILE   (sudo cat it)
   Two layers working together: Pi-hole blocks at DNS for all devices,
   Squid filters HTTP/HTTPS for devices pointed at the proxy.
================================================================
DONE2
fi
