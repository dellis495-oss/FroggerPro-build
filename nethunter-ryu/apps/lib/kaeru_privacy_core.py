# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Privacy checks and tools for the Linux systems. The tools follow Kaeru Privacy on Android (PrivacyTools.kt); the checks are
Linux ones. Everything only reads, nothing here changes a setting or goes online."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import datetime
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import unicodedata
from urllib.parse import unquote_plus, urlsplit
import uuid

# ---------------------------------------------------------------- links

STANDARD = set("""fbclid gclid gbraid wbraid dclid msclkid yclid twclid ttclid li_fat_id epik sccid irclickid rb_clickid wickedid
mc_cid mc_eid igshid igsh si ref_src ref_url spm _openstat vero_id hsctatracking _hsenc _hsmi mkt_tok oly_enc_id oly_anon_id s_cid
icid ncid cmpid _ga _gl _gac ved ei oq gs_lcrp sourceid aqs feature pp ysclid zanpid kclickid ef_id s_kwcid ad_id adset_id
campaign_id hsa_acc hsa_cam hsa_grp hsa_ad hsa_src hsa_tgt hsa_kw hsa_mt hsa_net hsa_ver""".split())
STANDARD_STARTS = ("utm_", "pk_", "mtm_", "piwik_", "ga_", "hsa_", "oly_", "mc_", "fb_")
AGGRESSIVE = set("""ref referrer source src campaign medium content term click_id clickid cid sid tid uid rid pid aid aff_id
affiliate partner promo share shared tracking track trk tag linkcode psc qid sr keywords context app client u ei ved usg sa ust
x_source via from origin email subscriber_id token""".split())
AGGRESSIVE_STARTS = ("pf_rd_", "pd_rd_", "ref_", "trk_", "track_", "aff_", "camp_", "ad_")
LINK_MODES = ("Normal", "Strict", "Remove all")


@dataclass
class Link:
    clean: str
    unwrapped: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    punycode: bool = False
    lookalike: bool = False
    unencrypted: bool = False
    host: str = ""


def _query(text):
    return [(p.partition("=")[0], p.partition("=")[2] if "=" in p else None) for p in text.split("&") if p]


def _web(text):
    return bool(text) and text.lower().startswith(("http://", "https://"))


def _is(host, name):
    return host == name or host.endswith("." + name)


def _unwrap(url):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    path, got = parts.path.lower(), {}
    for key, value in _query(parts.query):
        got.setdefault(key.lower(), value or "")
    first = lambda *names: next((unquote_plus(got[n]) for n in names if got.get(n)), "")
    if _is(host, "urldefense.com") and "/v3/__" in url:
        inner = url.split("/v3/__", 1)[1].split("__", 1)[0]
        return ("Proofpoint", inner) if _web(inner) else None
    if _is(host, "urldefense.proofpoint.com"):
        name, target = "Proofpoint", unquote_plus(got.get("u", "").replace("-", "%").replace("_", "/"))
    elif _is(host, "safelinks.protection.outlook.com"):
        name, target = "Microsoft SafeLinks", first("url")
    elif re.search(r"(^|\.)google\.[a-z.]+$", host) and path in ("/url", "/imgres"):
        name, target = "Google redirect", first("q", "url")
    elif host in ("l.facebook.com", "lm.facebook.com", "l.instagram.com", "l.messenger.com"):
        name, target = "Meta redirect", first("u")
    elif _is(host, "youtube.com") and path == "/redirect":
        name, target = "YouTube redirect", first("q")
    elif "redirect" in path or path.startswith(("/out", "/goto")):
        name, target = f"Redirect ({host})", first("url", "target", "redirect", "dest", "destination", "r")
    else:
        return None
    return (name, target) if _web(target) else None


def clean_link(text, mode="Normal"):
    url = text.strip()
    if url and "://" not in url and "." in url and " " not in url:
        url = "https://" + url
    chain = []
    for _ in range(4):
        step = _unwrap(url)
        if not step:
            break
        chain.append(step[0])
        url = step[1]
    if not _web(url):
        return Link(url, chain)
    rest, hash_mark, fragment = url.partition("#")
    base, _, query = rest.partition("?")
    kept, removed = [], []
    for key, value in _query(query):
        name = key.lower()
        tracker = name in STANDARD or name.startswith(STANDARD_STARTS)
        if mode == "Strict":
            tracker = tracker or name in AGGRESSIVE or name.startswith(AGGRESSIVE_STARTS)
        if tracker or mode == "Remove all":
            removed.append(key)
        else:
            kept.append(key if value is None else f"{key}={value}")
    low = fragment.lower()
    if low.startswith("utm_") or "fbclid=" in low or "gclid=" in low:
        hash_mark = fragment = ""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        host = ""
    puny, shown = any(p.startswith("xn--") for p in host.split(".")), host
    if puny:
        try:
            shown = ".".join(p[4:].encode().decode("punycode") if p.startswith("xn--") else p for p in host.split("."))
        except UnicodeError:
            pass
    report = inspect_text(shown)
    return Link(base + ("?" + "&".join(kept) if kept else "") + hash_mark + fragment, chain, removed, puny,
                report.mixed or report.lookalikes > 0 or (puny and not shown.isascii()), url.lower().startswith("http://"), shown)


# ---------------------------------------------------------------- hidden characters

BIDI = {0x202A: "Left-to-right embedding", 0x202B: "Right-to-left embedding", 0x202C: "End of direction change",
        0x202D: "Left-to-right override", 0x202E: "Right-to-left override (can disguise text)", 0x2066: "Left-to-right isolate",
        0x2067: "Right-to-left isolate", 0x2068: "First strong isolate", 0x2069: "End of isolate", 0x200E: "Left-to-right mark",
        0x200F: "Right-to-left mark", 0x061C: "Arabic letter mark"}
INVISIBLE = {0x200B: "Zero-width space", 0x200C: "Zero-width non-joiner", 0x200D: "Zero-width joiner", 0x2060: "Word joiner",
             0x2061: "Function application", 0x2062: "Invisible times", 0x2063: "Invisible separator", 0x2064: "Invisible plus",
             0xFEFF: "Byte order mark", 0x00AD: "Soft hyphen", 0x034F: "Combining grapheme joiner", 0x180E: "Mongolian vowel separator",
             0x2800: "Blank braille", 0x3164: "Hangul filler"}
LOOKALIKE = dict(zip("аеорсухѕіјһӏкмАВЕКМНОРСТХЅІЈαονρτχικΑΒΕΖΗΙΚΜΝΟΡΤΧΥ", "aeopcyxsijhlkmABEKMHOPCTXSIJaovptxikABEZHIKMNOPTXY"))


@dataclass
class Text:
    clean: str
    plain: str                      # lookalikes replaced as well
    found: list = field(default_factory=list)       # (position, code, what it is)
    removed: int = 0
    direction: int = 0
    tags: int = 0
    message: str = ""               # what the invisible tag characters spell
    invisible: int = 0
    lookalikes: int = 0
    mixed: bool = False


def inspect_text(text):
    out, clean, plain, message, scripts = Text("", ""), [], [], [], set()
    for at, char in enumerate(text):
        code = ord(char)
        if char.isalpha():
            scripts.add(unicodedata.name(char, "?").split()[0])
        what = None
        if code in BIDI:
            what, out.direction = BIDI[code], out.direction + 1
        elif 0xE0000 <= code <= 0xE007F:
            out.tags += 1
            seen = chr(code - 0xE0000)
            what = f"Hidden letter {seen}" if " " <= seen <= "~" else "Hidden tag"
            if " " <= seen <= "~":
                message.append(seen)
        elif code in INVISIBLE:
            what, out.invisible = INVISIBLE[code], out.invisible + 1
        elif (code < 32 and char not in "\t\n\r") or code == 127:
            what = "Control character"
        if what:
            out.removed += 1
        else:
            clean.append(char)
            plain.append(LOOKALIKE.get(char, char))
            if char in LOOKALIKE:
                out.lookalikes += 1
                what = f"{unicodedata.name(char, 'Letter').capitalize()}, looks like {LOOKALIKE[char]}"
        if what:
            out.found.append((at, f"U+{code:04X}", what))
    out.clean, out.plain, out.message = "".join(clean), "".join(plain), "".join(message)
    out.mixed = "LATIN" in scripts and bool(scripts & {"CYRILLIC", "GREEK"})
    return out


# ---------------------------------------------------------------- passwords

LOWER, UPPER, DIGITS, SYMBOLS = "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "0123456789", "!@#$%^&*()-_=+[]{}:;,.?"
CONFUSING = "0Oo1lI|"
ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "qwertzuiop", "azertyuiop", "1234567890", "1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik,9ol.0p;/",
        "!@#$%^&*()")
COMMON = """password passw0rd admin letmein welcome dragon monkey master shadow football iloveyou trustno1 sunshine princess secret
login root toor qwerty asdfgh zxcvbn abcdef android google lineage nothing kaeru 123456 654321 111111""".split()
LEET = str.maketrans("01!34@5$78", "oiieaasstb")
TIERS = ("Weak", "Fair", "Strong", "Very strong", "Overkill")


def words():
    path = Path(__file__).with_name("kaeru_wordlist.txt")
    return [line.split()[-1] for line in path.read_text().splitlines() if line.strip()]


def password(length=24, symbols=True, readable=True):
    """(password, bits). Every kind of character appears at least once."""
    length = min(max(length, 8), 128)
    kinds = ["".join(c for c in k if not (readable and c in CONFUSING))
             for k in (LOWER, UPPER, DIGITS, *([SYMBOLS] if symbols else []))]
    pool = "".join(kinds)
    out = [secrets.choice(k) for k in kinds] + [secrets.choice(pool) for _ in range(length - len(kinds))]
    secrets.SystemRandom().shuffle(out)
    return "".join(out), length * math.log2(len(pool))


def passphrase(count=6, separator="-"):
    pool, count = words(), min(max(count, 3), 16)
    return separator.join(secrets.choice(pool) for _ in range(count)), count * math.log2(len(pool))


def token(kind):
    if kind == "Hex":
        return secrets.token_hex(32), 256
    if kind == "Base64":
        return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="), 256
    return str(uuid.uuid4()), 122


@dataclass
class Strength:
    tier: int = 0
    bits: float = 0
    raw_bits: float = 0
    time: str = ""
    warnings: list = field(default_factory=list)


def check_password(text):
    if not text:
        return Strength()
    lower, pool = text.lower(), 0
    kinds = [bool(re.search(k, text)) for k in ("[a-z]", "[A-Z]", "[0-9]", r"[ -/:-@\[-`{-~]")]
    pool = sum(size for size, used in zip((26, 26, 10, 33), kinds) if used) + (64 if not text.isascii() else 0) or 1
    raw = bits = len(text) * math.log2(pool)
    notes = []
    if len(text) < 12:
        notes.append(f"{'Very short' if len(text) < 8 else 'Short'} ({len(text)} characters). Use 14 or more.")
        bits *= 0.65 if len(text) < 8 else 0.85
    walk = next((part for row in ROWS for way in (row, row[::-1]) for part in (way[i:i + 4] for i in range(len(way) - 3))
                 if part in lower), None)
    if walk:
        notes.append(f"Keys next to each other ({walk})")
        bits -= 18
    steps = [ord(b) - ord(a) for a, b in zip(lower, lower[1:])]
    if any(steps[i:i + 3] in ([1] * 3, [-1] * 3) for i in range(len(steps) - 2)):
        notes.append("Letters or numbers in order, like abcd or 1234")
        bits -= 15
    if re.search(r"(.)\1{2,}", text):
        notes.append("The same character three or more times in a row")
        bits -= 14
    elif re.search(r"(.{2,6})\1+", lower):
        notes.append("A part of it repeats")
        bits -= 12
    year = re.search(r"(?<!\d)(?:19[5-9]\d|20[0-3]\d)(?!\d)", text)
    if year:
        notes.append(f"Has a year in it ({year[0]})")
        bits -= 10
    common = next((w for w in COMMON if w in lower or w in lower.translate(LEET)), None)
    if common:
        notes.append(f"Has a common word in it ({common})")
        bits -= 26
    if len(text) >= 6 and len(set(text)) / len(text) < 0.45:
        notes.append(f"Only {len(set(text))} different characters")
        bits *= 0.72
    if sum(kinds) <= 1 and len(text) < 16:
        notes.append("Only one kind of character")
    bits = min(max(bits, 0), raw)
    tier = sum(bits >= limit for limit in (36, 56, 76, 100))
    time = ("Instantly", "Seconds to minutes", "Hours to days", "Months to years", "Centuries", "Over a million years")[
        sum(bits >= limit for limit in (30, 44, 56, 70, 86))]
    return Strength(tier, bits, raw, time, notes)


# ---------------------------------------------------------------- checks of this phone

GOOD, FIX, NOTE = "good", "fix", "note"


@dataclass
class Check:
    icon: str
    title: str
    state: str
    detail: str
    help: str = ""                  # how to change it


def run(*argv):
    """Output of a program, or None if it is missing, failed or hung."""
    if not shutil.which(argv[0]):
        return None
    try:
        done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=5, env={**os.environ, "LC_ALL": "C.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def active(unit):
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", unit], timeout=8).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None


def listeners(text):
    """{(port, protocol): program} for ports that other devices can reach, from ss -Htuln output."""
    found = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        address, _, port = parts[4].rpartition(":")
        address = address.strip("[]").partition("%")[0]
        if not port.isdigit() or address.startswith("127.") or address in ("::1", "::ffff:127.0.0.1"):
            continue
        program = re.search(r'\(\("([^"]+)"', line)
        found.setdefault((int(port), parts[0]), program[1] if program else "")
    return found


KNOWN_PORTS = {22: "remote sign-in (SSH)", 53: "name lookup", 68: "getting an address", 546: "getting an address", 5353: "finding nearby devices",
               1716: "KDE Connect", 5355: "finding nearby devices", 631: "printing", 9050: "Tor"}


def check_encryption():
    source = (run("findmnt", "-no", "SOURCE", "/") or "").strip().partition("[")[0]
    kinds = (run("lsblk", "-nso", "TYPE", source) or "").split() if source else []
    if not kinds:
        return Check("lock", "Storage encryption", NOTE, "Could not be checked")
    if "crypt" in kinds:
        return Check("lock", "Storage encryption", GOOD, "Your files are encrypted when the phone is off")
    return Check("lock-open", "Storage encryption", FIX, "Anyone holding the phone can read your files",
                 "Encryption is set up when Linux is installed.")


def terminal():
    return "Konsole" if shutil.which("konsole") else "Console"


def check_lock_phosh():
    enabled = (run("gsettings", "get", "org.gnome.desktop.screensaver", "lock-enabled") or "").strip()
    idle = (run("gsettings", "get", "org.gnome.desktop.session", "idle-delay") or "").split()
    if enabled not in ("true", "false") or not idle or not idle[-1].isdigit():
        return Check("smartphone", "Screen lock", NOTE, "Could not be checked")
    seconds = int(idle[-1])
    if enabled == "false" or not seconds:
        return Check("smartphone", "Screen lock", FIX, "The phone doesn't lock by itself", "Turn it on in Settings, under Privacy and Screen Lock.")
    minutes = max(1, round(seconds / 60))
    return Check("smartphone", "Screen lock", GOOD, f"Locks after {minutes} minute{'s' * (minutes != 1)}")


def check_lock():
    if not shutil.which("kreadconfig6"):
        return check_lock_phosh()
    get = lambda key, default: (run("kreadconfig6", "--file", "kscreenlockerrc", "--group", "Daemon", "--key", key, "--default", default)
                                or default).strip()
    if get("Autolock", "true") != "true":
        return Check("smartphone", "Screen lock", FIX, "The phone doesn't lock by itself", "Turn it on in Settings, under Screen lock.")
    minutes = get("Timeout", "5")
    return Check("smartphone", "Screen lock", GOOD, f"Locks after {minutes} minute{'s' * (minutes != '1')}")


def check_ssh():
    unit = "ssh" if shutil.which("apt-get") else "sshd"
    if active(unit):
        return Check("terminal", "Remote sign-in (SSH)", FIX, "On. Anyone on the same network can try to sign in.",
                     f"To turn it off, run this in {terminal()}:\nsudo systemctl disable --now {unit}")
    return Check("terminal", "Remote sign-in (SSH)", GOOD, "Off")


def check_ports():
    text = run("ss", "-Htulnp")
    if text is None:
        return Check("activity", "Open ports", NOTE, "Could not be checked")
    ports = {p: v for p, v in listeners(text).items() if p[0] not in (68, 546)}
    if not ports:
        return Check("activity", "Open ports", GOOD, "Other devices can't connect to anything here")
    names = "\n".join(f"{port}/{kind}: {who or KNOWN_PORTS.get(port, 'unknown program')}" for (port, kind), who in sorted(ports.items()))
    return Check("activity", "Open ports", NOTE, f"{len(ports)} open to other devices on the network", names)


def check_firewall():
    mode = "ops"
    for name in ("mode", "guard"):
        try:
            text = Path("/var/lib/ryu", name).read_text().strip()
        except OSError:
            continue
        mode = text if name == "mode" and text else mode
    if mode in ("hardened", "dark", "lab", "rf") or any(active(u) for u in ("firewalld", "nftables", "ufw")):
        return Check("shield-check", "Firewall", GOOD, f"On ({mode} mode)" if mode != "ops" else "On")
    return Check("shield", "Firewall", FIX, "Off. New connections from the network are not blocked.",
                 "Open RyuHeart, then Privacy, and choose Hardened.")


def check_tunnel():
    links = run("ip", "-o", "link", "show", "up") or ""
    tunnels = [n for n in re.findall(r"^\d+: ([^:@]+)", links, re.M) if re.match(r"(tun|tap|wg|ppp|proton|mullvad|tailscale)", n)]
    if tunnels:
        return Check("shield-check", "VPN", GOOD, f"Connected ({', '.join(tunnels)})")
    return Check("shield", "VPN", NOTE, "None. Your network provider can see which sites you connect to.")


def check_dns():
    text = run("resolvectl", "status") if active("systemd-resolved") else None
    if text and re.search(r"\+DNSOverTLS|DNSOverTLS=(yes|opportunistic)", text):
        return Check("search", "Private DNS", GOOD, "Site names are looked up over an encrypted link")
    return Check("search", "Private DNS", FIX, "Off. The network can see the name of every site you look up.",
                 "A VPN or Tor also hides these lookups.")


def check_wifi():
    active_wifi = [l.split(":") for l in (run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show", "--active") or "").splitlines()]
    ids = [p[0] for p in active_wifi if len(p) > 1 and "wireless" in p[1]]
    if not ids:
        return Check("smartphone", "Wi-Fi address", NOTE, "Not on Wi-Fi now")
    got = (run("nmcli", "-g", "802-11-wireless.cloned-mac-address,802-11-wireless-security.key-mgmt", "connection", "show", ids[0]) or "").splitlines()
    if len(got) > 1 and got[1] in ("", "none"):
        return Check("smartphone", "Wi-Fi security", FIX, "This Wi-Fi has no password or an old, broken one", "Use another network, or a VPN.")
    if got and got[0] in ("random", "stable", "stable-ssid"):
        return Check("smartphone", "Wi-Fi address", GOOD, "Networks see a made-up hardware address")
    return Check("smartphone", "Wi-Fi address", NOTE, "Networks may see the phone's real hardware address",
                 f"In {terminal()}, for the current network:\nnmcli connection modify " + ids[0] + " wifi.cloned-mac-address stable")


def check_bluetooth():
    text = run("bluetoothctl", "show")
    if not text:
        return Check("smartphone", "Bluetooth", NOTE, "Not available now")
    if "Powered: yes" not in text:
        return Check("smartphone", "Bluetooth", GOOD, "Off")
    if "Discoverable: yes" in text:
        return Check("smartphone", "Bluetooth", FIX, "On, and visible to every device nearby", "Turn off visibility in Settings, under Bluetooth.")
    return Check("smartphone", "Bluetooth", GOOD, "On, hidden from new devices")


def update_age(log, today):
    """Days since the last full system update in pacman's log, or None."""
    days = re.findall(r"^\[(\d{4}-\d\d-\d\d)[^\]]*\] \[PACMAN\] starting full system upgrade", log, re.M)
    return (today - datetime.date.fromisoformat(days[-1])).days if days else None


def apt_update_age(log, today):
    """Days since the last apt upgrade in its history log, or None."""
    days = [m[1] for m in re.finditer(r"^Start-Date: (\d{4}-\d\d-\d\d)[^\n]*\n(?:(?!Start-Date:)[^\n]+\n)*?"
                                      r"Commandline: [^\n]*\s(?:full-upgrade|dist-upgrade|upgrade)(?=\s)", log, re.M)]
    return (today - datetime.date.fromisoformat(days[-1])).days if days else None


def check_updates():
    apt = bool(shutil.which("apt-get"))
    how = (f"In {terminal()}:\nsudo apt update && sudo apt full-upgrade\nKeep the phone charging while it updates." if apt
           else "Updates are in Discover. Keep the phone charging while it updates.")
    try:
        text = Path("/var/log/apt/history.log" if apt else "/var/log/pacman.log").read_text(errors="replace")
        age = (apt_update_age if apt else update_age)(text, datetime.date.today())
    except (OSError, ValueError):
        age = None
    if age is None:
        return Check("refresh-cw", "System updates", NOTE, "Not updated since it was installed", how)
    return Check("refresh-cw", "System updates", FIX if age > 30 else GOOD, "Updated today" if age < 1 else f"Last updated {age} day{'s' * (age != 1)} ago",
                 how if age > 30 else "")


CHECKS = (check_encryption, check_lock, check_firewall, check_ssh, check_ports, check_dns, check_tunnel, check_wifi, check_bluetooth, check_updates)


def posture():
    order = {FIX: 0, NOTE: 1, GOOD: 2}
    with ThreadPoolExecutor(len(CHECKS)) as pool:
        return sorted(pool.map(lambda check: check(), CHECKS), key=lambda c: order[c.state])


def connections():
    """[(program, [addresses])] this user's programs are connected to now."""
    found = {}
    for line in (run("ss", "-Htnp", "state", "established") or "").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        address = parts[3].rpartition(":")[0].strip("[]").removeprefix("::ffff:")
        if address.startswith("127.") or address == "::1":
            continue
        name = re.search(r'\(\("([^"]+)"', line)
        found.setdefault(name[1] if name else "System", set()).add(address)
    return sorted((k, sorted(v)) for k, v in found.items())


# ---------------------------------------------------------------- Wave 7: Posture Baseline, Drift & .kcase (KPA1)

import glob as _glob  # noqa: E402
import json as _json  # noqa: E402
import stat as _stat  # noqa: E402
import tempfile as _tempfile  # noqa: E402

BASELINE_FORMAT = "KPA1"
BASELINE_MAX_BYTES = 4 * 1024 * 1024
DEFAULT_BASELINE_FILE = Path.home() / ".local/share/ryukaeru/privacy/posture_baseline.kpa1.json"

HARDENING_SYSCTLS = {
    "kernel.kptr_restrict": 1,
    "kernel.dmesg_restrict": 1,
    "kernel.yama.ptrace_scope": 1,
    "kernel.unprivileged_bpf_disabled": 1,
    "kernel.randomize_va_space": 2,
}

DEFAULT_SUID_ALLOWLIST = frozenset({
    "/usr/bin/sudo",
    "/usr/bin/passwd",
    "/usr/bin/su",
    "/usr/bin/chsh",
    "/usr/bin/chfn",
    "/usr/bin/gpasswd",
    "/usr/bin/newgrp",
    "/usr/bin/mount",
    "/usr/bin/umount",
    "/usr/bin/pkexec",
    "/usr/bin/fusermount3",
    "/usr/bin/fusermount",
    "/bin/su",
    "/bin/mount",
    "/bin/umount",
})


@dataclass(frozen=True)
class DriftAlert:
    kind: str
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    target: str
    detail: str

    def to_dict(self) -> dict:
        return {
            "detail": self.detail,
            "kind": self.kind,
            "severity": self.severity,
            "target": self.target,
        }


def _utc_iso_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_linux_score(
    listening_sockets: list[str] | None,
    firewall_active: bool,
    ssh_root_login: bool | None,
    ssh_password_auth: bool | None,
    suid_binaries: list[str],
    sysctls: dict[str, int | None],
    suid_allowlist: frozenset[str] = DEFAULT_SUID_ALLOWLIST,
) -> int:
    score = 100
    # Like an unreadable sysctl, an unreadable socket list never counts as good.
    score -= 20 if listening_sockets is None else min(len(listening_sockets) * 4, 20)
    if not firewall_active:
        score -= 20
    if ssh_root_login is True:
        score -= 20
    if ssh_password_auth is True:
        score -= 12
    unexpected_suid = [p for p in suid_binaries if p not in suid_allowlist]
    score -= min(len(unexpected_suid) * 6, 18)
    weak_sysctls = 0
    for key, min_val in HARDENING_SYSCTLS.items():
        val = sysctls.get(key)
        if val is None or val < min_val:
            weak_sysctls += 1
    score -= min(weak_sysctls * 5, 25)
    return max(0, min(100, score))


def parse_sshd_config_text(text: str) -> tuple[bool | None, bool | None]:
    """Return ``(permit_root_login_bool, password_auth_bool)`` from sshd_config text."""
    root_login: bool | None = None
    pw_auth: bool | None = None
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        key, val = parts[0].lower(), parts[1].strip().lower()
        if key == "match":  # what follows applies to some connections only
            break
        if key == "permitrootlogin" and root_login is None:
            root_login = val in ("yes", "true")
        elif key == "passwordauthentication" and pw_auth is None:
            pw_auth = val in ("yes", "true")
    return root_login, pw_auth


def read_sshd_config(path: Path = Path("/etc/ssh/sshd_config"), depth: int = 0) -> str:
    """The global sshd settings in the order sshd reads them, with ``Include`` files in place.

    The first value wins in sshd, and Debian, Kali and Arch include ``sshd_config.d`` at the top.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""
    except OSError:
        return ""
    out: list[str] = []
    for raw in text.splitlines():
        parts = raw.split("#", 1)[0].split()
        key = parts[0].lower() if parts else ""
        if key == "match":
            break
        if key == "include" and depth < 8:
            for pattern in parts[1:]:
                full = pattern if pattern.startswith("/") else str(Path("/etc/ssh") / pattern)
                out.extend(read_sshd_config(Path(p), depth + 1) for p in sorted(_glob.glob(full)))
        elif parts:
            out.append(raw)
    return "\n".join(out)


def _socket_names(text: str) -> list[str]:
    """``proto:port:program`` per reachable socket. Random UDP client ports change on every start, so
    they are named ``udp:ephemeral`` instead of being reported as new each time."""
    names = set()
    for (port, proto), who in listeners(text).items():
        if port not in (68, 546):
            shown = "ephemeral" if proto.startswith("udp") and port >= 32768 else port
            names.add(f"{proto}:{shown}:{who or 'unknown'}")
    return sorted(names)


def read_linux_sysctls(proc_root: Path = Path("/proc/sys")) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for key in sorted(HARDENING_SYSCTLS):
        rel = key.replace(".", "/")
        p = proc_root / rel
        val: int | None = None
        try:
            if not p.is_symlink() and p.is_file():
                raw = p.read_text(encoding="utf-8", errors="ignore").strip()
                if raw.lstrip("-").isdigit():
                    val = int(raw)
        except OSError:
            val = None
        out[key] = val
    return out


def collect_linux_suid(search_dirs: tuple[str, ...] = ("/usr/bin", "/usr/sbin", "/bin", "/sbin")) -> list[str]:
    found: set[str] = set()
    for d in search_dirs:
        dp = Path(d)
        if dp.is_symlink() or not dp.is_dir():
            continue
        try:
            for entry in dp.iterdir():
                try:
                    st = entry.lstat()
                    if _stat.S_ISREG(st.st_mode) and (st.st_mode & _stat.S_ISUID):
                        found.add(str(entry))
                except OSError:
                    continue
        except OSError:
            continue
    return sorted(found)


def capture_linux_posture_snapshot(
    *,
    timestamp_utc: str | None = None,
    ss_output: str | None = None,
    sshd_config_text: str | None = None,
    suid_binaries: list[str] | None = None,
    firewall_active: bool | None = None,
    sysctls: dict[str, int | None] | None = None,
) -> dict:
    """Capture a canonical KPA1 Linux posture baseline snapshot (read-only)."""
    raw_ss = ss_output if ss_output is not None else run("ss", "-Htulnp")
    sock_list = None if raw_ss is None else _socket_names(raw_ss)

    if sshd_config_text is None:
        sshd_config_text = read_sshd_config()
    ssh_root, ssh_pw = parse_sshd_config_text(sshd_config_text)

    if firewall_active is None:
        fw_check = check_firewall()
        firewall_active = fw_check.state == GOOD

    suids = sorted(set(suid_binaries if suid_binaries is not None else collect_linux_suid()))
    sc = dict(sysctls) if sysctls is not None else read_linux_sysctls()
    norm_sc = {k: sc.get(k) for k in sorted(HARDENING_SYSCTLS)}

    score = compute_linux_score(sock_list, bool(firewall_active), ssh_root, ssh_pw, suids, norm_sc)
    return {
        "firewall_active": bool(firewall_active),
        "format": BASELINE_FORMAT,
        "listening_sockets": sock_list,
        "platform": "linux",
        "score": score,
        "ssh_password_auth": ssh_pw,
        "ssh_root_login": ssh_root,
        "suid_binaries": suids,
        "sysctls": norm_sc,
        "timestamp_utc": timestamp_utc or _utc_iso_now(),
    }


def serialize_posture_snapshot(snapshot: dict) -> str:
    """Canonical sorted-key compact JSON representation for KPA1."""
    if not isinstance(snapshot, dict) or snapshot.get("format") != BASELINE_FORMAT:
        raise ValueError("Not a valid KPA1 posture snapshot")
    return _json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def parse_posture_snapshot(text: str) -> dict:
    if not isinstance(text, str) or len(text.encode("utf-8")) > BASELINE_MAX_BYTES:
        raise ValueError("Posture snapshot exceeds size limit")
    data = _json.loads(text)
    if not isinstance(data, dict) or data.get("format") != BASELINE_FORMAT:
        raise ValueError("Invalid KPA1 posture snapshot format")
    if data.get("platform") not in ("linux", "android"):
        raise ValueError("Unsupported KPA1 platform")
    score = data.get("score")
    if not isinstance(score, int) or isinstance(score, bool) or not (0 <= score <= 100):
        raise ValueError("Invalid KPA1 score")
    for key in ("listening_sockets", "suid_binaries"):
        if data.get(key) is not None and not (isinstance(data[key], list) and all(isinstance(v, str) for v in data[key])):
            raise ValueError(f"Invalid KPA1 {key}")
    sysctls = data.get("sysctls")
    if sysctls is not None and not (isinstance(sysctls, dict) and all(v is None or isinstance(v, int) for v in sysctls.values())):
        raise ValueError("Invalid KPA1 sysctls")
    return data


def diff_linux_posture(baseline: dict, current: dict) -> dict:
    """Compare two Linux KPA1 snapshots and emit typed drift alerts."""
    if baseline.get("format") != BASELINE_FORMAT or current.get("format") != BASELINE_FORMAT:
        raise ValueError("Invalid KPA1 snapshot format")
    if baseline.get("platform") != "linux" or current.get("platform") != "linux":
        raise ValueError("Expected linux KPA1 snapshots")

    alerts: list[DriftAlert] = []

    base_socks = set(baseline.get("listening_sockets") or ())
    cur_socks = sorted(set(current.get("listening_sockets") or ()))
    for s in cur_socks:
        if baseline.get("listening_sockets") is not None and s not in base_socks:
            alerts.append(DriftAlert("NEW_LISTENING_SOCKET", "MEDIUM", s, f"New non-loopback listener: {s}"))

    if baseline.get("firewall_active") and not current.get("firewall_active"):
        alerts.append(DriftAlert("FIREWALL_DISABLED", "CRITICAL", "firewall", "Firewall transitioned from active to inactive"))

    if baseline.get("ssh_root_login") is not True and current.get("ssh_root_login") is True:
        alerts.append(DriftAlert("SSH_HARDENING_REGRESSION", "CRITICAL", "PermitRootLogin", "SSH PermitRootLogin became enabled"))
    if baseline.get("ssh_password_auth") is not True and current.get("ssh_password_auth") is True:
        alerts.append(DriftAlert("SSH_HARDENING_REGRESSION", "HIGH", "PasswordAuthentication", "SSH PasswordAuthentication became enabled"))

    base_suid = set(baseline.get("suid_binaries") or ())
    for path in sorted(set(current.get("suid_binaries") or ())):
        if path not in base_suid:
            sev = "HIGH" if path not in DEFAULT_SUID_ALLOWLIST else "MEDIUM"
            alerts.append(DriftAlert("NEW_SUID_BINARY", sev, path, f"New SUID binary detected: {path}"))

    base_sc = baseline.get("sysctls") or {}
    cur_sc = current.get("sysctls") or {}
    for key, min_val in sorted(HARDENING_SYSCTLS.items()):
        old_v = base_sc.get(key)
        new_v = cur_sc.get(key)
        if old_v is not None and old_v >= min_val and (new_v is None or new_v < min_val):
            alerts.append(DriftAlert("SYSCTL_REGRESSION", "HIGH", key, f"{key} regressed from {old_v} to {new_v}"))

    old_score = int(baseline.get("score") or 0)
    new_score = int(current.get("score") or 0)
    if new_score < old_score:
        drop = old_score - new_score
        sev = "HIGH" if drop >= 15 else ("MEDIUM" if drop >= 5 else "LOW")
        alerts.append(DriftAlert("SCORE_DROP", sev, "score", f"Hardening score dropped from {old_score} to {new_score} (-{drop})"))

    return {
        "alerts": [a.to_dict() for a in alerts],
        "baseline_score": old_score,
        "baseline_timestamp": str(baseline.get("timestamp_utc") or ""),
        "current_score": new_score,
        "current_timestamp": str(current.get("timestamp_utc") or ""),
        "format": BASELINE_FORMAT,
        "platform": "linux",
        "score_delta": new_score - old_score,
    }


def save_posture_baseline(path: Path | str, snapshot: dict) -> Path:
    """Atomically write KPA1 baseline JSON with mode 0600, refusing symlinks."""
    import kaeru_fs as kfs

    payload = serialize_posture_snapshot(snapshot).encode("utf-8")
    if len(payload) > BASELINE_MAX_BYTES:
        raise ValueError("Baseline payload exceeds maximum allowed size")
    return kfs.atomic_write_0600(path, payload)


def load_posture_baseline(path: Path | str) -> dict:
    """Read KPA1 baseline JSON safely using O_NOFOLLOW + regular file + size cap."""
    import kaeru_fs as kfs

    try:
        raw = kfs.read_regular_bytes(path, BASELINE_MAX_BYTES)
    except kfs.FsError as exc:
        raise ValueError(f"Refusing unsafe or unreadable baseline path: {path}") from exc
    return parse_posture_snapshot(raw.decode("utf-8"))


def export_privacy_kcase_bytes(
    case_id: str,
    snapshot: dict,
    passphrase: str,
    drift_report: dict | None = None,
    *,
    iterations: int = 210_000,
) -> bytes:
    """Pack KPA1 posture snapshot (+ optional drift report) into an encrypted `.kcase` bundle."""
    import kaeru_casebook as casebook

    items = [
        {
            "kind": "recon_baseline",
            "path": "privacy/posture.json",
            "data": serialize_posture_snapshot(snapshot).encode("utf-8"),
        }
    ]
    if drift_report is not None:
        items.append({
            "kind": "recon_baseline",
            "path": "privacy/drift.json",
            "data": _json.dumps(drift_report, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"),
        })
    return casebook.pack_casebook_bytes(case_id, items, passphrase, iterations=iterations)


def export_privacy_kcase_file(
    dest_path: Path | str,
    case_id: str,
    snapshot: dict,
    passphrase: str,
    drift_report: dict | None = None,
    *,
    iterations: int = 210_000,
) -> Path:
    import kaeru_fs as kfs

    blob = export_privacy_kcase_bytes(case_id, snapshot, passphrase, drift_report=drift_report, iterations=iterations)
    return kfs.atomic_write_0600(dest_path, blob)
