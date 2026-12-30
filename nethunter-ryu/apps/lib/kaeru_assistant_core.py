# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Crybaby for Linux: engines, prompts, models and history. No GTK in here.

Ported from apps/KaeruAssistant. Neither engine gets tools: the assistant only reads what the
person sends and only answers with text.
"""
import codecs
import collections
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

INPUT_LIMIT = 7000        # UTF-8 bytes. A token is at least a byte, so this and a reply always fit CONTEXT
CONTEXT = 8192
ATTACH_LIMIT = 12_000     # characters
OUTPUT_LIMIT = 32_768     # characters
MIN_GGUF = 16 * 2**20
MODEL_NAME = "Qwen2.5 1.5B"
MODEL_FILE = "qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_URL = ("https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/"
             "91cad51170dc346986eccefdc2dd33a9da36ead9/" + MODEL_FILE)
MODEL_SIZE = 1_117_320_736
MODEL_SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"

Reply = collections.namedtuple("Reply", "text ok session note", defaults=(None, ""))


class AssistantError(Exception):
    """A failure whose text is meant for the person using the app."""


def data_dir():
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "kaeru-assistant"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def write_private(path, text):
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)


# ---------------------------------------------------------------- settings and history

PERSONAS = {
    "Concise": "You are Crybaby. Answer briefly and accurately.",
    "Code & Shell": "You are Crybaby, a concise POSIX shell, Linux, Python, and Kotlin coding helper. Prefer "
                    "minimal, correct commands and code blocks with brief explanations.",
    "Blue-Team": "You are Crybaby, a defensive security and privacy analyst. Help triage logs, crashes, "
                 "permissions, and hardening steps clearly and accurately.",
    "Editor": "You are Crybaby, a clear technical editor. Summarize, restructure, or tighten text while "
              "preserving facts and avoiding filler.",
}
SAMPLING = {"Precise": ("0", None), "Balanced": ("0.4", "0.9"), "Creative": ("0.75", "0.92")}
LENGTHS = {"Short": 192, "Medium": 384, "Long": 768}
# preset_id: (display label, default base URL, default model, requires API key)
CLOUD_PRESETS = {
    "openai": ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini", True),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", "openai/gpt-4o-mini", True),
    "gemini": ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash", True),
    "ollama": ("Ollama", "http://127.0.0.1:11434/v1", "llama3.2", False),
    "custom": ("Custom", "", "", False),
}
DEFAULTS = {
    "engine": "local",
    "persona": "Concise",
    "sampling": "Precise",
    "length": "Medium",
    "model": "",
    "cloud_preset": "openai",
    "cloud_url": CLOUD_PRESETS["openai"][1],
    "cloud_model": CLOUD_PRESETS["openai"][2],
    "keep": False,
    "cloud_ok": False,
}
CHOICES = {
    "engine": ("local", "cloud"),
    "persona": PERSONAS,
    "sampling": SAMPLING,
    "length": LENGTHS,
    "cloud_preset": CLOUD_PRESETS,
}


def load_settings():
    try:
        saved = json.loads((data_dir() / "settings.json").read_text())
    except (OSError, ValueError):
        saved = {}
    out = dict(DEFAULTS)
    if isinstance(saved, dict):
        if saved.get("engine") == "claude":
            saved = dict(saved, engine="cloud")
        for key, value in saved.items():
            if key in out and type(value) is type(out[key]) and value in CHOICES.get(key, (value,)):
                if key == "cloud_url":
                    value = value.strip()[:300]
                elif key == "cloud_model":
                    value = value.strip()[:120]
                out[key] = value
    return out


def save_settings(settings):
    write_private(data_dir() / "settings.json", json.dumps(settings))


def load_chats():
    """[{title, messages: [[who, text, ok]], session}], newest first."""
    try:
        rows = json.loads((data_dir() / "chats.json").read_text())
        return [{"title": str(row["title"]), "session": row.get("session") if isinstance(row.get("session"), str) else None,
                 "messages": [[str(who), str(text), bool(ok)] for who, text, ok in row["messages"]]} for row in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def save_chats(chats):
    rows = [dict(chat, messages=chat["messages"][-200:]) for chat in chats if chat["messages"]][:20]
    write_private(data_dir() / "chats.json", json.dumps(rows))


def forget_chats():
    (data_dir() / "chats.json").unlink(missing_ok=True)


def markdown(chat):
    out = [f"# {chat['title']}"]
    for who, text, _ in chat["messages"]:
        out.append(f"## {'You' if who == 'user' else 'Crybaby'}\n\n{text.strip()}")
    return "\n\n".join(out) + "\n"


# ---------------------------------------------------------------- prompts

PROMPTS = {
    "General": (
        ("Summarize the attachment", "Summarize the attached document in 5 concise bullet points."),
        ("Extract action items", "Extract concrete action items and open questions from this text: "),
        ("Explain simply", "Explain this concept plainly with one concrete example: "),
        ("Build a checklist", "Turn the following goal into a short step-by-step checklist: ")),
    "Code & Shell": (
        ("Explain and fix an error", "Explain the root cause of this error or stack trace and suggest the minimal fix:\n"),
        ("Shell, awk or sed", "Write a safe POSIX shell / awk / sed command to: "),
        ("Write a regex", "Write a clear regex and explain each part for matching: "),
        ("Review code", "Review this snippet for bugs, edge cases, and security issues:\n")),
    "Security & Logs": (
        ("Triage a phone report", "Analyze this device report and list likely causes and next diagnostic steps:\n"),
        ("Analyze log lines", "Summarize anomalies, errors, and timeline from these log lines:\n"),
        ("Hardening checklist", "Give a concise defensive hardening checklist for: "),
        ("Spot private details", "List any identifiers (emails, IPs, tokens, paths, names) that should be redacted "
                                 "before sharing this text:\n")),
    "Writing": (
        ("Clearer and shorter", "Rewrite this to be clearer and 30% shorter without losing facts:\n"),
        ("Compare two options", "Compare the pros, cons, and tradeoffs of: "),
        ("Incident note", "Draft a brief, factual incident note (Impact, Cause, Action Taken, Next Steps) from these notes:\n"),
        ("Handoff summary", "Summarize what is done, what is blocked, and exact next steps from these notes:\n")),
}

# ---------------------------------------------------------------- redaction

REDACT = (
    (r"\b(?:sk-ant-[\w-]{8,}|sk-[\w-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})", "<token>"),
    (r"(?i)\b(Bearer|Basic)\s+[\w.~+/=-]{8,}", r"\1 <token>"),
    (r"(?i)\b(password|passwd|psk|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|e?ssid)"
     r"(\s*[:=]\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;'\"}\]]+)", r"\1\2<redacted>"),
    (r"\b[\w.%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b", "<email>"),
    (r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b", "<mac>"),
    (r"\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b", "<ip>"),
    (r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){3,7}[0-9A-Fa-f]{1,4}\b", "<ip>"),
    (r"(?<![\w:])(?=[A-Fa-f:]*\d)(?:[0-9A-Fa-f]{1,4}:){1,6}:(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,5})?", "<ip>"),
    (r"(/home/)[^/\s'\"]+", r"\1<user>"),
    (r"(?<!\d)\d{14,20}(?!\d)", "<id>"),
)


def redact(text):
    for pattern, new in REDACT:
        text = re.sub(pattern, new, text)
    return text


# ---------------------------------------------------------------- device report

def _read(path):
    try:
        return Path(path).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def battery_temperature():
    """Degrees C, or None."""
    for supply in sorted(Path("/sys/class/power_supply").glob("*")):
        raw = _read(supply / "temp")
        if _read(supply / "type") == "Battery" and re.fullmatch(r"-?\d+", raw):
            return int(raw) / 10
    return None


def battery_level():
    """(percent or None, is it charging)"""
    for supply in sorted(Path("/sys/class/power_supply").glob("*")):
        raw = _read(supply / "capacity")
        if _read(supply / "type") == "Battery" and raw.isdigit():
            return int(raw), _read(supply / "status") in ("Charging", "Full")
    return None, False


def _output(*argv):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=10,
                              stdin=subprocess.DEVNULL)
        return done.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def device_report():
    """A short, redacted picture of the phone's health for the draft. Nothing is sent from here."""
    level, charging = battery_level()
    heat = battery_temperature()
    memory = dict(re.findall(r"^(\w+):\s+(\d+)", _read("/proc/meminfo"), re.M))
    disk = shutil.disk_usage("/")
    seconds = float((_read("/proc/uptime") or "0").split()[0])
    lines = [f"Kernel: {os.uname().release}", f"Up: {int(seconds // 3600)} h {int(seconds % 3600 // 60)} min",
             f"Load: {' '.join(_read('/proc/loadavg').split()[:3])}",
             f"Memory available: {int(memory.get('MemAvailable', 0)) // 1024} of {int(memory.get('MemTotal', 0)) // 1024} MiB",
             f"Storage free: {disk.free / 2**30:.1f} of {disk.total / 2**30:.1f} GiB"]
    if level is not None:
        lines.append(f"Battery: {level}%{', charging' if charging else ''}{f', {heat:.0f} C' if heat is not None else ''}")
    failed = _output("systemctl", "--failed", "--no-legend", "--plain")
    lines.append("Failed services: " + (", ".join(row.split()[0] for row in failed.splitlines() if row.split()) or "none"))
    errors = _output("journalctl", "-b", "-p", "err", "--no-pager", "-o", "cat", "-n", "200")
    counts = collections.Counter(line.strip()[:200] for line in errors.splitlines() if line.strip())
    if counts:
        lines.append("Most repeated errors since start:")
        lines += [f"{n} x {text}" for text, n in counts.most_common(15)]
    return redact("\n".join(lines))


# ---------------------------------------------------------------- attachments

def read_text(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(ATTACH_LIMIT * 4 + 1)
    if not data.strip():
        raise AssistantError("That file is empty")
    if b"\0" in data:
        raise AssistantError("Only text files and photos can be attached")
    text = data.decode("utf-8", "replace")
    if text.count("\ufffd") > max(4, len(text) // 20):
        raise AssistantError("Only text files and photos can be attached")
    return text[:ATTACH_LIMIT], len(text) > ATTACH_LIMIT or len(data) > ATTACH_LIMIT * 4


# ---------------------------------------------------------------- local model files

Gguf = collections.namedtuple("Gguf", "architecture name")


def inspect_gguf(path):
    """Architecture and name from a GGUF v2/v3 header, or None when it isn't a usable model."""
    try:
        with open(path, "rb") as handle:
            if os.fstat(handle.fileno()).st_size < MIN_GGUF or handle.read(4) != b"GGUF":
                return None
            version, _, pairs = struct.unpack("<IQQ", handle.read(20))
            if version not in (2, 3) or pairs > 4096:
                return None
            found = {}

            def text():
                size, = struct.unpack("<Q", handle.read(8))
                if size > 2**20:
                    raise ValueError
                return handle.read(size).decode("utf-8", "replace")
            fixed = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
            for _ in range(min(pairs, 64)):
                key = text()
                kind, = struct.unpack("<I", handle.read(4))
                if kind == 8:
                    found[key] = text()
                elif kind in fixed:
                    handle.seek(fixed[kind], 1)
                else:  # arrays come after the general.* keys
                    break
                if len(found.keys() & {"general.architecture", "general.name"}) == 2:
                    break
            arch = found.get("general.architecture")
            return Gguf(arch, found.get("general.name", "")[:80]) if arch else None
    except (OSError, ValueError, struct.error):
        return None


def models_dir():
    path = data_dir() / "models"
    path.mkdir(exist_ok=True, mode=0o700)
    return path


def installed_models():
    return sorted(p for p in models_dir().glob("*.gguf") if inspect_gguf(p))


def active_model(settings):
    models = installed_models()
    return next((p for p in models if p.name == settings["model"]), models[0] if models else None)


def download_model(progress, url=MODEL_URL, size=MODEL_SIZE, sha=MODEL_SHA):
    """Resumable. The model is only used after its size and SHA-256 match. progress may raise."""
    target = models_dir() / MODEL_FILE
    part = target.with_suffix(".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if shutil.disk_usage(part.parent).free < size - have + 2**28:
        raise AssistantError("Not enough free space for the model")
    digest = hashlib.sha256()
    if have:
        with open(part, "rb") as old:
            while block := old.read(2**20):
                digest.update(block)
                progress(have, size)
    if have < size:
        request = urllib.request.Request(url, headers={"User-Agent": "kaeru-assistant",
                                                       **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                if have and reply.status != 206:
                    have, digest = 0, hashlib.sha256()
                with open(part, "ab" if have else "wb") as out:
                    while block := reply.read(2**18):
                        have += len(block)
                        if have > size:
                            break
                        out.write(block)
                        digest.update(block)
                        progress(have, size)
        except (urllib.error.URLError, OSError) as exc:
            raise AssistantError("The download stopped. Try again to continue where it left off") from exc
    if have < size:
        raise AssistantError("The download stopped. Try again to continue where it left off")
    if have != size or digest.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise AssistantError("The download did not match its checksum, so it was deleted")
    os.replace(part, target)
    return target


def import_model(source, progress):
    source = Path(source)
    if not inspect_gguf(source):
        raise AssistantError("That isn't a GGUF model")
    size = source.stat().st_size
    if shutil.disk_usage(models_dir()).free < size + 2**28:
        raise AssistantError("Not enough free space for the model")
    name = re.sub(r"[^\w.-]+", "-", source.stem)[:80].strip(".-") or "model"
    target = models_dir() / f"{name}.gguf"
    if target.exists():
        raise AssistantError("A model with that name is already here")
    part = target.with_suffix(".import")
    try:
        with open(source, "rb") as reader, open(part, "wb") as out:
            done = 0
            while block := reader.read(2**20):
                out.write(block)
                done += len(block)
                progress(done, size)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return target


# ---------------------------------------------------------------- chat templates

TEMPLATES = {
    # start, turn(role, text), assistant lead, control markers to defuse in untrusted text
    "chatml": ("", "<|im_start|>{role}\n{text}<|im_end|>\n", "<|im_start|>assistant\n", ("<|",)),
    "llama3": ("<|begin_of_text|>", "<|start_header_id|>{role}<|end_header_id|>\n\n{text}<|eot_id|>",
               "<|start_header_id|>assistant<|end_header_id|>\n\n", ("<|",)),
    "gemma": ("", "<start_of_turn>{role}\n{text}<end_of_turn>\n", "<start_of_turn>model\n",
              ("<start_of_turn>", "<end_of_turn>")),
}
ENDINGS = ("[end of text]", "<|im_end|>", "<|eot_id|>", "<end_of_turn>")


def template_for(architecture):
    arch = (architecture or "").lower()
    return "gemma" if arch.startswith("gemma") else "llama3" if arch == "llama" else "chatml"


def build_prompt(template, system, previous, question, limit=INPUT_LIMIT):
    """The newest turns that fit. Raises when the question alone does not."""
    start, turn, lead, markers = TEMPLATES[template]

    def one(role, text):
        for marker in markers:
            text = text.replace(marker, marker[0] + " " + marker[1:])
        if template == "gemma":
            role = "model" if role == "assistant" else "user"
        return turn.format(role=role, text="{text}").replace("{text}", text)
    body = one("user", question) + lead
    if len(body.encode()) > limit:
        raise AssistantError("That's too long for the model on this phone. Shorten it or the attachment")
    for asked, answered in reversed(previous[-6:]):
        longer = one("user", asked) + one("assistant", answered) + body
        if len(longer.encode()) > limit:
            break
        body = longer
    return start + one("user" if template == "gemma" else "system", system) + body


def clean_output(text):
    text = text.strip()
    while any(text.endswith(end) for end in ENDINGS):
        for end in ENDINGS:
            text = text.removesuffix(end).rstrip()
    return text


# ---------------------------------------------------------------- engines

class Engine:
    """One running reply. stop() may be called from any thread, before or after the process starts."""

    def __init__(self):
        self.process = None
        self.stopped = False
        self.lock = threading.Lock()

    def stop(self):
        with self.lock:
            self.stopped = True
            self._kill()

    def _kill(self):
        if self.process and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _run(self, argv, stdin, on_text, timeout, env, cwd, guard=lambda: None):
        """Feed stdin and hand decoded stdout to on_text. Returns (exit code, stderr, reason it was ended)."""
        with self.lock:
            if self.stopped:
                return -1, "", "stopped"
            self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, env=env, cwd=cwd, start_new_session=True)
        process, errors, ended = self.process, collections.deque(maxlen=60), []

        def feed():
            try:
                process.stdin.write(stdin.encode("utf-8", "replace"))
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        def drain():
            for line in process.stderr:
                errors.append(line.decode("utf-8", "replace")[:500])

        def watch():
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                reason = "timeout" if time.monotonic() > deadline else guard()
                if reason:
                    ended.append(reason)
                    self._kill()
                    return
                time.sleep(0.5)
        helpers = [threading.Thread(target=t, daemon=True) for t in (feed, drain, watch)]
        for helper in helpers:
            helper.start()
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while data := process.stdout.read1(4096):
            on_text(decoder.decode(data))
        code = process.wait()
        helpers[1].join(2)
        return code, "".join(errors), "stopped" if self.stopped else ended[0] if ended else ""


def local_program():
    return shutil.which("llama-completion")


class LocalEngine(Engine):
    """llama.cpp on the CPU. The prompt goes over stdin, so it never appears in the process list."""
    HOT = 45

    def reply(self, settings, previous, question, on_text):
        program, model = local_program(), active_model(settings)
        if not program:
            return Reply("The on-phone engine isn't installed. Open Setup to add it.", False)
        if not model:
            return Reply("There is no model on this phone yet. Open Setup to download one.", False)
        heat = battery_temperature()
        if heat is not None and heat >= self.HOT:
            return Reply("The phone is hot. Let it cool down before using the on-phone model.", False)
        info = inspect_gguf(model)
        if info is None:
            return Reply("The selected model file could not be read. Open Setup to check it.", False)
        try:
            prompt = build_prompt(template_for(info.architecture), PERSONAS[settings["persona"]],
                                  previous, question)
        except AssistantError as exc:
            return Reply(str(exc), False)
        level, charging = battery_level()
        saving = level is not None and level < 20 and not charging
        threads = 2 if saving else min(4, os.cpu_count() or 2)
        temp, top_p = SAMPLING[settings["sampling"]]
        argv = [program, "-m", str(model), "-t", str(threads), "-c", str(CONTEXT), "-n",
                str(min(LENGTHS[settings["length"]], 192) if saving else LENGTHS[settings["length"]]),
                "--no-display-prompt", "--no-conversation", "--no-warmup", "--no-escape", "--offline", "--temp", temp]
        if top_p:
            argv += ["--top-p", top_p]
        argv += ["-f", "/dev/stdin"]
        out = []

        def collect(text):
            if sum(map(len, out)) < OUTPUT_LIMIT:
                out.append(text)
                on_text(text)

        def too_hot():
            now = battery_temperature()
            return "hot" if now is not None and now >= self.HOT + 3 else ""
        env = {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin", "HOME": str(data_dir())}
        began = time.monotonic()
        try:
            code, errors, ended = self._run(argv, prompt, collect, 300, env, "/", too_hot)
        except OSError:
            return Reply("The on-phone engine could not start.", False)
        text = clean_output("".join(out))
        if ended == "stopped" and text:
            return Reply(text, True, note="Stopped")
        if ended:
            return Reply({"stopped": "Stopped.", "hot": "Stopped so the phone can cool down.",
                          "timeout": "The model took too long. Try a shorter question."}[ended], False)
        if code or not text:
            hint = next((line.strip()[:160] for line in errors.splitlines()
                         if re.search("error|denied|cannot|failed", line, re.I)), "")
            return Reply("The on-phone model failed." + (f" ({hint})" if hint else ""), False)
        return Reply(text, True, note=f"On this phone · {time.monotonic() - began:.0f} s")


def api_key_path():
    return data_dir() / "cloud_key"


def load_api_key():
    try:
        return api_key_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def has_api_key():
    return bool(load_api_key())


def save_api_key(key):
    cleaned = (key or "").strip()
    if not cleaned:
        api_key_path().unlink(missing_ok=True)
    else:
        write_private(api_key_path(), cleaned)


def normalize_cloud_url(raw):
    url = (raw or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[:-len("/chat/completions")].rstrip("/")
    return url


def is_local_or_lan_host(host):
    if not host:
        return False
    h = host.strip().lower().strip("[]")
    if h == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def validate_cloud_url(raw):
    cleaned = normalize_cloud_url(raw)
    if not cleaned:
        return "Enter an API Base URL in Setup."
    if any(ch.isspace() or ord(ch) < 0x20 for ch in cleaned):
        return "The API Base URL contains invalid characters."
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        return "API Base URL must start with https:// (or http:// for localhost/LAN)."
    if not parsed.hostname:
        return "API Base URL is missing a host."
    if parsed.username is not None or parsed.password is not None:
        return "Do not put credentials in the API URL. Use the API key field."
    if scheme == "http" and not is_local_or_lan_host(parsed.hostname):
        return "Use https:// for remote servers (http:// is allowed only for localhost or LAN)."
    return ""


def cloud_preset_info(settings):
    return CLOUD_PRESETS.get(settings.get("cloud_preset", "openai"), CLOUD_PRESETS["openai"])


def cloud_preset_label(settings):
    return cloud_preset_info(settings)[0]


def effective_cloud_url(settings):
    _, default_url, _, _ = cloud_preset_info(settings)
    return normalize_cloud_url(settings.get("cloud_url") or default_url)


def effective_cloud_model(settings):
    _, _, default_model, _ = cloud_preset_info(settings)
    return (settings.get("cloud_model") or "").strip() or default_model


def cloud_host_label(settings):
    url = effective_cloud_url(settings)
    host = urllib.parse.urlparse(url).hostname if url else ""
    return host or cloud_preset_label(settings)


def parse_sse_line(raw_line):
    """Parse one OpenAI SSE or JSON line into (kind, payload)."""
    line = (raw_line or "").strip()
    if not line or line.startswith(":"):
        return "ignore", ""
    if line.startswith("data:"):
        payload = line[5:].strip()
    elif line.startswith("{"):
        payload = line
    else:
        return "ignore", ""
    if not payload:
        return "ignore", ""
    if payload == "[DONE]":
        return "done", ""
    try:
        obj = json.loads(payload)
    except ValueError:
        return "ignore", ""
    if not isinstance(obj, dict):
        return "ignore", ""
    err = obj.get("error")
    if isinstance(err, dict):
        msg = str(err.get("message") or "").strip()
        return "error", msg or "Provider returned an error."
    if isinstance(err, str) and err.strip():
        return "error", err.strip()
    choices = obj.get("choices")
    if not isinstance(choices, list) or not choices:
        return "ignore", ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    for field in ("delta", "message"):
        part = first.get(field)
        if isinstance(part, dict):
            if part.get("tool_calls") or part.get("function_call"):
                return "tool", ""
            text = part.get("content")
            if isinstance(text, str) and text:
                return "delta", text
            return "ignore", ""
    return "ignore", ""


def parse_models_list(body):
    try:
        obj = json.loads(body)
    except ValueError:
        return []
    data = obj.get("data") if isinstance(obj, dict) else None
    if not isinstance(data, list):
        return []
    seen = sorted({str(item["id"]).strip() for item in data
                   if isinstance(item, dict) and str(item.get("id") or "").strip()})
    return seen[:200]


def _extract_error_detail(body):
    raw = body or ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict) and err.get("message"):
                raw = str(err["message"])
            elif isinstance(err, str):
                raw = err
            elif obj.get("message"):
                raw = str(obj["message"])
    except ValueError:
        pass
    line = next((row.strip() for row in raw.splitlines() if row.strip()), "")
    return redact(line)[:160]


def explain_http_error(code, body, host):
    detail = _extract_error_detail(body)
    if code in (401, 403):
        return f"Authentication failed for {host}. Check your API key in Setup."
    if code == 404:
        return (f"Endpoint or model not found ({detail}). Check Base URL and Model in Setup."
                if detail else f"Endpoint or model not found on {host}. Check Base URL and Model in Setup.")
    if code == 429:
        return f"Rate limit or quota reached on {host}. Try again later or switch provider."
    if 500 <= code <= 599:
        return f"Server error ({code}) from {host}. Try again shortly."
    return f"Request failed ({code}): {detail}" if detail else f"Request failed ({code}) from {host}."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def test_cloud_connection(settings, api_key=None):
    """Test configured OpenAI-compatible endpoint via GET /models. Returns (ok, message, models)."""
    url = effective_cloud_url(settings)
    err = validate_cloud_url(url)
    if err:
        return False, err, []
    label, _, _, requires_key = cloud_preset_info(settings)
    key = load_api_key() if api_key is None else api_key.strip()
    if requires_key and not key:
        return False, f"Save an API key for {label} first.", []
    host = cloud_host_label(settings)
    headers = {"Accept": "application/json", "User-Agent": "kaeru-assistant"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(f"{url}/models", headers=headers, method="GET")
    try:
        with _OPENER.open(req, timeout=20) as resp:
            body = resp.read(262_144).decode("utf-8", "replace")
            models = parse_models_list(body)
            summary = f"Connected to {host} · {len(models)} models available" if models else f"Connected to {host}"
            return True, summary, models
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(16_384).decode("utf-8", "replace") if exc.fp else ""
            return False, explain_http_error(exc.code, body, host), []
        finally:
            exc.close()
    except urllib.error.URLError:
        return False, f"Could not reach {host}. Check the URL and network connection.", []
    except TimeoutError:
        return False, f"Connection to {host} timed out.", []
    except OSError as exc:
        return False, f"Could not connect to {host} ({type(exc).__name__}).", []


class OpenAiEngine(Engine):
    """Direct HTTPS OpenAI-compatible Chat Completions engine with streaming and no tool calls."""

    def __init__(self):
        super().__init__()
        self._sock = None

    def _kill(self):
        super()._kill()
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    @staticmethod
    def build_payload(settings, previous, question, image=None):
        messages = []
        system = PERSONAS.get(settings.get("persona", "Concise"), PERSONAS["Concise"])
        if system:
            messages.append({"role": "system", "content": system})
        for asked, answered in previous[-6:]:
            if asked and answered:
                messages.append({"role": "user", "content": asked})
                messages.append({"role": "assistant", "content": answered})
        if image:
            content = [
                {"type": "text", "text": question},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
            ]
        else:
            content = question
        messages.append({"role": "user", "content": content})
        return {
            "model": effective_cloud_model(settings),
            "stream": True,
            "messages": messages,
        }

    def reply(self, settings, previous, question, on_text, image=None, api_key=None):
        url = effective_cloud_url(settings)
        err = validate_cloud_url(url)
        if err:
            return Reply(err, False)
        model = effective_cloud_model(settings)
        if not model:
            return Reply("Set a model name in Cloud setup first.", False)
        label, _, _, requires_key = cloud_preset_info(settings)
        key = load_api_key() if api_key is None else api_key.strip()
        if requires_key and not key:
            return Reply(f"Save an API key for {label} in Setup first.", False)
        host = cloud_host_label(settings)
        payload = json.dumps(self.build_payload(settings, previous, question, image)).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "text/event-stream, application/json",
            "User-Agent": "kaeru-assistant",
        }
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(f"{url}/chat/completions", data=payload, headers=headers, method="POST")

        with self.lock:
            if self.stopped:
                return Reply("Stopped.", False)
        out = []
        total = 0
        stream_error = ""
        tool_seen = False
        try:
            resp = _OPENER.open(req, timeout=120)
            raw_sock = getattr(getattr(resp.fp, "raw", None), "_sock", None)
            with self.lock:
                self._sock = raw_sock
                if self.stopped:
                    if raw_sock is not None:
                        try:
                            raw_sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                    resp.close()
                    return Reply("Stopped.", False)
            try:
                while not self.stopped:
                    raw = resp.readline(262_144)
                    if not raw:
                        break
                    kind, data = parse_sse_line(raw.decode("utf-8", "replace"))
                    if kind == "delta":
                        room = OUTPUT_LIMIT - total
                        if room > 0:
                            chunk = data[:room]
                            out.append(chunk)
                            total += len(chunk)
                            on_text(chunk)
                    elif kind == "done":
                        break
                    elif kind == "tool":
                        tool_seen = True
                        break
                    elif kind == "error":
                        stream_error = data
                        break
            finally:
                with self.lock:
                    self._sock = None
                try:
                    resp.close()
                except Exception:
                    pass
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(16_384).decode("utf-8", "replace") if exc.fp else ""
                return Reply(explain_http_error(exc.code, body, host), False)
            finally:
                exc.close()
        except TimeoutError:
            return Reply(f"The request to {host} timed out. Try again.", False)
        except (urllib.error.URLError, OSError):
            if self.stopped:
                text = "".join(out).strip()
                return Reply(text or "Stopped.", bool(text), note="Stopped" if text else "")
            return Reply(f"Could not reach {host}. Check the URL and internet connection.", False)

        text = "".join(out).strip()
        if self.stopped:
            return Reply(text or "Stopped.", bool(text), note="Stopped" if text else "")
        if tool_seen:
            return Reply("The reply was dropped because the provider returned a tool call.", False)
        if stream_error:
            return Reply(f"Provider error: {redact(stream_error)[:160]}", False)
        if text:
            return Reply(text, True, note=f"{label} · {model}")
        return Reply(f"No reply received from {host}. Check the model name and try again.", False)


# ---------------------------------------------------------------- reply formatting

def blocks(text):
    """[(kind, language, body)] with kind "text" or "code"."""
    out, body, language, code = [], [], "", False

    def flush():
        joined = "\n".join(body).strip("\n")
        if joined.strip():
            out.append(("code" if code else "text", language if code else "", joined))
        body.clear()
    for line in text.split("\n"):
        fence = re.match(r"\s*```([\w+#.-]*)\s*$", line)
        if fence:
            flush()
            code, language = not code, fence[1]
        else:
            body.append(line)
    flush()
    return out


def to_markup(text):
    """Headings, bullets, bold and inline code as Pango markup. Everything else is escaped."""
    def escape(raw):
        return raw.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def inline(line):
        out = []
        for i, part in enumerate(re.split(r"`([^`\n]+)`", line)):
            if i % 2:
                out.append(f"<tt>{escape(part)}</tt>")
            else:
                out.append(re.sub(r"\*\*(\S(?:.*?\S)?)\*\*", r"<b>\1</b>", escape(part)))
        return "".join(out)
    lines = []
    for line in text.replace("\0", "").split("\n"):
        heading = re.match(r"#{1,6}\s+(.*)", line)
        if heading:
            lines.append(f"<b>{inline(heading[1].replace('**', ''))}</b>")
        else:
            lines.append(inline(re.sub(r"^(\s*)[-*]\s+", r"\1• ", line)))
    return "\n".join(lines)


# ---------------------------------------------------------------- sandboxed offline local tools

LOCAL_TOOLS = {
    "ryu_health": "Redacted system health summary (CPU/load, memory, disk, battery, failed units).",
    "recon_diff": "Compare a saved Wi-Fi/BLE baseline JSON against current scan records.",
    "net_explain": "Summarize socket table counts and notable TOR/TRACKER/WAN endpoints.",
    "voice_to_notes": "Format a voice transcript into a KaeruNotes Markdown preview (read-only).",
    "ir_runbook": "Offline incident-response playbook (evil_twin, ble_tracker, duress_recovery, usb_rogue, killswitch_trip).",
}

IR_RUNBOOKS = {
    "evil_twin": (
        "Evil Twin / Rogue AP Response",
        [
            "Disconnect Wi-Fi immediately and disable auto-join for the affected SSID.",
            "Switch to cellular/Tor-strict profile or airplane mode until clear.",
            "Do not enter credentials, MFA codes, or captive-portal prompts.",
        ],
        [
            "Export the KaeruRecon anomaly report as an encrypted .kcase bundle.",
            "Record BSSID, channel, security mode downgrade, and UTC timestamp.",
        ],
        [
            "Rotate any passwords or session tokens used on the network during the window.",
            "Verify the legitimate AP BSSID and WPA3/WPA2 settings before reconnecting.",
        ],
    ),
    "ble_tracker": (
        "Persistent BLE Tracker Response",
        [
            "Note the tracker fingerprint/name and window count without approaching unfamiliar vehicles/locations.",
            "Move to a public, well-lit location before stopping if you suspect physical tracking.",
            "Disable unnecessary Bluetooth advertising / switch to stealth posture.",
        ],
        [
            "Export KaeruRecon windowed sightings into an encrypted .kcase bundle.",
            "Keep screenshots/receipts offline without posting live location details.",
        ],
        [
            "Check personal bags, vehicle, and outer pockets for unauthorized tags.",
            "If an unknown tag is found, follow local safety guidance before resetting or discarding it.",
        ],
    ),
    "duress_recovery": (
        "Duress / Decoy Session Recovery",
        [
            "Confirm you are in a physically safe environment before touching primary credentials.",
            "Do not re-enter the primary passphrase while observed or on an untrusted device.",
            "Verify whether covert panic wiped caches, clipboard, or active tokens.",
        ],
        [
            "Check vault integrity and last known verified backup snapshot hash.",
            "Inspect KaeruNotes/KaeruPass only after restoring a clean trusted session.",
        ],
        [
            "Rotate compromised primary passphrases, recovery codes, and hardware keys.",
            "Re-enroll YubiKey/Shamir recovery shares and build a fresh decoy vault if exposed.",
        ],
    ),
    "usb_rogue": (
        "Rogue USB / BadUSB Response",
        [
            "Unplug the untrusted USB device immediately and lock the screen.",
            "Disable USB debugging (ADB) and restrict USB gadget/data modes in RyuHeart.",
            "Switch to charge-only or USB lock mode while moving away.",
        ],
        [
            "Capture device/kernel logs (dmesg/lsusb/kaeru-doctor) locally without connecting to untrusted networks.",
            "Record timestamp and physical source of the cable or dongle.",
        ],
        [
            "Audit recently created users, SSH keys, autorun scripts, and clipboard contents.",
            "Reboot into a verified boot state and run kaeru-doctor integrity audit.",
        ],
    ),
    "killswitch_trip": (
        "Network Killswitch Trip Response",
        [
            "Leave the killswitch engaged — do not disable firewall drop rules blindly.",
            "Verify why egress was dropped (VPN tunnel down, Tor circuit stall, or DNS leak attempt).",
            "Pause sensitive transfers until tunnel/Tor health is re-established.",
        ],
        [
            "Inspect KaeruNet flows and PCAP leak report for plaintext DNS/HTTP attempts.",
            "Export incident timeline/evidence to encrypted .kcase if unexpected egress occurred.",
        ],
        [
            "Validate WireGuard config (AllowedIPs, DNS, PostUp/PostDown) or restart Tor cleanly.",
            "Confirm zero non-tunnel leaks before resuming normal operations.",
        ],
    ),
}


def run_local_tool(name, args=None):
    """Execute a sandboxed, read-only offline local tool. Never runs a shell or writes files."""
    if name not in LOCAL_TOOLS:
        raise AssistantError(f"Unknown offline tool: {name}")
    params = args if isinstance(args, dict) else {}

    if name == "ryu_health":
        report = device_report()
        return {"tool": name, "read_only": True, "summary": report}

    if name == "recon_diff":
        import kaeru_recon_core as recon

        baseline = params.get("baseline")
        if not isinstance(baseline, dict):
            raise AssistantError("recon_diff requires a baseline dictionary")
        raw_aps = params.get("aps") or []
        raw_ble = params.get("ble") or []
        if not isinstance(raw_aps, list) or not isinstance(raw_ble, list):
            raise AssistantError("recon_diff aps and ble must be lists")
        aps = [
            recon.WifiAp(
                bssid=str(a.get("bssid") or ""),
                ssid=str(a.get("ssid") or ""),
                channel=int(a.get("channel") or 0),
                freq_mhz=int(a.get("freq_mhz") or 0),
                rssi_dbm=int(a.get("rssi_dbm") if a.get("rssi_dbm") is not None else -100),
                security=str(a.get("security") or "OPEN"),
                hidden=bool(a.get("hidden", False)),
            )
            for a in raw_aps
            if isinstance(a, dict)
        ]
        ble = [
            recon.BleDevice(
                mac=str(b.get("mac") or b.get("address") or ""),
                name=str(b.get("name") or ""),
                rssi_dbm=int(b["rssi_dbm"]) if b.get("rssi_dbm") is not None else None,
            )
            for b in raw_ble
            if isinstance(b, dict)
        ]
        try:
            diff = recon.diff_baseline(baseline, aps, ble)
        except ValueError as exc:
            raise AssistantError(str(exc)) from exc
        summary = (
            f"Rogue APs: {len(diff.rogue_aps)}, Downgrades: {len(diff.downgrades)}, "
            f"New hidden: {len(diff.hidden_new)}, Missing APs: {len(diff.missing_aps)}, "
            f"New BLE: {len(diff.new_ble)}"
        )
        return {
            "tool": name,
            "read_only": True,
            "summary": summary,
            "diff": {
                "rogue_aps": diff.rogue_aps,
                "downgrades": diff.downgrades,
                "hidden_new": diff.hidden_new,
                "missing_aps": diff.missing_aps,
                "known_ble": diff.known_ble,
                "new_ble": diff.new_ble,
            },
        }

    if name == "net_explain":
        import kaeru_net_core as net

        raw_flows = params.get("flows")
        if raw_flows is None:
            flows = net.read_live_proc_flows()
        elif isinstance(raw_flows, list):
            flows = [
                net.NetFlow(
                    proto=str(f.get("proto") or "tcp"),
                    local_ip=str(f.get("local_ip") or "0.0.0.0"),
                    local_port=int(f.get("local_port") or 0),
                    remote_ip=str(f.get("remote_ip") or "0.0.0.0"),
                    remote_port=int(f.get("remote_port") or 0),
                    state=str(f.get("state") or "ESTABLISHED"),
                    uid=int(f.get("uid") or 0),
                    inode=int(f.get("inode") or 0),
                    process=str(f.get("process") or ""),
                    classification=str(f.get("classification") or net.classify_endpoint(
                        str(f.get("remote_ip") or "0.0.0.0"),
                        int(f.get("remote_port") or 0),
                        str(f.get("process") or ""),
                        int(f.get("local_port") or 0),
                    )[0]),
                )
                for f in raw_flows
                if isinstance(f, dict)
            ]
        else:
            raise AssistantError("net_explain flows must be a list")
        counts = net.summarize_counts(flows)
        notable = [
            f"{f.classification} {net.format_endpoint(f.remote_ip, f.remote_port)} ({f.process or f.proto})"
            for f in flows
            if f.classification in (net.CLASS_TOR, net.CLASS_TRACKER, net.CLASS_WAN)
        ][:10]
        lines = [
            f"Total sockets: {len(flows)} · LOCAL={counts['LOCAL']} LAN={counts['LAN']} "
            f"TOR={counts['TOR']} TRACKER={counts['TRACKER']} WAN={counts['WAN']}"
        ]
        if notable:
            lines.append("Notable:")
            lines.extend(f"- {row}" for row in notable)
        return {"tool": name, "read_only": True, "counts": counts, "summary": "\n".join(lines)}

    if name == "ir_runbook":
        key = str(params.get("incident") or params.get("topic") or "").strip().lower()
        if key not in IR_RUNBOOKS:
            valid = ", ".join(sorted(IR_RUNBOOKS))
            raise AssistantError(f"Unknown incident runbook '{key}'. Valid runbooks: {valid}")
        title, contain, preserve, recover = IR_RUNBOOKS[key]
        lines = [f"## {title}", "", "### Contain"]
        lines.extend(f"- {step}" for step in contain)
        lines.extend(["", "### Preserve"])
        lines.extend(f"- {step}" for step in preserve)
        lines.extend(["", "### Recover"])
        lines.extend(f"- {step}" for step in recover)
        return {
            "tool": name,
            "read_only": True,
            "incident": key,
            "title": title,
            "summary": "\n".join(lines),
        }

    # voice_to_notes (read-only preview; caller decides whether to save)
    import kaeru_notes_core as notes

    transcript = str(params.get("transcript") or "").strip()
    if not transcript:
        raise AssistantError("voice_to_notes requires a non-empty transcript")
    title = str(params.get("title") or "Voice Memo").strip()[:120] or "Voice Memo"
    source = str(params.get("source") or "KaeruVoice").strip()[:40] or "KaeruVoice"
    burn_seconds = max(0, int(params.get("burn_seconds") or 0))
    entry = notes.build_transcript_note(title, redact(transcript), source=source, burn_seconds=burn_seconds)
    return {
        "tool": name,
        "read_only": True,
        "note": entry.to_dict(),
        "summary": entry.body,
    }
