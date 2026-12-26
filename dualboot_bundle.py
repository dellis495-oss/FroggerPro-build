"""Read-only selection and verification for RyuKaeru slot B image bundles."""
import argparse
import hashlib
import json
import re
import struct
import subprocess
import sys
import uuid
from pathlib import Path

BASE_IMAGES = {"boot", "init_boot", "dtbo", "vendor_boot", "pvmfw", "vbmeta",
               "recovery", "vbmeta_system", "vbmeta_vendor"}
IMAGES = BASE_IMAGES | {"ryu-linux-rootfs"}
BLOCK = 4096
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ryu_linux_layout as _layout  # noqa: E402  single source of the sda14 geometry
# 55 GiB sda14 layout: must match the slot b initramfs lookup exactly.
RYU_LINUX_BYTES = _layout.DISK_BYTES
RYU_LINUX_PARTS = [(_layout.BOOT[0], _layout.BOOT[1] - _layout.BOOT[0] + 1),
                   (_layout.ROOT[0], _layout.ROOT_BLOCKS),
                   (_layout.SHARED[0], _layout.SHARED_BLOCKS)]


def layout(path):
    marker = path / "LAYOUT.txt"
    value = marker.read_text().strip() if marker.is_file() else "super"
    require(value in ("super", "ryu_linux"), f"Unknown layout in {marker}: {value}")
    return value


def root_image(path):
    return path / ("ryu_linux.img" if layout(path) == "ryu_linux" else "ryu-linux-rootfs.img")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def select(distro, alpine_root, builds):
    if distro == "debian":
        paths = builds.glob("*/debian")
    elif distro in ("nethunter", "arch"):
        paths = builds.glob("*/" + distro)
    else:
        paths = (alpine_root / "images").glob("ryu-linux-*")
    bundles = [p for p in paths if p.is_dir() and not p.is_symlink()
               and not p.name.endswith(".partial") and (p / "SHA256SUMS").is_file()]
    require(bundles, f"No completed {distro} bundle found. No other distro will be selected.")
    return max(bundles, key=lambda p: ((p / "SHA256SUMS").stat().st_mtime_ns, str(p)))


def verify_hashes(path):
    manifest = path / "SHA256SUMS"
    require(manifest.is_file(), f"Missing {manifest}")
    hashes = {}
    for line in manifest.read_text().splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *](?:\./)?([\w.-]+\.s?img)", line)
        require(match, f"Malformed image checksum entry in {manifest}")
        digest, name = match.groups()
        require(name not in hashes, f"Duplicate checksum for {name}")
        hashes[name] = digest.lower()
    wanted = {n + ".img" for n in BASE_IMAGES}
    wanted |= {"ryu_linux.img", "ryu_linux.simg"} if layout(path) == "ryu_linux" else {"ryu-linux-rootfs.img"}
    require(wanted <= hashes.keys(), f"Missing checksums: {sorted(wanted - hashes.keys())}")
    for name in sorted(wanted):
        image = path / name
        require(image.is_file() and not image.is_symlink() and image.stat().st_size, f"Missing or invalid {image}")
        if name == "ryu_linux.simg":
            packed, expanded = _layout.sparse_hashes(image)
            require(packed == hashes[name], f"Checksum mismatch: {image}")
            require(expanded == hashes["ryu_linux.img"], "sparse image differs from raw Linux root")
            continue
        with image.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == hashes[name],
                    f"Checksum mismatch: {image}")


def identify(path):
    image = root_image(path)
    require("?" not in str(image), "Unsupported ? in image path")
    table = json.loads(subprocess.check_output(
        ["sfdisk", "--json", "--sector-size", str(BLOCK), image]))["partitiontable"]
    require(table["label"] == "gpt" and table["sectorsize"] == BLOCK, "Expected a 4 KiB GPT")
    if layout(path) == "ryu_linux":
        require(len(table["partitions"]) == 3, "Expected 3 partitions (boot, root, shared) in ryu_linux image")
        boot, root, shared = table["partitions"]
        require(0 < boot["start"] < boot["start"] + boot["size"] <= root["start"]
                and root["size"] > 0 and root["start"] + root["size"] <= shared["start"]
                and shared["size"] > 0 and (shared["start"] + shared["size"]) * BLOCK <= image.stat().st_size,
                "Overlapping or truncated Linux partitions")
        require(image.stat().st_size == RYU_LINUX_BYTES and
                [(p["start"], p["size"]) for p in (boot, root, shared)] == RYU_LINUX_PARTS,
                f"ryu_linux image does not match the {RYU_LINUX_BYTES >> 30} GiB sda14 geometry")
        # The boot scripts locate p2 by PARTUUID and need free space for LUKS2.
        # A matching 55 GiB disk size alone also admits older, full-size ext4 roots.
        list(_layout.repair_probes(image))
        require((path / "ryu_linux.img.chunks").is_file(), "Missing ryu_linux.img.chunks")
    else:
        require(len(table["partitions"]) == 2, "Expected 2 partitions (boot, root) in super Linux image")
        boot, root = table["partitions"]
        require(0 < boot["start"] < boot["start"] + boot["size"] <= root["start"]
                and root["size"] > 0 and (root["start"] + root["size"]) * BLOCK <= image.stat().st_size,
                "Overlapping or truncated Linux partitions")
    with (path / "boot.img").open("rb") as f:
        header = f.read(1580)
    require(header[:8] == b"ANDROID!" and struct.unpack_from("<I", header, 40)[0] == 4,
            "Expected Android boot image v4")
    words = header[44:].split(b"\0", 1)[0].decode().split()
    with image.open("rb") as stream:
        for key, part in (("boot", boot), ("root", root)):
            stream.seek(part["start"] * BLOCK + 1024)
            sb = stream.read(136)
            require(sb[56:58] == b"\x53\xef", f"Invalid {key} filesystem")
            value = uuid.UUID(bytes=sb[104:120])
            prefix = f"pmos_{key}_uuid="
            require([w for w in words if w.startswith(prefix)] == [prefix + str(value)],
                    f"Boot command line and {key} filesystem UUID disagree")
    # debugfs opens read-only by default. Inspect the actual partition, not its filename.
    disk = f"{image}?offset={root['start'] * BLOCK}"
    def read(name):
        return subprocess.check_output(["debugfs", "-R", "cat /etc/" + name, disk],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    return distro_of(read("debian_version"), read("alpine-release"), read("os-release"))


def distro_of(debian, alpine, os_release):
    """Name the system from three files in its /etc. Missing files are empty strings."""
    os_release = os_release.splitlines()
    # Arch Linux ARM says archarm; plain "arch" is the x86 distribution.
    if "ID=archarm" in os_release and not debian and not alpine:
        return "arch"
    if "ID=kali" in os_release and not alpine:
        return "nethunter"
    if debian.startswith("13") and not alpine and "ID=debian" in os_release:
        return "debian"
    if re.fullmatch(r"3\.\d+\.\d+.*", alpine) and not debian:
        return "alpine"
    raise ValueError("Could not verify Arch Linux ARM, Debian 13, NetHunter Pro (Kali) or Alpine inside Linux rootfs")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("distro", choices=["arch", "debian", "nethunter", "alpine", "auto"])
    parser.add_argument("alpine_root", type=Path)
    parser.add_argument("builds", type=Path)
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    require(args.directory or args.distro != "auto", "Select --arch, --debian, --nethunter, --alpine or --ryu-dir DIR")
    path = (args.directory or select(args.distro, args.alpine_root, args.builds)).resolve(strict=True)
    require(path.is_dir() and not path.name.endswith(".partial") and "\n" not in str(path),
            "Expected a completed image directory")
    print(f"Checking slot B images in {path}", file=sys.stderr)
    verify_hashes(path)
    distro = identify(path)
    require(args.distro in ("auto", distro), f"Requested {args.distro} but image contains {distro}")
    print(distro)
    print(path)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, struct.error) as exc:
        sys.exit(f"Slot B preflight failed: {exc}")
