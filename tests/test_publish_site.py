# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""build-and-publish.sh against a fake tree and fake upload tools. Nothing leaves this PC."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

FB = Path(__file__).resolve().parents[1]
STUB = '#!/bin/sh\necho "$(basename "$0") $*" >> "$CALLS"\n'


def tree(tmp):
    root = tmp / "root"
    fb, bin_ = root / "frogger-build", tmp / "bin"
    device = root / "device/nothing/FroggerPro"
    for folder in (fb / "site", fb / "ota", bin_, device / "apps/KaeruCommon"):
        folder.mkdir(parents=True)

    def script(path, text=STUB):
        path.write_text(text)
        path.chmod(0o755)
    shutil.copy2(FB / "build-and-publish.sh", fb)
    for name in ("security-check.sh", "upload-r2-release.sh", "publish-fdroid-r2.sh"):
        script(fb / name)
    script(bin_ / "aapt2", "#!/bin/sh\necho \"package: name='x' versionCode='20' versionName='1.0.20'\"\n")
    # Every tool that could reach the network is fake.
    for name in ("wrangler", "npx", "aws"):
        script(bin_ / name)
    script(bin_ / "curl", "#!/bin/sh\nexit 1\n")
    (fb / "update-site-downloads.py").write_text(
        "import os, sys\nopen(os.environ['CALLS'], 'a').write('update-site ' + sys.argv[1].split('/')[-1] + '\\n')\n")
    (device / "ryukaeruos_FroggerPro.mk").write_text("KAERU_VERSION := 1.0.11\n")
    (device / "apps/KaeruCommon/Android.bp").write_text('"--version-code", "20", "--version-name", "1.0.20"\n')
    for version in ("1.0.10", "1.0.11"):
        rel = fb / f"releases/RyuKaeruOS-{version}-20261230-FroggerPro"
        rel.mkdir(parents=True)
        (rel / "FroggerPro.json").write_text(json.dumps([{"version": version}]))
        with zipfile.ZipFile(rel / f"{rel.name}.zip", "w") as archive:
            archive.writestr("META-INF/com/android/metadata", "post-build-incremental=kaeru.1\n")
        digest = hashlib.sha256((rel / "FroggerPro.json").read_bytes()).hexdigest()
        (rel / "SHA256SUMS").write_text(f"{digest}  FroggerPro.json\n")
    apps = fb / "releases/standalone-1.0.20"
    apps.mkdir()
    (apps / "latest.json").write_text(json.dumps({"apps": [{"name": "A", "filename": "a.apk"}]}))
    digest = hashlib.sha256((apps / "latest.json").read_bytes()).hexdigest()
    (apps / "SHA256SUMS").write_text(f"{digest}  latest.json\n")
    # 1.0.10 is public, 1.0.11 is only staged.
    shutil.copy(fb / "releases/RyuKaeruOS-1.0.10-20261230-FroggerPro/FroggerPro.json", fb / "site/updates.json")
    shutil.copy(fb / "releases/RyuKaeruOS-1.0.11-20261230-FroggerPro/FroggerPro.json", fb / "ota/FroggerPro.json")
    return root, fb, bin_


def publish(tmp, *args, **extra):
    root, fb, bin_ = tree(tmp)
    if "ryu" in extra:
        ryu = tmp / "ryu"
        ryu.mkdir()
        args += ("--ryu-dir", str(ryu))
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", CALLS=str(tmp / "calls"), SKIP_BUILD="1", PUBLISH="1",
               RYU_ROOT=str(tmp / "none"))
    result = subprocess.run(["bash", str(fb / "build-and-publish.sh"), "--apps", "1.0.20", *args], env=env,
                            capture_output=True, text=True, timeout=60)
    calls = (tmp / "calls").read_text() if (tmp / "calls").exists() else ""
    version = json.loads((fb / "site/updates.json").read_text())[0]["version"]
    return result, calls, version


def test_apps_only_keeps_the_public_rom_on_the_site(tmp_path):
    result, calls, version = publish(tmp_path, "--apps-only")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "upload-r2-release" not in calls
    assert "update-site RyuKaeruOS-1.0.10-20261230-FroggerPro" in calls
    assert version == "1.0.10"


def test_rom_release_switches_the_site_feed_after_the_upload(tmp_path):
    result, calls, version = publish(tmp_path, "--no-dualboot")
    assert result.returncode == 0, result.stdout + result.stderr
    order = [calls.index(x) for x in ("upload-r2-release.sh", "update-site RyuKaeruOS-1.0.11", "wrangler pages deploy")]
    assert order == sorted(order), calls
    assert version == "1.0.11"


def test_a_private_linux_image_is_never_uploaded(tmp_path):
    result, calls, _ = publish(tmp_path, "--dualboot-only", ryu=True)
    assert result.returncode != 0
    assert "private image" in result.stdout + result.stderr
    assert "aws" not in calls


def test_building_a_release_leaves_the_site_alone():
    text = (FB / "release.sh").read_text()
    assert not [x for x in text.splitlines() if "site/updates.json" in x and not x.lstrip().startswith("#")]
