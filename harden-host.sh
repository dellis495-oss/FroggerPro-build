#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Harden / stabilize the FroggerPro build host (Athena OS). Written 2026-11-22 from a read-only audit.
#
#   frogger-build/harden-host.sh            # asks before every step (default answer: no)
#   frogger-build/harden-host.sh --dry-run  # only prints what each step would do
#
# Run as your normal user; root steps call sudo. Safe to re-run (each step checks first).
# Nothing here touches /mnt/frogger, out/, ccache data or user namespaces (the Android
# build sandbox needs kernel.unprivileged_userns_clone=1, so it is deliberately left on).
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

DRY=0; [ "${1:-}" = --dry-run ] && DRY=1
STAMP=$(date +%Y%m%d-%H%M%S)
SWAP_UUID="${SWAP_UUID:-}"                           # set in host.local.conf or /etc/frogger-host.conf
LUKS_DEV="${LUKS_DEV:-}"                             # set in host.local.conf or /etc/frogger-host.conf
SYSCTL_FILE=/etc/sysctl.d/90-frogger-hardening.conf

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
run()  { echo "  + $*"; [ "$DRY" -eq 1 ] || "$@"; }
ask()  { [ "$DRY" -eq 1 ] && { echo "  (dry run)"; return 0; }; read -r -p "  Do this? [y/N] " a; [[ "$a" =~ ^[Yy] ]]; }
skip() { echo "  skipped"; }

# 1 ---------------------------------------------------------------------------------------
say "1. Retire any unencrypted swap partition"
if [ -z "$SWAP_UUID" ] || [ "$SWAP_UUID" = "REPLACE_WITH_PLAIN_SWAP_UUID" ]; then
    echo "  SWAP_UUID is unset (configure SWAP_UUID in $SCRIPT_DIR/host.local.conf or /etc/frogger-host.conf to enable this step)"
else
SWAP_DEV=$(blkid -U "$SWAP_UUID" 2>/dev/null || true)
if [ -z "$SWAP_DEV" ]; then
    echo "  no partition with UUID $SWAP_UUID: already done"
elif ! grep -qE "^UUID=$SWAP_UUID" /etc/fstab; then
    echo "  $SWAP_DEV is no longer in /etc/fstab: already done"
else
    echo "  $SWAP_DEV is plain swap next to a LUKS root: RAM pages (keys, passwords) can be"
    echo "  written to it unencrypted and stay there across reboots."
    echo "  Steps: swapoff, comment it out of /etc/fstab (backup kept), TRIM the partition"
    echo "  so the old swap contents are erased. Only $SWAP_DEV is touched."
    if ask; then
        [ "$(lsblk -no FSTYPE "$SWAP_DEV")" = swap ] || { echo "  $SWAP_DEV is not swap; refusing"; exit 1; }
        run sudo swapoff "$SWAP_DEV" || true
        run sudo cp -a /etc/fstab "/etc/fstab.bak-$STAMP"
        run sudo sed -i -E "s|^(UUID=${SWAP_UUID}[[:space:]].*)$|# disabled $STAMP (unencrypted swap): \1|" /etc/fstab
        run sudo blkdiscard -f "$SWAP_DEV"
        run sudo systemctl daemon-reload
        swapon --show
    else skip; fi
fi
fi

# 2 ---------------------------------------------------------------------------------------
say "2. Kernel/network sysctl hardening ($SYSCTL_FILE)"
WANT='# FroggerPro host hardening (frogger-build/harden-host.sh)
# No core dumps from setuid programs (default from 50-coredump.conf is 2).
fs.suid_dumpable = 0
# Hide kernel pointers from everyone, including root tools without CAP_SYSLOG.
kernel.kptr_restrict = 2
# This PC is not a router: do not send ICMP redirects. (Docker needs ip_forward, not this.)
net.ipv4.conf.all.send_redirects = 0
net.ipv4.conf.default.send_redirects = 0
# Log packets with impossible source addresses.
net.ipv4.conf.all.log_martians = 1
net.ipv4.conf.default.log_martians = 1
net.ipv4.conf.all.accept_source_route = 0
net.ipv6.conf.all.accept_source_route = 0'
if [ -f "$SYSCTL_FILE" ] && [ "$(cat "$SYSCTL_FILE")" = "$WANT" ]; then
    echo "  already in place"
else
    echo "$WANT" | sed 's/^/    /'
    if ask; then
        [ "$DRY" -eq 1 ] || echo "$WANT" | sudo tee "$SYSCTL_FILE" >/dev/null
        run sudo sysctl --system --quiet
        sysctl fs.suid_dumpable kernel.kptr_restrict net.ipv4.conf.all.send_redirects net.ipv4.conf.all.log_martians
    else skip; fi
fi

# 3 ---------------------------------------------------------------------------------------
say "3. Disable Docker until it is needed"
if ! systemctl is-enabled --quiet docker.service 2>/dev/null && ! systemctl is-active --quiet docker.service; then
    echo "  docker already disabled"
else
    echo "  docker.service is enabled but no containers are running (docker0 is down)."
    echo "  Ports published by Docker bypass ufw. Re-enable any time with:"
    echo "    sudo systemctl enable --now docker"
    if ask; then
        run sudo systemctl disable --now docker.service docker.socket containerd.service
    else skip; fi
fi

# 4 ---------------------------------------------------------------------------------------
say "4. Make the ccache settings permanent (~/.zshrc)"
if grep -q 'FroggerPro ccache' ~/.zshrc 2>/dev/null; then
    echo "  already in ~/.zshrc"
else
    echo "  Adds USE_CCACHE=1 and CCACHE_EXEC=/usr/bin/ccache so the build command keeps"
    echo "  using ccache after a reboot or in a new terminal."
    if ask; then
        if [ "$DRY" -eq 0 ]; then
            printf '\n# FroggerPro ccache (frogger-build/harden-host.sh)\nexport USE_CCACHE=1\nexport CCACHE_EXEC=/usr/bin/ccache\n' >> ~/.zshrc
            echo "  appended to ~/.zshrc"
        fi
    else skip; fi
fi
# The cache directory must be a directory (an empty file here broke the build on 2026-11-22).
CD=$(ccache -k cache_dir 2>/dev/null || echo "$HOME/.cache/ccache")
if [ -e "$CD" ] && [ ! -d "$CD" ]; then echo "  WARNING: $CD exists but is not a directory"; else echo "  ccache dir OK: $CD"; fi

# 5 ---------------------------------------------------------------------------------------
say "5. Drop the duplicate /mnt/backup mount"
n=$(findmnt -rn -o TARGET /mnt/backup | wc -l)
if [ "$n" -le 1 ]; then
    echo "  mounted $n time(s): nothing to do"
else
    echo "  mounted $n times on top of itself; unmounting the top copy leaves one."
    if ask; then run sudo umount /mnt/backup; findmnt /mnt/backup; else skip; fi
fi

# 6 ---------------------------------------------------------------------------------------
say "6. Require a PIN for the TPM2 disk unlock (optional, interactive)"
if [ -z "$LUKS_DEV" ] || [ "$LUKS_DEV" = "/dev/nvme0n1pX" ]; then
    echo "  LUKS_DEV is unset (configure LUKS_DEV in $SCRIPT_DIR/host.local.conf or /etc/frogger-host.conf to enable this step)"
else
    echo "  Secure Boot is off and $LUKS_DEV unlocks from the TPM2 with no PIN, so anyone with"
    echo "  the PC gets to the login screen with the disk already decrypted."
    echo "  This re-enrolls the TPM2 slot with a PIN you choose. You will be asked for an"
    echo "  EXISTING LUKS passphrase first; do not continue unless you know it."
    if ask; then
        run sudo cryptsetup luksDump "$LUKS_DEV" | grep -E "^Keyslots:|^  [0-9]+: luks2|systemd-tpm2|Tokens:" || true
        run sudo systemd-cryptenroll --wipe-slot=tpm2 --tpm2-device=auto --tpm2-with-pin=yes "$LUKS_DEV"
        echo "  Next boot asks for the PIN. If you lose it, your LUKS passphrase still works."
    else skip; fi
fi

# Report only -------------------------------------------------------------------------------
say "Report: firewall and LAN-facing listeners (no changes)"
if [ "$DRY" -eq 1 ]; then sudo -n ufw status verbose 2>/dev/null || echo "  (ufw status needs sudo; shown on a real run)"; else sudo ufw status verbose; fi
ss -tulnH | awk '$5 !~ /^(127\.|\[::1\])/ {print "  " $1, $5}' | sort -u
echo
echo "  usbguard is left disabled on purpose (it blocks adb/fastboot re-enumeration)."
echo "  Done$( [ "$DRY" -eq 1 ] && echo ' (dry run, nothing changed)')."
