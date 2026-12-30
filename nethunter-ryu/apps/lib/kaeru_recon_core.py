# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for Kaeru Recon: Wi-Fi/BLE parsing, monitor detection, congestion, and baseline diffing."""
from dataclasses import asdict, dataclass
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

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
