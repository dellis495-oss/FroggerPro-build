# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Kaeru Assistant for Linux: engines, prompts, models and history. No GTK in here.

Ported from apps/KaeruAssistant. Neither engine gets tools: the assistant only reads what the
person sends and only answers with text.
"""
import codecs
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import threading
import time
import urllib.error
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
    tmp = path.with_name(path.name + ".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------- settings and history

PERSONAS = {
    "Concise": "You are Kaeru Assistant. Answer briefly and accurately.",
    "Code & Shell": "You are Kaeru Assistant, a concise POSIX shell, Linux, Python, and Kotlin coding helper. Prefer "
                    "minimal, correct commands and code blocks with brief explanations.",
    "Blue-Team": "You are Kaeru Assistant, a defensive security and privacy analyst. Help triage logs, crashes, "
                 "permissions, and hardening steps clearly and accurately.",
    "Editor": "You are Kaeru Assistant, a clear technical editor. Summarize, restructure, or tighten text while "
              "preserving facts and avoiding filler.",
}
SAMPLING = {"Precise": ("0", None), "Balanced": ("0.4", "0.9"), "Creative": ("0.75", "0.92")}
LENGTHS = {"Short": 192, "Medium": 384, "Long": 768}
CLAUDE_MODELS = ("default", "haiku", "sonnet", "opus")
DEFAULTS = {"engine": "local", "persona": "Concise", "sampling": "Precise", "length": "Medium", "model": "",
            "claude_model": "default", "keep": False, "cloud_ok": False}
CHOICES = {"engine": ("local", "claude"), "persona": PERSONAS, "sampling": SAMPLING, "length": LENGTHS,
           "claude_model": CLAUDE_MODELS}


def load_settings():
    try:
        saved = json.loads((data_dir() / "settings.json").read_text())
    except (OSError, ValueError):
        saved = {}
    out = dict(DEFAULTS)
    for key, value in (saved.items() if isinstance(saved, dict) else ()):
        if key in out and type(value) is type(out[key]) and value in CHOICES.get(key, (value,)):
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
        out.append(f"## {'You' if who == 'user' else 'Kaeru Assistant'}\n\n{text.strip()}")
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
        try:
            prompt = build_prompt(template_for(inspect_gguf(model).architecture), PERSONAS[settings["persona"]],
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


def claude_program():
    own = Path.home() / ".local/bin/claude"
    return str(own) if os.access(own, os.X_OK) else shutil.which("claude")


def claude_home():
    """Kept apart from any Claude Code the person uses in the terminal, with its own sign-in."""
    path = data_dir() / "claude"
    (path / "work").mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def claude_env():
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TERM", "USER", "LOGNAME", "SHELL",
            "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "HTTPS_PROXY", "https_proxy",
            "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS")}
    return dict(keep, CLAUDE_CONFIG_DIR=str(claude_home()), DISABLE_AUTOUPDATER="1")


def claude_signed_in():
    program = claude_program()
    if not program:
        return False
    try:
        return subprocess.run([program, "auth", "status"], env=claude_env(), cwd=claude_home() / "work", timeout=30,
                              stdin=subprocess.DEVNULL, capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class StreamParser:
    """Claude Code stream-json lines. Any tool event means the no-tools rule was broken."""

    def __init__(self, on_text):
        self.on_text, self.buffer = on_text, ""
        self.text, self.result, self.session, self.tool = [], None, None, False

    def feed(self, data):
        self.buffer += data
        *lines, self.buffer = self.buffer.split("\n")
        for line in lines:
            self.line(line)

    def line(self, line):
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            self.session = event.get("session_id")
        elif kind == "stream_event":
            inner = event.get("event") or {}
            delta = inner.get("delta") or {}
            if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                self.on_text(str(delta.get("text", "")))
        elif kind in ("assistant", "user"):
            content = (event.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else ():
                if isinstance(block, dict):
                    if block.get("type") == "text" and kind == "assistant":
                        self.text.append(str(block.get("text", "")))
                    self.tool |= block.get("type") in ("tool_use", "tool_result")
        elif kind == "result":
            self.result = event
            self.session = event.get("session_id") or self.session


class ClaudeEngine(Engine):
    """Claude Code in print mode with every tool, MCP server and customization switched off."""

    def reply(self, settings, session, question, on_text, image=None):
        program = claude_program()
        if not program:
            return Reply("Claude isn't installed yet. Open Setup to add it.", False)
        argv = [program, "-p", "--output-format", "stream-json", "--include-partial-messages", "--verbose", "--safe-mode",
                "--disable-slash-commands", "--tools", "", "--disallowedTools", "*", "--strict-mcp-config",
                "--mcp-config", '{"mcpServers":{}}', "--append-system-prompt", PERSONAS[settings["persona"]]]
        if settings["claude_model"] != "default":
            argv += ["--model", settings["claude_model"]]
        if session:
            argv += ["--resume", session]
        stdin = question
        if image:
            argv += ["--input-format", "stream-json"]
            stdin = json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image}},
                {"type": "text", "text": question}]}}) + "\n"
        parser = StreamParser(on_text)
        try:
            code, errors, ended = self._run(argv, stdin, parser.feed, 300, claude_env(), claude_home() / "work")
        except OSError:
            return Reply("Claude could not start.", False)
        parser.feed("\n")
        if parser.tool:
            return Reply("The reply was dropped because it tried to use a tool.", False)
        result = parser.result or {}
        text = str(result.get("result") or "".join(parser.text)).strip()
        if ended == "stopped":
            return Reply(text or "Stopped.", bool(text), parser.session, "Stopped" if text else "")
        if ended:
            return Reply("Claude took too long to answer. Check the connection and try again.", False, session)
        if not code and result.get("subtype") == "success" and not result.get("is_error") and text:
            return Reply(text, True, parser.session, "Claude")
        return Reply(self.explain(text + "\n" + errors), False, session)

    @staticmethod
    def explain(detail):
        low = detail.lower()
        if any(word in low for word in ("not logged in", "/login", "authentication", "invalid api key", "oauth")):
            return "Sign in to Claude in Setup, then try again."
        if any(word in low for word in ("limit reached", "rate limit", "usage limit", "hit your limit")):
            return "Claude's usage limit is reached. Try again later, or use the on-phone model."
        if "no conversation found" in low:
            return "This chat can't be continued. Start a new one."
        if "unknown option" in low:
            return "This version of Claude Code is too old. Update it in Setup."
        if any(word in low for word in ("enotfound", "econn", "network", "fetch failed", "connection", "eai_again")):
            return "Claude can't be reached. Check the internet connection."
        line = next((row.strip() for row in detail.splitlines() if row.strip()), "")
        return "Claude did not answer." + (f" ({redact(line)[:160]})" if line else "")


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
