# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Which partition early boot takes Linux from. Run: python3 slotb-crypt/test_find_root.py"""
import subprocess
import unittest
from pathlib import Path

LIB = Path(__file__).with_name("lib.sh")
SCRIPT = """
. "$1"
log() { :; }
sleep() { waits=$((waits + 1)); }
block_device() {
    case "$1" in
        PARTNAME=*) case " $HAVE " in *" ${1#PARTNAME=} "*) echo "/dev/${1#PARTNAME=}" ;; *) return 1 ;; esac ;;
        PARTUUID=$ROOT_GUID) [ -n "$NESTED" ] && echo /dev/loop0p2 ;;
        *) return 1 ;;
    esac
}
losetup() { for last; do :; done; used=$last; echo "$last" > "$OUT"; echo /dev/loop0; }
find_root; echo "status=$? P2=$P2 tries=$TRIES"
"""


def find(have, nested="1"):
    import tempfile
    with tempfile.NamedTemporaryFile("r") as out:
        r = subprocess.run(["sh", "-c", SCRIPT, "sh", LIB], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "HAVE": have, "NESTED": nested, "OUT": out.name})
        return r.stdout.strip(), out.read().strip()


class FindRoot(unittest.TestCase):
    def test_ryu_linux_always_wins(self):
        for have in ("ryu_linux", "userdata ryu_linux"):
            self.assertEqual(find(have), ("status=0 P2=/dev/loop0p2 tries=100", "/dev/ryu_linux"))

    def test_solo_phone_uses_userdata(self):
        self.assertEqual(find("userdata super"), ("status=0 P2=/dev/loop0p2 tries=100", "/dev/userdata"))

    def test_android_data_or_no_disk_is_refused(self):
        self.assertTrue(find("userdata", nested="")[0].startswith("status=1 P2= "))
        self.assertEqual(find("super")[1], "")
        self.assertTrue(find("super")[0].startswith("status=1"))


if __name__ == "__main__":
    unittest.main()
