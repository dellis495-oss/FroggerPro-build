#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Verify a staged FroggerPro release, optionally publish to R2 and Cloudflare Pages.

Run after release.sh and build-standalone-apps.sh, before replacing out/target_files.
Default is offline verification. --stage also updates local website files.
--publish uploads only versioned artifacts, checks public delivery, then switches
feeds and deploys Pages. --external-pages leaves the Pages deployment to a connector.
Never compiles, flashes, deletes previous releases or uploads private keys.
"""
import argparse
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SITE = HERE / "site"
BIN = ROOT / "out/host/linux-x86/bin"
TARGET = ROOT / "out/target/product/FroggerPro/obj/PACKAGING/target_files_intermediates/ryukaeruos_FroggerPro-target_files"
PUBLIC = "https://ota.reapingonline.org/ryukaeruos"
WEB = "https://reapingonline.org"
ACCOUNT = "2fc505ec562f5ee29f24a9b720476391"
APPS = {
    "RyuHeart", "KaeruFiles", "KaeruKeyboard", "KaeruDolphy", "KaeruOSINT",
    "KaeruPrivacyAudit", "KaeruRecon", "KaeruCamera", "KaeruQR", "KaeruLauncher",
    "KaeruPass", "KaeruNotes", "KaeruNet", "KaeruDrop", "KaeruVoice", "KaeruSDR",
    "KaeruAssistant", "KaeruBrowser", "KaeruCalculator", "KaeruGallery", "KaeruVeil", "KaeruMessages",
    "KaeruContacts", "KaeruPhone", "KaeruClock", "KaeruOnion", "KaeruEcho",
}
ROM_APPS = (APPS - {"KaeruRecon"}) | {"KaeruGlyph"}
sys.path.insert(0, str(ROOT / "system/update_engine/scripts"))
import update_payload


def require(condition, message):
    if not condition:
        raise SystemExit("STOP " + str(message))


def run(*args):
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_pairs(data):
    return dict(line.split("=", 1) for line in data.decode().splitlines() if "=" in line)


def verify_rom(folder, tmp):
    feed = folder / "FroggerPro.json"
    entry, = json.loads(feed.read_bytes())
    item, = entry["files"]
    name = item["filename"]
    match = re.fullmatch(r"RyuKaeruOS-([0-9.]+)-(\d{8})-FroggerPro\.zip", name)
    require(match and match[1] == entry["version"] and entry["type"] == "RELEASE", name)
    ota = folder / name
    kit = folder / (ota.stem + "-fastboot-images.zip")
    require(item["url"] == f"{PUBLIC}/FroggerPro/{name}", "OTA URL mismatch")
    require(item["size"] == ota.stat().st_size and sha(ota) == item["sha256"], "OTA hash or size")
    require((folder / "ryukaeruos-releasekey.x509.pem").read_bytes() ==
            (SITE / "keys/ryukaeruos-releasekey.x509.pem").read_bytes(), "release certificate")
    for file in (ota, kit):
        require(Path(str(file)+".sha256").read_text().split()[0] == sha(file), file)
    with zipfile.ZipFile(ota) as z:
        meta = read_pairs(z.read("META-INF/com/android/metadata"))
        build = meta["post-build-incremental"]
        require(re.fullmatch(r"kaeru\.\d{12,14}", build) and
                meta["post-build"].endswith("/" + build + ":user/release-keys"), "unofficial fingerprint")
        require(int(meta["post-timestamp"]) == entry["datetime"] and
                meta["ota-property-files"].strip() == item["ota_property_files"].strip() and
                meta["post-security-patch-level"] == item["os_patch_level"] and
                int(meta["post-sdk-level"]) == int(item["os_sdk_level"]), "OTA metadata vs feed")
        props = read_pairs(z.read("payload_properties.txt"))
        require(z.getinfo("payload.bin").file_size == int(props["FILE_SIZE"]), "payload size")
        with z.open("payload.bin") as stream:
            payload = update_payload.Payload(stream)
            payload.Init()
            require(payload.IsFull(), "Expected full OTA")
            parts = {p.partition_name: p.new_partition_info for p in payload.manifest.partitions}
        with z.open("payload.bin") as stream:
            digest = hashlib.sha256(stream.read(int(props["METADATA_SIZE"])))
            require(digest.digest() == base64.b64decode(props["METADATA_HASH"]), "payload metadata hash")
            while chunk := stream.read(4 << 20):
                digest.update(chunk)
            require(digest.digest() == base64.b64decode(props["FILE_HASH"]), "payload file hash")
    require(set(parts) == set((TARGET / "META/ab_partitions.txt").read_text().split()), "partition list")
    for part, info in parts.items():
        require(re.fullmatch(r"\w+", part), "partition name")
        images = [TARGET / sub / (part + ".img") for sub in ("IMAGES", "RADIO", "PREBUILT_IMAGES")]
        require(any(p.is_file() and p.stat().st_size == info.size and sha(p) == info.hash.hex()
                    for p in images), f"{part} differs from target files")
    with zipfile.ZipFile(kit) as z:
        for part in ("boot", "recovery", "vendor_boot", "vbmeta", "init_boot", "dtbo"):
            with z.open(part + ".img") as stream:
                require(hashlib.file_digest(stream, "sha256").digest() == parts[part].hash, part)
    print(f"Verified {build}, {len(parts)} partitions and fastboot kit", flush=True)
    tools = ROOT / "device/nothing/FroggerPro/tools"
    subprocess.run([sys.executable, tools / "audit-recovery-ota.py", "--recovery",
                    TARGET / "IMAGES/recovery.img", "--ota", ota, "--output", tmp / "signature.json"], check=True)
    extracted = tmp / "system_ext"
    run(BIN / "fsck.erofs", "--extract=" + str(extracted), "--no-preserve", TARGET / "IMAGES/system_ext.img")
    with (extracted / "etc/kaeru-ai/model.gguf").open("rb") as model:
        require(model.read(4) == b"GGUF" and (extracted / "bin/kaeru-ai/llama-completion").is_file(), "offline model")
    apks = sorted(p for p in extracted.rglob("*.apk") if p.stem.startswith(("Kaeru", "RyuHeart")))
    require(len(apks) == len(ROM_APPS) and {p.stem for p in apks} == ROM_APPS, "ROM APK set")
    for apk in apks:
        require(sha(apk) == sha(TARGET / "SYSTEM_EXT" / apk.relative_to(extracted)), apk.name)
    run("bash", HERE / "generate-kaeru-app-feed.sh", tmp / "rom-apks.json", *apks)
    print("Verified ROM app signatures and offline runtime", flush=True)
    return entry, ota, kit, datetime.strptime(match[2], "%Y%m%d").date().isoformat()


def verify_apps(folder, tmp):
    data = json.loads((folder / "latest.json").read_bytes())
    cert = run("openssl", "x509", "-in", SITE / "keys/ryuheart-standalone.x509.pem",
               "-noout", "-fingerprint", "-sha256").split("=")[1].replace(":", "").lower()
    require(len(data["apps"]) == len(APPS) and {x["name"] for x in data["apps"]} == APPS, "standalone APK set")
    versions = set()
    for app in data["apps"]:
        name, version = app["name"], app["version"]
        require(re.fullmatch(r"\d+(?:\.\d+)+", version), "app version")
        filename = f"{name}-v{version}-arm64.apk"
        apk = folder / filename
        pkg = "org.froggerpro." + name.removeprefix("Kaeru").lower() + ".standalone"
        require(app["filename"] == filename and app["packageName"] == pkg, filename)
        require(sha(apk) == app["sha256"] == Path(str(apk)+".sha256").read_text().split()[0]
                and apk.stat().st_size == app["size"], filename)
        badge = run(BIN / "aapt2", "dump", "badging", apk)
        require(f"name='{pkg}'" in badge and f"versionName='{version}'" in badge
                and "application-debuggable" not in badge, "badging " + filename)
        code = int(re.search(r"versionCode='(\d+)'", badge)[1])
        versions.add((version, code))
        sig = run(BIN / "apksigner", "verify", "--print-certs", apk)
        require("Signer #1 certificate SHA-256 digest: " + cert in sig, "wrong signer " + name)
        xml = run(BIN / "aapt2", "dump", "xmltree", "--file", "AndroidManifest.xml", apk)
        require(re.search(r"allowBackup.*=false", xml), "backup enabled " + name)
        with zipfile.ZipFile(apk) as z:
            require(z.testzip() is None, filename)
            if name == "KaeruKeyboard":
                authority = pkg + ".dictionarypack"
                require(authority in xml and any(authority.encode() in z.read(n)
                        for n in z.namelist() if n.endswith(".dex")), "dictionary namespace")
                require("lib/arm64-v8a/libjni_latinime.so" in z.namelist(), "keyboard JNI")
            if name == "RyuHeart":
                require(pkg + ".KAERU_BRIDGE" in xml, "bridge permission")
                for lib in ("termux", "kaeru_proot", "kaeru_loader", "ktalloc", "kshmem", "kaeru_xz", "klzma"):
                    require(f"lib/arm64-v8a/lib{lib}.so" in z.namelist(), lib)
        app["url"] = app["otaUrl"] = f"{PUBLIC}/apps/{filename}"
        app["versionCode"] = code
    require(len(versions) == 1, "inconsistent standalone versions")
    data["url"] = PUBLIC + "/apps"
    (tmp / "latest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    (tmp / "SHA256SUMS").write_text("".join(f"{a['sha256']}  {a['filename']}\n" for a in data["apps"]))
    print("Verified standalone signatures, package IDs and versions", versions, flush=True)
    return data
