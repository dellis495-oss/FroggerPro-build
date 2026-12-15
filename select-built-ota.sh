#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Print the branded OTA matching the local FroggerPro build properties.
set -euo pipefail

python3 -I - "$1" <<'PY'
import re
import sys
import zipfile
from pathlib import Path


def properties(text):
    return dict(line.split("=", 1) for line in text.splitlines()
                if "=" in line and not line.startswith("#"))


try:
    out = Path(sys.argv[1])
    system = properties((out / "system/build.prop").read_text())
    product = properties((out / "product/etc/build.prop").read_text())
    version = system["ro.kaeru.version"]
    date = product["ro.lineage.version"].split("-")[1]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", version) or not re.fullmatch(r"[0-9]{8}", date):
        raise ValueError("invalid local release version or date")

    ota = out / f"RyuKaeruOS-{version}-{date}-FroggerPro.zip"
    with zipfile.ZipFile(ota) as archive:
        metadata = properties(archive.read("META-INF/com/android/metadata").decode())
    if (metadata.get("ota-type") != "AB"
            or metadata.get("post-build") != system["ro.build.fingerprint"]
            or metadata.get("post-timestamp") != system["ro.build.date.utc"]):
        raise ValueError(f"{ota.name} does not match the local system build")
except (OSError, ValueError, KeyError, IndexError, zipfile.BadZipFile) as error:
    sys.exit(f"Cannot select the local OTA: {error}. Run m bacon or supply an explicit ZIP.")

print(ota)
PY
