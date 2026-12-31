# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for Kaeru Recon: Wi-Fi/BLE parsing, monitor detection, congestion, and baseline diffing."""
from dataclasses import asdict, dataclass
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

BASELINE_VERSION = 1

SECURITY_RANKS = {
    "OPEN": 0,
    "NONE": 0,
    "WEP": 1,
    "WPA": 2,
    "WPA2": 3,
    "WPA/WPA2": 3,
    "WPA2/WPA3": 4,
    "ENTERPRISE": 4,
    "WPA3": 5,
}


@dataclass
class WifiAp:
    bssid: str
    ssid: str
    channel: int
    freq_mhz: int
    rssi_dbm: int
    security: str
    hidden: bool = False


@dataclass
class BleDevice:
    mac: str
    name: str
    rssi_dbm: int | None = None
    seen_at: str = ""
    fingerprint: str = ""


@dataclass
class MonitorInterface:
    name: str
    phy: str
    iface_type: str
    channel: int | None = None


@dataclass
class ChannelLoad:
    band: str
    channel: int
    count: int
    strongest_dbm: int
    score: int


@dataclass
class BaselineDiff:
    rogue_aps: list[dict]
    downgrades: list[dict]
    hidden_new: list[dict]
    missing_aps: list[dict]
    known_ble: list[dict]
    new_ble: list[dict]


def freq_to_channel(freq_mhz: int) -> int:
    """Convert Wi-Fi frequency in MHz (2.4 / 5 / 6 GHz) to channel number."""
    if 2412 <= freq_mhz <= 2472:
        return (freq_mhz - 2407) // 5
    if freq_mhz == 2484:
        return 14
    if 5180 <= freq_mhz <= 5895:
        return (freq_mhz - 5000) // 5
    if 5955 <= freq_mhz <= 7115:
        return (freq_mhz - 5950) // 5
    return 0


def channel_band(freq_mhz: int, channel: int = 0) -> str:
    if freq_mhz >= 5925:
        return "6GHz"
    if freq_mhz >= 4900 or channel > 14:
        return "5GHz"
    return "2.4GHz"


def normalize_security(raw: str) -> str:
    """Normalize Wi-Fi security labels from iw or nmcli."""
    s = (raw or "").strip().upper()
    if not s or s in ("--", "NONE", "OPEN"):
        return "OPEN"
    has_sae = "SAE" in s or "WPA3" in s
    has_wpa2 = "WPA2" in s or "RSN" in s
    has_wpa1 = bool(re.search(r"\bWPA\b|WPA1", s))
    has_eap = "802.1X" in s or "EAP" in s or "ENTERPRISE" in s
    if has_eap and (has_wpa2 or has_sae):
        return "ENTERPRISE"
    if has_sae and has_wpa2:
        return "WPA2/WPA3"
    if has_sae:
        return "WPA3"
    if has_wpa2 and has_wpa1:
        return "WPA/WPA2"
    if has_wpa2:
        return "WPA2"
    if has_wpa1:
        return "WPA"
    if "WEP" in s:
        return "WEP"
    return s


def security_rank(sec: str) -> int:
    norm = normalize_security(sec)
    return SECURITY_RANKS.get(norm, 2)


def _is_hidden_ssid(ssid: str) -> bool:
    if not ssid:
        return True
    cleaned = ssid.replace("\\x00", "").strip()
    return not cleaned


def parse_iw_scan(text: str) -> list[WifiAp]:
    """Parse `iw dev <iface> scan` output into WifiAp records."""
    aps: list[WifiAp] = []
    cur: dict | None = None

    def flush():
        if not cur or not cur.get("bssid"):
            return
        freq = int(cur.get("freq", 0))
        ch = int(cur.get("channel", 0)) or freq_to_channel(freq)
        raw_ssid = cur.get("ssid", "")
        hidden = _is_hidden_ssid(raw_ssid)
        ssid = "" if hidden else raw_ssid
        tokens = []
        if cur.get("rsn"):
            tokens.append("WPA2")
        if cur.get("sae"):
            tokens.append("WPA3")
        if cur.get("wpa"):
            tokens.append("WPA")
        if cur.get("eap"):
            tokens.append("802.1X")
        if cur.get("privacy") and not tokens:
            tokens.append("WEP")
        sec = normalize_security(" ".join(tokens))
        aps.append(WifiAp(
            bssid=cur["bssid"].upper(),
            ssid=ssid,
            channel=ch,
            freq_mhz=freq,
            rssi_dbm=int(round(cur.get("rssi", -100))),
            security=sec,
            hidden=hidden,
        ))

    for line in text.splitlines():
        m_bss = re.match(r"^BSS\s+([0-9a-fA-F:]{17})\b", line)
        if m_bss:
            flush()
            cur = {"bssid": m_bss.group(1)}
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.startswith("freq:"):
            val = s.split(":", 1)[1].strip()
            try:
                cur["freq"] = float(val)
            except ValueError:
                pass
        elif s.startswith("signal:"):
            m_sig = re.search(r"(-?\d+(?:\.\d+)?)\s*dBm", s)
            if m_sig:
                cur["rssi"] = float(m_sig.group(1))
        elif s.startswith("SSID:"):
            cur["ssid"] = s.split(":", 1)[1].strip()
        elif s.startswith("capability:") and "Privacy" in s:
            cur["privacy"] = True
        elif s.startswith("DS Parameter set: channel"):
            m_ch = re.search(r"channel\s+(\d+)", s)
            if m_ch:
                cur["channel"] = int(m_ch.group(1))
        elif s.startswith("RSN:"):
            cur["rsn"] = True
        elif s.startswith("WPA:"):
            cur["wpa"] = True
        elif "Authentication suites:" in s:
            if "SAE" in s:
                cur["sae"] = True
            if "802.1X" in s:
                cur["eap"] = True
    flush()
    aps.sort(key=lambda a: a.rssi_dbm, reverse=True)
    return aps


def _split_nmcli_escaped(line: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    esc = False
    for ch in line:
        if esc:
            buf.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def parse_nmcli_wifi(text: str) -> list[WifiAp]:
    """Parse `nmcli -t -f BSSID,SSID,CHAN,FREQ,SIGNAL,SECURITY dev wifi list` output."""
    aps: list[WifiAp] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        fields = _split_nmcli_escaped(line)
        if len(fields) < 6:
            continue
        bssid, ssid, chan_s, freq_s, sig_s, sec_s = fields[:6]
        if not re.fullmatch(r"[0-9a-fA-F:]{17}", bssid.strip()):
            continue
        m_freq = re.search(r"(\d+)", freq_s)
        freq = int(m_freq.group(1)) if m_freq else 0
        try:
            ch = int(chan_s.strip())
        except ValueError:
            ch = freq_to_channel(freq)
        try:
            sig = max(0, min(100, int(sig_s.strip())))
        except ValueError:
            sig = 0
        rssi = int(round(-100 + sig * 0.5))
        hidden = _is_hidden_ssid(ssid)
        aps.append(WifiAp(
            bssid=bssid.strip().upper(),
            ssid="" if hidden else ssid,
            channel=ch,
            freq_mhz=freq,
            rssi_dbm=rssi,
            security=normalize_security(sec_s),
            hidden=hidden,
        ))
    aps.sort(key=lambda a: a.rssi_dbm, reverse=True)
    return aps


def parse_iw_dev(text: str) -> list[MonitorInterface]:
    """Parse `iw dev` output and return detected interfaces (flagging monitor mode)."""
    out: list[MonitorInterface] = []
    phy = ""
    cur: dict | None = None

    def flush():
        if cur and cur.get("name"):
            out.append(MonitorInterface(
                name=cur["name"],
                phy=cur.get("phy", ""),
                iface_type=cur.get("type", "unknown"),
                channel=cur.get("channel"),
            ))

    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("phy#"):
            phy = s
        elif s.startswith("Interface "):
            flush()
            cur = {"name": s.split(None, 1)[1].strip(), "phy": phy}
        elif cur is not None:
            if s.startswith("type "):
                cur["type"] = s.split(None, 1)[1].strip().lower()
            elif s.startswith("channel "):
                m_ch = re.match(r"channel\s+(\d+)", s)
                if m_ch:
                    cur["channel"] = int(m_ch.group(1))
    flush()
    return out


def monitor_interfaces(text: str) -> list[MonitorInterface]:
    return [i for i in parse_iw_dev(text) if i.iface_type == "monitor"]


def parse_bluetoothctl_devices(text: str) -> list[BleDevice]:
    """Parse `bluetoothctl devices` or concatenated `bluetoothctl info` blocks."""
    devices: dict[str, BleDevice] = {}
    cur_mac: str | None = None
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for raw in text.splitlines():
        s = raw.strip()
        m_dev = re.match(r"^Device\s+([0-9A-Fa-f:]{17})(?:\s+(.*))?$", s)
        if m_dev:
            mac = m_dev.group(1).upper()
            name = (m_dev.group(2) or "").strip()
            existing = devices.get(mac)
            if existing:
                if name and not existing.name:
                    existing.name = name
            else:
                devices[mac] = BleDevice(mac=mac, name=name or mac, rssi_dbm=None, seen_at=now)
            cur_mac = mac
            continue
        if cur_mac:
            m_name = re.match(r"^(?:Alias|Name):\s+(.+)$", s)
            if m_name:
                val = m_name.group(1).strip()
                if val and devices[cur_mac].name == cur_mac:
                    devices[cur_mac].name = val
            m_rssi = re.search(r"RSSI:\s*(?:0x[0-9a-fA-F]+\s*\()?(-?\d+)", s)
            if m_rssi:
                devices[cur_mac].rssi_dbm = int(m_rssi.group(1))
    result = list(devices.values())
    result.sort(key=lambda d: (d.rssi_dbm is None, -(d.rssi_dbm or -120), d.name.lower()))
    return result


def score_channels(aps: list[WifiAp]) -> list[ChannelLoad]:
    """Compute channel congestion score (0-100) with 2.4 GHz adjacent-channel overlap weighting."""
    if not aps:
        return []
    buckets: dict[tuple[str, int], list[WifiAp]] = {}
    for ap in aps:
        if ap.channel <= 0:
            continue
        key = (channel_band(ap.freq_mhz, ap.channel), ap.channel)
        buckets.setdefault(key, []).append(ap)

    loads: list[ChannelLoad] = []
    for (band, ch), group in sorted(buckets.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        strongest = max(a.rssi_dbm for a in group)
        weight = 0.0
        for ap in aps:
            ap_band = channel_band(ap.freq_mhz, ap.channel)
            if ap_band != band or ap.channel <= 0:
                continue
            strength = max(0.1, min(1.0, (ap.rssi_dbm + 100) / 60.0))
            if ap.channel == ch:
                weight += strength * 22.0
            elif band == "2.4GHz" and abs(ap.channel - ch) <= 4:
                overlap = 1.0 - abs(ap.channel - ch) / 5.0
                weight += strength * overlap * 12.0
        loads.append(ChannelLoad(
            band=band,
            channel=ch,
            count=len(group),
            strongest_dbm=strongest,
            score=max(0, min(100, int(round(weight)))),
        ))
    return loads


def build_baseline(site: str, aps: list[WifiAp], ble_devices: list[BleDevice]) -> dict:
    """Create Android KaeruRecon-compatible site baseline JSON (version=1)."""
    return {
        "version": BASELINE_VERSION,
        "site": (site or "default").strip()[:64],
        "saved_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "wifi": [
            {
                "bssid": ap.bssid.upper(),
                "ssid": ap.ssid,
                "band": channel_band(ap.freq_mhz, ap.channel).replace("GHz", " GHz"),
                "channel": ap.channel,
                "freq_mhz": ap.freq_mhz,
                "rssi": ap.rssi_dbm,
                "security": normalize_security(ap.security),
                "hidden": bool(ap.hidden),
            }
            for ap in aps
        ],
        "ble": [
            {
                "address": dev.mac.upper(),
                "name": dev.name,
                "rssi": -90 if dev.rssi_dbm is None else dev.rssi_dbm,
                "seenCount": 1,
                "seen_at": dev.seen_at,
            }
            for dev in ble_devices
        ],
    }


def validate_baseline(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("version") != BASELINE_VERSION:
        raise ValueError("Unsupported baseline format (expected version=1)")
    if not all(isinstance(data.get(k), list) and all(isinstance(x, dict) for x in data[k]) for k in ("wifi", "ble")):
        raise ValueError("Baseline must contain wifi and ble lists")
    return data


def save_baseline(path: Path | str, data: dict) -> Path:
    validate_baseline(data)
    target = Path(path)
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, target)
    return target


def load_baseline(path: Path | str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_baseline(data)


def diff_baseline(baseline: dict, aps: list[WifiAp], ble_devices: list[BleDevice]) -> BaselineDiff:
    """Compare live Wi-Fi/BLE scan against a saved site baseline."""
    validate_baseline(baseline)
    base_by_bssid = {str(w.get("bssid", "")).upper(): w for w in baseline["wifi"] if w.get("bssid")}
    base_by_ssid: dict[str, list[dict]] = {}
    for w in baseline["wifi"]:
        ssid = str(w.get("ssid", ""))
        if ssid:
            base_by_ssid.setdefault(ssid, []).append(w)
    # Android writes "address"; Linux wrote "mac" before the two formats were made the same.
    base_ble = {str(b.get("address") or b.get("mac")).upper() for b in baseline["ble"] if b.get("address") or b.get("mac")}

    rogue_aps: list[dict] = []
    downgrades: list[dict] = []
    hidden_new: list[dict] = []
    seen_bssids: set[str] = set()

    for ap in aps if base_by_bssid else []:
        bssid = ap.bssid.upper()
        seen_bssids.add(bssid)
        cur_rank = security_rank(ap.security)
        if bssid in base_by_bssid:
            old = base_by_bssid[bssid]
            old_sec = normalize_security(str(old.get("security", "OPEN")))
            if cur_rank < security_rank(old_sec):
                downgrades.append({
                    **asdict(ap),
                    "reason": f"Security downgraded {old_sec} -> {normalize_security(ap.security)}",
                    "baseline_security": old_sec,
                })
            continue
        if ap.hidden:
            hidden_new.append({**asdict(ap), "reason": "New hidden AP"})
        elif ap.ssid in base_by_ssid:
            expected_max = max(security_rank(str(x.get("security", "OPEN"))) for x in base_by_ssid[ap.ssid])
            reason = "Unknown BSSID broadcasting baseline SSID (possible evil twin)"
            rogue_aps.append({**asdict(ap), "reason": reason})
            if cur_rank < expected_max:
                downgrades.append({
                    **asdict(ap),
                    "reason": f"Rogue BSSID for {ap.ssid} has weaker security ({normalize_security(ap.security)})",
                })
        else:
            rogue_aps.append({**asdict(ap), "reason": "New AP not in baseline"})

    missing_aps = [w for bssid, w in base_by_bssid.items() if bssid not in seen_bssids]

    known_ble: list[dict] = []
    new_ble: list[dict] = []
    for dev in ble_devices:
        mac = dev.mac.upper()
        if mac in base_ble:
            known_ble.append(asdict(dev))
        elif base_ble:      # a baseline without Bluetooth says nothing about these
            new_ble.append(asdict(dev))

    return BaselineDiff(
        rogue_aps=rogue_aps,
        downgrades=downgrades,
        hidden_new=hidden_new,
        missing_aps=missing_aps,
        known_ble=known_ble,
        new_ble=new_ble,
    )


def _run(args: list[str], timeout: int = 12) -> tuple[int, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def detect_monitor_interfaces() -> list[MonitorInterface]:
    if not shutil.which("iw"):
        return []
    rc, out = _run(["iw", "dev"], timeout=6)
    return monitor_interfaces(out) if rc == 0 else []


def scan_wifi(iface: str | None = None) -> tuple[str, list[WifiAp]]:
    """Run live Wi-Fi scan via `iw` (preferred) or `nmcli` fallback."""
    if iface and (iface.startswith("-") or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", iface)):
        raise ValueError("Invalid Wi-Fi interface name")
    if shutil.which("iw"):
        dev = iface
        if not dev:
            rc, out = _run(["iw", "dev"], timeout=6)
            ifaces = parse_iw_dev(out) if rc == 0 else []
            managed = [i.name for i in ifaces if i.iface_type in ("managed", "monitor")]
            dev = managed[0] if managed else ""
        if dev:
            rc, out = _run(["iw", "dev", dev, "scan"], timeout=15)
            if rc == 0 and out.strip():
                return f"iw:{dev}", parse_iw_scan(out)
    if shutil.which("nmcli"):
        rc, out = _run([
            "nmcli", "-t", "-f", "BSSID,SSID,CHAN,FREQ,SIGNAL,SECURITY",
            "dev", "wifi", "list", "--rescan", "yes",
        ], timeout=15)
        if rc == 0:
            return "nmcli", parse_nmcli_wifi(out)
    return "unavailable", []


def scan_ble() -> tuple[str, list[BleDevice]]:
    if not shutil.which("bluetoothctl"):
        return "unavailable", []
    rc, out = _run(["bluetoothctl", "devices"], timeout=8)
    if rc != 0:
        return "bluetoothctl", []
    return "bluetoothctl", parse_bluetoothctl_devices(out)


@dataclass
class AnomalyReport:
    generated_utc: str
    site: str
    evil_twins: list[dict]
    downgrades: list[dict]
    hidden_aps: list[dict]
    rogue_aps: list[dict]
    persistent_trackers: list[dict]
    window_count: int = 1

    @property
    def total_anomalies(self) -> int:
        return (
            len(self.evil_twins)
            + len(self.downgrades)
            + len(self.hidden_aps)
            + len(self.rogue_aps)
            + len(self.persistent_trackers)
        )

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "generated_utc": self.generated_utc,
            "site": self.site,
            "window_count": self.window_count,
            "summary": {
                "evil_twins": len(self.evil_twins),
                "downgrades": len(self.downgrades),
                "hidden_aps": len(self.hidden_aps),
                "rogue_aps": len(self.rogue_aps),
                "persistent_trackers": len(self.persistent_trackers),
                "total": self.total_anomalies,
            },
            "evil_twins": self.evil_twins,
            "downgrades": self.downgrades,
            "hidden_aps": self.hidden_aps,
            "rogue_aps": self.rogue_aps,
            "persistent_trackers": self.persistent_trackers,
        }


def _ble_tracker_key(dev: BleDevice) -> str:
    if dev.fingerprint and dev.fingerprint.strip():
        return "fp:" + dev.fingerprint.strip().lower()
    return "mac:" + dev.mac.strip().upper()


def _utc_iso(ts: float | None = None) -> str:
    dt = datetime.datetime.fromtimestamp(time.time() if ts is None else ts, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class AnomalyWatcher:
    """Continuous baseline diffing and persistent BLE tracker detection across distinct windows."""

    def __init__(
        self,
        baseline: dict | None = None,
        *,
        site: str = "default",
        min_windows: int = 3,
        min_window_gap_sec: float = 60.0,
    ):
        if min_windows < 2:
            raise ValueError("min_windows must be >= 2")
        if min_window_gap_sec <= 0:
            raise ValueError("min_window_gap_sec must be > 0")
        self.baseline = validate_baseline(baseline) if baseline is not None else None
        self.site = str((self.baseline or {}).get("site") or site or "default").strip()[:64]
        self.min_windows = int(min_windows)
        self.min_window_gap_sec = float(min_window_gap_sec)
        self._seen_windows: set[str] = set()
        self._ble_history: dict[str, dict] = {}
        self._known_ble_macs: set[str] = set()
        if self.baseline is not None:
            self._known_ble_macs = {
                str(b.get("address") or b.get("mac")).upper()
                for b in self.baseline["ble"]
                if b.get("address") or b.get("mac")
            }

    def set_baseline(self, baseline: dict | None) -> None:
        self.baseline = validate_baseline(baseline) if baseline is not None else None
        if self.baseline is not None:
            self.site = str(self.baseline.get("site") or self.site).strip()[:64]
            self._known_ble_macs = {
                str(b.get("address") or b.get("mac")).upper()
                for b in self.baseline["ble"]
                if b.get("address") or b.get("mac")
            }
        else:
            self._known_ble_macs = set()

    def _detect_evil_twins_no_baseline(self, aps: list[WifiAp]) -> tuple[list[dict], list[dict], list[dict]]:
        by_ssid: dict[str, list[WifiAp]] = {}
        hidden_aps: list[dict] = []
        for ap in aps:
            if ap.hidden:
                hidden_aps.append({**asdict(ap), "reason": "Hidden SSID observed"})
            else:
                by_ssid.setdefault(ap.ssid, []).append(ap)

        evil_twins: list[dict] = []
        downgrades: list[dict] = []
        for ssid, group in by_ssid.items():
            if len(group) < 2:
                continue
            ranks = {ap.bssid.upper(): security_rank(ap.security) for ap in group}
            max_rank = max(ranks.values())
            min_rank = min(ranks.values())
            if min_rank < max_rank:
                for ap in group:
                    r = ranks[ap.bssid.upper()]
                    if r < max_rank:
                        entry = {
                            **asdict(ap),
                            "reason": f"Evil twin candidate: mixed security on SSID '{ssid}' ({normalize_security(ap.security)})",
                        }
                        evil_twins.append(entry)
                        downgrades.append(entry)
        return evil_twins, downgrades, hidden_aps

    def observe(
        self,
        aps: list[WifiAp],
        ble_devices: list[BleDevice],
        *,
        timestamp: float | None = None,
        window_id: str | None = None,
        location: str = "",
    ) -> AnomalyReport:
        ts = time.time() if timestamp is None else float(timestamp)
        loc = (location or "").strip()[:64]
        if window_id is not None and str(window_id).strip():
            wid = str(window_id).strip()[:64]
        else:
            bucket = int(ts // self.min_window_gap_sec)
            wid = f"{bucket}:{loc}" if loc else f"t:{bucket}"
        self._seen_windows.add(wid)
        ts_iso = _utc_iso(ts)

        # Update BLE sliding-window history.
        for dev in ble_devices:
            mac = dev.mac.upper()
            if mac in self._known_ble_macs:
                continue
            key = _ble_tracker_key(dev)
            rec = self._ble_history.setdefault(key, {
                "key": key,
                "macs": set(),
                "names": set(),
                "windows": set(),
                "locations": set(),
                "first_seen": ts_iso,
                "last_seen": ts_iso,
                "rssi_min": dev.rssi_dbm,
                "rssi_max": dev.rssi_dbm,
            })
            rec["macs"].add(mac)
            if dev.name:
                rec["names"].add(dev.name)
            rec["windows"].add(wid)
            if loc:
                rec["locations"].add(loc)
            rec["last_seen"] = ts_iso
            if dev.rssi_dbm is not None:
                rec["rssi_min"] = dev.rssi_dbm if rec["rssi_min"] is None else min(rec["rssi_min"], dev.rssi_dbm)
                rec["rssi_max"] = dev.rssi_dbm if rec["rssi_max"] is None else max(rec["rssi_max"], dev.rssi_dbm)

        persistent_trackers: list[dict] = []
        for rec in self._ble_history.values():
            win_count = len(rec["windows"])
            if win_count >= self.min_windows:
                loc_list = sorted(rec["locations"])
                persistent_trackers.append({
                    "key": rec["key"],
                    "macs": sorted(rec["macs"]),
                    "names": sorted(rec["names"]),
                    "window_count": win_count,
                    "windows": sorted(rec["windows"]),
                    "locations": loc_list,
                    "first_seen": rec["first_seen"],
                    "last_seen": rec["last_seen"],
                    "rssi_min": rec["rssi_min"],
                    "rssi_max": rec["rssi_max"],
                    "reason": (
                        f"Persistent BLE tracker across {win_count} windows"
                        + (f" ({len(loc_list)} locations)" if len(loc_list) > 1 else "")
                    ),
                })
        persistent_trackers.sort(key=lambda t: (-t["window_count"], t["key"]))

        if self.baseline is not None:
            diff = diff_baseline(self.baseline, aps, ble_devices)
            evil_twins = [r for r in diff.rogue_aps if "evil twin" in r.get("reason", "").lower()]
            evil_bssids = {r.get("bssid", "").upper() for r in evil_twins}
            rogue_only = [r for r in diff.rogue_aps if r.get("bssid", "").upper() not in evil_bssids]
            # Also promote known-BSSID security downgrades into evil_twins alert list if not already there.
            for d in diff.downgrades:
                b = d.get("bssid", "").upper()
                if b not in evil_bssids:
                    evil_twins.append(d)
                    evil_bssids.add(b)
            downgrades = diff.downgrades
            hidden_aps = diff.hidden_new
        else:
            evil_twins, downgrades, hidden_aps = self._detect_evil_twins_no_baseline(aps)
            rogue_only = []

        return AnomalyReport(
            generated_utc=ts_iso,
            site=self.site,
            evil_twins=evil_twins,
            downgrades=downgrades,
            hidden_aps=hidden_aps,
            rogue_aps=rogue_only,
            persistent_trackers=persistent_trackers,
            window_count=len(self._seen_windows),
        )


def _import_casebook():
    try:
        import kaeru_casebook  # type: ignore
        return kaeru_casebook
    except ImportError:
        lib_dir = str(Path(__file__).resolve().parent)
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import kaeru_casebook  # type: ignore
        return kaeru_casebook


def _default_case_id(prefix: str, label: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", label or "default").strip("-")[:24] or "default"
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{safe}-{stamp}"


def export_anomalies_kcase_bytes(
    report: AnomalyReport | dict,
    passphrase: str,
    *,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> bytes:
    """Serialize a recon anomaly report into an encrypted `.kcase` byte blob."""
    cb = _import_casebook()
    data = report.to_dict() if isinstance(report, AnomalyReport) else dict(report)
    payload = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    cid = case_id or _default_case_id("recon", str(data.get("site") or "site"))
    item: dict = {"kind": "recon_baseline", "path": "recon/anomalies.json", "data": payload}
    if lat is not None:
        item["lat"] = float(lat)
    if lon is not None:
        item["lon"] = float(lon)
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    return cb.pack_casebook_bytes(cid, [item], passphrase, origin=origin, iterations=iters)


def export_anomalies_kcase(
    dest_path: Path | str,
    report: AnomalyReport | dict,
    passphrase: str,
    *,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> Path:
    """Write a recon anomaly report into an encrypted `.kcase` archive (0600, atomic, no symlinks)."""
    cb = _import_casebook()
    data = report.to_dict() if isinstance(report, AnomalyReport) else dict(report)
    payload = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    cid = case_id or _default_case_id("recon", str(data.get("site") or "site"))
    item: dict = {"kind": "recon_baseline", "path": "recon/anomalies.json", "data": payload}
    if lat is not None:
        item["lat"] = float(lat)
    if lon is not None:
        item["lon"] = float(lon)
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    return cb.pack_casebook(dest_path, cid, [item], passphrase, origin=origin, iterations=iters)


# ------------------------------------------------------------ Incident Timeline & Correlation

_GLYPH_NONE = "NONE"
_GLYPH_EVIL_TWIN = "EVIL_TWIN"
_GLYPH_BLE_TRACKER = "BLE_TRACKER"
_GLYPH_RF_ANOMALY = "RF_ANOMALY"


def _parse_iso_epoch(raw: str | float | int | None) -> float:
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s:
        return 0.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _severity_level(score: int) -> str:
    if score >= 75:
        return "CRITICAL"
    if score >= 50:
        return "HIGH"
    if score >= 25:
        return "MEDIUM"
    return "LOW"


@dataclass(frozen=True)
class IncidentEvent:
    timestamp_utc: str
    epoch_sec: float
    signal_class: str  # "wifi" | "ble" | "rf"
    kind: str          # "evil_twin" | "downgrade" | "hidden_ap" | "rogue_ap" | "ble_tracker" | "rf_burst" | "rf_floor_jump"
    severity: int
    summary: str
    detail: str = ""
    glyph_alert: str = _GLYPH_NONE

    def to_dict(self) -> dict:
        return {
            "timestamp_utc": self.timestamp_utc,
            "epoch_sec": round(self.epoch_sec, 3),
            "signal_class": self.signal_class,
            "kind": self.kind,
            "severity": self.severity,
            "summary": self.summary,
            "detail": self.detail,
            "glyph_alert": self.glyph_alert,
        }


@dataclass(frozen=True)
class IncidentCluster:
    window_start_utc: str
    window_end_utc: str
    events: list[IncidentEvent]
    signal_classes: list[str]
    score: int
    level: str
    recommended_glyph: str
    correlation_note: str

    def to_dict(self) -> dict:
        return {
            "window_start_utc": self.window_start_utc,
            "window_end_utc": self.window_end_utc,
            "signal_classes": self.signal_classes,
            "score": self.score,
            "level": self.level,
            "recommended_glyph": self.recommended_glyph,
            "correlation_note": self.correlation_note,
            "event_count": len(self.events),
            "events": [e.to_dict() for e in self.events],
        }


@dataclass(frozen=True)
class IncidentTimeline:
    generated_utc: str
    site: str
    window_sec: float
    clusters: list[IncidentCluster]
    total_events: int
    multi_class_hits: int
    composite_score: int
    composite_level: str
    recommended_glyph: str

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "generated_utc": self.generated_utc,
            "site": self.site,
            "window_sec": self.window_sec,
            "summary": {
                "total_events": self.total_events,
                "cluster_count": len(self.clusters),
                "multi_class_hits": self.multi_class_hits,
                "composite_score": self.composite_score,
                "composite_level": self.composite_level,
                "recommended_glyph": self.recommended_glyph,
            },
            "clusters": [c.to_dict() for c in self.clusters],
        }


def _recommended_glyph_for_events(events: list[IncidentEvent], level: str) -> str:
    kinds = {e.kind for e in events}
    if "evil_twin" in kinds or "downgrade" in kinds:
        return _GLYPH_EVIL_TWIN
    if "ble_tracker" in kinds:
        return _GLYPH_BLE_TRACKER
    if "rf_burst" in kinds or "rf_floor_jump" in kinds:
        return _GLYPH_RF_ANOMALY
    if ("rogue_ap" in kinds or "hidden_ap" in kinds) and level in ("HIGH", "CRITICAL"):
        return _GLYPH_EVIL_TWIN
    return _GLYPH_NONE


def correlate_incidents(
    recon_report: AnomalyReport | dict | None = None,
    rf_events: list | None = None,
    *,
    window_sec: float = 120.0,
    site: str = "default",
    generated_utc: str | None = None,
) -> IncidentTimeline:
    """Correlate Wi-Fi, BLE, and RF anomaly events into a scored UTC incident timeline."""
    if window_sec <= 0:
        raise ValueError("window_sec must be > 0")
    events: list[IncidentEvent] = []
    effective_site = str(site or "default").strip()[:64] or "default"

    if recon_report is not None:
        rep = recon_report.to_dict() if isinstance(recon_report, AnomalyReport) else dict(recon_report)
        effective_site = str(rep.get("site") or effective_site).strip()[:64] or effective_site
        base_ts = str(rep.get("generated_utc") or _utc_iso())
        base_epoch = _parse_iso_epoch(base_ts)

        for item in rep.get("evil_twins") or []:
            ssid = str(item.get("ssid") or item.get("bssid") or "AP")
            events.append(IncidentEvent(
                timestamp_utc=str(item.get("timestamp_utc") or base_ts),
                epoch_sec=_parse_iso_epoch(item.get("timestamp_utc") or base_ts) or base_epoch,
                signal_class="wifi",
                kind="evil_twin",
                severity=55,
                summary=f"Evil twin / downgrade on {ssid}",
                detail=str(item.get("reason") or ""),
                glyph_alert=_GLYPH_EVIL_TWIN,
            ))
        evil_bssids = {str(x.get("bssid") or "").upper() for x in (rep.get("evil_twins") or []) if x.get("bssid")}
        for item in rep.get("downgrades") or []:
            bssid = str(item.get("bssid") or "").upper()
            if bssid and bssid in evil_bssids:
                continue
            ssid = str(item.get("ssid") or bssid or "AP")
            events.append(IncidentEvent(
                timestamp_utc=str(item.get("timestamp_utc") or base_ts),
                epoch_sec=_parse_iso_epoch(item.get("timestamp_utc") or base_ts) or base_epoch,
                signal_class="wifi",
                kind="downgrade",
                severity=50,
                summary=f"Security downgrade on {ssid}",
                detail=str(item.get("reason") or ""),
                glyph_alert=_GLYPH_EVIL_TWIN,
            ))
        for item in rep.get("hidden_aps") or []:
            bssid = str(item.get("bssid") or "hidden")
            events.append(IncidentEvent(
                timestamp_utc=str(item.get("timestamp_utc") or base_ts),
                epoch_sec=_parse_iso_epoch(item.get("timestamp_utc") or base_ts) or base_epoch,
                signal_class="wifi",
                kind="hidden_ap",
                severity=25,
                summary=f"Hidden AP {bssid}",
                detail=str(item.get("reason") or ""),
                glyph_alert=_GLYPH_NONE,
            ))
        for item in rep.get("rogue_aps") or []:
            label = str(item.get("ssid") or item.get("bssid") or "AP")
            events.append(IncidentEvent(
                timestamp_utc=str(item.get("timestamp_utc") or base_ts),
                epoch_sec=_parse_iso_epoch(item.get("timestamp_utc") or base_ts) or base_epoch,
                signal_class="wifi",
                kind="rogue_ap",
                severity=35,
                summary=f"Rogue / new AP {label}",
                detail=str(item.get("reason") or ""),
                glyph_alert=_GLYPH_NONE,
            ))
        for item in rep.get("persistent_trackers") or []:
            ts = str(item.get("last_seen") or base_ts)
            names = item.get("names") or []
            label = ", ".join(str(n) for n in names if n) or str(item.get("key") or "tracker")
            events.append(IncidentEvent(
                timestamp_utc=ts,
                epoch_sec=_parse_iso_epoch(ts) or base_epoch,
                signal_class="ble",
                kind="ble_tracker",
                severity=50,
                summary=f"Persistent BLE tracker: {label}",
                detail=str(item.get("reason") or ""),
                glyph_alert=_GLYPH_BLE_TRACKER,
            ))

    for raw_rf in rf_events or []:
        ev = asdict(raw_rf) if hasattr(raw_rf, "__dataclass_fields__") else dict(raw_rf)
        ts = str(ev.get("timestamp_utc") or _utc_iso())
        kind = "rf_floor_jump" if str(ev.get("kind") or "") == "floor_jump" else "rf_burst"
        sev = 48 if kind == "rf_floor_jump" else 40
        band = str(ev.get("band") or "RF")
        delta = float(ev.get("delta_db") or 0.0)
        events.append(IncidentEvent(
            timestamp_utc=ts,
            epoch_sec=_parse_iso_epoch(ts),
            signal_class="rf",
            kind=kind,
            severity=sev,
            summary=f"RF {kind.replace('rf_', '')} on {band} (+{delta:.1f} dB)",
            detail=f"{ev.get('freq_hz', 0)} Hz @ {ev.get('power_db', 0)} dBFS",
            glyph_alert=_GLYPH_RF_ANOMALY,
        ))

    events.sort(key=lambda e: (e.epoch_sec, e.signal_class, e.kind, e.summary))

    clusters: list[IncidentCluster] = []
    if events:
        cur: list[IncidentEvent] = [events[0]]
        for ev in events[1:]:
            if (ev.epoch_sec - cur[-1].epoch_sec) <= window_sec:
                cur.append(ev)
            else:
                clusters.append(_score_cluster(cur))
                cur = [ev]
        clusters.append(_score_cluster(cur))

    multi_hits = sum(1 for c in clusters if len(c.signal_classes) >= 2)
    comp_score = max((c.score for c in clusters), default=0)
    comp_level = _severity_level(comp_score)
    top_glyph = _recommended_glyph_for_events(events, comp_level) if events else _GLYPH_NONE
    gen = generated_utc or _utc_iso()
    return IncidentTimeline(
        generated_utc=gen,
        site=effective_site,
        window_sec=float(window_sec),
        clusters=clusters,
        total_events=len(events),
        multi_class_hits=multi_hits,
        composite_score=comp_score,
        composite_level=comp_level,
        recommended_glyph=top_glyph,
    )


def _score_cluster(events: list[IncidentEvent]) -> IncidentCluster:
    classes = sorted({e.signal_class for e in events})
    base = max(e.severity for e in events)
    extra = min(20, max(0, len(events) - 1) * 5)
    boost = 35 if len(classes) >= 3 else 20 if len(classes) == 2 else 0
    score = max(0, min(100, base + extra + boost))
    level = _severity_level(score)
    glyph = _recommended_glyph_for_events(events, level)
    if len(classes) >= 2:
        note = f"Correlated multi-signal incident ({' + '.join(c.upper() for c in classes)})"
    else:
        note = f"Single-class {classes[0].upper()} cluster ({len(events)} event(s))"
    return IncidentCluster(
        window_start_utc=events[0].timestamp_utc,
        window_end_utc=events[-1].timestamp_utc,
        events=events,
        signal_classes=classes,
        score=score,
        level=level,
        recommended_glyph=glyph,
        correlation_note=note,
    )


def export_timeline_kcase_bytes(
    timeline: IncidentTimeline | dict,
    passphrase: str,
    *,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
) -> bytes:
    """Serialize a correlated tactical incident timeline into an encrypted `.kcase` blob."""
    cb = _import_casebook()
    data = timeline.to_dict() if isinstance(timeline, IncidentTimeline) else dict(timeline)
    payload = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    cid = case_id or _default_case_id("timeline", str(data.get("site") or "site"))
    item: dict = {"kind": "recon_baseline", "path": "recon/timeline.json", "data": payload}
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    return cb.pack_casebook_bytes(cid, [item], passphrase, origin=origin, iterations=iters)


def export_timeline_kcase(
    dest_path: Path | str,
    timeline: IncidentTimeline | dict,
    passphrase: str,
    *,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
) -> Path:
    """Write a correlated tactical incident timeline into an encrypted `.kcase` bundle (0600, atomic)."""
    cb = _import_casebook()
    data = timeline.to_dict() if isinstance(timeline, IncidentTimeline) else dict(timeline)
    payload = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    cid = case_id or _default_case_id("timeline", str(data.get("site") or "site"))
    item: dict = {"kind": "recon_baseline", "path": "recon/timeline.json", "data": payload}
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    return cb.pack_casebook(dest_path, cid, [item], passphrase, origin=origin, iterations=iters)


# ------------------------------------------------------------ Curated OUI Vendor & Channel Congestion Risk

CURATED_OUI_TABLE: dict[str, tuple[str, bool]] = {
    # (Vendor label, rogue_risk)
    "24:0A:C4": ("Espressif", True),
    "30:AE:A4": ("Espressif", True),
    "84:CC:A8": ("Espressif", True),
    "A4:CF:12": ("Espressif", True),
    "EC:FA:BC": ("Espressif", True),
    "00:C0:CA": ("Alfa Network", True),
    "00:13:37": ("Hak5 / Pineapple", True),
    "80:E1:26": ("Flipper Devices", True),
    "80:E1:27": ("Flipper Devices", True),
    "B8:27:EB": ("Raspberry Pi", True),
    "DC:A6:32": ("Raspberry Pi", True),
    "E4:5F:01": ("Raspberry Pi", True),
    "D8:3A:DD": ("Raspberry Pi", True),
    "04:18:D6": ("Ubiquiti", False),
    "18:E8:29": ("Ubiquiti", False),
    "78:8A:20": ("Ubiquiti", False),
    "F0:9F:C2": ("Ubiquiti", False),
    "00:1B:D5": ("Cisco", False),
    "00:26:99": ("Cisco", False),
    "58:BF:EA": ("Cisco", False),
    "F4:CF:E2": ("Cisco", False),
    "00:1C:B3": ("Apple", False),
    "3C:15:C2": ("Apple", False),
    "F0:18:98": ("Apple", False),
    "3C:5A:B4": ("Google", False),
    "54:60:09": ("Google", False),
    "F4:F5:D8": ("Google", False),
    "2C:BE:EB": ("Nothing", False),
    "A0:A2:3C": ("Nothing", False),
}


def classify_mac_oui(mac: str) -> dict:
    """Classify a MAC/BSSID for locally-administered randomization bit (0x02), vendor, and rogue hardware risk."""
    raw = str(mac or "").strip().upper().replace("-", ":")
    parts = raw.split(":")
    if len(parts) < 3 or any(not re.fullmatch(r"[0-9A-F]{2}", p) for p in parts[:3]):
        return {"oui": "", "vendor": "Unknown", "locally_administered": False, "rogue_risk": False}
    first_octet = int(parts[0], 16)
    locally_admin = bool(first_octet & 0x02)
    oui = ":".join(parts[:3])
    hit = CURATED_OUI_TABLE.get(oui)
    if hit is not None:
        vendor, rogue = hit
    elif locally_admin:
        vendor, rogue = "Locally Administered (Randomized)", False
    else:
        vendor, rogue = "Unknown", False
    return {
        "oui": oui,
        "vendor": vendor,
        "locally_administered": locally_admin,
        "rogue_risk": rogue,
    }


def analyze_channel_risk(aps: list[WifiAp]) -> dict:
    """Analyze 2.4/5 GHz channel congestion & overlap risk and recommend cleanest channels."""
    loads = score_channels(aps)
    by_key = {(l.band, l.channel): l for l in loads}
    channels_24: dict[int, int] = {}
    for ch in (1, 6, 11):
        # Include adjacent-channel overlap from nearby APs within 4 channels
        weight = 0.0
        for ap in aps:
            if channel_band(ap.freq_mhz, ap.channel) != "2.4GHz" or ap.channel <= 0:
                continue
            diff = abs(ap.channel - ch)
            if diff <= 4:
                strength = max(0.1, min(1.0, (ap.rssi_dbm + 100) / 60.0))
                overlap = 1.0 if diff == 0 else (1.0 - diff / 5.0) * 0.65
                weight += strength * overlap * 24.0
        channels_24[ch] = max(0, min(100, int(round(weight))))
    best_24 = min(channels_24, key=lambda c: (channels_24[c], c))

    cands_5 = [36, 40, 44, 48, 149, 153, 157, 161]
    channels_5 = {ch: (by_key[("5GHz", ch)].score if ("5GHz", ch) in by_key else 0) for ch in cands_5}
    best_5 = min(channels_5, key=lambda c: (channels_5[c], c))

    max_score = max((l.score for l in loads), default=0)
    level = "HIGH" if max_score >= 70 else "MODERATE" if max_score >= 35 else "LOW"
    return {
        "max_score": max_score,
        "risk_level": level,
        "best_24ghz_channel": best_24,
        "best_5ghz_channel": best_5,
        "scores_24ghz": channels_24,
        "scores_5ghz": channels_5,
        "channel_loads": [asdict(l) for l in loads],
    }
