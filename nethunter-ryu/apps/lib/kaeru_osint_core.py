# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline OSINT suite core for Linux KaeruOSINT.

Parity port of Android KaeruOSINT offline capabilities:
- Multi-engine OSINT dork templates & custom dork composer
- IOC extractor, defang/refang, and URL redirect unwrapper
- Hash, IPv4/IPv6 (+ EUI-64), domain/IDN/lookalike, JWT, and pure-Python JPEG EXIF analyzers
- AES-256-GCM encrypted local casebook (atomic 0600 writes, symlink refusal)
- .kcase import/export/verification via read-only kaeru_casebook
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import time
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import kaeru_casebook as casebook
import kaeru_fs as kfs

CASEBOOK_MAGIC = b"KCSB1\x00\x00\x00"
SALT_LEN = 16
NONCE_LEN = 12
HEADER_LEN = len(CASEBOOK_MAGIC) + SALT_LEN + NONCE_LEN  # 36 bytes
DEFAULT_ITERATIONS = 210_000
MIN_ITERATIONS = 1_000
FALLBACK_CASEBOOK_PATH = Path.home() / ".local/share/ryukaeru/osint/casebook.enc"


class OsintError(Exception):
    """Raised on invalid input or casebook crypto/IO errors."""


# ---------------------------------------------------------------- search engines & dorks

SEARCH_ENGINES: dict[str, tuple[str, str]] = {
    "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q={q}"),
    "startpage": ("Startpage", "https://www.startpage.com/sp/search?query={q}"),
    "brave": ("Brave", "https://search.brave.com/search?q={q}"),
    "google": ("Google", "https://www.google.com/search?q={q}"),
    "bing": ("Bing", "https://www.bing.com/search?q={q}"),
    "yandex": ("Yandex", "https://yandex.com/search/?text={q}"),
    "github": ("GitHub Code", "https://github.com/search?type=code&q={q}"),
}

DORK_TEMPLATES: tuple[dict[str, str], ...] = (
    {"id": "exp-dir", "category": "Exposure", "title": "Open directories", "template": 'site:{t} intitle:"index of"'},
    {"id": "exp-env", "category": "Exposure", "title": "Exposed .env / config", "template": 'site:{t} (ext:env OR ext:ini OR ext:cfg OR ext:yml) "PASSWORD" OR "SECRET"'},
    {"id": "exp-login", "category": "Exposure", "title": "Admin & login portals", "template": "site:{t} (inurl:admin OR inurl:login OR inurl:dashboard OR intitle:\"sign in\")"},
    {"id": "exp-backup", "category": "Exposure", "title": "Backup archives", "template": "site:{t} (ext:bak OR ext:old OR ext:sql OR ext:zip OR ext:tar.gz)"},
    {"id": "doc-pdf", "category": "Documents", "title": "Public PDFs & slides", "template": "site:{t} (filetype:pdf OR filetype:pptx OR filetype:docx)"},
    {"id": "doc-csv", "category": "Documents", "title": "Spreadsheets & exports", "template": "site:{t} (filetype:xlsx OR filetype:xls OR filetype:csv)"},
    {"id": "doc-conf", "category": "Documents", "title": "Confidential markings", "template": 'site:{t} filetype:pdf ("confidential" OR "internal use only")'},
    {"id": "infra-sub", "category": "Infrastructure", "title": "Subdomain sweep", "template": "site:*.{t} -www.{t}"},
    {"id": "infra-api", "category": "Infrastructure", "title": "API docs & Swagger", "template": "site:{t} (inurl:swagger OR inurl:openapi OR inurl:graphql OR inurl:/api/v)"},
    {"id": "infra-err", "category": "Infrastructure", "title": "Stack traces & errors", "template": 'site:{t} ("SQL syntax" OR "Traceback" OR "Exception in thread")'},
    {"id": "id-email", "category": "Identity", "title": "Email mentions", "template": '"@{t}"'},
    {"id": "id-paste", "category": "Identity", "title": "Paste & leak mentions", "template": '"{t}" (site:pastebin.com OR site:gist.github.com OR site:paste.ee)'},
    {"id": "code-key", "category": "Code", "title": "API keys & tokens", "template": '"{t}" (password OR api_key OR secret OR "BEGIN RSA PRIVATE KEY")'},
    {"id": "code-repo", "category": "Code", "title": "GitHub / GitLab mentions", "template": '"{t}" (site:github.com OR site:gitlab.com)'},
)

DORK_CATEGORIES: tuple[str, ...] = ("All", "Exposure", "Documents", "Infrastructure", "Identity", "Code")


def render_dork(template: str, target: str, engine: str = "duckduckgo") -> tuple[str, str]:
    """Render a dork template for a target and return ``(query, search_url)``."""
    clean_target = refang((target or "").strip())
    if not clean_target:
        raise OsintError("Enter a domain or keyword target first")
    if engine not in SEARCH_ENGINES:
        raise OsintError(f"Unsupported search engine: {engine}")
    query = template.replace("{t}", clean_target)
    url = SEARCH_ENGINES[engine][1].format(q=quote_plus(query))
    return query, url


def compose_dork(
    target: str = "",
    *,
    use_site: bool = True,
    filetype: str = "",
    inurl: str = "",
    intitle: str = "",
    intext: str = "",
    exclude: str = "",
    extra: str = "",
    engine: str = "duckduckgo",
) -> tuple[str, str]:
    """Build a custom OSINT dork query and search URL."""
    if engine not in SEARCH_ENGINES:
        raise OsintError(f"Unsupported search engine: {engine}")
    parts: list[str] = []
    t = refang((target or "").strip())
    if t:
        parts.append(f"site:{t}" if use_site else f'"{t}"')
    if filetype.strip():
        parts.append(f"filetype:{filetype.strip().lstrip('.')}")
    if inurl.strip():
        parts.append(f"inurl:{inurl.strip()}")
    if intitle.strip():
        parts.append(f'intitle:"{intitle.strip()}"' if " " in intitle.strip() else f"intitle:{intitle.strip()}")
    if intext.strip():
        parts.append(f'intext:"{intext.strip()}"' if " " in intext.strip() else f"intext:{intext.strip()}")
    for ex in exclude.replace(",", " ").split():
        ex = ex.strip().lstrip("-")
        if ex:
            parts.append(f"-{ex}")
    if extra.strip():
        parts.append(extra.strip())
    if not parts:
        raise OsintError("Add a target or at least one dork operator")
    query = " ".join(parts)
    url = SEARCH_ENGINES[engine][1].format(q=quote_plus(query))
    return query, url


def list_dorks(category: str = "All") -> list[dict[str, str]]:
    cat = (category or "All").strip()
    if cat == "All":
        return list(DORK_TEMPLATES)
    return [d for d in DORK_TEMPLATES if d["category"].lower() == cat.lower()]


# ---------------------------------------------------------------- defang / refang / IOC extractor

_RE_URL = re.compile(r"(?i)\bhttps?://[^\s<>\"')\]\}]+")
_RE_EMAIL = re.compile(r"(?i)\b[a-z0-9._%+-]{1,64}@[a-z0-9.-]{1,253}\.[a-z]{2,24}\b")
_RE_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b")
_RE_IPV6 = re.compile(r"(?i)(?<![0-9a-f:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![0-9a-f:])")
_RE_DOMAIN = re.compile(
    r"(?i)\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:com|net|org|io|gov|edu|mil|co|uk|de|fr|jp|au|ca|nl|ch|se|no|fi|ru|cn|in|br|es|it|pl|ua|cz|kr|tw|hk|sg|ae|il|"
    r"me|tv|cc|info|biz|xyz|app|dev|ai|cloud|tech|online|site|top|pro|onion|arpa|gg|sh|ly|to|eu|us|nz|za|at|be|dk|ie|pt|zip|mov)\b"
)
_RE_CVE = re.compile(r"(?i)\bCVE-(?:1999|20\d{2})-\d{4,7}\b")
_RE_ASN = re.compile(r"(?i)\bAS\d{1,10}\b")
_RE_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]*\b")
_RE_AWS = re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA)[A-Z0-9]{16}\b")
_RE_MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
_RE_HEX = re.compile(r"\b[0-9a-fA-F]{32,128}\b")
_RE_BTC_BECH32 = re.compile(r"\bbc1[ac-hj-np-z02-9]{25,62}\b")
_RE_BTC_LEGACY = re.compile(r"\b[13][a-km-zA-HJ-NP-Z1-9]{25,34}\b")
_RE_ETH = re.compile(r"\b0x[0-9a-fA-F]{40}\b")
_RE_XMR = re.compile(r"\b4[0-9AB][1-9A-HJ-NP-Za-km-z]{93}\b")

HASH_LENGTHS = {
    32: "MD5 / NTLM",
    40: "SHA-1",
    56: "SHA-224",
    64: "SHA-256",
    96: "SHA-384",
    128: "SHA-512",
}

RISKY_TLDS = frozenset({"zip", "mov", "top", "xyz", "gq", "tk", "ml", "cf", "ga", "click", "loan", "work"})
WRAPPER_PARAMS = frozenset({"url", "u", "q", "target", "dest", "destination", "redirect", "redirect_url", "redir", "next", "continue", "r", "link", "to"})


def refang(text: str) -> str:
    s = text or ""
    s = re.sub(r"(?i)hxxps\s*\[\s*://\s*\]|hxxps://", "https://", s)
    s = re.sub(r"(?i)hxxp\s*\[\s*://\s*\]|hxxp://", "http://", s)
    s = s.replace("[://]", "://").replace("[.]", ".").replace("(.)", ".")
    s = s.replace("[@]", "@").replace("(@)", "@")
    s = re.sub(r"(?i)\[at\]", "@", s)
    s = re.sub(r"(?i)\[dot\]", ".", s)
    return s


def defang(text: str) -> str:
    s = text or ""
    s = re.sub(r"(?i)\bhttps://", "hxxps[://]", s)
    s = re.sub(r"(?i)\bhttp://", "hxxp[://]", s)
    s = re.sub(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b", r"\1[.]\2[.]\3[.]\4", s)
    s = re.sub(r"(?i)([a-z0-9._%+-]+)@([a-z0-9.-]+\.[a-z]{2,})", lambda m: f"{m.group(1)}[@]{m.group(2).replace('.', '[.]')}", s)
    s = re.sub(r"(?i)(hxxps?\[://\])([^/\s?#]+)", lambda m: m.group(1) + m.group(2).replace(".", "[.]"), s)
    s = re.sub(
        r"(?i)\b([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.(com|net|org|io|gov|edu|co|uk|de|fr|ru|cn|xyz|top|info|biz|app|dev|ai|cloud|onion)\b",
        r"\1[.]\2",
        s,
    )
    return s


def _dedup(seq: list[Any]) -> list[Any]:
    seen = set()
    out = []
    for item in seq:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _valid_ipv6(value: str) -> bool:
    try:
        ipaddress.IPv6Address(value)
        return True
    except ValueError:
        return False


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


@dataclass
class ExtractedIocs:
    urls: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    ipv4s: list[str] = field(default_factory=list)
    ipv6s: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    hashes: list[tuple[str, str]] = field(default_factory=list)
    cves: list[str] = field(default_factory=list)
    asns: list[str] = field(default_factory=list)
    crypto: list[tuple[str, str]] = field(default_factory=list)
    aws_keys: list[str] = field(default_factory=list)
    jwts: list[str] = field(default_factory=list)
    macs: list[str] = field(default_factory=list)

    @property
    def total_count(self) -> int:
        return (
            len(self.urls) + len(self.domains) + len(self.ipv4s) + len(self.ipv6s)
            + len(self.emails) + len(self.hashes) + len(self.cves) + len(self.asns)
            + len(self.crypto) + len(self.aws_keys) + len(self.jwts) + len(self.macs)
        )

    def to_plain_text(self, defanged: bool = False) -> str:
        lines: list[str] = []

        def add_group(title: str, items: list[str]) -> None:
            if not items:
                return
            lines.append(f"## {title} ({len(items)})")
            for it in items:
                lines.append(defang(it) if defanged else it)
            lines.append("")

        add_group("URLs", self.urls)
        add_group("Domains", self.domains)
        add_group("IPv4", self.ipv4s)
        add_group("IPv6", self.ipv6s)
        add_group("Emails", self.emails)
        add_group("CVEs", self.cves)
        add_group("ASNs", self.asns)
        add_group("Hashes", [f"{a}: {h}" for a, h in self.hashes])
        add_group("Crypto", [f"{c}: {addr}" for c, addr in self.crypto])
        add_group("AWS Keys", self.aws_keys)
        add_group("JWTs", self.jwts)
        add_group("MACs", self.macs)
        return "\n".join(lines).strip()


def extract_iocs(raw_text: str) -> ExtractedIocs:
    text = refang(raw_text or "")
    urls = _dedup([m.rstrip(".,;!?") for m in _RE_URL.findall(text)])
    emails = _dedup([m.lower() for m in _RE_EMAIL.findall(text)])
    ipv4s = _dedup(_RE_IPV4.findall(text))
    macs = _dedup([m.replace("-", ":").upper() for m in _RE_MAC.findall(text)])
    mac_set = {m.lower() for m in macs}
    ipv6s = _dedup([m.lower() for m in _RE_IPV6.findall(text) if m.lower() not in mac_set and _valid_ipv6(m)])

    url_hosts = []
    for u in urls:
        try:
            host = (urlparse(u).hostname or "").lower()
            if host and not _is_ip(host):
                url_hosts.append(host)
        except ValueError:
            pass
    email_domains = [e.partition("@")[2] for e in emails if "@" in e]
    domains = _dedup([d.lower() for d in _RE_DOMAIN.findall(text) if not _is_ip(d)] + url_hosts + email_domains)

    cves = _dedup([m.upper() for m in _RE_CVE.findall(text)])
    asns = _dedup([m.upper() for m in _RE_ASN.findall(text) if 1 <= int(m[2:]) <= 4_294_967_295])
    jwts = _dedup(_RE_JWT.findall(text))
    aws_keys = _dedup(_RE_AWS.findall(text))

    hashes: list[tuple[str, str]] = []
    seen_hash = set()
    for m in _RE_HEX.findall(text):
        h = m.lower()
        algo = HASH_LENGTHS.get(len(h))
        if algo and h not in seen_hash:
            seen_hash.add(h)
            hashes.append((algo, h))

    crypto: list[tuple[str, str]] = []
    seen_crypto = set()
    for chain, pat in (
        ("BTC (Bech32)", _RE_BTC_BECH32),
        ("ETH", _RE_ETH),
        ("XMR", _RE_XMR),
        ("BTC (Base58)", _RE_BTC_LEGACY),
    ):
        for addr in pat.findall(text):
            if chain == "BTC (Base58)" and addr.lower() in seen_hash:
                continue
            if addr not in seen_crypto:
                seen_crypto.add(addr)
                crypto.append((chain, addr))

    return ExtractedIocs(
        urls=urls, domains=domains, ipv4s=ipv4s, ipv6s=ipv6s, emails=emails,
        hashes=hashes, cves=cves, asns=asns, crypto=crypto, aws_keys=aws_keys,
        jwts=jwts, macs=macs,
    )


def unwrap_redirect_url(raw: str) -> str | None:
    clean = refang((raw or "").strip())
    try:
        parsed = urlparse(clean)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if "urldefense.proofpoint.com" in host:
        qs = parse_qs(parsed.query)
        u_vals = qs.get("u")
        if u_vals:
            decoded = u_vals[0].replace("-", "%").replace("_", "/")
            return unquote(decoded)
    qs = parse_qs(parsed.query)
    for key in WRAPPER_PARAMS:
        vals = qs.get(key)
        if vals:
            cand = unquote(vals[0]).strip()
            if cand.lower().startswith(("http://", "https://")):
                return cand
    return None


# ---------------------------------------------------------------- hash / IP / domain / JWT / EXIF analyzers

def analyze_hash(raw: str) -> dict[str, Any]:
    token = (raw or "").strip()
    if ":" in token and not re.fullmatch(r"[0-9a-fA-F:]+", token):
        token = token.rpartition(":")[2].strip()
    if re.fullmatch(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}", token):
        return {"valid": True, "length": len(token), "value": token, "candidates": ["bcrypt"], "warning": ""}
    if re.fullmatch(r"\$argon2(i|d|id)\$.+", token):
        return {"valid": True, "length": len(token), "value": token, "candidates": ["Argon2"], "warning": ""}
    if not re.fullmatch(r"[0-9a-fA-F]+", token):
        raise OsintError("Input is not a valid hex digest or recognized modular hash")
    low = token.lower()
    algo_map = {
        8: ["CRC32"],
        16: ["MySQL 3.x", "XXH64"],
        32: ["MD5", "NTLM", "LM"],
        40: ["SHA-1", "RIPEMD-160"],
        56: ["SHA-224", "SHA3-224"],
        64: ["SHA-256", "SHA3-256", "BLAKE2s"],
        96: ["SHA-384", "SHA3-384"],
        128: ["SHA-512", "SHA3-512", "BLAKE2b"],
    }
    candidates = algo_map.get(len(low), [])
    warning = "" if candidates else f"Unusual hex digest length ({len(low)} chars)"
    return {
        "valid": bool(candidates),
        "length": len(low),
        "bits": len(low) * 4,
        "value": low,
        "candidates": candidates,
        "warning": warning,
    }


def analyze_ip(raw: str) -> dict[str, Any]:
    clean = refang((raw or "").strip()).strip("[]")
    try:
        if "/" in clean:
            net = ipaddress.ip_network(clean, strict=False)
            return {
                "kind": "cidr",
                "version": net.version,
                "network": str(net),
                "netmask": str(net.netmask),
                "broadcast": str(net.broadcast_address),
                "num_addresses": net.num_addresses,
                "first": str(net.network_address),
                "last": str(net.broadcast_address),
                "is_private": net.is_private,
                "is_global": net.is_global,
            }
        addr = ipaddress.ip_address(clean)
    except ValueError as exc:
        raise OsintError(f"Invalid IP or CIDR: {clean}") from exc

    scope = "global/public"
    if addr.is_loopback:
        scope = "loopback"
    elif addr.is_link_local:
        scope = "link-local"
    elif addr.is_multicast:
        scope = "multicast"
    elif addr.is_reserved:
        scope = "reserved"
    elif addr.is_private:
        scope = "private"

    out: dict[str, Any] = {
        "kind": "address",
        "version": addr.version,
        "address": str(addr),
        "expanded": addr.exploded,
        "scope": scope,
        "is_private": addr.is_private,
        "is_global": addr.is_global,
        "is_loopback": addr.is_loopback,
        "integer": int(addr),
        "reverse_ptr": addr.reverse_pointer,
    }
    if isinstance(addr, ipaddress.IPv6Address):
        raw_bytes = addr.packed
        # EUI-64 check: bytes 11..12 == 0xff, 0xfe
        if raw_bytes[11] == 0xFF and raw_bytes[12] == 0xFE:
            mac_bytes = bytes([raw_bytes[8] ^ 0x02, raw_bytes[9], raw_bytes[10], raw_bytes[13], raw_bytes[14], raw_bytes[15]])
            out["eui64_mac"] = ":".join(f"{b:02X}" for b in mac_bytes)
    return out


def analyze_domain(raw: str) -> dict[str, Any]:
    text = refang((raw or "").strip())
    if not text:
        raise OsintError("Enter a domain or URL to analyze")
    unwrapped = unwrap_redirect_url(text)
    if "://" in text:
        try:
            parsed = urlparse(text)
            host = (parsed.hostname or "").strip().lower().rstrip(".")
            user_trick = "@" in parsed.netloc
            scheme = parsed.scheme.lower()
            port = parsed.port
        except ValueError as exc:
            raise OsintError("Malformed URL") from exc
    else:
        host = text.split("/", 1)[0].split(":", 1)[0].strip().lower().rstrip(".")
        user_trick = False
        scheme = ""
        port = None
    if not host:
        raise OsintError("No domain found in input")
    labels = host.split(".")
    tld = labels[-1] if len(labels) > 1 else ""
    warnings: list[str] = []
    if user_trick:
        warnings.append("URL contains '@' userinfo — possible phishing obfuscation")
    if scheme == "http":
        warnings.append("Unencrypted HTTP scheme")
    if port and port not in (80, 443):
        warnings.append(f"Non-standard port ({port})")
    puny = any(lbl.startswith("xn--") for lbl in labels) or not host.isascii()
    if puny:
        warnings.append("IDN / punycode label detected — check for lookalike homographs")
    if tld in RISKY_TLDS:
        warnings.append(f"TLD .{tld} is frequently abused in phishing")
    if tld == "onion":
        warnings.append("Tor v3/v2 onion hidden service address")
    if _is_ip(host):
        warnings.append("Uses bare IP address instead of a domain name")
    try:
        ascii_host = host.encode("idna").decode("ascii")
        unicode_host = ascii_host.encode("ascii").decode("idna")
    except UnicodeError:
        ascii_host = host
        unicode_host = host
    return {
        "input": text,
        "host": host,
        "ascii_host": ascii_host,
        "unicode_host": unicode_host,
        "labels": labels,
        "tld": tld,
        "punycode": puny,
        "is_onion": tld == "onion",
        "unwrapped_url": unwrapped,
        "warnings": warnings,
    }


def _b64url_decode(part: str) -> bytes:
    pad = "=" * ((-len(part)) % 4)
    return base64.urlsafe_b64decode((part + pad).encode("ascii"))


def analyze_jwt(raw: str, now_epoch: int | None = None) -> dict[str, Any]:
    """Decode and audit a JWT offline without verifying secrets or sending it anywhere."""
    token = (raw or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    parts = token.split(".")
    if len(parts) != 3:
        raise OsintError("Expected a 3-segment JWT (header.payload.signature)")
    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    except Exception as exc:
        raise OsintError("Failed to decode JWT header/payload as UTF-8 JSON") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise OsintError("JWT header and payload must be JSON objects")

    warnings: list[str] = []
    alg = str(header.get("alg") or "")
    if alg.lower() == "none":
        warnings.append("CRITICAL: alg='none' — unsigned token!")
    elif alg.upper().startswith("HS"):
        warnings.append(f"Symmetric algorithm ({alg}) — offline verification requires shared secret")
    if not parts[2]:
        warnings.append("Signature segment is empty")

    now = int(time.time() if now_epoch is None else now_epoch)
    timestamps: dict[str, str] = {}
    for key in ("iat", "nbf", "exp"):
        val = payload.get(key)
        if isinstance(val, (int, float)):
            ts = int(val)
            timestamps[key] = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
            if key == "exp" and ts < now:
                warnings.append("Token is EXPIRED")
            if key == "nbf" and ts > now:
                warnings.append("Token is NOT YET VALID (nbf in future)")

    sig_preview = f"{parts[2][:8]}… ({len(parts[2])} chars)" if parts[2] else "(empty)"
    return {
        "alg": alg or "unknown",
        "header": header,
        "payload": payload,
        "timestamps": timestamps,
        "signature_redacted": sig_preview,
        "warnings": warnings,
    }


# ---------------------------------------------------------------- pure-Python JPEG EXIF analyzer

_EXIF_TAGS = {
    0x010F: "Make",
    0x0110: "Model",
    0x0112: "Orientation",
    0x0131: "Software",
    0x0132: "DateTime",
    0x013B: "Artist",
    0x8298: "Copyright",
    0x8769: "ExifIFDPointer",
    0x8825: "GPSInfoIFDPointer",
    0x9003: "DateTimeOriginal",
    0x9004: "DateTimeDigitized",
}


def _read_ifd(data: bytes, tiff_start: int, ifd_offset: int, endian: str) -> dict[int, Any]:
    out: dict[int, Any] = {}
    pos = tiff_start + ifd_offset
    if pos + 2 > len(data):
        return out
    (count,) = struct.unpack(endian + "H", data[pos : pos + 2])
    pos += 2
    for _ in range(min(count, 256)):
        if pos + 12 > len(data):
            break
        tag, ftype, fcount = struct.unpack(endian + "HHI", data[pos : pos + 8])
        raw_val = data[pos + 8 : pos + 12]
        pos += 12
        if ftype == 2:  # ASCII
            if fcount <= 4:
                val = raw_val[:fcount].rstrip(b"\x00").decode("utf-8", errors="replace")
            else:
                (off,) = struct.unpack(endian + "I", raw_val)
                s = tiff_start + off
                val = data[s : s + min(fcount, 1024)].rstrip(b"\x00").decode("utf-8", errors="replace")
            out[tag] = val
        elif ftype == 3 and fcount == 1:  # SHORT
            out[tag] = struct.unpack(endian + "H", raw_val[:2])[0]
        elif ftype == 4 and fcount == 1:  # LONG
            out[tag] = struct.unpack(endian + "I", raw_val)[0]
    return out


def analyze_exif_bytes(blob: bytes) -> dict[str, Any]:
    """Extract common EXIF metadata & privacy warnings from JPEG bytes (pure Python)."""
    if not blob:
        raise OsintError("Empty image data")
    sha256 = hashlib.sha256(blob).hexdigest()
    fields: dict[str, Any] = {}
    has_gps = False
    warnings: list[str] = []
    if blob[:2] != b"\xff\xd8":
        return {"format": "unknown", "size": len(blob), "sha256": sha256, "has_exif": False, "has_gps": False, "fields": fields, "warnings": ["Not a JPEG file — EXIF parser supports JPEG APP1 segments"]}

    idx = 2
    has_exif = False
    while idx + 4 <= len(blob):
        if blob[idx] != 0xFF:
            break
        marker = blob[idx + 1]
        if marker in (0xDA, 0xD9):  # SOS / EOI
            break
        (seg_len,) = struct.unpack(">H", blob[idx + 2 : idx + 4])
        if seg_len < 2 or idx + 2 + seg_len > len(blob):
            break
        seg = blob[idx + 4 : idx + 2 + seg_len]
        if marker == 0xE1 and seg.startswith(b"Exif\x00\x00") and len(seg) >= 14:
            has_exif = True
            tiff = seg[6:]
            if tiff[:2] == b"II":
                endian = "<"
            elif tiff[:2] == b"MM":
                endian = ">"
            else:
                break
            (ifd0_off,) = struct.unpack(endian + "I", tiff[4:8])
            ifd0 = _read_ifd(tiff, 0, ifd0_off, endian)
            for tag, val in ifd0.items():
                name = _EXIF_TAGS.get(tag)
                if name and not name.endswith("Pointer"):
                    fields[name] = val
            if 0x8769 in ifd0 and isinstance(ifd0[0x8769], int):
                sub = _read_ifd(tiff, 0, ifd0[0x8769], endian)
                for tag, val in sub.items():
                    name = _EXIF_TAGS.get(tag)
                    if name:
                        fields[name] = val
            if 0x8825 in ifd0:
                has_gps = True
                warnings.append("PRIVACY RISK: GPS location IFD is present in image EXIF")
            break
        idx += 2 + seg_len

    if any(k in fields for k in ("Make", "Model", "Software")):
        warnings.append("Device/software fingerprint metadata present")
    if any(k in fields for k in ("Artist", "Copyright")):
        warnings.append("Author/owner identifying metadata present")
    if any(k in fields for k in ("DateTime", "DateTimeOriginal")):
        warnings.append("Capture timestamp metadata present")
    return {
        "format": "jpeg",
        "size": len(blob),
        "sha256": sha256,
        "has_exif": has_exif,
        "has_gps": has_gps,
        "fields": fields,
        "warnings": warnings,
    }


def analyze_exif_file(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise OsintError(f"Refusing symlink or non-regular file: {p}")
    if p.stat().st_size > 64 * 1024 * 1024:
        raise OsintError("Image file exceeds 64 MiB limit")
    info = analyze_exif_bytes(p.read_bytes())
    info["name"] = p.name
    return info


# ---------------------------------------------------------------- encrypted local casebook & .kcase bridge

def default_casebook_path() -> Path:
    return FALLBACK_CASEBOOK_PATH


def _zeroize(buf: bytearray) -> None:
    kfs.zeroize_bytes(buf)


def _derive_key(passphrase: str, salt: bytes, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    if not passphrase:
        raise OsintError("Passphrase must not be empty")
    if iterations < MIN_ITERATIONS:
        raise OsintError(f"PBKDF2 iterations must be >= {MIN_ITERATIONS}")
    pw = bytearray(passphrase.encode("utf-8"))
    try:
        return hashlib.pbkdf2_hmac("sha256", bytes(pw), salt, iterations, dklen=32)
    finally:
        _zeroize(pw)


def encrypt_casebook(text: str, passphrase: str, *, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    header = CASEBOOK_MAGIC + salt + nonce
    key = bytearray(_derive_key(passphrase, salt, iterations))
    try:
        payload = json.dumps({"iterations": iterations, "text": text, "updated_utc": int(time.time())}).encode("utf-8")
        # Include iteration count in AAD by storing fixed default or header prefix.
        ct = AESGCM(bytes(key)).encrypt(nonce, payload, header)
    finally:
        _zeroize(key)
    return header + struct.pack(">I", iterations) + ct


def decrypt_casebook(blob: bytes, passphrase: str) -> str:
    if len(blob) < HEADER_LEN + 4 + 16:
        raise OsintError("Casebook file is too short or truncated")
    if blob[:8] != CASEBOOK_MAGIC:
        raise OsintError("Not a KaeruOSINT encrypted casebook")
    header = blob[:HEADER_LEN]
    salt = blob[8 : 8 + SALT_LEN]
    nonce = blob[8 + SALT_LEN : HEADER_LEN]
    (iterations,) = struct.unpack(">I", blob[HEADER_LEN : HEADER_LEN + 4])
    if iterations < MIN_ITERATIONS or iterations > 10_000_000:
        raise OsintError("Unsafe PBKDF2 iteration count in casebook")
    ct = blob[HEADER_LEN + 4 :]
    key = bytearray(_derive_key(passphrase, salt, iterations))
    try:
        plaintext = AESGCM(bytes(key)).decrypt(nonce, ct, header)
    except InvalidTag as exc:
        raise OsintError("Wrong passphrase or tampered casebook") from exc
    finally:
        _zeroize(key)
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        raise OsintError("Malformed casebook payload")
    return data["text"]


def save_casebook_file(path: Path | str, text: str, passphrase: str, *, iterations: int = DEFAULT_ITERATIONS) -> Path:
    dest = Path(path)
    if dest.is_symlink():
        raise OsintError(f"Refusing symlink destination: {dest}")
    blob = encrypt_casebook(text, passphrase, iterations=iterations)
    try:
        return kfs.atomic_write_0600(dest, blob)
    except kfs.FsError as exc:
        raise OsintError(str(exc)) from exc


def load_casebook_file(path: Path | str, passphrase: str) -> str:
    src = Path(path)
    if src.is_symlink() or not src.is_file():
        raise OsintError(f"Casebook must be a regular non-symlink file: {src}")
    return decrypt_casebook(src.read_bytes(), passphrase)


def export_osint_kcase(
    dest_path: Path | str,
    case_id: str,
    notes_text: str,
    passphrase: str,
    *,
    extra_items: list[dict[str, Any]] | None = None,
    iterations: int = casebook.DEFAULT_ITERATIONS,
) -> Path:
    """Export casebook notes (+ optional extracted IOC summary/items) to a .kcase bundle."""
    items: list[dict[str, Any]] = [
        {"kind": "osint", "path": "osint/casebook.md", "data": (notes_text or "").encode("utf-8")}
    ]
    iocs = extract_iocs(notes_text or "")
    if iocs.total_count > 0:
        items.append({"kind": "osint", "path": "osint/iocs.txt", "data": iocs.to_plain_text(defanged=True).encode("utf-8")})
    for extra in extra_items or []:
        items.append(extra)
    return casebook.pack_casebook(dest_path, case_id, items, passphrase, origin="linux", iterations=iterations)


def import_osint_kcase(
    src_path: Path | str,
    passphrase: str,
    *,
    iterations: int = casebook.DEFAULT_ITERATIONS,
) -> tuple[dict[str, Any], str]:
    """Decrypt & verify a .kcase bundle and return ``(manifest, imported_markdown)``."""
    src = Path(src_path)
    if src.is_symlink() or not src.is_file():
        raise OsintError(f"Casebook bundle must be a regular non-symlink file: {src}")
    manifest, files = casebook.unpack_casebook_bytes(src.read_bytes(), passphrase, iterations=iterations)
    parts = [f"# Imported Case: {manifest.get('case_id', 'unknown')}\n"]
    for rel, data in sorted(files.items()):
        try:
            text = data.decode("utf-8")
            parts.append(f"## {rel}\n\n{text}")
        except UnicodeDecodeError:
            parts.append(f"## {rel}\n\n_(binary payload, {len(data)} bytes)_")
    return manifest, "\n\n".join(parts)


# ---------------------------------------------------------------- Cross-Case IOC Extractor, Defanger & Correlator

def defang_ioc(kind: str, value: str) -> str:
    """Defang an extracted IOC deterministically (hxxps://, hxxp://, [.])."""
    k = str(kind or "").lower()
    v = str(value or "")
    if k == "url":
        low = v.lower()
        if low.startswith("https://"):
            scheme, rest = "hxxps://", v[8:]
        elif low.startswith("http://"):
            scheme, rest = "hxxp://", v[7:]
        else:
            scheme, rest = "", v
        # Replace dots only in the authority/host portion before /, ?, or #
        cut = len(rest)
        for ch in ("/", "?", "#"):
            idx = rest.find(ch)
            if idx != -1 and idx < cut:
                cut = idx
        return scheme + rest[:cut].replace(".", "[.]") + rest[cut:]
    if k in ("domain", "ipv4"):
        return v.replace(".", "[.]")
    return v


def extract_typed_iocs(raw_text: str) -> dict[str, list[str]]:
    """Extract normalized, deduplicated IOCs keyed by canonical type."""
    ex = extract_iocs(raw_text or "")
    md5s = sorted({h for algo, h in ex.hashes if len(h) == 32})
    sha1s = sorted({h for algo, h in ex.hashes if len(h) == 40})
    sha256s = sorted({h for algo, h in ex.hashes if len(h) == 64})
    btcs = sorted({addr for chain, addr in ex.crypto if chain.startswith("BTC")})
    xmrs = sorted({addr for chain, addr in ex.crypto if chain == "XMR"})
    return {
        "btc": btcs,
        "cve": sorted(ex.cves),
        "domain": sorted(ex.domains),
        "ipv4": sorted(ex.ipv4s),
        "ipv6": sorted(ex.ipv6s),
        "mac": sorted(ex.macs),
        "md5": md5s,
        "sha1": sha1s,
        "sha256": sha256s,
        "url": sorted(ex.urls),
        "xmr": xmrs,
    }


def split_cases(raw: str) -> dict[str, str]:
    """Split pasted text on ``=== case-name ===`` lines. A name used twice is one case; blank text before the first
    line is none."""
    cases: dict[str, list[str]] = {}
    cur: str | None = None
    for line in str(raw or "").splitlines():
        s = line.strip()
        if s.startswith("===") and s.endswith("===") and len(s) > 6:
            cur = s.strip("=").strip() or f"case-{len(cases) + 1}"
            cases.setdefault(cur, [])
        elif cur is not None or s:
            if cur is None:
                cur = "case-1"
            cases.setdefault(cur, []).append(line)
    return {cid: "\n".join(lines) for cid, lines in cases.items()}


def correlate_case_iocs(cases: dict[str, str]) -> dict[str, Any]:
    """Correlate overlapping IOCs across multiple named casebook notes / .kcase texts."""
    if not isinstance(cases, dict):
        raise OsintError("cases must be a mapping of case_id -> text")
    index: dict[tuple[str, str], set[str]] = {}
    valid_cases: list[str] = []
    for raw_id, text in sorted(cases.items()):
        cid = str(raw_id or "").strip()
        if not cid:
            continue
        valid_cases.append(cid)
        typed = extract_typed_iocs(str(text or ""))
        for kind, values in typed.items():
            for val in values:
                index.setdefault((kind, val), set()).add(cid)

    overlaps: list[dict[str, Any]] = []
    for (kind, val), cids in index.items():
        if len(cids) >= 2:
            overlaps.append({
                "cases": sorted(cids),
                "defanged": defang_ioc(kind, val),
                "kind": kind,
                "value": val,
            })
    overlaps.sort(key=lambda item: (-len(item["cases"]), item["kind"], item["value"]))
    return {
        "case_count": len(valid_cases),
        "overlap_count": len(overlaps),
        "overlaps": overlaps,
    }


def correlation_to_canonical_json(report: dict[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def correlation_to_markdown(report: dict[str, Any]) -> str:
    overlaps = report.get("overlaps") or []
    lines = [
        f"## Cross-Case IOC Overlap ({len(overlaps)})",
        f"Cases analyzed: {int(report.get('case_count') or 0)}",
        "",
    ]
    if not overlaps:
        lines.append("No overlapping indicators found across cases.")
    else:
        for item in overlaps:
            cids = ", ".join(item["cases"])
            lines.append(f"- **{item['kind']}**: `{item['defanged']}` ({len(item['cases'])} cases: {cids})")
    return "\n".join(lines)
    sections: list[str] = [f"# Imported Case: {manifest.get('case_id', 'unknown')} ({manifest.get('origin', 'unknown')})"]
    for rel, data in sorted(files.items()):
        if rel.endswith((".md", ".txt", ".json")):
            sections.append(f"## {rel}\n\n{data.decode('utf-8', errors='replace').strip()}")
        else:
            digest = hashlib.sha256(data).hexdigest()
            sections.append(f"## {rel}\n\nBinary attachment ({len(data)} bytes, `sha256:{digest[:16]}…`)")
    return manifest, "\n\n".join(sections).strip()
