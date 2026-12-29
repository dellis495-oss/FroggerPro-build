# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for KaeruNet: visual firewall & live connection map.

Parses `/proc/net/{tcp,tcp6,udp,udp6}`, `ss -tunap`, and `nft list ruleset`,
classifies endpoints (`LOCAL`, `LAN`, `TOR`, `TRACKER`, `WAN`) with built-in
offline tracker heuristics, previews `nftables` / `kaeru-mode` rules, and
exports JSON summaries or synthetic PCAP-header metadata snapshots to `ryu_shared`.
"""
from __future__ import annotations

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
        return host_part.strip("[]").split("%", 1)[0], 0 if port_part == "*" else int(port_part)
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


def generate_nft_block_rule(ip: str, port: int | None = None, proto: str = "tcp") -> str:
    """Generate a preview-only nftables drop rule for an endpoint."""
    clean = ip.strip().split("%", 1)[0]
    addr = ipaddress.ip_address(clean)
    family = "ip6" if addr.version == 6 else "ip"
    p = proto.lower().rstrip("6")
    if p not in ("tcp", "udp"):
        p = "tcp"
    if port and 1 <= port <= 65535:
        return (
            f"nft add rule inet kaeru output {family} daddr {addr} "
            f"{p} dport {port} counter drop"
        )
    return f"nft add rule inet kaeru output {family} daddr {addr} counter drop"


def generate_kaeru_mode_preview(mode: str) -> list[str]:
    """Preview nftables / kaeru-mode posture commands without executing them."""
    m = mode.strip().lower()
    if m == "dark":
        return [
            "kaeru-mode dark",
            "nft add table inet kaeru",
            "nft 'add chain inet kaeru output { type filter hook output priority 0; policy drop; }'",
            "nft add rule inet kaeru output oif lo accept",
            "nft add rule inet kaeru output ct state established,related accept",
            "nft add rule inet kaeru output counter drop",
        ]
    if m == "hardened":
        return [
            "kaeru-mode hardened",
            "nft add table inet kaeru",
            "nft 'add chain inet kaeru input { type filter hook input priority 0; policy drop; }'",
            "nft 'add chain inet kaeru output { type filter hook output priority 0; policy accept; }'",
            "nft add rule inet kaeru input ct state established,related accept",
            "nft add rule inet kaeru input iif lo accept",
            "nft add rule inet kaeru output ip daddr { 172.217.0.0/16, 157.240.0.0/16 } counter drop",
        ]
    if m == "rf":
        return [
            "kaeru-mode rf",
            "rfkill block all",
            "nft 'add chain inet kaeru output { type filter hook output priority 0; policy drop; }'",
            "nft add rule inet kaeru output oif lo accept",
        ]
    return [
        "kaeru-mode normal",
        "nft flush table inet kaeru",
    ]


def build_pcap_header(linktype: int = 101, snaplen: int = 65535) -> bytes:
    """Build a valid 24-byte libpcap global header (little-endian, microsecond precision).

    linktype 101 = LINKTYPE_RAW (raw IPv4/IPv6).
    """
    return struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, snaplen, linktype)


def build_pcap_flow_snapshot(flows: Sequence[NetFlow], snap_time: float | None = None) -> bytes:
    """Generate a valid libpcap file containing synthetic IPv4/TCP metadata packets for flow export."""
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
    name = stem or time.strftime("kaerunet-%Y%m%d-%H%M%S")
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
        pcap_path = target / f"{name}.pcap"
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
