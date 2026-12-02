#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""netsec-alertd: Unified real-time alerting daemon for Suricata, Snort, Fail2Ban, and USBGuard.

Watches:
  - /var/log/suricata/*/eve.json (dynamic per-interface Suricata EVE alerts)
  - /var/log/snort/*/alert       (dynamic per-interface Snort fast alerts)
  - systemd journal for fail2ban.service (Ban/Unban) and usbguard.service (blocked USB)

Outputs:
  - Unified logs: /var/log/netsec-alerts.log (human) & /var/log/netsec-alerts.jsonl (JSONL)
  - KDE/XDG desktop notifications via notify-send (filtered by severity + deduplicated)
  - Optional push webhook (ntfy, Discord, Slack, or generic JSON) via /etc/netsec-alertd.conf
"""

import collections
import glob
import grp
import json
import os
import pwd
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

DEFAULT_CONFIG = {
    "DESKTOP_USER": os.environ.get("SUDO_USER") or "reaps",
    "MIN_DESKTOP_SEVERITY": "2",   # 1=Critical only, 2=Critical+High/Med, 3=All
    "IGNORE_DECODER_NOISE": "1",   # Suppress Suricata stream/decoder SIDs 2200000-2299999 from popups
    "COOLDOWN_SEC": "120",         # Deduplicate identical alerts for N seconds
    "MAX_NOTIFY_PER_MIN": "10",    # Hard burst cap on desktop popups per minute
    "LOG_GROUP": "wheel",
    "LOG_FILE": "/var/log/netsec-alerts.log",
    "JSONL_FILE": "/var/log/netsec-alerts.jsonl",
    "WEBHOOK_URL": "",             # Optional: https://ntfy.sh/topic, Discord, Slack, or custom JSON URL
    "WEBHOOK_TOKEN": "",           # Optional Bearer token (e.g. for private ntfy server)
    "WEBHOOK_MIN_SEVERITY": "1",   # Only push critical (1) or high (2) alerts externally
}

# Snort fast-alert line regex:
# 11/25-02:51:03.123456  [**] [1:2010935:3] ET SCAN ... [**] [Classification: ...] [Priority: 2] {TCP} 1.2.3.4:123 -> 5.6.7.8:80
SNORT_RE = re.compile(
    r"^\S+\s+\[\*\*\]\s+\[(\d+):(\d+):(\d+)\]\s+(.*?)\s+\[\*\*\]"
    r"(?:\s+\[Classification:\s*(.*?)\])?"
    r"(?:\s+\[Priority:\s*(\d+)\])?"
    r"(?:\s+\{([^}]+)\}\s+(\S+)\s+->\s+(\S+))?"
)

F2B_BAN_RE = re.compile(r"\[([^\]]+)\]\s+(Ban|Unban)\s+(\S+)")
USBG_ID_RE = re.compile(r'\bid[= ]([0-9a-fA-F]{4}:[0-9a-fA-F]{4})')
USBG_NAME_RE = re.compile(r'\bname[= ]"([^"]*)"')


def load_config(path="/etc/netsec-alertd.conf"):
    cfg = dict(DEFAULT_CONFIG)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    host_conf = os.environ.get("FROGGER_HOST_CONF") or os.path.join(script_dir, "host.local.conf")
    if not os.path.isfile(host_conf):
        host_conf = "/etc/frogger-host.conf"
    for cfg_path in (host_conf, path):
        if cfg_path and os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k in cfg:
                        cfg[k] = v
    return cfg


class AlertDispatcher:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.min_desktop_sev = int(cfg["MIN_DESKTOP_SEVERITY"])
        self.ignore_decoder = cfg["IGNORE_DECODER_NOISE"] in ("1", "true", "yes")
        self.cooldown_sec = int(cfg["COOLDOWN_SEC"])
        self.max_per_min = int(cfg["MAX_NOTIFY_PER_MIN"])
        self.webhook_url = cfg["WEBHOOK_URL"].strip()
        self.webhook_token = cfg["WEBHOOK_TOKEN"].strip()
        self.webhook_min_sev = int(cfg["WEBHOOK_MIN_SEVERITY"])

        self.dedup = {}  # key -> [last_sent_ts, suppressed_count]
        self.notify_times = collections.deque()

        self.desktop_user = cfg["DESKTOP_USER"]
        try:
            pw = pwd.getpwnam(self.desktop_user)
            self.desktop_uid = pw.pw_uid
        except KeyError:
            self.desktop_uid = 1000

        self._ensure_log_files()

    def _ensure_log_files(self):
        gid = -1
        try:
            gid = grp.getgrnam(self.cfg["LOG_GROUP"]).gr_gid
        except KeyError:
            pass
        for path in (self.cfg["LOG_FILE"], self.cfg["JSONL_FILE"]):
            if not path:
                continue
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if not os.path.exists(path):
                with open(path, "a", encoding="utf-8"):
                    pass
            try:
                if gid != -1 and os.geteuid() == 0:
                    os.chown(path, 0, gid)
                os.chmod(path, 0o640)
            except OSError:
                pass

    def emit(self, source, severity, title, details, iface="", sid=0, src_ip="", dst_ip="", category=""):
        now = time.time()
        ts_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))
        ts_short = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))

        sev_label = {1: "CRIT", 2: "HIGH", 3: "INFO"}.get(severity, f"P{severity}")
        record = {
            "ts": ts_iso,
            "source": source,
            "iface": iface,
            "severity": severity,
            "level": sev_label,
            "sid": sid,
            "category": category,
            "src": src_ip,
            "dst": dst_ip,
            "title": title,
            "details": details,
        }

        human = (
            f"{ts_short} [{sev_label}] [{source}"
            f"{':' + iface if iface else ''}] {title}"
            f"{' | ' + details if details else ''}"
        )

        # Always write to unified logs
        with self.lock:
            try:
                with open(self.cfg["JSONL_FILE"], "a", encoding="utf-8") as jf:
                    jf.write(json.dumps(record, ensure_ascii=False) + "\n")
                with open(self.cfg["LOG_FILE"], "a", encoding="utf-8") as lf:
                    lf.write(human + "\n")
            except OSError as e:
                print(f"[netsec-alertd] log write error: {e}", file=sys.stderr)

            # Filter decoder/stream protocol noise from popups
            if self.ignore_decoder and source == "suricata" and 2200000 <= sid <= 2299999:
                return

            key = (source, iface, title, src_ip)
            entry = self.dedup.get(key)
            suppressed = 0
            if entry is not None:
                last_ts, sup_cnt = entry
                if now - last_ts < self.cooldown_sec:
                    entry[1] = sup_cnt + 1
                    return
                suppressed = sup_cnt
            self.dedup[key] = [now, 0]

            # Evict stale dedup entries periodically
            if len(self.dedup) > 2000:
                cutoff = now - (self.cooldown_sec * 3)
                self.dedup = {k: v for k, v in self.dedup.items() if v[0] >= cutoff}

            do_desktop = severity <= self.min_desktop_sev
            if do_desktop:
                while self.notify_times and now - self.notify_times[0] > 60:
                    self.notify_times.popleft()
                if len(self.notify_times) >= self.max_per_min:
                    do_desktop = False
                else:
                    self.notify_times.append(now)

            do_webhook = bool(self.webhook_url) and severity <= self.webhook_min_sev

        body = details
        if suppressed > 0:
            body = f"{body}\n(+{suppressed} repeated in last {self.cooldown_sec}s)".strip()

        header = f"[{sev_label}] {source.upper()}{(' (' + iface + ')') if iface else ''}: {title}"

        if do_desktop:
            self._send_desktop(severity, header, body)
        if do_webhook:
            threading.Thread(
                target=self._send_webhook,
                args=(severity, header, body, record),
                daemon=True,
            ).start()

    def _send_desktop(self, severity, header, body):
        bus_path = f"/run/user/{self.desktop_uid}/bus"
        if not os.path.exists(bus_path):
            return
        urgency = "critical" if severity <= 1 else ("normal" if severity == 2 else "low")
        icon = "security-low" if severity <= 1 else "security-medium"
        timeout = "15000" if severity <= 1 else "8000"

        notify_cmd = [
            "/usr/bin/notify-send",
            "-a", "NetSec IDS",
            "-u", urgency,
            "-i", icon,
            "-t", timeout,
            header[:140],
            body[:400],
        ]
        env_prefix = [
            "/usr/bin/env",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path={bus_path}",
            f"XDG_RUNTIME_DIR=/run/user/{self.desktop_uid}",
        ]
        if os.geteuid() == 0:
            cmd = ["/usr/sbin/runuser", "-u", self.desktop_user, "--"] + env_prefix + notify_cmd
        else:
            cmd = env_prefix + notify_cmd
        try:
            subprocess.run(cmd, timeout=5, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def _send_webhook(self, severity, header, body, record):
        url = self.webhook_url
        headers = {"User-Agent": "netsec-alertd/1.0"}
        if self.webhook_token:
            headers["Authorization"] = f"Bearer {self.webhook_token}"

        try:
            if "discord.com/api/webhooks" in url or "discordapp.com/api/webhooks" in url:
                headers["Content-Type"] = "application/json"
                data = json.dumps({"content": f"**{header}**\n{body}"}).encode("utf-8")
            elif "hooks.slack.com" in url:
                headers["Content-Type"] = "application/json"
                data = json.dumps({"text": f"*{header}*\n{body}"}).encode("utf-8")
            elif "ntfy" in url:
                safe_title = re.sub(r"[\r\n]+", " ", header).encode("ascii", errors="replace").decode("ascii").strip()
                headers["Title"] = safe_title[:120]
                headers["Priority"] = "urgent" if severity <= 1 else ("high" if severity == 2 else "default")
                headers["Tags"] = "rotating_light" if severity <= 1 else "warning"
                data = body.encode("utf-8")
            else:
                headers["Content-Type"] = "application/json"
                data = json.dumps(record).encode("utf-8")

            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=8):
                pass
        except Exception as e:
            print(f"[netsec-alertd] webhook error: {e}", file=sys.stderr)


class DynamicTailer:
    """Tails files matching glob patterns, handling rotation, truncation, and new interfaces."""

    def __init__(self, patterns, callback):
        self.patterns = patterns
        self.callback = callback
        self.files = {}  # path -> (file_obj, inode)

    def _discover(self, seek_end=True):
        matched = set()
        for pat in self.patterns:
            for path in glob.glob(pat):
                if os.path.isfile(path):
                    matched.add(path)

        # Close removed files
        for path in list(self.files.keys()):
            if path not in matched:
                try:
                    self.files[path][0].close()
                except OSError:
                    pass
                del self.files[path]

        # Open new or rotated files
        for path in matched:
            try:
                st = os.stat(path)
            except OSError:
                continue
            cur = self.files.get(path)
            if cur is None:
                try:
                    fh = open(path, "rb")
                    if seek_end:
                        fh.seek(0, os.SEEK_END)
                    self.files[path] = (fh, st.st_ino)
                except OSError:
                    pass
            else:
                fh, ino = cur
                if st.st_ino != ino or st.st_size < fh.tell():
                    try:
                        fh.close()
                    except OSError:
                        pass
                    try:
                        fh = open(path, "rb")
                        self.files[path] = (fh, st.st_ino)
                    except OSError:
                        del self.files[path]

    def prime(self):
        self._discover(seek_end=True)

    def poll(self):
        self._discover(seek_end=False)
        for path, (fh, _) in list(self.files.items()):
            while True:
                pos = fh.tell()
                raw_line = fh.readline()
                if not raw_line:
                    break
                if not raw_line.endswith(b"\n"):
                    fh.seek(pos)
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                self.callback(path, line)


def parse_suricata_line(dispatcher, path, line):
    if '"alert"' not in line:
        return
    try:
        ev = json.loads(line)
    except json.JSONDecodeError:
        return
    if ev.get("event_type") != "alert":
        return
    alert = ev.get("alert") or {}
    iface = os.path.basename(os.path.dirname(path))
    if iface == "suricata":
        iface = ev.get("in_iface", "")
    sev = int(alert.get("severity", 3))
    sid = int(alert.get("signature_id", 0))
    sig = alert.get("signature", "Suricata Alert")
    cat = alert.get("category", "")
    src = ev.get("src_ip", "")
    sport = ev.get("src_port", "")
    dst = ev.get("dest_ip", "")
    dport = ev.get("dest_port", "")
    proto = ev.get("proto", "")
    flow = f"{proto} {src}{':' + str(sport) if sport else ''} -> {dst}{':' + str(dport) if dport else ''}".strip()
    details = f"{flow} | SID:{sid}" + (f" | {cat}" if cat else "")
    dispatcher.emit("suricata", sev, sig, details, iface=iface, sid=sid, src_ip=src, dst_ip=dst, category=cat)


def parse_snort_line(dispatcher, path, line):
    m = SNORT_RE.match(line)
    if not m:
        return
    _gid, sid_s, _rev, msg, cat, prio_s, proto, src, dst = m.groups()
    iface = os.path.basename(os.path.dirname(path))
    if iface == "snort":
        iface = ""
    sid = int(sid_s)
    sev = int(prio_s) if prio_s else 2
    src_ip = (src or "").split(":")[0]
    dst_ip = (dst or "").split(":")[0]
    flow = f"{proto or ''} {src or ''} -> {dst or ''}".strip()
    details = f"{flow} | SID:{sid}" + (f" | {cat}" if cat else "")
    dispatcher.emit("snort", sev, msg.strip(), details, iface=iface, sid=sid, src_ip=src_ip, dst_ip=dst_ip, category=cat or "")


def watch_journal(dispatcher, stop_event):
    cmd = [
        "/usr/bin/journalctl",
        "-f", "-n", "0", "-o", "json",
        "-u", "fail2ban.service",
        "-u", "usbguard.service",
    ]
    while not stop_event.is_set():
        proc = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            assert proc.stdout is not None
            for raw in proc.stdout:
                if stop_event.is_set():
                    break
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                unit = entry.get("_SYSTEMD_UNIT", "")
                msg = entry.get("MESSAGE", "")
                if not isinstance(msg, str):
                    continue

                if unit == "fail2ban.service":
                    m = F2B_BAN_RE.search(msg)
                    if m:
                        jail, action, ip = m.groups()
                        sev = 1 if action == "Ban" else 3
                        dispatcher.emit(
                            "fail2ban", sev, f"{action} {ip}",
                            f"jail={jail}", src_ip=ip, category="fail2ban"
                        )
                elif unit == "usbguard.service":
                    if "target=block" in msg.lower():
                        m_id = USBG_ID_RE.search(msg)
                        m_name = USBG_NAME_RE.search(msg)
                        dev_id = m_id.group(1) if m_id else "unknown"
                        dev_name = (m_name.group(1) if m_name and m_name.group(1) else "USB device")
                        dispatcher.emit(
                            "usbguard", 1, f"Blocked USB device ({dev_id})",
                            f"{dev_name} — allow via: usbguard list-devices && usbguard allow-device <id>",
                            src_ip=dev_id, category="usbguard",
                        )
        except Exception as e:
            print(f"[netsec-alertd] journal watcher error: {e}", file=sys.stderr)
        finally:
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        if not stop_event.is_set():
            time.sleep(3)


def main():
    cfg = load_config()
    dispatcher = AlertDispatcher(cfg)

    if "--test" in sys.argv:
        dispatcher.emit(
            "netsec-test", 1, "Security Alerting Active",
            "Monitoring Suricata (all ifaces), Snort (all ifaces), Fail2Ban, and USBGuard.",
            iface="all", sid=9999999, category="self-test",
        )
        print("Sent test alert to unified log, desktop notification, and webhook (if configured).")
        return

    stop_event = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
    signal.signal(signal.SIGINT, lambda *_: stop_event.set())

    suri_tailer = DynamicTailer(
        ["/var/log/suricata/*/eve.json", "/var/log/suricata/eve.json"],
        lambda p, l: parse_suricata_line(dispatcher, p, l),
    )
    snort_tailer = DynamicTailer(
        ["/var/log/snort/*/alert", "/var/log/snort/alert"],
        lambda p, l: parse_snort_line(dispatcher, p, l),
    )
    suri_tailer.prime()
    snort_tailer.prime()

    jt = threading.Thread(target=watch_journal, args=(dispatcher, stop_event), daemon=True)
    jt.start()

    print("[netsec-alertd] started; watching Suricata, Snort, Fail2Ban, and USBGuard", flush=True)
    while not stop_event.is_set():
        suri_tailer.poll()
        snort_tailer.poll()
        stop_event.wait(0.5)


if __name__ == "__main__":
    main()
