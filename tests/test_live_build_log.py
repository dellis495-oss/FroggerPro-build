# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Check live logging with synthetic shell functions in a temporary tree."""
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile
import time
import unittest


class LiveLog(unittest.TestCase):
    def test_stream_and_status(self):
        for code in (0, 42, 9):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                fb = root / "frogger-build"
                fb.mkdir()
                script = fb / "combined-build.sh"
                shutil.copy2(Path(__file__).resolve().parents[1] / script.name, script)
                shutil.copy2(Path(__file__).resolve().parents[1] / "ryukaeru.sh", fb)
                for name, body in (("git", "echo fixture"), ("ccache", "exit 0"), ("pgrep", "exit 1")):
                    tool = fb / name
                    tool.write_text("#!/bin/sh\n" + body + "\n")
                    tool.chmod(0o755)
                audits = root / "device/nothing/FroggerPro/tools"
                audits.mkdir(parents=True)
                for name in ("java-runtime", "vendor-runtime", "privapp-permissions"):
                    (audits / f"audit-{name}.py").write_text(
                        "import sys, pathlib\npathlib.Path(sys.argv[-1]).write_text('{}')\n"
                        f"sys.exit({int(code == 9 and name == 'vendor-runtime')})\n"
                    )
                (root / "build").mkdir()
                (root / "build/envsetup.sh").write_text("""
lunch() { TARGET_PRODUCT=ryukaeruos_FroggerPro; TARGET_BUILD_VARIANT=user; }
m() {
    [[ $1 == bacon ]] || return 0
    echo progress-stdout
    echo progress-stderr >&2
    read -r -t 8 gate || return 91
    echo finished
    return "$CODE"
}
""")
                (fb / "select-built-ota.sh").write_text("exit 0\n")
                env = dict(PATH=f"{fb}:/usr/bin:/bin", HOME=td, CODE=str(0 if code == 9 else code))
                with subprocess.Popen(["bash", script], env=env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
                    out = b""
                    deadline = time.monotonic() + 5
                    while b"progress-stderr" not in out:
                        self.assertGreater(deadline, time.monotonic(), out)
                        if select.select([proc.stdout], [], [], .2)[0]:
                            data = os.read(proc.stdout.fileno(), 4096)
                            self.assertTrue(data, out)
                            out += data
                    log, = (fb / "logs").glob("combined-build-*.log")
                    self.assertIsNone(proc.poll())
                    self.assertEqual(log.read_bytes(), b"progress-stdout\nprogress-stderr\n")
                    out += proc.communicate(b"continue\n", timeout=5)[0]
                    self.assertEqual(proc.returncode, code, out)
                    self.assertEqual(len(list(fb.glob("logs/*-audits/*.json"))), 0 if code == 42 else 3)
                    self.assertEqual(out.count(b"progress-stdout"), 1)
                    self.assertIn(b"finished\n", log.read_bytes())
