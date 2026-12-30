# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for Kaeru Dolphy: serial discovery, Flipper CLI framing, and .sub/.ir/.nfc/Ducky parsers."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import select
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
