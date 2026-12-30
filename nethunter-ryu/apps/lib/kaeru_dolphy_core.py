# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for Kaeru Dolphy: serial discovery, Flipper CLI framing, and .sub/.ir/.nfc/Ducky parsers."""
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import select
import stat
import time

try:
    import serial  # type: ignore
except ImportError:
    serial = None


@dataclass
class SerialPort:
    path: str
    name: str
    product: str = ""
    manufacturer: str = ""
    vid_pid: str = ""


@dataclass
class ParsedFile:
    kind: str
    valid: bool
    summary: str
    fields: dict[str, str]
    errors: list[str]
    warnings: list[str]


CLI_PRESETS: dict[str, tuple[str, str, str]] = {
    "device_info": ("Device Info", "device_info", "Hardware, firmware & build"),
    "power_info": ("Power Info", "power info", "Battery %, voltage & charge"),
    "subghz_rx": ("Sub-GHz RX", "subghz rx 433920000", "Listen on 433.92 MHz"),
    "nfc_detect": ("NFC Detect", "nfc detect", "Probe nearby NFC tag"),
    "rfid_read": ("RFID Read", "rfid read", "Read 125 kHz LF tag"),
    "ir_rx": ("IR Receive", "ir rx", "Capture infrared frame"),
    "badusb_list": ("BadUSB Files", "storage list /ext/badusb", "List DuckyScript payloads"),
    "storage_info": ("SD Storage", "storage info /ext", "Free/total space on SD"),
}

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MAX_CMD_LEN = 256

DUCKY_COMMANDS = {
    "REM", "DELAY", "DEFAULT_DELAY", "DEFAULTDELAY", "STRING", "STRINGLN", "STRING_DELAY",
    "ENTER", "RETURN", "TAB", "SPACE", "BACKSPACE", "DELETE", "DEL", "ESCAPE", "ESC",
    "UP", "DOWN", "LEFT", "RIGHT", "UPARROW", "DOWNARROW", "LEFTARROW", "RIGHTARROW",
    "HOME", "END", "PAGEUP", "PAGEDOWN", "INSERT", "CAPSLOCK", "NUMLOCK", "SCROLLLOCK",
    "PRINTSCREEN", "PAUSE", "BREAK", "MENU", "APP", "REPEAT",
    "GUI", "WINDOWS", "COMMAND", "CTRL", "CONTROL", "ALT", "SHIFT", "CTRL-ALT", "CTRL-SHIFT",
    "ALT-SHIFT", "ALT-TAB", "HOLD", "RELEASE", "INJECT_MOD", "WAIT_FOR_BUTTON_PRESS",
    "ID", "BT_ID", "BLE_ID", "ALTCHAR", "ALTSTRING", "ALTCODE", "GUI-SHIFT", "GUI-CTRL", "CTRL-ALT-SHIFT",
    "LED_OFF", "LED_R", "LED_G", "LED_B", "SYSRQ", "MEDIA", "GLOBE",
} | {f"F{n}" for n in range(1, 25)}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def discover_serial_ports(dev_root: str | Path = "/dev", sys_usb_root: str | Path = "/sys/class/tty") -> list[SerialPort]:
    """Find /dev/ttyACM* and /dev/ttyUSB* serial devices with optional sysfs USB metadata."""
    dev_dir = Path(dev_root)
    sys_dir = Path(sys_usb_root)
    ports: list[SerialPort] = []
    seen: set[str] = set()
    for pattern in ("ttyACM[0-9]*", "ttyUSB[0-9]*"):
        for node in sorted(dev_dir.glob(pattern)):
            path_s = str(node)
            if path_s in seen:
                continue
            seen.add(path_s)
            product = ""
            manufacturer = ""
            vid_pid = ""
            sys_node = sys_dir / node.name / "device"
            if sys_node.exists():
                try:
                    resolved = sys_node.resolve()
                    for parent in (resolved, *resolved.parents[:3]):
                        vid = _read_text(parent / "idVendor")
                        pid = _read_text(parent / "idProduct")
                        if vid and pid:
                            vid_pid = f"{vid}:{pid}"
                            product = _read_text(parent / "product")
                            manufacturer = _read_text(parent / "manufacturer")
                            break
                except OSError:
                    pass
            ports.append(SerialPort(
                path=path_s,
                name=node.name,
                product=product,
                manufacturer=manufacturer,
                vid_pid=vid_pid,
            ))
    return ports


def frame_cli_command(cmd: str) -> bytes:
    """Validate and frame a Flipper Zero CLI command safely with CRLF."""
    if not isinstance(cmd, str):
        raise ValueError("Command must be text")
    stripped = cmd.strip()
    if not stripped:
        raise ValueError("Enter a CLI command")
    if len(stripped) > MAX_CMD_LEN:
        raise ValueError(f"Command too long (max {MAX_CMD_LEN} chars)")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in stripped):
        raise ValueError("Command contains control characters")
    return (stripped + "\r\n").encode("ascii", errors="strict")


def strip_cli_echo(raw: str, cmd: str = "") -> str:
    """Strip ANSI escapes, echoed command line, and trailing Flipper prompt."""
    clean = ANSI_RE.sub("", raw or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = clean.splitlines()
    while lines and cmd and lines[0].strip().removeprefix(">:").strip() in ("", cmd.strip()):
        lines = lines[1:]
    while lines and re.fullmatch(r"(?:\^C|\x07|\s)*(?:>\s*:\s*)?", lines[-1]):
        lines.pop()
    return "\n".join(lines).strip()


PROMPT = b">: "
LISTENING = re.compile(r"^(subghz rx|nfc detect|rfid read|ir rx|ikey read|log)\b")


def _talk(read, write, payload: bytes, cmd: str, timeout: float) -> str:
    """read(seconds) returns what arrived, or b"" when nothing did."""
    def until_prompt(seconds, limit=65536):
        got, end = bytearray(), time.monotonic() + seconds
        while time.monotonic() < end and len(got) < limit:
            got += read(min(0.1, max(0.0, end - time.monotonic())))
            if got.rstrip(b"\x07").endswith(PROMPT):
                break
        return bytes(got)

    # A Flipper greets with a banner and a prompt when the port opens. Reading on without waiting for
    # it would take the greeting for the answer. Ctrl+C also ends a command that is still running.
    write(b"\x03")
    until_prompt(1.0)
    while read(0.2):        # the greeting and the Ctrl+C both end in a prompt
        pass
    write(payload)
    listening = LISTENING.match(cmd.strip().lower())
    raw = until_prompt(max(timeout, 10.0) if listening else timeout)
    if not raw.endswith(PROMPT):
        write(b"\x03")          # never leave the radio on after the window stopped listening
        raw += until_prompt(1.0)
    return strip_cli_echo(raw.decode("utf-8", errors="replace"), cmd)


def send_serial_command(port: str, cmd: str, baud: int = 230400, timeout: float = 2.0) -> str:
    """Send a framed CLI command using pyserial if installed, else stdlib termios."""
    payload = frame_cli_command(cmd)
    if not re.fullmatch(r"/dev/(?:ttyACM|ttyUSB)\d+", port):
        raise ValueError("Select a /dev/ttyACM* or /dev/ttyUSB* serial port")
    if serial is not None:
        with serial.Serial(port, baudrate=baud, timeout=0.25, write_timeout=2.0) as ser:
            def read(seconds):
                ser.timeout = seconds
                return ser.read(ser.in_waiting or 1)
            return _talk(read, ser.write, payload, cmd, timeout)

    import termios
    baud_map = {
        9600: termios.B9600,
        19200: termios.B19200,
        38400: termios.B38400,
        57600: termios.B57600,
        115200: termios.B115200,
        230400: termios.B230400,
    }
    if baud not in baud_map:
        raise ValueError(f"Unsupported baud rate: {baud}")
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0
        attrs[4] = baud_map[baud]
        attrs[5] = baud_map[baud]
        termios.tcsetattr(fd, termios.TCSANOW, attrs)

        def read(seconds):
            if not select.select([fd], [], [], seconds)[0]:
                return b""
            try:
                return os.read(fd, 4096)
            except BlockingIOError:
                return b""
        def write(data):
            view = memoryview(data)
            deadline = time.monotonic() + timeout
            while view:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                    raise TimeoutError("Serial write timed out")
                try:
                    wrote = os.write(fd, view)
                except BlockingIOError:
                    continue
                if wrote <= 0:
                    raise OSError("Serial port closed during write")
                view = view[wrote:]
        return _talk(read, write, payload, cmd, timeout)
    finally:
        os.close(fd)


def _parse_kv_lines(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        fields[k.strip()] = v.strip()
    return fields


def parse_sub_file(text: str) -> ParsedFile:
    """Parse and validate a Flipper Sub-GHz (.sub) file."""
    fields = _parse_kv_lines(text)
    errors: list[str] = []
    warnings: list[str] = []
    ft = fields.get("Filetype", "")
    if "SubGhz" not in ft:
        errors.append("Missing or invalid Filetype (expected Flipper SubGhz ...)")
    if "Version" not in fields:
        errors.append("Missing Version field")
    freq_s = fields.get("Frequency", "")
    freq_hz = 0
    if not freq_s:
        errors.append("Missing Frequency field")
    else:
        try:
            freq_hz = int(freq_s)
            if not (280_000_000 <= freq_hz <= 960_000_000):
                warnings.append(f"Frequency {freq_hz / 1e6:.2f} MHz outside typical Sub-GHz bands (300–928 MHz)")
        except ValueError:
            errors.append(f"Invalid Frequency value: {freq_s}")
    proto = fields.get("Protocol", "")
    if not proto:
        errors.append("Missing Protocol field")
    elif proto.upper() == "RAW":
        raw_vals = re.findall(r"-?\d+", fields.get("RAW_Data", ""))
        if not raw_vals:
            errors.append("RAW protocol requires RAW_Data samples")
    elif "Key" not in fields and "Bit" not in fields:
        warnings.append("Parsed protocol has no Key or Bit field")
    freq_label = f"{freq_hz / 1e6:.2f} MHz" if freq_hz else "?"
    summary = f"Sub-GHz · {proto or '?'} · {freq_label}"
    return ParsedFile(kind="sub", valid=not errors, summary=summary, fields=fields, errors=errors, warnings=warnings)


def parse_ir_file(text: str) -> ParsedFile:
    """Parse and validate a Flipper Infrared (.ir) file."""
    fields = _parse_kv_lines(text)
    errors: list[str] = []
    warnings: list[str] = []
    if "IR" not in fields.get("Filetype", ""):
        errors.append("Missing or invalid Filetype (expected Flipper IR ...)")
    if "Version" not in fields:
        errors.append("Missing Version field")
    blocks = re.split(r"(?m)^#\s*$", text)
    signals = 0
    for block in blocks:
        kv = _parse_kv_lines(block)
        if "name" in kv:
            signals += 1
            sig_type = kv.get("type", "")
            if sig_type == "parsed":
                for req in ("protocol", "address", "command"):
                    if req not in kv:
                        errors.append(f"Signal '{kv['name']}' missing {req}")
            elif sig_type == "raw":
                if "data" not in kv:
                    errors.append(f"RAW signal '{kv['name']}' missing data")
            else:
                errors.append(f"Signal '{kv['name']}' has invalid type '{sig_type}'")
    if signals == 0:
        errors.append("No IR signal entries found")
    summary = f"Infrared · {signals} signal{'s' if signals != 1 else ''}"
    return ParsedFile(kind="ir", valid=not errors, summary=summary, fields=fields, errors=errors, warnings=warnings)


def parse_nfc_file(text: str) -> ParsedFile:
    """Parse and validate a Flipper NFC (.nfc) file."""
    fields = _parse_kv_lines(text)
    errors: list[str] = []
    warnings: list[str] = []
    if "NFC" not in fields.get("Filetype", ""):
        errors.append("Missing or invalid Filetype (expected Flipper NFC device)")
    if "Version" not in fields:
        errors.append("Missing Version field")
    uid = fields.get("UID", "")
    if not uid:
        errors.append("Missing UID field")
    elif not re.fullmatch(r"(?:[0-9A-Fa-f]{2}\s+)*[0-9A-Fa-f]{2}", uid):
        errors.append(f"Malformed UID hex bytes: {uid}")
    dev_type = fields.get("Device type", "Unknown")
    blocks = sum(1 for k in fields if k.startswith("Block ") or k.startswith("Page "))
    summary = f"NFC · {dev_type} · {blocks} block/page entries"
    if not blocks:
        warnings.append("No Block/Page dump data present")
    return ParsedFile(kind="nfc", valid=not errors, summary=summary, fields=fields, errors=errors, warnings=warnings)


def parse_ducky_script(text: str) -> ParsedFile:
    """Parse and validate a DuckyScript / Flipper BadUSB payload."""
    errors: list[str] = []
    warnings: list[str] = []
    cmd_count = 0
    total_delay_ms = 0
    for idx, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        cmd = parts[0].upper()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd == "REM":
            continue
        if cmd not in DUCKY_COMMANDS:
            errors.append(f"Line {idx}: unknown command '{cmd}'")
            continue
        cmd_count += 1
        if cmd in ("DELAY", "DEFAULT_DELAY", "DEFAULTDELAY"):
            if not arg.isdigit():
                errors.append(f"Line {idx}: {cmd} requires integer milliseconds")
            else:
                ms = int(arg)
                total_delay_ms += ms
                if ms > 30000:
                    warnings.append(f"Line {idx}: very long delay ({ms} ms)")
        elif cmd == "REPEAT":
            if not arg.isdigit() or int(arg) < 1:
                errors.append(f"Line {idx}: REPEAT requires positive integer")
        elif cmd in ("STRING", "STRINGLN") and not arg:
            warnings.append(f"Line {idx}: empty {cmd}")
    if cmd_count == 0 and not errors:
        warnings.append("Script contains no executable commands")
    fields = {"Commands": str(cmd_count), "Total delay (ms)": str(total_delay_ms)}
    summary = f"DuckyScript · {cmd_count} commands · {total_delay_ms} ms delay"
    return ParsedFile(kind="ducky", valid=not errors, summary=summary, fields=fields, errors=errors, warnings=warnings)


def detect_and_parse(filename: str, text: str) -> ParsedFile:
    """Dispatch parser by file extension or content header."""
    head = text[:120]       # what the text says about itself counts more than an old file name
    for mark, parser in (("Flipper SubGhz", parse_sub_file), ("IR signals file", parse_ir_file), ("IR library file", parse_ir_file),
                         ("Flipper IR", parse_ir_file), ("Flipper NFC", parse_nfc_file)):
        if mark in head:
            return parser(text)
    parser = {".sub": parse_sub_file, ".ir": parse_ir_file, ".nfc": parse_nfc_file}.get(Path(filename or "").suffix.lower())
    if parser:
        return parser(text)
    return parse_ducky_script(text)


# ------------------------------------------------------------------ Wave 7: Signal Auditor, Diff & DuckyScript Risk

MAX_AUDIT_BYTES = 4 * 1024 * 1024
CASEBOOK_KIND = "sdr_capture"  # existing allowlisted kind in kaeru_casebook.ALLOWED_KINDS

CLASS_FIXED_CLONEABLE = "FIXED_CLONEABLE"
CLASS_ROLLING_AUTH = "ROLLING_AUTHENTICATED"
CLASS_RAW_REVIEW = "RAW_UNCLASSIFIED"
CLASS_UNKNOWN = "UNKNOWN"

WEAK_MIFARE_KEYS: frozenset[str] = frozenset({
    "FFFFFFFFFFFF",
    "A0A1A2A3A4A5",
    "D3F7D3F7D3F7",
    "000000000000",
    "B0B1B2B3B4B5",
})

_FIXED_PROTOS = (
    "princeton", "pt2262", "em4100", "hidprox", "hid", "indala", "awid",
    "mifare classic", "came", "nice flo", "linear",
)
_ROLLING_PROTOS = (
    "keeloq", "secplus", "security+", "desfire", "ntag424", "mifare plus", "aes",
)
_BIDI_CHARS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_HEX12_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}[ ]?){6}\b")
_B64_BLOB_RE = re.compile(r"[A-Za-z0-9+/]{32,}={0,2}")
_DUCKY_RULES: tuple[tuple[str, str, int, re.Pattern[str]], ...] = (
    ("PIPE_TO_SHELL", "Remote script piped directly to shell", 40,
     re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash|zsh|ash|dash|python3?|perl|iex)\b", re.I)),
    ("POWERSHELL_ENCODED", "Obfuscated/hidden PowerShell execution", 35,
     re.compile(r"\b(?:powershell|pwsh)(?:\.exe)?\b[^\n]*(?:-enc(?:odedcommand)?|-w(?:indowstyle)?\s+hidden|-nop(?:rofile)?|iex\b|invoke-expression)", re.I)),
    ("DESTRUCTIVE_CMD", "Destructive filesystem/disk command", 35,
     re.compile(r"(?:\brm\s+-[a-z]*r[a-z]*f\b|\brm\s+-[a-z]*f[a-z]*r\b|\bmkfs\b|\bdd\s+if=|\bshred\b|\bformat\s+[a-z]:)", re.I)),
    ("PERSISTENCE", "Startup/persistence modification", 25,
     re.compile(r"(?:\breg\s+add\b|\bschtasks\b|\bcrontab\b|\bsystemctl\s+enable\b|\bhklm\\|\bhkcu\\|/etc/cron|~/.bashrc)", re.I)),
    ("PRIV_ESC", "Privilege escalation command", 20,
     re.compile(r"(?:\bsudo\b|\bsu\s+-?\s*root\b|\bchmod\s+[+0-7]*[467s][0-7]{0,3}\b|\bsetuid\b)", re.I)),
    ("EXFIL_CHANNEL", "External URL or reverse-shell/exfil channel", 20,
     re.compile(r"(?:https?://|ftp://|/dev/tcp/|\bncat\b|\bsocat\b|\bnc\s+-[a-z]*[ec]\b|\bnc\s+\d+\.\d+\.\d+\.\d+)", re.I)),
    ("BASE64_OBFUSCATION", "Base64 decoding or long encoded blob", 20,
     re.compile(r"(?:\bbase64\s+(?:-d|--decode)\b|frombase64string)", re.I)),
)


def sanitize_display_text(text: str, max_len: int = 240) -> str:
    """Strip ANSI escapes, control chars, and bidi overrides for safe display/audit output."""
    clean = ANSI_RE.sub("", text or "")
    out = "".join(ch for ch in clean if (ch == " " or (ord(ch) >= 0x20 and ord(ch) != 0x7F)) and ch not in _BIDI_CHARS)
    return out.strip()[:max_len]


def read_audit_file_safe(path: str | Path, max_bytes: int = MAX_AUDIT_BYTES) -> bytes:
    """Read a regular non-symlink file safely via O_RDONLY | O_NOFOLLOW with strict size cap."""
    src = Path(path)
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ValueError(f"Refusing non-regular or unreadable file: {src.name}") from exc
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Not a regular file: {src.name}")
        if st.st_size > max_bytes:
            raise ValueError(f"File exceeds {max_bytes // (1024 * 1024)} MiB audit limit")
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"File exceeds {max_bytes // (1024 * 1024)} MiB audit limit")
    return data


def _norm_hex(val: str) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", val or "").upper()


def parse_rfid_file(text: str) -> ParsedFile:
    """Parse and validate a Flipper 125 kHz RFID (.rfid) capture."""
    fields = _parse_kv_lines(text)
    errors: list[str] = []
    warnings: list[str] = []
    if "RFID" not in fields.get("Filetype", ""):
        errors.append("Missing or invalid Filetype (expected Flipper RFID key)")
    if "Version" not in fields:
        errors.append("Missing Version field")
    key_type = fields.get("Key type", "")
    data_hex = fields.get("Data", "")
    if not key_type:
        errors.append("Missing Key type field")
    if not data_hex or not re.fullmatch(r"(?:[0-9A-Fa-f]{2}\s+)*[0-9A-Fa-f]{2}", data_hex):
        errors.append("Missing or malformed RFID Data hex bytes")
    summary = f"RFID · {key_type or '?'}"
    return ParsedFile(kind="rfid", valid=not errors, summary=summary, fields=fields, errors=errors, warnings=warnings)


def classify_protocol(kind: str, protocol: str, dev_type: str = "") -> str:
    """Classify a hardware signal protocol as fixed/cloneable vs rolling/authenticated."""
    combo = f"{protocol} {dev_type}".strip().lower()
    if not combo:
        return CLASS_UNKNOWN
    if any(tok in combo for tok in _ROLLING_PROTOS):
        return CLASS_ROLLING_AUTH
    if any(tok in combo for tok in _FIXED_PROTOS):
        return CLASS_FIXED_CLONEABLE
    if kind == "sub" and protocol.strip().upper() == "RAW":
        return CLASS_RAW_REVIEW
    return CLASS_UNKNOWN


def find_weak_mifare_keys(text: str) -> list[str]:
    """Detect default/well-known MIFARE Classic 6-byte keys inside an NFC dump."""
    found: list[str] = []
    seen: set[str] = set()
    for raw_line in (text or "").splitlines():
        tokens = re.findall(r"[0-9A-Fa-f]{2}", raw_line.split(":", 1)[-1] if ":" in raw_line else raw_line)
        # Check sliding 6-byte windows (catches keys inside 16-byte sector trailers as well as standalone).
        for i in range(0, max(0, len(tokens) - 5)):
            cand = "".join(tokens[i : i + 6]).upper()
            if cand in WEAK_MIFARE_KEYS and cand not in seen:
                seen.add(cand)
                found.append(cand)
        # Also handle contiguous 12-hex keys without spaces.
        for compact in re.findall(r"\b[0-9A-Fa-f]{12}\b", raw_line):
            cand = compact.upper()
            if cand in WEAK_MIFARE_KEYS and cand not in seen:
                seen.add(cand)
                found.append(cand)
    return sorted(found)


def compute_signal_fingerprint(
    kind: str,
    protocol: str,
    frequency_hz: int,
    uid_hex: str,
    key_hex: str,
    raw_sample_count: int,
) -> str:
    """Deterministic canonical SHA-256 signal fingerprint shared with Kotlin DolphySignalAudit.kt."""
    canon = f"DOLPHY1|{kind.lower()}|{protocol.strip().lower()}|{int(frequency_hz)}|{uid_hex.upper()}|{key_hex.upper()}|{int(raw_sample_count)}"
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SignalAudit:
    kind: str                       # sub | ir | nfc | rfid
    valid: bool
    protocol: str
    security_class: str             # FIXED_CLONEABLE | ROLLING_AUTHENTICATED | RAW_UNCLASSIFIED | UNKNOWN
    frequency_hz: int
    uid_hex: str
    key_fingerprint: str            # first 8 hex chars of SHA-256(normalized key), or ""
    raw_sample_count: int
    weak_keys: tuple[str, ...]
    signal_fingerprint: str
    findings: tuple[str, ...]
    summary: str

    def to_dict(self) -> dict:
        return asdict(self)


def audit_signal_capture(filename: str, text: str) -> SignalAudit:
    """Offline security auditor for Flipper .sub, .ir, .nfc, and .rfid captures."""
    if not isinstance(text, str):
        raise ValueError("Capture input must be text")
    if len(text.encode("utf-8", errors="replace")) > MAX_AUDIT_BYTES:
        raise ValueError("Capture exceeds 4 MiB audit limit")

    head = text[:120]
    if "Flipper RFID" in head or Path(filename or "").suffix.lower() == ".rfid":
        parsed = parse_rfid_file(text)
    else:
        parsed = detect_and_parse(filename, text)

    kind = parsed.kind
    fields = parsed.fields
    proto = ""
    dev_type = ""
    freq_hz = 0
    uid_hex = ""
    key_hex = ""
    raw_samples = 0
    weak_keys: list[str] = []
    findings: list[str] = []

    if kind == "sub":
        proto = sanitize_display_text(fields.get("Protocol", ""), 64)
        try:
            freq_hz = int(fields.get("Frequency", "0") or 0)
        except ValueError:
            freq_hz = 0
        key_hex = _norm_hex(fields.get("Key", ""))
        if proto.upper() == "RAW":
            raw_samples = len(re.findall(r"-?\d+", fields.get("RAW_Data", "")))
    elif kind == "ir":
        blocks = re.split(r"(?m)^#\s*$", text)
        protos: list[str] = []
        cmds: list[str] = []
        for blk in blocks:
            kv = _parse_kv_lines(blk)
            if "name" not in kv:
                continue
            if kv.get("type") == "parsed":
                p = sanitize_display_text(kv.get("protocol", ""), 32)
                if p and p not in protos:
                    protos.append(p)
                cmds.append(_norm_hex(kv.get("address", "")) + _norm_hex(kv.get("command", "")))
            elif kv.get("type") == "raw":
                raw_samples += len(re.findall(r"\d+", kv.get("data", "")))
                try:
                    freq_hz = freq_hz or int(kv.get("frequency", "0") or 0)
                except ValueError:
                    pass
        proto = ",".join(sorted(protos)) if protos else ("RAW" if raw_samples else "")
        key_hex = "".join(sorted(cmds))
    elif kind == "nfc":
        dev_type = sanitize_display_text(fields.get("Device type", ""), 64)
        proto = dev_type
        uid_hex = _norm_hex(fields.get("UID", ""))
        weak_keys = find_weak_mifare_keys(text)
        block_keys = sorted(k for k in fields if k.startswith("Block ") or k.startswith("Page "))
        raw_samples = len(block_keys)
        if weak_keys:
            findings.append(f"Default/weak MIFARE Classic key(s) detected: {', '.join(weak_keys)}")
    elif kind == "rfid":
        proto = sanitize_display_text(fields.get("Key type", ""), 64)
        key_hex = _norm_hex(fields.get("Data", ""))
        uid_hex = key_hex

    sec_class = classify_protocol(kind, proto, dev_type)
    if sec_class == CLASS_FIXED_CLONEABLE:
        findings.append(f"Fixed-code/static-cloneable protocol ({proto or dev_type}) — replay/cloning risk.")
    elif sec_class == CLASS_ROLLING_AUTH:
        findings.append(f"Rolling-code/authenticated protocol ({proto or dev_type}).")
    elif sec_class == CLASS_RAW_REVIEW:
        findings.append("RAW capture requires manual review to determine fixed vs rolling coding.")

    for err in parsed.errors:
        findings.append(f"Parse error: {sanitize_display_text(err, 120)}")
    for warn in parsed.warnings:
        findings.append(f"Warning: {sanitize_display_text(warn, 120)}")

    key_fp = hashlib.sha256(key_hex.encode("ascii")).hexdigest()[:8] if key_hex else ""
    sig_fp = compute_signal_fingerprint(kind, proto, freq_hz, uid_hex, key_hex, raw_samples)
    summary = f"{kind.upper()} · {proto or '?'} · {sec_class} · fp:{sig_fp[:12]}"
    return SignalAudit(
        kind=kind,
        valid=parsed.valid,
        protocol=proto,
        security_class=sec_class,
        frequency_hz=freq_hz,
        uid_hex=uid_hex,
        key_fingerprint=key_fp,
        raw_sample_count=raw_samples,
        weak_keys=tuple(weak_keys),
        signal_fingerprint=sig_fp,
        findings=tuple(findings),
        summary=summary,
    )


@dataclass(frozen=True)
class SignalDiffItem:
    category: str   # KIND_CHANGE | PROTOCOL_CHANGE | FREQUENCY_DRIFT | KEY_CHANGE | UID_CHANGE | TIMING_DRIFT | SECURITY_DOWNGRADE | WEAK_KEY_ADDED
    detail: str


@dataclass(frozen=True)
class SignalDiffReport:
    identical: bool
    baseline_fingerprint: str
    current_fingerprint: str
    items: tuple[SignalDiffItem, ...]

    def to_dict(self) -> dict:
        return asdict(self)


def diff_signals(baseline: SignalAudit, current: SignalAudit) -> SignalDiffReport:
    """Compare two SignalAudit records and report protocol/frequency/key/timing drift."""
    items: list[SignalDiffItem] = []
    if baseline.kind != current.kind:
        items.append(SignalDiffItem("KIND_CHANGE", f"{baseline.kind} -> {current.kind}"))
    if baseline.protocol.lower() != current.protocol.lower():
        items.append(SignalDiffItem("PROTOCOL_CHANGE", f"{baseline.protocol or 'none'} -> {current.protocol or 'none'}"))
    if baseline.frequency_hz != current.frequency_hz:
        delta = current.frequency_hz - baseline.frequency_hz
        items.append(SignalDiffItem("FREQUENCY_DRIFT", f"{baseline.frequency_hz} Hz -> {current.frequency_hz} Hz (delta {delta:+d} Hz)"))
    if baseline.uid_hex != current.uid_hex:
        items.append(SignalDiffItem("UID_CHANGE", f"{baseline.uid_hex or 'none'} -> {current.uid_hex or 'none'}"))
    if baseline.key_fingerprint != current.key_fingerprint:
        items.append(SignalDiffItem("KEY_CHANGE", f"key_fp {baseline.key_fingerprint or 'none'} -> {current.key_fingerprint or 'none'}"))
    if baseline.raw_sample_count != current.raw_sample_count:
        items.append(SignalDiffItem("TIMING_DRIFT", f"samples {baseline.raw_sample_count} -> {current.raw_sample_count}"))
    if baseline.security_class == CLASS_ROLLING_AUTH and current.security_class == CLASS_FIXED_CLONEABLE:
        items.append(SignalDiffItem("SECURITY_DOWNGRADE", f"{baseline.security_class} -> {current.security_class}"))
    new_weak = sorted(set(current.weak_keys) - set(baseline.weak_keys))
    if new_weak:
        items.append(SignalDiffItem("WEAK_KEY_ADDED", f"Added weak MIFARE key(s): {', '.join(new_weak)}"))

    return SignalDiffReport(
        identical=(baseline.signal_fingerprint == current.signal_fingerprint and not items),
        baseline_fingerprint=baseline.signal_fingerprint,
        current_fingerprint=current.signal_fingerprint,
        items=tuple(items),
    )


@dataclass(frozen=True)
class DuckyFinding:
    rule: str
    line: int
    weight: int
    detail: str


@dataclass(frozen=True)
class DuckyAuditReport:
    score: int              # 0..100
    level: str              # LOW | MEDIUM | HIGH | CRITICAL
    command_count: int
    findings: tuple[DuckyFinding, ...]

    def to_dict(self) -> dict:
        return asdict(self)


def audit_ducky_script(text: str) -> DuckyAuditReport:
    """Static BadUSB / DuckyScript risk auditor. NEVER executes any command."""
    if not isinstance(text, str):
        raise ValueError("DuckyScript input must be text")
    if len(text.encode("utf-8", errors="replace")) > MAX_AUDIT_BYTES:
        raise ValueError("DuckyScript exceeds 4 MiB audit limit")

    findings: list[DuckyFinding] = []
    seen_rules: set[str] = set()
    cmd_count = 0
    score = 0

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        first = line.split(None, 1)[0].upper()
        if first == "REM":
            continue
        cmd_count += 1
        for rule_id, detail, weight, pattern in _DUCKY_RULES:
            if pattern.search(line):
                if rule_id not in seen_rules:
                    seen_rules.add(rule_id)
                    score += weight
                findings.append(DuckyFinding(rule_id, lineno, weight, detail))
        if "BASE64_OBFUSCATION" not in seen_rules and _B64_BLOB_RE.search(line):
            seen_rules.add("BASE64_OBFUSCATION")
            score += 20
            findings.append(DuckyFinding("BASE64_OBFUSCATION", lineno, 20, "Long base64-like encoded blob"))

    clamped = min(100, score)
    level = (
        "CRITICAL" if clamped >= 75
        else "HIGH" if clamped >= 45
        else "MEDIUM" if clamped >= 20
        else "LOW"
    )
    return DuckyAuditReport(score=clamped, level=level, command_count=cmd_count, findings=tuple(findings))


def export_dolphy_audit_kcase(
    filename: str,
    raw_bytes: bytes,
    audit_dict: dict,
    out_path: str | Path,
    passphrase: str,
    *,
    case_id: str = "kaerudolphy-audit",
) -> Path:
    """Pack hardware capture + audit JSON into an encrypted `.kcase` bundle (kind=sdr_capture)."""
    import kaeru_casebook as cb

    if len(raw_bytes) > MAX_AUDIT_BYTES:
        raise ValueError("Capture exceeds 4 MiB audit limit")
    out = Path(out_path)
    if out.is_symlink():
        raise ValueError("Output path must not be a symlink")
    ext = re.sub(r"[^a-z0-9]", "", Path(filename or "capture.txt").suffix.lower())[:8] or "txt"
    audit_json = json.dumps(audit_dict, indent=2, sort_keys=True).encode("utf-8")
    blob = cb.pack_casebook_bytes(
        case_id,
        [
            {"kind": CASEBOOK_KIND, "path": "dolphy/audit.json", "data": audit_json},
            {"kind": CASEBOOK_KIND, "path": f"dolphy/capture.{ext}", "data": bytes(raw_bytes)},
        ],
        passphrase,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(blob)
        fh.flush()
        os.fsync(fh.fileno())
    return out
