#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Refuse a public root filesystem that holds a login, a device key, this phone's data or vendor files.

  check-public.py ROOT.tar [--proprietary DIR]... [WORD...]

DIR: nothing in the image may be a copy of a file in it. WORD: a private string that must not appear.
"""
import argparse
import hashlib
import re
import tarfile
from pathlib import Path

FORBIDDEN = [re.compile(p) for p in (
    r"etc/ssh/ssh_host_.*",
    r"etc/ssl/private/.+",
    r"var/lib/droid-juicer/sensors/mnt/.*persist/.+",
    r"etc/NetworkManager/system-connections/.+",
    r"var/lib/NetworkManager/.*(secret_key|\.lease)",
    r"var/lib/bluetooth/.+",
    r"(root|home/[^/]+)/\.ssh/.+",
    r"(root|home/[^/]+)/\.(bash|zsh|python)_history",
    r"var/lib/systemd/random-seed",
    r"etc/sudoers\.d/.*(nopasswd|bringup).*",
    r"tmp/.+",
    r"etc/acdbdata/.+",
    r"usr/share/ryukaeru/cameras\.json.*",
    r"var/lib/ryu-camera/.+",
    r"var/lib/droid-juicer/sensors/vendor/.+",
    r"usr/lib/firmware/(qca/ms|gen[78]|gmu_gen|vpu|goodix|CAMERA_ICP|evass|st54l|haptic|aw882|focaltech|FT3683).*",
)]
# Open source files that the vendor tree or our own firmware folder also contains.
OPEN = ("regulatory.db", "regulatory.db.p7s", "WCNSS_qcom_cfg.ini")
# English wordlists can legitimately contain names/words from private-words.local;
# they still undergo FORBIDDEN path and vendor SHA-256 checks.
WORD_SCAN_SKIP = {"usr/share/kaeru-keyboard/words.tsv"}
# The published contact address in our licence headers. A build user named "reaper" would match it.
PUBLIC_ADDRESS = re.compile(rb"(?<![\w.+-])reaper@reapingonline\.org(?![\w-]|\.\w)")

# Ways to become root without a password. systemctl, nft -f or a shell in such a rule gives any app the phone.
ROOT_TOOLS = re.compile(
    r"""["'/](?:(?:systemctl|sh|bash|env|python3?|macchanger|podman|ryu-box|cryptsetup|mount)(?=["'/\s])|nft(?=["'/]| (?!list ruleset["'])))"""
)


def free_root(name, text):
    """Why a sudo or polkit file hands out root, or None."""
    code = "\n".join(re.sub(r"^\s*(#|//).*", "", line) for line in text.splitlines())
    if name == "etc/sudoers" or name.startswith("etc/sudoers.d/"):
        return "sudo without a password" if "NOPASSWD" in code or "!authenticate" in code else None
    if re.fullmatch(r"(etc|usr/share)/polkit-1/rules\.d/[^/]+\.rules", name) and "policykit.exec" in code \
            and "Result.YES" in code:
        if 'lookup("command_line")' not in code or ROOT_TOOLS.search(code):
            return "any app can run a tool as root without a password"
    return None


def digests(folders):
    """sha256 of every vendor file that is large enough to be recognisable."""
    return {hashlib.sha256(p.read_bytes()).hexdigest(): p.name for folder in folders
            for p in Path(folder).rglob("*")
            if p.is_file() and not p.is_symlink() and p.stat().st_size >= 256 and p.name not in OPEN}


def problems(tar, words=(), vendor=None):
    found, slot, users = [], False, {}
    # "name@" must be the whole name: "greenreaper@" is not the build user "reaper".
    needles = {w: re.compile((rb"(?<![\w.+-])" if w.endswith("@") else b"") + re.escape(w.encode()))
               for w in words if w}
    for member in tar:
        name = member.name.removeprefix("./").rstrip("/")
        if any(p.fullmatch(name) for p in FORBIDDEN) and not member.isdir():
            found.append(f"private file: {name}")
        if not member.isfile():
            continue
        data = tar.extractfile(member).read()
        match = (vendor or {}).get(hashlib.sha256(data).hexdigest())
        if match:
            found.append(f"vendor file {match}: {name}")
        if name in ("etc/shadow", "etc/shadow-"):
            for line in data.decode().splitlines():
                user, password = line.split(":")[:2]
                users[name, user] = password
                if password.strip("!*") or not password:
                    found.append(f"{name}: {user} has a login or an empty password")
        reason = free_root(name, data.decode(errors="replace")) if "sudoers" in name or "polkit-1" in name else None
        if reason:
            found.append(f"{reason}: {name}")
        if name == "etc/machine-id" and data.strip():
            found.append("machine-id is set")
        if name == "var/lib/dbus/machine-id":
            found.append("dbus machine-id is set")
        if name == "etc/ryu-login-slot":
            slot = len(data) == 512 and data.startswith(b"RYU-LOGIN-") and member.mode & 0o777 == 0o600
        if name not in WORD_SCAN_SKIP:
            text = PUBLIC_ADDRESS.sub(b"", data)
            found += [f"private text in {name}: {w}" for w, p in needles.items() if p.search(text)]
    if not slot:
        found.append("no usable login slot")
    if not users:
        found.append("no shadow file")
    return found


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("root")
    args.add_argument("words", nargs="*")
    args.add_argument("--proprietary", action="append", default=[])
    args = args.parse_args()
    vendor = digests(args.proprietary)
    if args.proprietary and len(vendor) < 100:
        raise SystemExit("STOPPED: the vendor file folders are missing, so nothing can be compared")
    print(f"Comparing with {len(vendor)} vendor files")
    with tarfile.open(args.root, "r|") as archive:
        bad = problems(archive, args.words, vendor)
    if bad:
        raise SystemExit("STOPPED: not safe to publish:\n  " + "\n  ".join(bad[:40]))
    print("Public check passed: no login, device keys, phone data or vendor files in the root filesystem.")
