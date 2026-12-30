# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Reads, checks and makes QR codes offline. The rules follow KaeruQR on Android (QrPayloadParser.kt)."""
from dataclasses import dataclass, field
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import unquote_plus, urlsplit

SAFE, CAUTION, HIGH = "Clean", "Caution", "Warning"
TRACKING = set("fbclid gclid dclid gbraid wbraid msclkid twclid yclid mc_cid mc_eid igshid si s spm ref ref_src ref_url "
               "feature mkt_tok vero_id _hsenc _hsmi oly_anon_id oly_enc_id rb_clickid wickedid".split())
SHORTENERS = ("bit.ly tinyurl.com t.co goo.gl ow.ly is.gd buff.ly cutt.ly rb.gy shorturl.at tiny.cc rebrand.ly lnkd.in "
              "qrco.de qrfy.io qr.ae").split()
RISKY_TLDS = set("zip mov top xyz gq tk ml cf ga click loan work".split())
IPV4 = re.compile(r"\d{1,3}(\.\d{1,3}){3}")
PRODUCTS = {"EAN8", "EAN13", "UPCA", "UPCE", "DATABAR", "ITF"}


class QrError(Exception):
    """A message to show the person."""


@dataclass
class Payload:
    raw: str
    kind: str
    title: str
    summary: str = ""
    fields: list = field(default_factory=list)      # (label, value, is it a secret)
    warnings: list = field(default_factory=list)
    risk: str = SAFE
    clean_url: str = ""
    wifi: dict = field(default_factory=dict)


def strip_tracking(url):
    base, mark, rest = url.partition("?")
    if not mark:
        return url, []
    query, hash_mark, fragment = rest.partition("#")
    kept, removed = [], []
    for part in filter(None, query.split("&")):
        key = part.partition("=")[0].lower()
        (removed if key.startswith("utm_") or key in TRACKING else kept).append(part)
    if not removed:
        return url, []
    return base + ("?" + "&".join(kept) if kept else "") + hash_mark + fragment, [p.partition("=")[0].lower() for p in removed]


def split_escaped(text, mark=";"):
    return [p for p in re.findall(r"(?:\\.|[^\\" + re.escape(mark) + r"])+", text, re.S) if p]


def pairs(text):
    out = {}
    for part in split_escaped(text):
        key, colon, value = part.partition(":")
        if colon and key:
            out[key.upper()] = re.sub(r"\\(.)", r"\1", value, flags=re.S)
    return out


def query_of(text):
    out = {}
    for part in filter(None, text.split("&")):
        key, _, value = part.partition("=")
        out[unquote_plus(key)] = unquote_plus(value)
    return out


def parse(raw, form="QRCode"):
    text = raw.strip()
    upper = text.upper()
    if not text:
        return Payload(raw, "Text", "Empty code", "There is no text in it")
    for starts, reader in ((("WIFI:",), _wifi), (("OTPAUTH://",), _otp), (("RYU-LUKS-RECOVERY://",), _luks_recovery),
                           (("BEGIN:VCARD",), _vcard), (("MECARD:",), _mecard),
                           (("BEGIN:VEVENT", "BEGIN:VCALENDAR"), _event), (("HTTP://", "HTTPS://"), _url),
                           (("MAILTO:", "MATMSG:"), _email), (("TEL:",), _phone), (("SMSTO:", "SMS:"), _sms), (("GEO:",), _geo),
                           (("BITCOIN:", "ETHEREUM:", "MONERO:", "LIGHTNING:"), _crypto)):
        if upper.startswith(starts):
            return reader(text)
    if re.sub(r"[^A-Z0-9]", "", form.upper()) in PRODUCTS and text.isdigit():
        return Payload(text, "Product barcode", f"Barcode {text}", form, [("Code", text, False), ("Type", form, False)])
    return Payload(text, "Text", text.splitlines()[0][:48], f"{len(text)} characters", [("Text", text, False)])


def _url(raw):
    try:
        parts = urlsplit(raw)
        host, port, user = (parts.hostname or "").lower(), parts.port, "@" in parts.netloc
    except ValueError:
        host, port, user = "", None, False
    warnings = []
    if raw.lower().startswith("http://"):
        warnings.append("Not encrypted (HTTP). Anyone on the network can read it.")
    if user:
        warnings.append("Has a sign-in name before the @, a common phishing trick. The real site is what comes after it.")
    puny = any(p.startswith("xn--") for p in host.split(".")) or not host.isascii()
    direct = bool(IPV4.fullmatch(host)) or ":" in host
    if not host:
        warnings.append("The site name is broken.")
    if puny:
        warnings.append("Punycode name: it may use letters that look like other letters.")
    if direct:
        warnings.append("Goes to a bare IP address instead of a named site.")
    if any(host == s or host.endswith("." + s) for s in SHORTENERS):
        warnings.append("Link shortener: the real destination is hidden.")
    if host.rpartition(".")[2] in RISKY_TLDS:
        warnings.append(f"Sites ending in .{host.rpartition('.')[2]} are often used for scams.")
    if port and port not in (80, 443):
        warnings.append(f"Uses an unusual port ({port}).")
    clean, removed = strip_tracking(raw)
    fields = [("Site", host or "unknown", False), ("Link", clean, False)]
    if removed:
        fields.append(("Trackers removed", ", ".join(removed), False))
    return Payload(raw, "Web link", host or raw[:48], f"{len(removed)} tracker(s) removed" if removed else clean[:96], fields,
                   warnings, HIGH if user or puny or direct or not host else CAUTION if warnings else SAFE, clean)


def _wifi(raw):
    got = pairs(raw[5:])
    name, password, security = got.get("S", ""), got.get("P", ""), got.get("T", "").strip() or "nopass"
    hidden = got.get("H", "").lower() in ("true", "1")
    warnings = []
    if security.upper() in ("NOPASS", "OPEN"):
        warnings.append("Open network: others nearby can see unencrypted traffic.")
    if security.upper() == "WEP":
        warnings.append("WEP security can be broken in minutes.")
    fields = [("Network", name or "(no name)", False), ("Security", security, False)]
    if password:
        fields.append(("Password", password, True))
    if hidden:
        fields.append(("Hidden", "Yes", False))
    return Payload(raw, "Wi-Fi network", name or "Wi-Fi network", f"Security: {security}", fields, warnings,
                   CAUTION if warnings else SAFE, wifi={"ssid": name, "password": password, "security": security, "hidden": hidden})


def _luks_recovery_crc(target: str, slot: int, key_b32: str) -> str:
    return hashlib.sha256(f"{target}:{slot}:{key_b32}".encode("ascii")).hexdigest()[:8]


def format_luks_recovery_uri(target: str, slot: int, key_bytes: bytes) -> str:
    """Encode an offline LUKS2 recovery QR URI (Contract #27)."""
    if target not in ("ryu-root", "ryu-shared"):
        raise QrError("Recovery target must be ryu-root or ryu-shared")
    if not isinstance(slot, int) or isinstance(slot, bool) or slot < 0 or slot > 31:
        raise QrError("Recovery slot must be an integer between 0 and 31")
    if not key_bytes or len(key_bytes) > 512:
        raise QrError("Recovery key length is invalid")
    key_b32 = base64.b32encode(key_bytes).decode("ascii").rstrip("=")
    crc = _luks_recovery_crc(target, slot, key_b32)
    return f"ryu-luks-recovery://v1?target={target}&slot={slot}&key={key_b32}&crc={crc}"


def parse_luks_recovery_uri(uri: str) -> dict:
    """Parse and CRC-verify an offline LUKS2 recovery QR URI (Contract #27)."""
    raw = (uri or "").strip()
    parts = urlsplit(raw)
    if parts.scheme.lower() != "ryu-luks-recovery" or parts.netloc.lower() != "v1":
        raise QrError("Expected ryu-luks-recovery://v1?... URI")
    got = query_of(parts.query)
    target = got.get("target", "").strip()
    slot_s = got.get("slot", "").strip()
    key_b32 = got.get("key", "").strip().upper()
    crc = got.get("crc", "").strip().lower()
    if target not in ("ryu-root", "ryu-shared"):
        raise QrError("Invalid recovery target")
    if not slot_s.isdigit() or not 0 <= int(slot_s) <= 31:
        raise QrError("Invalid recovery keyslot")
    slot = int(slot_s)
    if not key_b32 or not re.fullmatch(r"[A-Z2-7]+", key_b32):
        raise QrError("Invalid base32 recovery key")
    if not re.fullmatch(r"[0-9a-f]{8}", crc):
        raise QrError("Invalid recovery CRC format")
    expected_crc = _luks_recovery_crc(target, slot, key_b32)
    if not hmac.compare_digest(crc, expected_crc):
        raise QrError("Recovery QR CRC check failed — code may be damaged or altered")
    pad = "=" * ((-len(key_b32)) % 8)
    try:
        key_bytes = base64.b32decode(key_b32 + pad, casefold=False)
    except Exception as exc:
        raise QrError("Invalid base32 recovery key") from exc
    return {"target": target, "slot": slot, "key_b32": key_b32, "key_bytes": key_bytes, "crc": crc, "sensitive": True}


def _luks_recovery(raw):
    try:
        info = parse_luks_recovery_uri(raw)
    except QrError as exc:
        return Payload(raw, "LUKS2 recovery", "Invalid recovery QR", str(exc),
                       [("Recovery data", raw, True)], [str(exc)], HIGH)
    fields = [
        ("Target", info["target"], False),
        ("Keyslot", str(info["slot"]), False),
        ("CRC", info["crc"], False),
        ("Recovery key", info["key_b32"], True),
    ]
    return Payload(
        raw,
        "LUKS2 recovery",
        f"LUKS2 recovery · {info['target']} slot {info['slot']}",
        "Sensitive recovery key — hidden from history",
        fields,
        ["Contains an offline disk recovery key. Never save to plaintext history or screenshots."],
        HIGH,
    )


def _otp(raw):
    rest, _, query = raw[10:].partition("?")
    kind, _, name = rest.partition("/")
    name, got = unquote_plus(name), query_of(query)
    issuer = got.get("issuer") or (name.partition(":")[0] if ":" in name else "")
    fields = [("Type", kind.upper(), False), ("Issuer", issuer, False), ("Account", name, False),
              ("Secret", got.get("secret", ""), True),
              ("Settings", f"{got.get('algorithm', 'SHA1')}, {got.get('digits', '6')} digits, {got.get('period', '30')} s", False)]
    return Payload(raw, "Two-factor code", issuer or name or "Two-factor secret", "Secret hidden", [f for f in fields if f[1]],
                   ["Holds a private two-factor secret. Keep it out of screenshots and the clipboard."], CAUTION)


def _lines(raw, names):
    found = []
    for text in raw.splitlines():
        key, colon, value = text.partition(":")
        key = key.partition(";")[0].strip().upper()
        if colon and value.strip() and key in names:
            found.append((names[key], value.strip(), False))
    return found


def _named(raw, kind, fields, label, fallback):
    return Payload(raw, kind, next((v for k, v, _ in fields if k == label), fallback), f"{len(fields)} detail(s)", fields)


def _vcard(raw):
    return _named(raw, "Contact", _lines(raw, {"FN": "Name", "ORG": "Organization", "TEL": "Phone", "EMAIL": "Email", "URL": "Website",
                                               "TITLE": "Title"}), "Name", "Contact card")


def _mecard(raw):
    names = {"N": "Name", "TEL": "Phone", "EMAIL": "Email", "URL": "Website", "ORG": "Organization"}
    return _named(raw, "Contact", [(names[k], v, False) for k, v in pairs(raw[7:]).items() if k in names and v], "Name", "Contact card")


def _event(raw):
    return _named(raw, "Calendar event", _lines(raw, {"SUMMARY": "Event", "DTSTART": "Starts", "DTEND": "Ends", "LOCATION": "Place"}),
                  "Event", "Calendar event")


def _email(raw):
    if raw.upper().startswith("MATMSG:"):
        got = pairs(raw[7:])
        to, subject, body = got.get("TO", ""), got.get("SUB", ""), got.get("BODY", "")
    else:
        to, _, query = raw[7:].partition("?")
        got = query_of(query)
        to, subject, body = to.strip(), got.get("subject", ""), got.get("body", "")
    fields = [(k, v, False) for k, v in (("To", to), ("Subject", subject), ("Message", body)) if v]
    return Payload(raw, "Email", to or "Email", subject or "Email address", fields)


def _phone(raw):
    return Payload(raw, "Phone number", raw[4:].strip() or "Phone", "Phone number", [("Phone", raw[4:].strip(), False)])


def _sms(raw):
    to, _, text = raw.partition(":")[2].partition(":")
    return Payload(raw, "Text message", to or "Text message", text[:80] or "Text message",
                   [(k, v, False) for k, v in (("To", to), ("Message", text)) if v])


def _geo(raw):
    place, _, query = raw[4:].partition("?")
    return Payload(raw, "Location", place or "Location", "A place on the map",
                   [(k, v, False) for k, v in (("Coordinates", place), ("Search", unquote_plus(query))) if v])


def _crypto(raw):
    coin, _, rest = raw.partition(":")
    address, _, query = rest.partition("?")
    got = query_of(query)
    fields = [("Coin", coin.capitalize(), False), ("Address", address, False)]
    fields += [(k.capitalize(), got[k], False) for k in ("amount", "label") if got.get(k)]
    return Payload(raw, "Crypto payment", f"{coin.capitalize()} payment", address[:42], fields,
                   ["Check the whole address before sending. A payment can't be undone."], CAUTION)


# ---------------------------------------------------------------- making and reading pictures

def escape(text):
    return re.sub(r'([\\;,:"])', r"\\\1", text)


def wifi_text(name, password="", security="WPA", hidden=False):
    kind = security if password else "nopass"
    return f"WIFI:T:{kind};S:{escape(name)};" + (f"P:{escape(password)};" if password else "") + ("H:true;" if hidden else "") + ";"


def encode(text, level="M"):
    """Rows of booleans, True for a dark square. The text goes in on stdin, so other programs can't see it."""
    if not text:
        raise QrError("Type something first")
    if level not in ("L", "M", "Q", "H"):
        raise QrError("Invalid error correction level")
    if not shutil.which("qrencode"):
        raise QrError("The qrencode package is missing")
    done = subprocess.run(["qrencode", "-8", "-l", level, "-m", "0", "-t", "ASCII", "-o", "-"], input=text.encode(), capture_output=True,
                          timeout=20)
    if done.returncode:
        raise QrError("That is too long for one QR code" if len(text.encode()) > 1200 else "This could not be made into a QR code")
    rows = [[line[i] == "#" for i in range(0, len(line), 2)] for line in done.stdout.decode().splitlines() if line]
    if not rows or any(len(r) != len(rows) for r in rows):
        raise QrError("This could not be made into a QR code")
    return rows


def pixels(rows, scale=16, quiet=4):
    """(side, RGB bytes) with the white border that scanners need."""
    side = (len(rows) + 2 * quiet) * scale
    blank, out = b"\xff" * (side * 3), bytearray()
    out += blank * (quiet * scale)
    for row in rows:
        edge = b"\xff" * (quiet * scale * 3)
        out += (edge + b"".join((b"\0" if dark else b"\xff") * (scale * 3) for dark in row) + edge) * scale
    out += blank * (quiet * scale)
    return side, bytes(out)


def decode(png):
    """[(text, type)] for every code in a PNG or JPEG file."""
    if not shutil.which("ZXingReader"):
        return decode_here(png)
    done = subprocess.run(["ZXingReader", "-mode", "plain", "-json", os.path.abspath(png)], capture_output=True, text=True, errors="replace", timeout=30)
    found = []
    for row in done.stdout.splitlines():
        try:
            item = json.loads(row)
        except ValueError:
            continue
        for one in item if isinstance(item, list) else [item]:
            if isinstance(one, dict) and one.get("Text"):
                found.append((one["Text"], one.get("Format") or one.get("Symbology") or "QRCode"))
    return found


def decode_here(picture):
    """The same with the library's Python module: Kali's ZXingReader package pulls in all of OpenCV and Qt."""
    try:
        import numpy
        import zxingcpp
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, GLib
    except (ImportError, ValueError):
        raise QrError("The zxing-cpp package is missing") from None
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(picture))
    except GLib.Error:
        return []
    w, h, step, parts = pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_rowstride(), pixbuf.get_n_channels()
    data = pixbuf.read_pixel_bytes().get_data().ljust(step * h, b"\0")           # the last row may be cut short
    rows = numpy.frombuffer(data, numpy.uint8)[:step * h].reshape(h, step)[:, :w * parts].reshape(h, w, parts)
    grey = numpy.ascontiguousarray(rows[:, :, :3].mean(axis=2).astype(numpy.uint8))
    return [(code.text, str(code.format).rpartition(".")[2] or "QRCode") for code in zxingcpp.read_barcodes(grey) if code.text]


# ---------------------------------------------------------------- history

class History:
    """Kept only on this phone, readable only by this user. Secrets are never written."""
    LIMIT = 200

    def __init__(self, path=None):
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        self.path = Path(path or base / "kaeru-qr/history.json")

    def items(self):
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [i for i in data if isinstance(i, dict) and isinstance(i.get("text"), str)] if isinstance(data, list) else []

    def add(self, payload, made=False):
        if any(secret for _, _, secret in payload.fields):
            return False
        items = [i for i in self.items() if i["text"] != payload.raw]
        items.insert(0, {"text": payload.raw, "kind": payload.kind, "title": payload.title, "made": made, "at": int(time.time())})
        self._write(items[:self.LIMIT])
        return True

    def clear(self):
        self.path.unlink(missing_ok=True)

    def _write(self, items):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp")
        new = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            new.unlink(missing_ok=True)
            raise
        os.replace(new, self.path)
