# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for kaeru_sync.py (Contract #27 deterministic LWW merge + backup)."""
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_notes_core as notes_core  # noqa: E402
import kaeru_pass_core as pass_core  # noqa: E402
import kaeru_sync as sync  # noqa: E402


class SyncTests(unittest.TestCase):
    def test_deterministic_lww_merge_and_tombstones(self):
        local = [
            {"id": "1", "title": "old", "updatedAt": 100, "deleted": False, "deviceId": "android"},
            {"id": "2", "title": "tie-a", "updatedAt": 200, "deleted": False, "deviceId": "android"},
            {"id": "3", "title": "kept", "updatedAt": 300, "deleted": False, "deviceId": "linux"},
        ]
        remote = [
            {"id": "1", "title": "deleted-new", "updatedAt": 150, "deleted": True, "deviceId": "linux"},
            {"id": "2", "title": "tie-z", "updatedAt": 200, "deleted": False, "deviceId": "linux"},
            {"id": "4", "title": "added", "updatedAt": 50, "deleted": False, "deviceId": "android"},
        ]
        merged, stats = sync.merge_entries(local, remote)
        by_id = {e["id"]: e for e in merged}
        self.assertTrue(by_id["1"]["deleted"])
        self.assertEqual(by_id["2"]["title"], "tie-z")  # "linux" > "android" tie-breaker
        self.assertEqual(by_id["3"]["title"], "kept")
        self.assertEqual(by_id["4"]["title"], "added")
        self.assertEqual(stats["tombstones"], 1)
        self.assertEqual(stats["added_remote"], 1)
        self.assertEqual(stats["took_remote"], 2)

    def test_sync_pass_and_notes_with_encrypted_0600_backup(self):
        pw = "correct-horse-battery-staple"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            local_p = root / "local.kpv"
            remote_p = root / "remote.kpv"
            lv = pass_core.PassVault(entries=[pass_core.PassEntry(id="a", title="local-a", updated_at=100, device_id="linux")])
            rv = pass_core.PassVault(entries=[
                pass_core.PassEntry(id="a", title="remote-a", updated_at=200, device_id="android"),
                pass_core.PassEntry(id="b", title="remote-b", updated_at=150, device_id="android"),
            ])
            pass_core.save_vault_file(local_p, lv, pw, iterations=1000)
            pass_core.save_vault_file(remote_p, rv, pw, iterations=1000)

            res = sync.sync_pass_vault(local_p, remote_p, pw, iterations=1000, timestamp=1700000000)
            bak = res["backup_path"]
            self.assertEqual(bak.name, "local.kpv.pre-sync-1700000000.bak")
            self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
            self.assertEqual(pass_core.load_vault_file(bak, pw).entries[0].title, "local-a")
            merged = pass_core.load_vault_file(local_p, pw)
            self.assertEqual({e.id: e.title for e in merged.entries}, {"a": "remote-a", "b": "remote-b"})

            # Notes sync
            ln = root / "local.knv"
            rn = root / "remote.knv"
            notes_core.save_notes_file(ln, notes_core.NotesVault(notes=[notes_core.NoteEntry(id="n1", title="old", updated_at=10)]), pw, iterations=1000)
            notes_core.save_notes_file(rn, notes_core.NotesVault(notes=[notes_core.NoteEntry(id="n1", title="gone", updated_at=20, deleted=True)]), pw, iterations=1000)
            nres = sync.sync_notes_vault(ln, rn, pw, iterations=1000, timestamp=1700000001)
            self.assertEqual(nres["active_count"], 0)
            self.assertEqual(stat.S_IMODE(nres["backup_path"].stat().st_mode), 0o600)

            # Symlink refusal
            link = root / "link.kpv"
            link.symlink_to(local_p)
            with self.assertRaises(sync.SyncError):
                sync.sync_pass_vault(link, remote_p, pw)


if __name__ == "__main__":
    unittest.main()
