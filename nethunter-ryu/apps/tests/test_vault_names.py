# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""The vault helper runs as root and closes mappings: it must never reach the encrypted root."""
import re
import unittest
from pathlib import Path

FB = Path(__file__).resolve().parents[3]


class VaultNames(unittest.TestCase):
    def test_vault_cannot_name_the_root_mapping(self):
        root = re.search(r"^MAP=(\S+)$", (FB / "slotb-crypt/lib.sh").read_text(), re.M)[1]
        vault = (FB / "nethunter-ryu/apps/libexec/kaeru-vault").read_text()
        prefix = re.findall(r"^map=(\w*?)\$", vault, re.M)
        self.assertEqual((root, prefix), ("ryu-root", ["kaeru_vault_"]))
        self.assertFalse(root.startswith(prefix[0]))
        used = re.findall(r"cryptsetup (?:close|open [^|;}]*?) *\"([^\"]*)\"(?: \"([^\"]*)\")?", vault)
        self.assertTrue(used)
        for names in used:
            self.assertEqual([n for n in names if n][-1], "$map")
        self.assertNotRegex(vault, r"dmsetup|/dev/mapper/(?!\$map)")


if __name__ == "__main__":
    unittest.main()
