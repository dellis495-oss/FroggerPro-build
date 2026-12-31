# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Host unit tests for kaeru_net_core."""
from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_net_core as net  # noqa: E402

SAMPLE_PROC_TCP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:235A 00000000:0000 0A 00000000:00000000 00:00000000 00000000   110        0 12345 1 0000000000000000 100 0 0 10 0
   1: 0A01A8C0:C123 0410D9AC:01BB 01 00000000:00000000 02:00000100 00000000  1000        0 23456 2 0000000000000000 20 4 30 10 -1
   2: 0A01A8C0:C124 0101A8C0:0035 01 00000000:00000000 00:00000000 00000000  1000        0 34567 1 0000000000000000 20 4 30 10 -1
   3: 0A01A8C0:C125 01010101:01BB 01 00000000:00000000 00:00000000 00000000  1000        0 45678 1 0000000000000000 20 4 30 10 -1
"""

SAMPLE_PROC_TCP6 = """  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000001000000:235A 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 110 0 99999 1 0 100 0 0 10 0
   1: 0000000000000000FFFF00000A01A8C0:D000 0000000000000000FFFF00000100F09D:01BB 01 00000000:00000000 00:00000000 00000000 1000 0 88888 1 0 100 0 0 10 0
"""

SAMPLE_SS = """Netid State  Recv-Q Send-Q Local Address:Port  Peer Address:Port Process
tcp   LISTEN 0      128    127.0.0.1:9050      0.0.0.0:*         users:(("tor",pid=412,fd=6))
tcp   ESTAB  0      0      192.168.1.10:52344  172.217.16.4:443  users:(("chromium",pid=1999,fd=42))
udp   UNCONN 0      0      192.168.1.10:49152  9.9.9.9:53        users:(("systemd-resolve",pid=222,fd=12))
"""

SAMPLE_NFT = """table inet kaeru {
    chain input {
        type filter hook input priority filter; policy drop;
        ct state established,related accept
        iif lo accept
    }
    chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 172.217.0.0/16 counter drop
    }
}
"""


def test_parse_proc_tcp_and_classify():
    flows = net.parse_proc_net_text(
        SAMPLE_PROC_TCP,
        "tcp",
        uid_map={110: "tor", 1000: "user"},
        inode_map={23456: (900, "tracker-probe")},
    )
    assert len(flows) == 4
    # 127.0.0.1:9050 LISTEN -> TOR
    assert flows[0].local_ip == "127.0.0.1"
    assert flows[0].local_port == 9050
    assert flows[0].state == "LISTEN"
    assert flows[0].classification == net.CLASS_TOR
    # 172.217.16.4:443 -> TRACKER
    assert flows[1].remote_ip == "172.217.16.4"
    assert flows[1].remote_port == 443
    assert flows[1].pid == 900
    assert flows[1].classification == net.CLASS_TRACKER
    # 192.168.1.1:53 -> LAN
    assert flows[2].remote_ip == "192.168.1.1"
    assert flows[2].classification == net.CLASS_LAN
    # 1.1.1.1:443 -> WAN
    assert flows[3].remote_ip == "1.1.1.1"
    assert flows[3].classification == net.CLASS_WAN


def test_parse_proc_tcp6_mapped_and_loopback():
    flows = net.parse_proc_net_text(SAMPLE_PROC_TCP6, "tcp6")
    assert len(flows) == 2
    assert flows[0].local_ip == "::1"
    assert flows[0].classification == net.CLASS_TOR
    assert flows[1].local_ip == "192.168.1.10"
    assert flows[1].remote_ip == "157.240.0.1"
    assert flows[1].classification == net.CLASS_TRACKER


def test_parse_ss_and_counts():
    flows = net.parse_ss_tunap(SAMPLE_SS)
    assert len(flows) == 3
    counts = net.summarize_counts(flows)
    assert counts[net.CLASS_TOR] == 1
    assert counts[net.CLASS_TRACKER] == 1
    assert counts[net.CLASS_WAN] == 1
    assert flows[0].process == "tor"
    assert flows[1].state == "ESTABLISHED"
    assert flows[2].proto == "udp"


def test_parse_nft_ruleset():
    chains = net.parse_nft_ruleset(SAMPLE_NFT)
    assert len(chains) == 2
    assert chains[0].family == "inet"
    assert chains[0].table == "kaeru"
    assert chains[0].chain == "input"
    assert chains[0].policy == "drop"
    assert chains[0].rule_count == 2
    assert chains[1].chain == "output"
    assert chains[1].rule_count == 1


def test_block_rule_and_modes():
    rule = net.generate_nft_block_rule("172.217.16.4", 443, "tcp").splitlines()
    assert rule[0].endswith("add table inet kaeru_net") and "add chain" in rule[1]
    assert rule[2].endswith("ip daddr 172.217.16.4 tcp dport 443 counter reject")
    assert "ip6 daddr 2a03:2880::1 counter reject" in net.generate_nft_block_rule("2a03:2880::1")
    assert "ip daddr 10.0.0.0/8 counter" in net.generate_nft_block_rule("10.1.2.3/8")
    for bad in ("not-an-ip", "10.0.0.0/33", "1.2.3.4; reboot"):
        with pytest.raises(ValueError):
            net.generate_nft_block_rule(bad)
    with pytest.raises(ValueError):
        net.generate_nft_block_rule("1.2.3.4", 70000)


def test_mode_commands_exist_in_ryu_mode():
    found = (p / "ryu-linux/ryu-linux-base/bin/ryu-mode" for p in Path(__file__).resolve().parents)
    tool = next((p for p in found if p.is_file()), None)
    if tool is None:
        pytest.skip("Ryu Arch source not present")
    assert f"set <{'|'.join(('ops', 'dark', 'hardened', 'lab', 'rf'))}>" in tool.read_text()
    assert set(net.MODES) == {"ops", "dark", "hardened", "lab", "rf"}


def test_pcap_header_and_export(tmp_path):
    flows = net.parse_proc_net_text(SAMPLE_PROC_TCP, "tcp")
    paths = net.export_snapshot(flows, out_dir=tmp_path, stem="unit")
    assert paths["json"].is_file()
    assert paths["pcap"].is_file()
    pcap = paths["pcap"].read_bytes()
    magic, major, minor, _tz, _sig, _snap, linktype = struct.unpack("<IHHiIII", pcap[:24])
    assert magic == 0xA1B2C3D4
    assert (major, minor) == (2, 4)
    assert linktype == 101
    assert len(pcap) > 24


def test_classify_process_hint_and_loopback():
    cls, _ = net.classify_endpoint("8.8.8.8", 443, process="com.facebook.analytics")
    assert cls == net.CLASS_TRACKER
    cls2, _ = net.classify_endpoint("127.0.0.1", 8080)
    assert cls2 == net.CLASS_LOCAL


def test_export_snapshot_rejects_path_traversal(tmp_path):
    flows = net.parse_proc_net_text(SAMPLE_PROC_TCP, "tcp")
    for bad in ("../escape", "sub/name", "a\\b", ".."):
        with pytest.raises(ValueError):
            net.export_snapshot(flows, out_dir=tmp_path, stem=bad)


def test_split_ss_addr_handles_malformed_zone_port():
    assert net._split_ss_addr("[fe80::1%wlan0]:badport") == ("fe80::1", 0)


_WG_PRIV = "cO+4q2d4X9p2sL5nK8mJ1hG4fD7sA0zX3cV6bN9mQ2E="
_WG_PUB = "aB+4q2d4X9p2sL5nK8mJ1hG4fD7sA0zX3cV6bN9mQ2E="
_WG_PSK = "dE+4q2d4X9p2sL5nK8mJ1hG4fD7sA0zX3cV6bN9mQ2E="


def test_wireguard_validator_no_secret_leak_and_killswitch_warning():
    cfg_no_ks = f"""
[Interface]
PrivateKey = {_WG_PRIV}
Address = 10.66.66.2/32, fd42:42:42::2/128
DNS = 10.66.66.1

[Peer]
PublicKey = {_WG_PUB}
PresharedKey = {_WG_PSK}
AllowedIPs = 0.0.0.0/0
Endpoint = vpn.example:51820
"""
    res = net.parse_and_validate_wireguard(cfg_no_ks)
    assert res.valid
    assert res.has_private_key and res.private_key_valid
    assert res.peers[0].has_preshared_key and res.peers[0].preshared_key_valid
    assert not res.has_killswitch_hook
    assert res.risk == net.RISK_HIGH
    joined = " ".join(res.issues)
    assert "IPv6 leak" in joined
    assert "FAIL-CLOSED WARNING" in joined
    assert _WG_PRIV not in repr(res)
    assert _WG_PSK not in repr(res)

    cfg_hardened = f"""
[Interface]
PrivateKey = {_WG_PRIV}
Address = 10.66.66.2/32
DNS = 10.66.66.1
PostUp = iptables -I OUTPUT ! -o %i -j REJECT

[Peer]
PublicKey = {_WG_PUB}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = [2001:db8::1]:51820
"""
    res2 = net.parse_and_validate_wireguard(cfg_hardened)
    assert res2.valid
    assert res2.has_killswitch_hook
    assert res2.risk == net.RISK_SAFE
    assert _WG_PRIV not in repr(res2)

    bad_cfg = "[Interface]\nPrivateKey = NOT-A-KEY-SECRET-12345\n[Peer]\nPublicKey = BAD\nAllowedIPs = 999.0.0.0/1\n"
    res3 = net.parse_and_validate_wireguard(bad_cfg)
    assert not res3.valid
    assert res3.risk == net.RISK_HIGH
    assert "NOT-A-KEY-SECRET-12345" not in repr(res3)


def test_killswitch_rule_generator_and_status():
    for profile in (net.PROFILE_NORMAL, net.PROFILE_STEALTH, net.PROFILE_TOR_STRICT, net.PROFILE_AIRGAP_HARDENED):
        nft = net.generate_killswitch_rules(profile, backend="nftables", wg_interface="wg0", tor_uid=110)
        assert "table inet kaeru_killswitch" in nft
        ipt = net.generate_killswitch_rules(profile, backend="iptables", wg_interface="wg0", tor_uid=110)
        assert "iptables -w" in ipt

    tor_nft = net.generate_killswitch_rules(net.PROFILE_TOR_STRICT, tor_uid=110)
    assert "meta skuid 110 accept" in tor_nft
    assert "drop all non-Tor egress" in tor_nft

    airgap_nft = net.generate_killswitch_rules(net.PROFILE_AIRGAP_HARDENED)
    assert "airgap loopback only" in airgap_nft

    with pytest.raises(ValueError):
        net.generate_killswitch_rules("unknown")
    with pytest.raises(ValueError):
        net.generate_killswitch_rules(net.PROFILE_STEALTH, wg_interface="wg0; rm -rf /")
    with pytest.raises(ValueError):
        net.generate_killswitch_rules(net.PROFILE_STEALTH, wg_interface="-j")

    assert net.evaluate_killswitch_status(net.PROFILE_NORMAL, []).state == net.KS_NOT_REQUIRED
    assert net.evaluate_killswitch_status(net.PROFILE_TOR_STRICT, []).state == net.KS_INACTIVE
    drop_chains = [
        net.NftRuleSummary("inet", "kaeru", "input", "drop", 1),
        net.NftRuleSummary("inet", "kaeru", "output", "drop", 1),
    ]
    assert net.evaluate_killswitch_status(net.PROFILE_TOR_STRICT, drop_chains).state == net.KS_ACTIVE


def test_killswitch_keeps_the_tunnel_and_replies_working():
    nft = net.generate_killswitch_rules(net.PROFILE_STEALTH, backend="nftables", wg_interface="wg0")
    out = nft[nft.index("chain output"):]
    # DNS inside the tunnel is fine, so the tunnel comes first; WireGuard's own packets must get out.
    assert out.index('oifname "wg0" accept') < out.index("udp dport 53")
    assert "meta mark 0xca6c accept" in out
    assert "established" not in out  # connections from before the switch must not keep leaking

    ipt = net.generate_killswitch_rules(net.PROFILE_STEALTH, backend="iptables", wg_interface="wg0")
    lines = ipt.splitlines()
    assert "iptables -w -A KAERU_KS_IN -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN" in lines
    assert "iptables -w -A KAERU_KS_IN -i lo -j RETURN" in lines
    assert lines.index("iptables -w -A KAERU_KS_OUT -o wg0 -j RETURN") < lines.index(
        "iptables -w -A KAERU_KS_OUT -p udp --dport 53 -j REJECT")
    assert "-F OUTPUT" not in ipt and "-P " not in ipt  # other firewall rules stay as they are

    own = [
        net.NftRuleSummary("ip", "filter", "KAERU_KS_IN", "", 3),
        net.NftRuleSummary("ip", "filter", "KAERU_KS_OUT", "", 3),
    ]
    assert net.evaluate_killswitch_status(net.PROFILE_STEALTH, own).state == net.KS_ACTIVE


def test_rogue_ap_and_profile_audit():
    clean = net.score_ap_risk("HomeLab", "aa:bb:cc:dd:ee:01", encryption="WPA3", known_bssids=["aa:bb:cc:dd:ee:01"])
    assert clean.level == "LOW" and clean.score == 0

    evil = net.score_ap_risk(
        "Free Airport WiFi",
        "de:ad:be:ef:00:01",
        encryption="OPEN",
        known_bssids=["aa:bb:cc:dd:ee:01"],
        known_encryption="WPA2",
        captive_http_status=302,
        dns_answers=["192.168.1.1"],
        gateway_ip="192.168.1.1",
    )
    assert evil.level == "HIGH" and evil.score == 100
    assert any("Evil-twin" in s for s in evil.signals)
    assert any("downgrade" in s for s in evil.signals)
    assert any("Captive-portal" in s for s in evil.signals)

    flows = net.parse_proc_net_text(SAMPLE_PROC_TCP, "tcp")
    report = net.audit_opsec_profile(
        net.PROFILE_AIRGAP_HARDENED,
        flows,
        chains=[],
        mac_randomized=False,
        radios_active=["wifi"],
    )
    assert report.status == "FAIL"
    assert report.score < 50


def _build_dns_query(domain: str) -> bytes:
    hdr = struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    q = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.split(".")) + b"\x00"
    return hdr + q + struct.pack(">HH", 1, 1)


def _ipv4_udp(src: str, dst: str, sport: int, dport: int, payload: bytes) -> bytes:
    import ipaddress
    udp = struct.pack(">HHHH", sport, dport, 8 + len(payload), 0) + payload
    ip = struct.pack(
        "!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0,
        ipaddress.IPv4Address(src).packed, ipaddress.IPv4Address(dst).packed,
    )
    return ip + udp


def _ipv4_tcp(src: str, dst: str, sport: int, dport: int, payload: bytes) -> bytes:
    import ipaddress
    tcp = struct.pack("!HHLLBBHHH", sport, dport, 1, 1, 0x50, 0x18, 4096, 0, 0) + payload
    ip = struct.pack(
        "!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0,
        ipaddress.IPv4Address(src).packed, ipaddress.IPv4Address(dst).packed,
    )
    return ip + tcp


def _pack_pcap(pkts: list[bytes], *, endian: str = "<", linktype: int = 101) -> bytes:
    magic = b"\xd4\xc3\xb2\xa1" if endian == "<" else b"\xa1\xb2\xc3\xd4"
    out = [magic, struct.pack(endian + "HHIIII", 2, 4, 0, 0, 65535, linktype)]
    for p in pkts:
        out.append(struct.pack(endian + "IIII", 1700000000, 0, len(p), len(p)))
        out.append(p)
    return b"".join(out)


def _pack_pcapng(pkts: list[bytes], *, linktype: int = 101) -> bytes:
    # SHB (LE)
    shb_body = b"\x4d\x3c\x2b\x1a" + struct.pack("<HHq", 1, 0, -1)
    shb = struct.pack("<II", 0x0A0D0D0A, 12 + len(shb_body)) + shb_body + struct.pack("<I", 12 + len(shb_body))
    # IDB
    idb_body = struct.pack("<HHI", linktype, 0, 65535)
    idb = struct.pack("<II", 0x00000001, 12 + len(idb_body)) + idb_body + struct.pack("<I", 12 + len(idb_body))
    blocks = [shb, idb]
    for p in pkts:
        pad = (4 - (len(p) % 4)) % 4
        epb_body = struct.pack("<IIIII", 0, 0, 0, len(p), len(p)) + p + (b"\x00" * pad)
        tlen = 12 + len(epb_body)
        blocks.append(struct.pack("<II", 0x00000006, tlen) + epb_body + struct.pack("<I", tlen))
    return b"".join(blocks)


def test_pcap_le_be_and_pcapng_leak_inspector(tmp_path):
    dns_pkt = _ipv4_udp("192.168.1.5", "8.8.8.8", 50000, 53, _build_dns_query("tracker.example.org"))
    http_pkt = _ipv4_tcp(
        "192.168.1.5", "93.184.216.34", 50001, 80,
        b"GET /beacon HTTP/1.1\r\nHost: example.org\r\nAuthorization: Bearer SECRET123\r\n\r\n",
    )
    ftp_pkt = _ipv4_tcp("192.168.1.5", "198.51.100.10", 50002, 21, b"USER test\r\n")
    tor_pkt = _ipv4_tcp("127.0.0.1", "127.0.0.1", 50003, 9050, b"\x05\x01\x00")

    for endian in ("<", ">"):
        pcap = _pack_pcap([dns_pkt, http_pkt, ftp_pkt, tor_pkt], endian=endian, linktype=101)
        rep = net.inspect_pcap_leaks(pcap)
        assert rep.format == "pcap"
        assert rep.packet_count == 4 and rep.parsed_ip_packets == 4
        assert "tracker.example.org" in rep.dns_queries
        assert any("example.org GET /beacon" in r for r in rep.http_requests)
        assert "SECRET123" not in str(rep.to_dict())
        assert "FTP" in rep.cleartext_ports and "HTTP" in rep.cleartext_ports
        assert rep.level == "HIGH" and rep.score >= 60

    # Ethernet-wrapped PCAPNG
    eth_dns = b"\x00" * 12 + b"\x08\x00" + dns_pkt
    pcapng = _pack_pcapng([eth_dns], linktype=1)
    rep_ng = net.inspect_pcap_leaks(pcapng)
    assert rep_ng.format == "pcapng"
    assert "tracker.example.org" in rep_ng.dns_queries
    assert rep_ng.score >= 25

    # Clean encrypted TLS to allowlisted IP -> LOW risk
    clean_tls = _ipv4_tcp("192.168.1.5", "198.51.100.5", 50010, 443, b"\x16\x03\x01\x00\x05hello")
    rep_clean = net.inspect_pcap_leaks(_pack_pcap([clean_tls]), allowlist_ips=["198.51.100.5"])
    assert rep_clean.score == 0 and rep_clean.level == "LOW"

    # Fail-closed on empty, corrupt, truncated, oversized
    for bad in (b"", b"NOTPCAP12345678901234567890", _pack_pcap([dns_pkt])[:-5]):
        with pytest.raises(net.PcapParseError):
            net.inspect_pcap_leaks(bad)
    with pytest.raises(net.PcapParseError, match="maximum"):
        net.inspect_pcap_leaks(b"\x00" * (net.MAX_PCAP_BYTES + 1))

    # File helper refuses symlinks
    real_f = tmp_path / "cap.pcap"
    real_f.write_bytes(_pack_pcap([clean_tls]))
    assert net.inspect_pcap_file(real_f).level == "LOW"
    sym_f = tmp_path / "sym.pcap"
    sym_f.symlink_to(real_f)
    with pytest.raises(net.PcapParseError, match="regular file"):
        net.inspect_pcap_file(sym_f)


VEC_X509_DER_B64 = (
    "MIIBcjCCAUygAwIBAgIDASNFMA0GCSqGSIb3DQEBBQUAMBwxGjAYBgNVBAMMEXJ5dS5leGFtcGxlLmxvY2FsMB4XDTI0MDEwMTAwMDAwMFoX"
    "DTI2MDEwMTAwMDAwMFowHDEaMBgGA1UEAwwRcnl1LmV4YW1wbGUubG9jYWwwgZ8wDQYJKoZIhvcNAQEBBQADgY0AMIGJAoGBAMUBAgMEBQYH"
    "CAkKCwwNDg8QERITFBUWFxgZGhscHR4fICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj9AQUJDREVGR0hJSktMTU5PUFFSU1RVVldY"
    "WVpbXF1eX2BhYmNkZWZnaGlqa2xtbm9wcXJzdHV2d3h5ent8fX5/AgMBAAGjMzAxMC8GA1UdEQQoMCaCEXJ5dS5leGFtcGxlLmxvY2Fsggsq"
    "LnJ5dS5sb2NhbIcEwAACCjANBgkqhkiG9w0BAQUFAAMRAKurq6urq6urq6urq6urq6s="
)


def test_x509_cert_inspector_der_and_pem_shared_vector():
    import base64

    der = base64.b64decode(VEC_X509_DER_B64)
    pem = "-----BEGIN CERTIFICATE-----\n" + "\n".join(VEC_X509_DER_B64[i:i+64] for i in range(0, len(VEC_X509_DER_B64), 64)) + "\n-----END CERTIFICATE-----\n"

    for inp in (der, pem, pem.encode("ascii")):
        info = net.inspect_x509_cert(inp, now_epoch=1798761600)  # 2027-01-01 -> expired
        assert info.subject_cn == "ryu.example.local"
        assert info.issuer_cn == "ryu.example.local"
        assert info.serial_hex == "012345"
        assert info.not_before_utc == "2024-01-01T00:00:00Z"
        assert info.not_after_utc == "2026-01-01T00:00:00Z"
        assert info.expired is True
        assert info.not_yet_valid is False
        assert info.self_signed is True
        assert info.signature_algorithm == "sha1WithRSAEncryption"
        assert info.weak_signature is True
        assert info.public_key_algorithm == "RSA"
        assert info.rsa_bits == 1024
        assert info.weak_key is True
        assert info.san_dns == ("ryu.example.local", "*.ryu.local")
        assert info.san_ip == ("192.0.2.10",)
        assert info.cert_sha256_hex == "57e7ae2e84b6e7a7b0fdac1bf03b9e6a051b334032f7c55cf4a39654b919e714"
        assert info.spki_sha256_hex == "aaa98df756375bcdba36dbc1049d942e8d0bb5612cc240a28abd3ad25854f293"
        assert info.spki_pin_b64 == "qqmN91Y3W826NtvBBJ2ULo0LtWEswkCiir060lhU8pM="
        assert len(info.warnings) == 4

    # Inside validity window -> not expired
    valid_now = net.inspect_x509_cert(der, now_epoch=1735689600)  # 2025-01-01
    assert valid_now.expired is False and valid_now.not_yet_valid is False

    # Fail-closed on truncated, trailing bytes, indefinite length, corrupt PEM, oversized
    for bad in (b"", der[:-10], der + b"\x00", b"\x30\x80\x00\x00", "-----BEGIN CERTIFICATE-----\n!!!\n-----END CERTIFICATE-----"):
        with pytest.raises(net.CertParseError):
            net.inspect_x509_cert(bad)
    with pytest.raises(net.CertParseError, match="exceeds"):
        net.inspect_x509_cert(b"\x00" * (net.MAX_CERT_BYTES + 1))


def test_offline_dns_resolver_privacy_auditor():
    quad9 = net.audit_dns_resolver("https://dns.quad9.net/dns-query")
    assert quad9.transport == "doh" and quad9.provider == "Quad9"
    assert quad9.score == 100 and quad9.level == "LOW" and quad9.findings == ()

    mullvad = net.audit_dns_resolver("tls://dns.mullvad.net:853")
    assert mullvad.transport == "dot" and mullvad.provider == "Mullvad DNS"
    assert mullvad.score == 100 and mullvad.level == "LOW"

    cf = net.audit_dns_resolver("1.1.1.1:853")
    assert cf.transport == "dot" and cf.provider == "Cloudflare"
    assert cf.score == 90 and cf.level == "LOW"

    bad = net.audit_dns_resolver("8.8.8.8:53", dnssec=False, plaintext_fallback=True)
    assert bad.transport == "plain" and bad.score == 0 and bad.level == "HIGH"
    assert any("Plaintext DNS" in f for f in bad.findings)
    assert any("fallback" in f for f in bad.findings)
    assert any("DNSSEC" in f for f in bad.findings)

    no_verify = net.audit_dns_resolver(
        "https://dns.quad9.net/dns-query",
        verify_tls=False,
        ecs_enabled=True,
        qname_minimization=False,
    )
    assert no_verify.score == 55 and no_verify.level == "MEDIUM"

    unknown = net.audit_dns_resolver("resolver.custom.example")
    assert unknown.transport == "unknown" and unknown.provider == "Unknown" and unknown.score == 70

    local = net.audit_dns_resolver("127.0.0.1:53", protocol="plain")
    assert local.provider == "Local Stub" and any("loopback" in f for f in local.findings)

    with pytest.raises(ValueError):
        net.audit_dns_resolver("   ")
