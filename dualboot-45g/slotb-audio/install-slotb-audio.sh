#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# SPDX-FileCopyrightText: ReapinOnline <reaper@reapingonline.org>
# Install the FroggerPro slot b audio stack system-wide, on the phone (slot b Linux).
# Default is a check that prints what would change; --apply does it (needs root).
#   STAGE  staged /usr/local tree from build-slotb-audio.sh (default ~ryu/ar/stage)
#   CONF   device config: card-defs.xml, backend_conf.xml, acdb/ (default ~ryu/ar/etc)
#   ASSETS this folder's etc/ and usr/ (default: the script's directory)
set -euo pipefail
ASSETS=${ASSETS:-$(cd "$(dirname "$0")" && pwd)}
STAGE=${STAGE:-/home/ryu/ar/stage}
CONF=${CONF:-/home/ryu/ar/etc}
DSPROOT=/var/lib/ryu-audio/dsproot
DSP_PART=/run/msm-firmware-loader/mnt/dsp_b
UNITS="ryu-audiopd.service ryu-agm.service"
APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1

fail() { echo "ERROR: $*" >&2; exit 1; }
for f in "$STAGE/usr/local/bin/agm_server" "$STAGE/usr/local/bin/hexagonrpcd" \
         "$STAGE/usr/local/bin/ryu-agm-route" "$STAGE/usr/local/bin/ryu-voice" "$CONF/card-defs.xml" "$CONF/backend_conf.xml" \
         "$CONF/acdb/QRD_kera_acdb_cal.acdb" "$ASSETS/etc/systemd/system/ryu-agm.service"; do
    [ -e "$f" ] || fail "missing $f"
done
grep -q '<name>PCM106</name>' "$CONF/card-defs.xml" \
    || fail "card-defs.xml: voice PCMs must be named PCM106/PCM108 (ryu-voice uses PCMn controls)"
grep -q 'name="MI2S-LPAIF-RX-PRIMARY" rate="48000" ch="2" bits="32"' "$CONF/backend_conf.xml" \
    || fail "backend_conf.xml: MI2S-LPAIF-RX-PRIMARY must be 2 ch / 32 bit"

echo "Plan:"
echo "  /usr/local       <- $STAGE/usr/local ($(find "$STAGE/usr/local" -type f | wc -l) files)"
echo "  /etc             <- $ASSETS/etc (dbus policy, ALSA, PipeWire, WirePlumber, systemd units)"
echo "  /usr/local       <- $ASSETS/usr/local (ryu-audio-route, ryu-audio-output, ryu-call-audio + user unit)"
echo "  /etc/card-defs.xml /etc/backend_conf.xml /etc/acdbdata/ <- $CONF"
echo "  $DSPROOT/{dsp -> $DSP_PART, acdb -> /etc/acdbdata}"
echo "  user ryu -> group audio; enable + start: $UNITS"
if [ $APPLY = 0 ]; then
    echo "Check only. Run with --apply as root to install."
    exit 0
fi
[ "$(id -u)" = 0 ] || fail "--apply needs root"

# The hand-started test server (from ~ryu/ar/prefix) would hold the audio PD.
pkill -f '^/home/ryu/ar/prefix/bin/hexagonrpcd' || true

# Stop the running stack first; replace files rather than overwrite them in place.
systemctl stop $UNITS ryu-audio-route.service 2>/dev/null || true
# Copy contents only, as root:root with plain modes. Never "cp -a dir/. /target/":
# that also copies the staging folder's owner and mode onto /etc and /usr/local.
copy_tree() {  # copy_tree SRC DST: files and dirs under SRC into DST
    (cd "$1" && find . -mindepth 1 -type d -printf '%P\0') | \
        while IFS= read -r -d '' d; do install -d -o root -g root -m 755 "$2/$d"; done
    (cd "$1" && find . -mindepth 1 ! -type d -printf '%P\0') | \
        while IFS= read -r -d '' f; do
            if [ -L "$1/$f" ]; then ln -sfn "$(readlink "$1/$f")" "$2/$f"
            elif [ -x "$1/$f" ]; then install -o root -g root -m 755 "$1/$f" "$2/$f"
            else install -o root -g root -m 644 "$1/$f" "$2/$f"; fi
        done
}
copy_tree "$STAGE/usr/local" /usr/local
ldconfig
copy_tree "$ASSETS/etc" /etc
copy_tree "$ASSETS/usr/local" /usr/local
install -m 644 "$CONF/card-defs.xml" /etc/card-defs.xml
install -m 644 "$CONF/backend_conf.xml" /etc/backend_conf.xml
install -d -m 755 /etc/acdbdata
install -m 644 "$CONF"/acdb/* /etc/acdbdata/
install -d -m 755 "$DSPROOT"
ln -sfn "$DSP_PART" "$DSPROOT/dsp"
ln -sfn /etc/acdbdata "$DSPROOT/acdb"
usermod -aG audio ryu
# Round-5 first install had a separate route unit; the route now runs from ryu-agm.service.
if [ -e /etc/systemd/system/ryu-audio-route.service ]; then
    systemctl disable ryu-audio-route.service || true
    rm -f /etc/systemd/system/ryu-audio-route.service
fi

systemctl daemon-reload
systemctl reload dbus
systemctl enable $UNITS
systemctl restart $UNITS
systemctl --no-pager --lines=0 status $UNITS || true
# Call audio for gnome-calls, per user session (replaces callaudiod on the bus).
systemctl --global enable ryu-call-audio.service
echo "Installed. In the ryu session: systemctl --user daemon-reload; systemctl --user restart pipewire ryu-call-audio"
