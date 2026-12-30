# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for KaeruNet: visual firewall & live connection map.

Parses `/proc/net/{tcp,tcp6,udp,udp6}`, `ss -tunap`, and `nft list ruleset`,
classifies endpoints (`LOCAL`, `LAN`, `TOR`, `TRACKER`, `WAN`) with built-in
offline tracker heuristics, previews `nftables` / `kaeru-mode` rules, and
exports JSON summaries or synthetic PCAP-header metadata snapshots to `ryu_shared`.
"""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import time
from typing import Iterable, Sequence

# Endpoint classifications matching Android NetFlowParser.kt
CLASS_LOCAL = "LOCAL"
CLASS_LAN = "LAN"
CLASS_TOR = "TOR"
CLASS_TRACKER = "TRACKER"
CLASS_WAN = "WAN"

TCP_STATES = {
    "01": "ESTABLISHED",
    "02": "SYN_SENT",
    "03": "SYN_RECV",
    "04": "FIN_WAIT1",
    "05": "FIN_WAIT2",
    "06": "TIME_WAIT",
    "07": "CLOSE",
    "08": "CLOSE_WAIT",
    "09": "LAST_ACK",
    "0A": "LISTEN",
    "0B": "CLOSING",
    "0C": "NEW_SYN_RECV",
}

TOR_PORTS = frozenset({9001, 9030, 9040, 9050, 9051, 9053, 9150})

# Built-in offline tracker/telemetry/ad-tech IP prefixes & hostnames (no DNS required).
TRACKER_CIDRS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = tuple(
    ipaddress.ip_network(c)
    for c in (
        # Common ad/analytics/telemetry IPv4 ranges (offline heuristic subset)
        "172.217.0.0/16",    # Google / DoubleClick / Crashlytics edge
        "142.250.0.0/15",    # Google telemetry / Ads edge
        "216.58.192.0/19",   # Google analytics/ads
        "31.13.24.0/21",     # Meta / Facebook SDK
        "31.13.64.0/18",     # Meta / Facebook SDK
        "157.240.0.0/16",    # Meta / Facebook SDK
        "185.60.216.0/22",   # Meta telemetry
        "199.59.148.0/22",   # X / Twitter analytics
        "104.244.40.0/21",   # X / Twitter telemetry
        "52.94.224.0/19",    # Amazon ads / telemetry
        "54.239.16.0/20",    # Amazon mobile analytics
        "13.107.42.0/24",    # Microsoft telemetry
        "40.76.0.0/14",      # Microsoft Azure telemetry
        "23.200.0.0/13",     # Akamai tracking edge
        "198.41.128.0/17",   # Cloudflare telemetry/mixpanel edge
        "17.248.128.0/18",   # Apple telemetry
        "2607:f8b0::/32",    # Google IPv6 edge
        "2a03:2880::/32",    # Meta IPv6 edge
    )
)

TRACKER_PROCESS_HINTS: tuple[str, ...] = (
    "adservice",
    "doubleclick",
    "analytics",
    "telemetry",
    "crashlytics",
    "facebook",
    "meta.",
    "tiktok",
    "bytedance",
    "appsflyer",
    "adjust",
    "branch",
    "mixpanel",
    "amplitude",
    "sentry",
)


@dataclass(frozen=True)
class NetFlow:
    proto: str
    local_ip: str
    local_port: int
    remote_ip: str
    remote_port: int
    state: str
    uid: int
    inode: int
    process: str = ""
    pid: int | None = None
    classification: str = CLASS_WAN
    reason: str = ""
    rx_queue: int = 0
    tx_queue: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class NftRuleSummary:
    family: str
    table: str
    chain: str
    policy: str
    rule_count: int
    raw_rules: tuple[str, ...] = field(default_factory=tuple)


def _decode_ipv4_hex(hex_ip: str) -> str:
    """Decode little-endian 8-hex-char IPv4 address from /proc/net/tcp."""
    raw = bytes.fromhex(hex_ip)
    if len(raw) != 4:
        raise ValueError(f"invalid ipv4 hex: {hex_ip}")
    return str(ipaddress.IPv4Address(raw[::-1]))


def _decode_ipv6_hex(hex_ip: str) -> str:
    """Decode Linux /proc/net/tcp6 32-hex-char IPv6 address (four LE u32 words)."""
    raw = bytes.fromhex(hex_ip)
    if len(raw) != 16:
        raise ValueError(f"invalid ipv6 hex: {hex_ip}")
    # Linux prints each 32-bit group in host (little) endian order.
    be = b"".join(raw[i : i + 4][::-1] for i in range(0, 16, 4))
    addr = ipaddress.IPv6Address(be)
    if addr.ipv4_mapped is not None:
        return str(addr.ipv4_mapped)
    return str(addr)


def _parse_addr_port(token: str, is_v6: bool) -> tuple[str, int]:
    hex_ip, hex_port = token.split(":", 1)
    ip = _decode_ipv6_hex(hex_ip) if is_v6 else _decode_ipv4_hex(hex_ip)
    return ip, int(hex_port, 16)


def classify_endpoint(
    remote_ip: str,
    remote_port: int,
    process: str = "",
    local_port: int = 0,
    tracker_cidrs: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = TRACKER_CIDRS,
) -> tuple[str, str]:
    """Classify an endpoint into LOCAL, LAN, TOR, TRACKER, or WAN."""
    if remote_port in TOR_PORTS or local_port in TOR_PORTS:
        return CLASS_TOR, f"Tor port {remote_port or local_port}"

    clean_ip = remote_ip.strip().split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(clean_ip)
    except ValueError:
        return CLASS_WAN, "unparsed address"

    if addr.is_loopback or addr.is_unspecified:
        return CLASS_LOCAL, "loopback/wildcard"

    if addr.is_private or addr.is_link_local or addr.is_multicast:
        return CLASS_LAN, "RFC1918/link-local"

    proc_l = process.lower()
    for hint in TRACKER_PROCESS_HINTS:
        if hint in proc_l:
            return CLASS_TRACKER, f"process match: {hint}"

    if "tor" == proc_l or proc_l.endswith("/tor"):
        return CLASS_TOR, "process: tor"

    for net in tracker_cidrs:
        if addr.version == net.version and addr in net:
            return CLASS_TRACKER, f"offline tracker CIDR {net}"

    return CLASS_WAN, "external public endpoint"


def parse_proc_net_text(
    text: str,
    proto: str,
    uid_map: dict[int, str] | None = None,
    inode_map: dict[int, tuple[int, str]] | None = None,
) -> list[NetFlow]:
    """Parse contents of `/proc/net/{tcp,tcp6,udp,udp6}` into NetFlow records."""
    proto_l = proto.lower()
    is_v6 = proto_l.endswith("6")
    is_udp = proto_l.startswith("udp")
    uid_map = uid_map or {}
    inode_map = inode_map or {}
    flows: list[NetFlow] = []

    lines = text.splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 10:
            continue
        try:
            local_ip, local_port = _parse_addr_port(parts[1], is_v6)
            remote_ip, remote_port = _parse_addr_port(parts[2], is_v6)
            state_hex = parts[3].upper()
            tx_hex, rx_hex = parts[4].split(":", 1)
            tx_q, rx_q = int(tx_hex, 16), int(rx_hex, 16)
            uid = int(parts[7])
            inode = int(parts[9])
        except (ValueError, IndexError):
            continue

        state = TCP_STATES.get(state_hex, state_hex)
        if is_udp and state == "CLOSE":
            state = "UNCONN"

        pid, proc = None, ""
        if inode and inode in inode_map:
            pid, proc = inode_map[inode]
        elif uid in uid_map:
            proc = uid_map[uid]

        cls, reason = classify_endpoint(remote_ip, remote_port, proc, local_port)
        flows.append(
            NetFlow(
                proto=proto_l,
                local_ip=local_ip,
                local_port=local_port,
                remote_ip=remote_ip,
                remote_port=remote_port,
                state=state,
                uid=uid,
                inode=inode,
                process=proc,
                pid=pid,
                classification=cls,
                reason=reason,
                rx_queue=rx_q,
                tx_queue=tx_q,
            )
        )
    return flows


def load_uid_map(passwd_path: str | Path = "/etc/passwd") -> dict[int, str]:
    """Map numeric UIDs to usernames from /etc/passwd."""
    out: dict[int, str] = {}
    try:
        for line in Path(passwd_path).read_text(encoding="utf-8", errors="replace").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split(":")
            if len(parts) >= 3:
                try:
                    out[int(parts[2])] = parts[0]
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def scan_proc_inodes(proc_root: str | Path = "/proc") -> dict[int, tuple[int, str]]:
    """Best-effort mapping of socket inode -> (pid, comm) under /proc."""
    out: dict[int, tuple[int, str]] = {}
    root = Path(proc_root)
    try:
        entries = list(root.iterdir())
    except OSError:
        return out
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        fd_dir = entry / "fd"
        try:
            fds = list(fd_dir.iterdir())
        except OSError:
            continue
        comm = ""
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:[") and target.endswith("]"):
                try:
                    inode = int(target[8:-1])
                except ValueError:
                    continue
                if not comm:
                    try:
                        comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        comm = f"pid:{pid}"
                out[inode] = (pid, comm)
    return out


def read_live_proc_flows(proc_root: str | Path = "/proc") -> list[NetFlow]:
    """Read live socket tables from /proc/net/{tcp,tcp6,udp,udp6}."""
    root = Path(proc_root)
    uid_map = load_uid_map()
    inode_map = scan_proc_inodes(root)
    flows: list[NetFlow] = []
    for name in ("tcp", "tcp6", "udp", "udp6"):
        p = root / "net" / name
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        flows.extend(parse_proc_net_text(text, name, uid_map=uid_map, inode_map=inode_map))
    return flows


_SS_ENDPOINT_RE = re.compile(r"^\[?([^\]]+?)\]?:(\d+|\*)$")
_SS_PROC_RE = re.compile(r'\("([^"]+)",pid=(\d+),fd=(\d+)\)')


def _split_ss_addr(token: str) -> tuple[str, int]:
    t = token.strip()
    if "%" in t:
        host_part, port_part = t.rsplit(":", 1)
        try:
            port = 0 if port_part == "*" else int(port_part)
        except ValueError:
            port = 0
        return host_part.strip("[]").split("%", 1)[0], port
    m = _SS_ENDPOINT_RE.match(t)
    if not m:
        return t, 0
    host, port = m.group(1), m.group(2)
    if host == "*":
        host = "0.0.0.0"
    return host, 0 if port == "*" else int(port)


def parse_ss_tunap(text: str) -> list[NetFlow]:
    """Parse `ss -tunap` output into NetFlow entries."""
    flows: list[NetFlow] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("Netid"):
            continue
        parts = s.split()
        if len(parts) < 6:
            continue
        proto = parts[0].lower()
        state = parts[1].upper()
        if state == "ESTAB":
            state = "ESTABLISHED"
        try:
            rx_q = int(parts[2])
            tx_q = int(parts[3])
        except ValueError:
            rx_q, tx_q = 0, 0
        local_ip, local_port = _split_ss_addr(parts[4])
        remote_ip, remote_port = _split_ss_addr(parts[5])
        if ":" in local_ip or ":" in remote_ip:
            if not proto.endswith("6"):
                proto = proto + "6"
        pid, proc = None, ""
        m_proc = _SS_PROC_RE.search(line)
        if m_proc:
            proc = m_proc.group(1)
            pid = int(m_proc.group(2))
        cls, reason = classify_endpoint(remote_ip, remote_port, proc, local_port)
        flows.append(
            NetFlow(
                proto=proto,
                local_ip=local_ip,
                local_port=local_port,
                remote_ip=remote_ip,
                remote_port=remote_port,
                state=state,
                uid=0,
                inode=0,
                process=proc,
                pid=pid,
                classification=cls,
                reason=reason,
                rx_queue=rx_q,
                tx_queue=tx_q,
            )
        )
    return flows


def read_ss_flows(timeout: float = 4.0) -> list[NetFlow]:
    if not shutil.which("ss"):
        return read_live_proc_flows()
    try:
        done = subprocess.run(
            ["ss", "-tunap"], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return read_live_proc_flows()
    if done.returncode != 0 or not done.stdout.strip():
        return read_live_proc_flows()
    return parse_ss_tunap(done.stdout)


def parse_nft_ruleset(text: str) -> list[NftRuleSummary]:
    """Parse `nft list ruleset` text into structured chain summaries."""
    summaries: list[NftRuleSummary] = []
    cur_family = ""
    cur_table = ""
    cur_chain = ""
    cur_policy = "accept"
    cur_rules: list[str] = []
    depth = 0

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("table "):
            parts = line.split()
            if len(parts) >= 3:
                cur_family, cur_table = parts[1], parts[2].rstrip("{")
            depth = 1
            continue
        if line.startswith("chain ") and cur_table:
            parts = line.split()
            cur_chain = parts[1].rstrip("{")
            cur_policy = "accept"
            cur_rules = []
            depth = 2
            continue
        if depth == 2:
            if line == "}":
                summaries.append(
                    NftRuleSummary(
                        family=cur_family,
                        table=cur_table,
                        chain=cur_chain,
                        policy=cur_policy,
                        rule_count=len(cur_rules),
                        raw_rules=tuple(cur_rules),
                    )
                )
                cur_chain = ""
                cur_rules = []
                depth = 1
                continue
            pol = re.search(r"policy\s+(\w+);", line)
            if pol:
                cur_policy = pol.group(1)
            elif not line.startswith("type "):
                cur_rules.append(line)
        elif depth == 1 and line == "}":
            cur_family = ""
            cur_table = ""
            depth = 0
    return summaries


def read_nft_ruleset(timeout: float = 4.0) -> list[NftRuleSummary]:
    if not shutil.which("nft"):
        return []
    try:
        done = subprocess.run(
            ["nft", "list", "ruleset"], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    return parse_nft_ruleset(done.stdout)


def summarize_counts(flows: Iterable[NetFlow]) -> dict[str, int]:
    counts = {
        CLASS_LOCAL: 0,
        CLASS_LAN: 0,
        CLASS_TOR: 0,
        CLASS_TRACKER: 0,
        CLASS_WAN: 0,
    }
    for flow in flows:
        counts[flow.classification] = counts.get(flow.classification, 0) + 1
    return counts


def generate_nft_block_rule(target: str, port: int | None = None, proto: str = "tcp") -> str:
    """Commands that block outgoing traffic to an address or network until the next restart.

    The first two create Kaeru Net's own table and chain; running them again changes nothing.
    """
    clean = target.strip().split("%", 1)[0]
    addr = ipaddress.ip_network(clean, strict=False) if "/" in clean else ipaddress.ip_address(clean)
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Port must be 1-65535")
    family = "ip6" if addr.version == 6 else "ip"
    kind = "udp" if proto.lower().startswith("udp") else "tcp"
    service = f" {kind} dport {port}" if port else ""
    return "\n".join((
        "sudo nft add table inet kaeru_net",
        "sudo nft 'add chain inet kaeru_net output { type filter hook output priority 0; policy accept; }'",
        f"sudo nft add rule inet kaeru_net output {family} daddr {addr}{service} counter reject",
    ))


# What `ryu-mode set <name>` does on Ryu Arch.
MODES = {
    "ops": "Normal use. The mode firewall is off; incoming connections stay blocked.",
    "hardened": "Blocks incoming connections and turns Bluetooth off.",
    "dark": "Blocks everything that does not go through Tor.",
    "lab": "Cuts the whole system off from every network. Only connections inside the phone work.",
    "rf": "Wi-Fi, Bluetooth and cellular go off. USB radios keep working.",
}


def mode_command(mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode}")
    return f"sudo ryu-mode set {mode}"


def build_pcap_header(linktype: int = 101, snaplen: int = 65535) -> bytes:
    """Build a valid 24-byte libpcap global header (little-endian, microsecond precision).

    linktype 101 = LINKTYPE_RAW (raw IPv4/IPv6).
    """
    return struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, snaplen, linktype)


def build_pcap_flow_snapshot(flows: Sequence[NetFlow], snap_time: float | None = None) -> bytes:
    """Generate a valid libpcap file with packets rebuilt from the socket list. This is not captured traffic."""
    ts = time.time() if snap_time is None else snap_time
    sec = int(ts)
    usec = int((ts - sec) * 1_000_000)
    chunks = [build_pcap_header(linktype=101)]
    for flow in flows:
        try:
            src = ipaddress.ip_address(flow.local_ip.split("%", 1)[0])
            dst = ipaddress.ip_address(flow.remote_ip.split("%", 1)[0])
        except ValueError:
            continue
        if src.version != 4 or dst.version != 4:
            continue
        proto_num = 17 if flow.proto.startswith("udp") else 6
        if proto_num == 6:
            l4 = struct.pack("!HHLLBBHHH", flow.local_port & 0xFFFF, flow.remote_port & 0xFFFF, 0, 0, 0x50, 0x02, 4096, 0, 0)
        else:
            l4 = struct.pack("!HHHH", flow.local_port & 0xFFFF, flow.remote_port & 0xFFFF, 8, 0)
        total_len = 20 + len(l4)
        ip_hdr = struct.pack(
            "!BBHHHBBH4s4s",
            0x45, 0, total_len, 0, 0, 64, proto_num, 0, src.packed, dst.packed,
        )
        pkt = ip_hdr + l4
        chunks.append(struct.pack("<IIII", sec, usec, len(pkt), len(pkt)))
        chunks.append(pkt)
    return b"".join(chunks)


def export_snapshot(
    flows: Sequence[NetFlow],
    out_dir: str | Path | None = None,
    stem: str | None = None,
    include_pcap: bool = True,
) -> dict[str, Path]:
    """Export JSON flow summary (and optional synthetic PCAP snapshot) to `ryu_shared/net`."""
    if out_dir is None:
        base = Path(os.environ.get("RYU_SHARED_DIR", Path.home() / "ryu_shared"))
        target = base / "net"
    else:
        target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    raw_stem = (stem or time.strftime("kaerunet-%Y%m%d-%H%M%S")).strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(raw_stem).name).strip(".-")
    if not name or ".." in raw_stem or "/" in raw_stem or "\\" in raw_stem:
        raise ValueError("Invalid snapshot name")
    payload = {
        "version": 1,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "counts": summarize_counts(flows),
        "total": len(flows),
        "flows": [f.to_dict() for f in flows],
    }
    json_path = target / f"{name}.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    out = {"json": json_path}
    if include_pcap:
        pcap_path = target / f"{name}-rebuilt.pcap"
        pcap_path.write_bytes(build_pcap_flow_snapshot(flows))
        out["pcap"] = pcap_path
    return out


def format_endpoint(ip: str, port: int) -> str:
    if ":" in ip:
        return f"[{ip}]:{port}"
    return f"{ip}:{port}"


def local_ip_hints() -> list[str]:
    """Return local non-loopback IPv4 hints without sending any traffic."""
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


# ------------------------------------------------------------------ OpSec Profiles, WireGuard & Killswitch

PROFILE_NORMAL = "normal"
PROFILE_STEALTH = "stealth"
PROFILE_TOR_STRICT = "tor-strict"
PROFILE_AIRGAP_HARDENED = "airgap-hardened"

RISK_SAFE = "SAFE"
RISK_CAUTION = "CAUTION"
RISK_HIGH = "HIGH"

KS_ACTIVE = "ACTIVE"
KS_PARTIAL = "PARTIAL"
KS_INACTIVE = "INACTIVE"
KS_NOT_REQUIRED = "NOT_REQUIRED"

_IFACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,14}$")
_B64_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{43}=$")
_LURE_SSID_HINTS = ("free", "airport", "guest", "public", "starbucks", "xfinity", "wifi", "hotspot", "hotel")
_PUBLIC_DNS_IPS = frozenset({"8.8.8.8", "8.8.4.4", "1.1.1.1", "1.0.0.1", "9.9.9.9", "208.67.222.222", "208.67.220.220"})


@dataclass(frozen=True)
class OpSecProfile:
    key: str
    label: str
    summary: str
    requires_killswitch: bool
    mac_randomization: bool
    dot_required: bool
    radios_off: bool
    ryu_mode_hint: str


OPSEC_PROFILES: dict[str, OpSecProfile] = {
    PROFILE_NORMAL: OpSecProfile(
        key=PROFILE_NORMAL,
        label="Normal",
        summary="Standard routing with inbound drop baseline and advisory leak checks.",
        requires_killswitch=False,
        mac_randomization=False,
        dot_required=False,
        radios_off=False,
        ryu_mode_hint="ops",
    ),
    PROFILE_STEALTH: OpSecProfile(
        key=PROFILE_STEALTH,
        label="Stealth",
        summary="MAC randomization, DNS-over-TLS (port 853), plaintext DNS drop, and leak audit.",
        requires_killswitch=True,
        mac_randomization=True,
        dot_required=True,
        radios_off=False,
        ryu_mode_hint="hardened",
    ),
    PROFILE_TOR_STRICT: OpSecProfile(
        key=PROFILE_TOR_STRICT,
        label="Tor-Strict",
        summary="Fail-closed killswitch dropping all non-Tor egress (IPv4 and IPv6).",
        requires_killswitch=True,
        mac_randomization=True,
        dot_required=False,
        radios_off=False,
        ryu_mode_hint="dark",
    ),
    PROFILE_AIRGAP_HARDENED: OpSecProfile(
        key=PROFILE_AIRGAP_HARDENED,
        label="Airgap-Hardened",
        summary="Radios off and loopback-only egress audit; drops all LAN/WAN traffic.",
        requires_killswitch=True,
        mac_randomization=True,
        dot_required=False,
        radios_off=True,
        ryu_mode_hint="lab",
    ),
}


@dataclass(frozen=True)
class KillswitchStatus:
    profile: str
    state: str          # ACTIVE | PARTIAL | INACTIVE | NOT_REQUIRED
    summary: str


@dataclass(frozen=True)
class WireGuardPeerReport:
    has_public_key: bool
    public_key_valid: bool
    has_preshared_key: bool
    preshared_key_valid: bool
    allowed_ips: tuple[str, ...]
    endpoint: str
    endpoint_valid: bool
    full_tunnel_v4: bool
    full_tunnel_v6: bool
    issues: tuple[str, ...]


@dataclass(frozen=True)
class WireGuardValidation:
    """Validated WireGuard configuration summary. NEVER stores PrivateKey or PresharedKey values."""
    valid: bool
    risk: str           # SAFE | CAUTION | HIGH
    has_private_key: bool
    private_key_valid: bool
    addresses: tuple[str, ...]
    dns_servers: tuple[str, ...]
    has_killswitch_hook: bool
    full_tunnel_v4: bool
    full_tunnel_v6: bool
    peer_count: int
    peers: tuple[WireGuardPeerReport, ...]
    issues: tuple[str, ...]


@dataclass(frozen=True)
class ApRiskReport:
    score: int          # 0..100
    level: str          # LOW | MEDIUM | HIGH
    signals: tuple[str, ...]


@dataclass(frozen=True)
class ProfileAuditReport:
    profile: str
    status: str         # PASS | WARN | FAIL
    score: int          # 0..100 (higher = safer)
    findings: tuple[str, ...]


def _is_valid_wg_key(value: str) -> bool:
    v = value.strip()
    if not _B64_KEY_RE.match(v):
        return False
    try:
        raw = base64.b64decode(v, validate=True)
    except Exception:
        return False
    return len(raw) == 32 and any(b != 0 for b in raw)


def _validate_endpoint(endpoint: str) -> bool:
    ep = endpoint.strip()
    if not ep:
        return False
    if ep.startswith("["):
        if "]:" not in ep:
            return False
        host, port_s = ep[1:].rsplit("]:", 1)
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return False
    else:
        if ep.count(":") != 1:
            return False
        host, port_s = ep.rsplit(":", 1)
        if not host or any(c.isspace() for c in host) or "/" in host or ";" in host:
            return False
    try:
        port = int(port_s)
    except ValueError:
        return False
    return 1 <= port <= 65535


def _has_killswitch_command(commands: Sequence[str]) -> bool:
    """Detect whether PostUp/PreDown hooks install an explicit drop/reject egress killswitch."""
    for cmd in commands:
        low = cmd.lower()
        has_fw = ("iptables" in low) or ("ip6tables" in low) or ("nft" in low)
        has_drop = ("drop" in low) or ("reject" in low)
        has_iface = ("%i" in low) or ("wg" in low) or ("fwmark" in low)
        if has_fw and has_drop and has_iface:
            return True
    return False


def parse_and_validate_wireguard(config_text: str) -> WireGuardValidation:
    """Parse and validate a WireGuard INI config without ever logging or returning secret keys."""
    if not isinstance(config_text, str) or not config_text.strip():
        return WireGuardValidation(
            valid=False,
            risk=RISK_HIGH,
            has_private_key=False,
            private_key_valid=False,
            addresses=(),
            dns_servers=(),
            has_killswitch_hook=False,
            full_tunnel_v4=False,
            full_tunnel_v6=False,
            peer_count=0,
            peers=(),
            issues=("Empty WireGuard configuration.",),
        )

    section = ""
    iface: dict[str, list[str]] = {}
    raw_peers: list[dict[str, list[str]]] = []
    cur_peer: dict[str, list[str]] | None = None
    issues: list[str] = []

    for raw_line in config_text.splitlines():
        line = raw_line.split("#", 1)[0].split(";", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1].strip().lower()
            section = sec
            if sec == "peer":
                cur_peer = {}
                raw_peers.append(cur_peer)
            elif sec != "interface":
                issues.append(f"Unknown section ignored: [{sec}]")
            continue
        if "=" not in line:
            issues.append("Malformed config line (expected key = value).")
            continue
        k, v = line.split("=", 1)
        key_l = k.strip().lower()
        val = v.strip()
        if section == "interface":
            iface.setdefault(key_l, []).append(val)
        elif section == "peer" and cur_peer is not None:
            cur_peer.setdefault(key_l, []).append(val)
        else:
            issues.append("Key/value entry found outside [Interface] or [Peer].")

    # Never copy PrivateKey or PresharedKey values into error messages, logs, or dataclasses.
    priv_vals = iface.get("privatekey", [])
    has_priv = bool(priv_vals and priv_vals[0])
    priv_valid = has_priv and _is_valid_wg_key(priv_vals[0])
    if not has_priv:
        issues.append("Missing [Interface] PrivateKey.")
    elif not priv_valid:
        issues.append("[Interface] PrivateKey has invalid WireGuard key format (redacted).")

    addresses: list[str] = []
    for raw_addr in iface.get("address", []):
        for tok in raw_addr.split(","):
            t = tok.strip()
            if not t:
                continue
            try:
                ipaddress.ip_interface(t)
                addresses.append(t)
            except ValueError:
                issues.append(f"Invalid interface Address CIDR: {t}")
    if not addresses:
        issues.append("Missing [Interface] Address.")

    dns_servers: list[str] = []
    for raw_dns in iface.get("dns", []):
        for tok in raw_dns.split(","):
            t = tok.strip()
            if not t:
                continue
            try:
                ipaddress.ip_address(t)
                dns_servers.append(t)
            except ValueError:
                issues.append(f"Invalid DNS server address: {t}")
    if not dns_servers:
        issues.append("DNS not set — high DNS leak risk outside tunnel.")
    else:
        pub_dns = [d for d in dns_servers if d in _PUBLIC_DNS_IPS]
        if pub_dns:
            issues.append("DNS uses public resolver(s) (" + ", ".join(pub_dns) + ") — verify queries stay inside tunnel.")

    post_up = iface.get("postup", [])
    has_ks = _has_killswitch_command(post_up)

    peer_reports: list[WireGuardPeerReport] = []
    any_full_v4 = False
    any_full_v6 = False
    if not raw_peers:
        issues.append("Missing [Peer] section.")

    for idx, p in enumerate(raw_peers, start=1):
        p_issues: list[str] = []
        pub_vals = p.get("publickey", [])
        has_pub = bool(pub_vals and pub_vals[0])
        pub_valid = has_pub and _is_valid_wg_key(pub_vals[0])
        if not has_pub:
            p_issues.append(f"Peer {idx}: missing PublicKey.")
        elif not pub_valid:
            p_issues.append(f"Peer {idx}: invalid PublicKey format.")

        psk_vals = p.get("presharedkey", [])
        has_psk = bool(psk_vals and psk_vals[0])
        psk_valid = (not has_psk) or _is_valid_wg_key(psk_vals[0])
        if has_psk and not psk_valid:
            p_issues.append(f"Peer {idx}: invalid PresharedKey format (redacted).")

        allowed: list[str] = []
        full_v4 = False
        full_v6 = False
        for raw_a in p.get("allowedips", []):
            for tok in raw_a.split(","):
                t = tok.strip()
                if not t:
                    continue
                try:
                    net = ipaddress.ip_network(t, strict=False)
                    allowed.append(str(net))
                    if str(net) == "0.0.0.0/0":
                        full_v4 = True
                    elif str(net) == "::/0":
                        full_v6 = True
                except ValueError:
                    p_issues.append(f"Peer {idx}: invalid AllowedIPs entry '{t}'.")
        if not allowed:
            p_issues.append(f"Peer {idx}: missing AllowedIPs.")
        elif full_v4 and not full_v6:
            p_issues.append(f"Peer {idx}: AllowedIPs covers 0.0.0.0/0 without ::/0 — IPv6 leak risk.")
        any_full_v4 = any_full_v4 or full_v4
        any_full_v6 = any_full_v6 or full_v6

        ep_vals = p.get("endpoint", [])
        endpoint = ep_vals[0].strip() if ep_vals else ""
        ep_valid = True
        if endpoint:
            ep_valid = _validate_endpoint(endpoint)
            if not ep_valid:
                p_issues.append(f"Peer {idx}: invalid Endpoint '{endpoint}'.")
        else:
            p_issues.append(f"Peer {idx}: no Endpoint configured (passive/inbound peer only).")

        issues.extend(p_issues)
        peer_reports.append(
            WireGuardPeerReport(
                has_public_key=has_pub,
                public_key_valid=pub_valid,
                has_preshared_key=has_psk,
                preshared_key_valid=psk_valid,
                allowed_ips=tuple(allowed),
                endpoint=endpoint,
                endpoint_valid=ep_valid,
                full_tunnel_v4=full_v4,
                full_tunnel_v6=full_v6,
                issues=tuple(p_issues),
            )
        )

    if (any_full_v4 or any_full_v6) and not has_ks:
        issues.append("FAIL-CLOSED WARNING: Full-tunnel config has no PostUp nftables/iptables killswitch rule.")

    structural_ok = priv_valid and bool(addresses) and bool(peer_reports) and all(
        pr.public_key_valid and pr.preshared_key_valid and bool(pr.allowed_ips) and pr.endpoint_valid
        for pr in peer_reports
    )
    if not structural_ok:
        risk = RISK_HIGH
    elif not has_ks and (any_full_v4 or any_full_v6):
        risk = RISK_HIGH
    elif not dns_servers or (any_full_v4 and not any_full_v6):
        risk = RISK_HIGH
    elif issues:
        risk = RISK_CAUTION
    else:
        risk = RISK_SAFE

    return WireGuardValidation(
        valid=structural_ok,
        risk=risk,
        has_private_key=has_priv,
        private_key_valid=priv_valid,
        addresses=tuple(addresses),
        dns_servers=tuple(dns_servers),
        has_killswitch_hook=has_ks,
        full_tunnel_v4=any_full_v4,
        full_tunnel_v6=any_full_v6,
        peer_count=len(peer_reports),
        peers=tuple(peer_reports),
        issues=tuple(issues),
    )


def generate_killswitch_rules(
    profile: str,
    *,
    backend: str = "nftables",
    wg_interface: str | None = None,
    tor_uid: int | None = None,
    allow_lan: bool = False,
) -> str:
    """Pure, testable nftables or iptables killswitch ruleset generator (no root required)."""
    key = profile.strip().lower()
    if key not in OPSEC_PROFILES:
        raise ValueError(f"Unknown OpSec profile: {profile}")
    be = backend.strip().lower()
    if be not in ("nftables", "iptables"):
        raise ValueError(f"Unsupported backend: {backend} (expected nftables or iptables)")
    if wg_interface is not None and wg_interface != "":
        if not _IFACE_RE.match(wg_interface):
            raise ValueError(f"Invalid interface name: {wg_interface}")
    if tor_uid is not None and not (0 <= int(tor_uid) <= 65535):
        raise ValueError("tor_uid must be in 0..65535")

    if be == "nftables":
        return _gen_nft_killswitch(key, wg_interface or None, tor_uid, allow_lan)
    return _gen_iptables_killswitch(key, wg_interface or None, tor_uid, allow_lan)


_KS_LAN = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
# wg-quick marks WireGuard's own encrypted packets with this, so they may leave outside the tunnel.
_WG_NFT_MARK = "meta mark 0xca6c"
_WG_IPT_MARK = "0xca6c"
_KS_TOR_NOTE = "# Tor must run as uid {uid}. Change that number if yours is different, or nothing gets out."


def _gen_nft_killswitch(profile: str, wg_iface: str | None, tor_uid: int | None, allow_lan: bool) -> str:
    airgap = profile == PROFILE_AIRGAP_HARDENED
    lan = "{ " + ", ".join(_KS_LAN) + " }"
    nd = "icmpv6 type { nd-router-solicit, nd-router-advert, nd-neighbor-solicit, nd-neighbor-advert } accept"
    uid = 9001 if tor_uid is None else int(tor_uid)
    lines = [f"# KaeruNet OpSec killswitch ({profile}) — generated offline"]
    if profile == PROFILE_TOR_STRICT:
        lines.append(_KS_TOR_NOTE.format(uid=uid))
    lines += [
        "# Undo: nft delete table inet kaeru_killswitch",
        "add table inet kaeru_killswitch",
        "delete table inet kaeru_killswitch",
        "table inet kaeru_killswitch {",
        "    chain input {",
        "        type filter hook input priority 0; policy drop;",
        "        iifname \"lo\" accept",
    ]
    if not airgap:
        lines.append("        ct state established,related accept")
        if profile != PROFILE_TOR_STRICT:
            lines.append(f"        {nd}")
        if allow_lan:
            lines.append(f"        ip saddr {lan} accept")
    lines += [
        "        counter drop",
        "    }",
        "    chain forward {",
        "        type filter hook forward priority 0; policy drop;",
        "        counter drop",
        "    }",
        "    chain output {",
        f"        type filter hook output priority 0; policy {'accept' if profile == PROFILE_NORMAL else 'drop'};",
        "        oifname \"lo\" accept",
    ]
    if profile == PROFILE_NORMAL:
        if wg_iface:
            lines.append(f"        # Advisory WireGuard interface: {wg_iface}")
    elif profile == PROFILE_STEALTH:
        if wg_iface:
            lines.append(f"        oifname \"{wg_iface}\" accept comment \"allow WireGuard tunnel\"")
            lines.append(f"        meta l4proto udp {_WG_NFT_MARK} accept comment \"WireGuard's own packets\"")
        lines.append("        udp dport 53 counter reject comment \"block plaintext DNS leak\"")
        lines.append("        tcp dport 53 counter reject comment \"block plaintext DNS leak\"")
        if not wg_iface:
            lines.append("        tcp dport 853 accept comment \"allow DNS-over-TLS\"")
            lines.append("        tcp dport 443 accept comment \"allow HTTPS\"")
        lines.append(f"        {nd}")
        if allow_lan:
            lines.append(f"        ip daddr {lan} accept")
        lines.append("        counter drop")
    elif profile == PROFILE_TOR_STRICT:
        lines.append(f"        meta skuid {uid} accept comment \"allow Tor daemon egress\"")
        if allow_lan:
            lines.append(f"        ip daddr {lan} accept")
        lines.append("        counter reject comment \"drop all non-Tor egress\"")
    else:  # PROFILE_AIRGAP_HARDENED
        lines.append("        counter drop comment \"airgap loopback only\"")
    lines += ["    }", "}"]
    return "\n".join(lines) + "\n"


def _gen_iptables_killswitch(profile: str, wg_iface: str | None, tor_uid: int | None, allow_lan: bool) -> str:
    """Rules live in chains of their own, so other firewall rules stay as they are and undo is simple.

    Allowed packets RETURN to the rules that were there before; everything else is dropped here.
    """
    uid = 9001 if tor_uid is None else int(tor_uid)
    lines = [f"# KaeruNet OpSec killswitch ({profile}) — iptables/ip6tables"]
    if profile == PROFILE_TOR_STRICT:
        lines.append(_KS_TOR_NOTE.format(uid=uid))
    chains = [("INPUT", "KAERU_KS_IN"), ("FORWARD", "KAERU_KS_FWD")]
    if profile != PROFILE_NORMAL:
        chains.append(("OUTPUT", "KAERU_KS_OUT"))
    for hook, chain in chains:
        lines.append(f"# Undo: iptables -w -D {hook} -j {chain}; ip6tables -w -D {hook} -j {chain}")

    for tool in ("iptables", "ip6tables"):
        v4 = tool == "iptables"
        nd = [] if v4 else [f"-p icmpv6 --icmpv6-type {t} -j RETURN" for t in (133, 134, 135, 136)]
        lan = _KS_LAN if v4 and allow_lan else ()
        inbound = ["-i lo -j RETURN"]
        if profile != PROFILE_AIRGAP_HARDENED:
            inbound.append("-m conntrack --ctstate ESTABLISHED,RELATED -j RETURN")
            if profile != PROFILE_TOR_STRICT:
                inbound += nd
            inbound += [f"-s {net} -j RETURN" for net in lan]
        inbound.append("-j DROP")
        outbound = ["-o lo -j RETURN"]
        if profile == PROFILE_STEALTH:
            if wg_iface:
                outbound.append(f"-o {wg_iface} -j RETURN")
                outbound.append(f"-p udp -m mark --mark {_WG_IPT_MARK} -j RETURN")
            outbound += ["-p udp --dport 53 -j REJECT", "-p tcp --dport 53 -j REJECT"]
            if not wg_iface:
                outbound += ["-p tcp --dport 853 -j RETURN", "-p tcp --dport 443 -j RETURN"]
            outbound += nd
        elif profile == PROFILE_TOR_STRICT:
            outbound.append(f"-m owner --uid-owner {uid} -j RETURN")
        if profile != PROFILE_AIRGAP_HARDENED:
            outbound += [f"-d {net} -j RETURN" for net in lan]
        outbound.append("-j REJECT" if profile == PROFILE_TOR_STRICT else "-j DROP")

        rules = {"KAERU_KS_IN": inbound, "KAERU_KS_FWD": ["-j DROP"], "KAERU_KS_OUT": outbound}
        for hook, chain in chains:
            lines.append(f"{tool} -w -N {chain} 2>/dev/null || {tool} -w -F {chain}")
            lines += [f"{tool} -w -A {chain} {rule}" for rule in rules[chain]]
            lines.append(f"{tool} -w -C {hook} -j {chain} 2>/dev/null || {tool} -w -I {hook} 1 -j {chain}")
        if profile == PROFILE_NORMAL:
            lines.append(f"{tool} -w -D OUTPUT -j KAERU_KS_OUT 2>/dev/null || true")
    return "\n".join(lines) + "\n"


def evaluate_killswitch_status(profile: str, chains: Sequence[NftRuleSummary]) -> KillswitchStatus:
    """Assess whether the active nftables ruleset satisfies the selected OpSec profile."""
    key = profile.strip().lower()
    if key not in OPSEC_PROFILES:
        raise ValueError(f"Unknown OpSec profile: {profile}")
    spec = OPSEC_PROFILES[key]
    if not spec.requires_killswitch:
        return KillswitchStatus(key, KS_NOT_REQUIRED, "Normal profile does not require a strict egress killswitch.")
    def drops(hook: str, own_chain: str) -> bool:
        # The iptables ruleset has chains of its own and leaves the hook's policy alone.
        return any(
            (c.chain.lower() == hook and c.policy == "drop") or (c.chain == own_chain and c.rule_count > 0)
            for c in chains
        )

    out_drop = drops("output", "KAERU_KS_OUT")
    in_drop = drops("input", "KAERU_KS_IN")
    if out_drop and in_drop:
        return KillswitchStatus(key, KS_ACTIVE, f"Output and input default-drop killswitch detected for {spec.label}.")
    if out_drop or in_drop:
        return KillswitchStatus(key, KS_PARTIAL, "Only one direction has default-drop policy; leak risk remains.")
    return KillswitchStatus(key, KS_INACTIVE, f"No default-drop killswitch chain found for {spec.label} profile.")


def score_ap_risk(
    ssid: str,
    bssid: str = "",
    *,
    encryption: str = "WPA2",
    is_hidden: bool = False,
    known_bssids: Sequence[str] = (),
    known_encryption: str | None = None,
    captive_http_status: int | None = None,
    dns_answers: Sequence[str] = (),
    gateway_ip: str = "",
) -> ApRiskReport:
    """Score rogue-AP, evil-twin, and captive-portal risk (0..100)."""
    score = 0
    signals: list[str] = []
    enc = encryption.strip().upper()
    norm_bssid = bssid.strip().lower()
    known_set = {b.strip().lower() for b in known_bssids if b.strip()}

    if enc in ("", "OPEN", "NONE", "NOPASS"):
        score += 35
        signals.append("Open/unencrypted Wi-Fi network.")
    elif enc == "WEP":
        score += 30
        signals.append("Weak legacy WEP encryption.")

    if known_set and norm_bssid and norm_bssid not in known_set:
        score += 40
        signals.append("Evil-twin indicator: BSSID does not match pinned AP list for this SSID.")

    if known_encryption:
        rank = {"OPEN": 0, "NONE": 0, "NOPASS": 0, "WEP": 1, "WPA": 2, "WPA2": 3, "WPA3": 4}
        k_rank = rank.get(known_encryption.strip().upper(), 0)
        c_rank = rank.get(enc, 0)
        if c_rank < k_rank:
            score += 45
            signals.append(f"Security downgrade detected ({known_encryption.upper()} -> {enc or 'OPEN'}).")

    if captive_http_status is not None and captive_http_status in (200, 301, 302, 303, 307, 308):
        score += 25
        signals.append(f"Captive-portal hijack indicator (HTTP {captive_http_status} on probe).")

    for ans in dns_answers:
        try:
            addr = ipaddress.ip_address(ans.strip())
            if addr.is_private or addr.is_loopback or (gateway_ip and str(addr) == gateway_ip.strip()):
                score += 25
                signals.append(f"Suspicious DNS hijack answer ({ans}) pointing to local/gateway address.")
                break
        except ValueError:
            continue

    low_ssid = ssid.strip().lower()
    if any(hint in low_ssid for hint in _LURE_SSID_HINTS):
        score += 10
        signals.append("SSID matches common public/lure hotspot pattern.")

    if is_hidden:
        score += 10
        signals.append("Hidden SSID broadcast.")

    clamped = min(100, max(0, score))
    level = "HIGH" if clamped >= 60 else "MEDIUM" if clamped >= 25 else "LOW"
    return ApRiskReport(score=clamped, level=level, signals=tuple(signals))


def audit_opsec_profile(
    profile: str,
    flows: Sequence[NetFlow],
    *,
    chains: Sequence[NftRuleSummary] = (),
    mac_randomized: bool = False,
    dot_enabled: bool = False,
    radios_active: Sequence[str] = (),
    wg_validation: WireGuardValidation | None = None,
) -> ProfileAuditReport:
    """Audit live posture against an OpSec profile (pure function, zero side effects)."""
    key = profile.strip().lower()
    if key not in OPSEC_PROFILES:
        raise ValueError(f"Unknown OpSec profile: {profile}")
    spec = OPSEC_PROFILES[key]
    score = 100
    findings: list[str] = []

    counts = summarize_counts(flows)
    ks = evaluate_killswitch_status(key, chains)
    if spec.requires_killswitch and ks.state != KS_ACTIVE:
        score -= 35 if ks.state == KS_INACTIVE else 15
        findings.append(f"Killswitch {ks.state}: {ks.summary}")

    if spec.mac_randomization and not mac_randomized:
        score -= 15
        findings.append("MAC randomization is not enabled.")
    if spec.dot_required and not dot_enabled:
        score -= 20
        findings.append("DNS-over-TLS (DoT) is not enabled.")
    if spec.radios_off and radios_active:
        score -= 35
        findings.append("Active radio(s) during Airgap-Hardened profile: " + ", ".join(radios_active))

    if counts.get(CLASS_TRACKER, 0) > 0:
        score -= min(25, 5 * counts[CLASS_TRACKER])
        findings.append(f"{counts[CLASS_TRACKER]} active tracker endpoint(s) detected.")

    if key == PROFILE_TOR_STRICT and counts.get(CLASS_WAN, 0) > 0:
        score -= 30
        findings.append(f"{counts[CLASS_WAN]} non-Tor WAN socket(s) active under Tor-Strict.")
    if key == PROFILE_AIRGAP_HARDENED:
        egress = counts.get(CLASS_WAN, 0) + counts.get(CLASS_LAN, 0) + counts.get(CLASS_TRACKER, 0)
        if egress > 0:
            score -= 40
            findings.append(f"{egress} non-loopback socket(s) active under Airgap-Hardened.")

    if wg_validation is not None and wg_validation.risk == RISK_HIGH:
        score -= 25
        findings.append("WireGuard configuration has HIGH risk findings.")

    final_score = max(0, min(100, score))
    status = "PASS" if final_score >= 80 else "WARN" if final_score >= 50 else "FAIL"
    return ProfileAuditReport(profile=key, status=status, score=final_score, findings=tuple(findings))


# ------------------------------------------------------------------ Offline PCAP / PCAPNG Leak Inspector

MAX_PCAP_BYTES = 16 * 1024 * 1024
MAX_PCAP_PACKETS = 50_000
CLEARTEXT_PORTS: dict[int, str] = {
    21: "FTP",
    23: "Telnet",
    25: "SMTP",
    80: "HTTP",
    110: "POP3",
    143: "IMAP",
    587: "SMTP-SUB",
}
_HTTP_METHODS = (b"GET ", b"POST ", b"PUT ", b"HEAD ", b"DELETE ", b"OPTIONS ", b"PATCH ")


class PcapParseError(ValueError):
    """Fail-closed error parsing PCAP or PCAPNG capture bytes."""


@dataclass(frozen=True)
class CleartextFinding:
    protocol: str
    dst_ip: str
    dst_port: int
    detail: str


@dataclass(frozen=True)
class PcapLeakReport:
    format: str                         # "pcap" | "pcapng"
    packet_count: int
    parsed_ip_packets: int
    score: int                          # 0..100
    level: str                          # LOW | MEDIUM | HIGH
    dns_queries: tuple[str, ...]
    http_requests: tuple[str, ...]
    cleartext_ports: tuple[str, ...]
    non_tor_destinations: tuple[str, ...]
    findings: tuple[CleartextFinding, ...]

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "format": self.format,
            "packet_count": self.packet_count,
            "parsed_ip_packets": self.parsed_ip_packets,
            "score": self.score,
            "level": self.level,
            "dns_queries": list(self.dns_queries),
            "http_requests": list(self.http_requests),
            "cleartext_ports": list(self.cleartext_ports),
            "non_tor_destinations": list(self.non_tor_destinations),
            "findings": [asdict(f) for f in self.findings],
        }


def _safe_ascii_label(raw: bytes) -> str:
    return "".join(chr(b) if 32 <= b <= 126 else "?" for b in raw)


def _parse_dns_qname(dns_msg: bytes) -> str | None:
    """Safely extract the first queried domain name from a DNS packet (loop-protected)."""
    if len(dns_msg) < 12:
        return None
    flags, qdcount = struct.unpack(">HH", dns_msg[2:6])
    # Skip responses (QR=1) only if needed; we flag plaintext queries (QR=0) with >=1 question.
    if (flags & 0x8000) != 0 or qdcount < 1:
        return None
    pos = 12
    labels: list[str] = []
    jumps = 0
    while pos < len(dns_msg) and len(labels) < 32:
        length = dns_msg[pos]
        if length == 0:
            break
        if (length & 0xC0) == 0xC0:
            if pos + 1 >= len(dns_msg) or jumps >= 4:
                return None
            ptr = ((length & 0x3F) << 8) | dns_msg[pos + 1]
            if ptr >= len(dns_msg):
                return None
            pos = ptr
            jumps += 1
            continue
        if length > 63 or pos + 1 + length > len(dns_msg):
            return None
        labels.append(_safe_ascii_label(dns_msg[pos + 1 : pos + 1 + length]))
        pos += 1 + length
    if not labels:
        return None
    name = ".".join(labels).strip(".")
    if not name or len(name) > 253:
        return None
    return name


def _extract_http_summary(payload: bytes) -> str | None:
    """Extract sanitized HTTP request line + Host header (never Authorization/Cookie)."""
    if not any(payload.startswith(m) for m in _HTTP_METHODS):
        return None
    head = payload[:512]
    lines = head.split(b"\r\n")
    if not lines:
        return None
    req_line = _safe_ascii_label(lines[0])[:120]
    host = ""
    for line in lines[1:12]:
        low = line.lower()
        if low.startswith(b"host:"):
            host = _safe_ascii_label(line[5:].strip())[:80]
            break
    return f"{host} {req_line}".strip() if host else req_line


def _extract_ip_packet(pkt: bytes, linktype: int) -> bytes | None:
    """Strip link-layer header to return raw IPv4/IPv6 bytes, or None for non-IP frames."""
    if linktype == 101:  # LINKTYPE_RAW
        return pkt if pkt else None
    if linktype == 1:  # Ethernet II
        if len(pkt) < 14:
            return None
        ethertype = struct.unpack(">H", pkt[12:14])[0]
        off = 14
        if ethertype == 0x8100:  # 802.1Q VLAN
            if len(pkt) < 18:
                return None
            ethertype = struct.unpack(">H", pkt[16:18])[0]
            off = 18
        if ethertype in (0x0800, 0x86DD):
            return pkt[off:]
        return None
    if linktype == 113:  # Linux SLL v1
        if len(pkt) < 16:
            return None
        proto = struct.unpack(">H", pkt[14:16])[0]
        return pkt[16:] if proto in (0x0800, 0x86DD) else None
    if linktype == 276:  # Linux SLL v2
        if len(pkt) < 20:
            return None
        proto = struct.unpack(">H", pkt[0:2])[0]
        return pkt[20:] if proto in (0x0800, 0x86DD) else None
    return None


def _decode_ip_l4(ip_pkt: bytes) -> tuple[str, int, int, int, bytes] | None:
    """Decode raw IPv4/IPv6 packet -> (dst_ip, l4_proto, dst_port, src_port, l4_payload)."""
    if not ip_pkt:
        return None
    ver = (ip_pkt[0] >> 4) & 0x0F
    if ver == 4:
        if len(ip_pkt) < 20:
            return None
        ihl = (ip_pkt[0] & 0x0F) * 4
        if ihl < 20 or len(ip_pkt) < ihl:
            return None
        proto = ip_pkt[9]
        dst_ip = str(ipaddress.IPv4Address(ip_pkt[16:20]))
        l4 = ip_pkt[ihl:]
    elif ver == 6:
        if len(ip_pkt) < 40:
            return None
        proto = ip_pkt[6]
        dst_ip = str(ipaddress.IPv6Address(ip_pkt[24:40]))
        off = 40
        # Bounded IPv6 extension header skip
        for _ in range(4):
            if proto in (0, 43, 60):  # Hop-by-Hop, Routing, Dest Options
                if off + 2 > len(ip_pkt):
                    return None
                ext_len = (ip_pkt[off + 1] + 1) * 8
                proto = ip_pkt[off]
                off += ext_len
                if off > len(ip_pkt):
                    return None
            elif proto == 44:  # Fragment
                if off + 8 > len(ip_pkt):
                    return None
                proto = ip_pkt[off]
                off += 8
            else:
                break
        l4 = ip_pkt[off:]
    else:
        return None

    if proto == 17:  # UDP
        if len(l4) < 8:
            return None
        src_port, dst_port, udp_len = struct.unpack(">HHH", l4[:6])
        end = min(len(l4), udp_len) if udp_len >= 8 else len(l4)
        return dst_ip, 17, dst_port, src_port, l4[8:end]
    if proto == 6:  # TCP
        if len(l4) < 20:
            return None
        src_port, dst_port = struct.unpack(">HH", l4[:4])
        data_off = ((l4[12] >> 4) & 0x0F) * 4
        if data_off < 20 or data_off > len(l4):
            return None
        return dst_ip, 6, dst_port, src_port, l4[data_off:]
    return None


def _iter_classic_pcap(data: bytes) -> tuple[str, list[tuple[int, bytes]]]:
    if len(data) < 24:
        raise PcapParseError("Truncated PCAP global header")
    magic = data[:4]
    if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
        endian = "<"
    elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
        endian = ">"
    else:
        raise PcapParseError("Unrecognized PCAP magic bytes")
    _maj, _min, _tz, _sig, snaplen, linktype = struct.unpack(endian + "HHIIII", data[4:24])
    if snaplen == 0 or snaplen > MAX_PCAP_BYTES:
        raise PcapParseError("Invalid PCAP snaplen")
    pos = 24
    packets: list[tuple[int, bytes]] = []
    while pos < len(data):
        if pos + 16 > len(data):
            raise PcapParseError("Truncated PCAP packet header")
        _ts_s, _ts_us, incl_len, _orig_len = struct.unpack(endian + "IIII", data[pos : pos + 16])
        pos += 16
        if incl_len > snaplen or pos + incl_len > len(data):
            raise PcapParseError("Truncated or oversized PCAP packet data")
        packets.append((linktype, data[pos : pos + incl_len]))
        pos += incl_len
        if len(packets) > MAX_PCAP_PACKETS:
            raise PcapParseError(f"Capture exceeds maximum {MAX_PCAP_PACKETS} packets")
    return "pcap", packets


def _iter_pcapng(data: bytes) -> tuple[str, list[tuple[int, bytes]]]:
    if len(data) < 28:
        raise PcapParseError("Truncated PCAPNG section header")
    bom = data[8:12]
    if bom == b"\x4d\x3c\x2b\x1a":
        endian = "<"
    elif bom == b"\x1a\x2b\x3c\x4d":
        endian = ">"
    else:
        raise PcapParseError("Invalid PCAPNG byte-order magic")
    pos = 0
    if_linktypes: list[int] = []
    packets: list[tuple[int, bytes]] = []
    while pos < len(data):
        if pos + 12 > len(data):
            raise PcapParseError("Truncated PCAPNG block header")
        btype, total_len = struct.unpack(endian + "II", data[pos : pos + 8])
        if total_len < 12 or (total_len % 4) != 0 or pos + total_len > len(data):
            raise PcapParseError("Malformed PCAPNG block length")
        trailer_len = struct.unpack(endian + "I", data[pos + total_len - 4 : pos + total_len])[0]
        if trailer_len != total_len:
            raise PcapParseError("PCAPNG block trailer length mismatch")
        body = data[pos + 8 : pos + total_len - 4]
        if btype == 0x0A0D0D0A:  # Section Header Block
            if len(body) < 16:
                raise PcapParseError("Truncated PCAPNG SHB body")
            if_linktypes = []
        elif btype == 0x00000001:  # Interface Description Block
            if len(body) < 8:
                raise PcapParseError("Truncated PCAPNG IDB body")
            linktype = struct.unpack(endian + "H", body[0:2])[0]
            if_linktypes.append(linktype)
        elif btype == 0x00000006:  # Enhanced Packet Block
            if len(body) < 20:
                raise PcapParseError("Truncated PCAPNG EPB body")
            if_id, _ts_hi, _ts_lo, cap_len, _orig_len = struct.unpack(endian + "IIIII", body[:20])
            if 20 + cap_len > len(body):
                raise PcapParseError("Truncated PCAPNG EPB packet data")
            if if_id >= len(if_linktypes):
                raise PcapParseError("PCAPNG EPB references unknown interface ID")
            packets.append((if_linktypes[if_id], body[20 : 20 + cap_len]))
            if len(packets) > MAX_PCAP_PACKETS:
                raise PcapParseError(f"Capture exceeds maximum {MAX_PCAP_PACKETS} packets")
        pos += total_len
    return "pcapng", packets


def inspect_pcap_leaks(
    data: bytes,
    *,
    allowlist_ips: Sequence[str] = (),
) -> PcapLeakReport:
    """Offline pure-Python PCAP / PCAPNG DNS & cleartext leak inspector (zero root, zero network)."""
    if not isinstance(data, (bytes, bytearray)):
        raise PcapParseError("Capture data must be bytes")
    raw = bytes(data)
    if len(raw) == 0:
        raise PcapParseError("Capture data is empty")
    if len(raw) > MAX_PCAP_BYTES:
        raise PcapParseError(f"Capture exceeds maximum {MAX_PCAP_BYTES} bytes")

    if raw[:4] == b"\x0a\x0d\x0d\x0a":
        fmt, packets = _iter_pcapng(raw)
    else:
        fmt, packets = _iter_classic_pcap(raw)

    allow_set = {ip.strip() for ip in allowlist_ips if ip.strip()}
    parsed_ip = 0
    dns_set: list[str] = []
    dns_seen: set[str] = set()
    http_list: list[str] = []
    http_seen: set[str] = set()
    cleartext_svc: list[str] = []
    cleartext_seen: set[str] = set()
    non_tor: list[str] = []
    non_tor_seen: set[str] = set()
    findings: list[CleartextFinding] = []

    for linktype, pkt in packets:
        ip_pkt = _extract_ip_packet(pkt, linktype)
        if ip_pkt is None:
            continue
        decoded = _decode_ip_l4(ip_pkt)
        if decoded is None:
            continue
        parsed_ip += 1
        dst_ip, l4_proto, dst_port, src_port, payload = decoded

        # 1. Plaintext DNS (UDP/TCP 53)
        if dst_port == 53 and payload:
            dns_body = payload[2:] if (l4_proto == 6 and len(payload) > 2) else payload
            qname = _parse_dns_qname(dns_body)
            if qname and qname not in dns_seen:
                dns_seen.add(qname)
                if len(dns_set) < 100:
                    dns_set.append(qname)
                findings.append(CleartextFinding("DNS", dst_ip, dst_port, f"Plaintext query: {qname}"))

        # 2. Cleartext HTTP
        if l4_proto == 6 and payload:
            http_sum = _extract_http_summary(payload)
            if http_sum is not None and http_sum not in http_seen:
                http_seen.add(http_sum)
                if len(http_list) < 50:
                    http_list.append(http_sum)
                findings.append(CleartextFinding("HTTP", dst_ip, dst_port, http_sum))

        # 3. Legacy cleartext ports
        if dst_port in CLEARTEXT_PORTS:
            svc = CLEARTEXT_PORTS[dst_port]
            if svc not in cleartext_seen:
                cleartext_seen.add(svc)
                cleartext_svc.append(svc)
            if svc != "HTTP":
                findings.append(CleartextFinding(svc, dst_ip, dst_port, f"Cleartext {svc} port {dst_port}"))

        # 4. Non-Tor public WAN destinations
        if dst_port not in TOR_PORTS and src_port not in TOR_PORTS and dst_ip not in allow_set:
            try:
                addr = ipaddress.ip_address(dst_ip)
                is_public = not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified)
            except ValueError:
                is_public = False
            if is_public and dst_ip not in non_tor_seen:
                non_tor_seen.add(dst_ip)
                if len(non_tor) < 100:
                    non_tor.append(dst_ip)

    score = 0
    if dns_set:
        score += min(45, 25 + 5 * len(dns_set))
    if http_list:
        score += min(45, 30 + 5 * len(http_list))
    other_clear = [s for s in cleartext_svc if s != "HTTP"]
    if other_clear:
        score += min(40, 20 * len(other_clear))
    if non_tor:
        score += min(25, 5 * len(non_tor))
    score = min(100, score)
    level = "HIGH" if score >= 60 else "MEDIUM" if score >= 25 else "LOW"

    return PcapLeakReport(
        format=fmt,
        packet_count=len(packets),
        parsed_ip_packets=parsed_ip,
        score=score,
        level=level,
        dns_queries=tuple(dns_set),
        http_requests=tuple(http_list),
        cleartext_ports=tuple(cleartext_svc),
        non_tor_destinations=tuple(non_tor),
        findings=tuple(findings[:100]),
    )


def inspect_pcap_file(path: str | Path, *, allowlist_ips: Sequence[str] = ()) -> PcapLeakReport:
    """Safely read and inspect a non-symlink PCAP/PCAPNG file (capped at 16 MiB)."""
    import stat as _stat

    src = Path(path)
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise PcapParseError(f"Not a regular file: {src}") from exc
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not _stat.S_ISREG(st.st_mode):
            raise PcapParseError(f"Not a regular file: {src}")
        if st.st_size > MAX_PCAP_BYTES:
            raise PcapParseError(f"Capture exceeds maximum {MAX_PCAP_BYTES} bytes")
        data = fh.read(MAX_PCAP_BYTES + 1)
    if len(data) > MAX_PCAP_BYTES:
        raise PcapParseError(f"Capture exceeds maximum {MAX_PCAP_BYTES} bytes")
    return inspect_pcap_leaks(data, allowlist_ips=allowlist_ips)


def export_leak_report_kcase(
    report: PcapLeakReport,
    out_path: str | Path,
    passphrase: str,
    *,
    case_id: str = "kaerunet-leak-audit",
) -> Path:
    """Pack a `PcapLeakReport` JSON summary into an encrypted `.kcase` bundle via `kaeru_casebook`."""
    import kaeru_casebook as cb

    out = Path(out_path)
    if out.is_symlink():
        raise PcapParseError("Output path must not be a symlink")
    payload = json.dumps(report.to_dict(), indent=2, sort_keys=True).encode("utf-8")
    blob = cb.pack_casebook_bytes(
        case_id,
        [{"kind": "net_pcap", "path": "net/leak_report.json", "data": payload}],
        passphrase,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(blob)
        fh.flush()
        os.fsync(fh.fileno())
    return out
