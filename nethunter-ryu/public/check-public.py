#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Refuse a public root filesystem that holds a login, a device key or this phone's data.

  check-public.py ROOT.tar [WORD...]    WORDs are extra private strings that must not appear
"""
import re
import sys
import tarfile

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
)]


def problems(tar, words=()):
    found, slot, users = [], False, {}
    needles = [w.encode() for w in words if w]
    for member in tar:
        name = member.name.removeprefix("./").rstrip("/")
        if any(p.fullmatch(name) for p in FORBIDDEN) and not member.isdir():
            found.append(f"private file: {name}")
        if not member.isfile():
            continue
        data = tar.extractfile(member).read()
        if name in ("etc/shadow", "etc/shadow-"):
            for line in data.decode().splitlines():
                user, password = line.split(":")[:2]
                users[name, user] = password
                if password.strip("!*") or not password:
                    found.append(f"{name}: {user} has a login or an empty password")
        if name == "etc/machine-id" and data.strip():
            found.append("machine-id is set")
        if name == "var/lib/dbus/machine-id":
            found.append("dbus machine-id is set")
        if name == "etc/ryu-login-slot":
            slot = len(data) == 512 and data.startswith(b"RYU-LOGIN-") and member.mode & 0o777 == 0o600
        found += [f"private text in {name}: {w.decode()}" for w in needles if w in data]
    if not slot:
        found.append("no usable login slot")
    if not users:
        found.append("no shadow file")
    return found


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    with tarfile.open(sys.argv[1], "r|") as archive:
        bad = problems(archive, sys.argv[2:])
    if bad:
        raise SystemExit("STOPPED: not safe to publish:\n  " + "\n  ".join(bad[:40]))
    print("Public check passed: no login, device keys or phone data in the root filesystem.")
