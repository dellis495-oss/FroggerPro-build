# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_notes_core as core  # noqa: E402


def test_knv1_encrypt_decrypt_roundtrip_and_tamper():
    note = core.new_from_template("pentest", title="Exercise Alpha", burn_seconds=3600, now_epoch=1_700_000_000)
    note.attachments.append(core.Attachment(name="scan.json", kind="attachment", sha256="ab" * 32, bytes=42, preview="{}"))
    vault = core.NotesVault(name="Ops Notebook", notes=[note])
    blob = core.encrypt_notes(vault, "obsidian-emerald", iterations=1000)
    assert blob[:4] == b"KNV1"
    loaded = core.decrypt_notes(blob, "obsidian-emerald")
    assert loaded.name == "Ops Notebook"
    assert len(loaded.notes) == 1
    assert loaded.notes[0].title == "Exercise Alpha"
    assert loaded.notes[0].template == "pentest"
    assert loaded.notes[0].burn_at_epoch == 1_700_003_600
    assert loaded.notes[0].attachments[0].name == "scan.json"

    with pytest.raises(ValueError):
        core.decrypt_notes(blob, "wrong")

    tampered = bytearray(blob)
    tampered[4] = 2
    with pytest.raises(ValueError):
        core.decrypt_notes(bytes(tampered), "obsidian-emerald")


def test_knv1_default_200k_iterations():
    vault = core.NotesVault(notes=[core.new_from_template("quick", "Check200k")])
    blob = core.encrypt_notes(vault, "pass-200k")
    version, iters = struct.unpack(">BI", blob[4:9])
    assert version == 1
    assert iters == 600_000
    assert core.decrypt_notes(blob, "pass-200k").notes[0].title == "Check200k"


def test_templates_search_and_tags():
    assert set(core.TEMPLATES.keys()) == {"pentest", "wifi", "incident", "quick"}
    v = core.NotesVault(notes=[
        core.new_from_template("wifi", "Lobby Survey"),
        core.new_from_template("incident", "Alert 42"),
    ])
    v.notes[0].tags.append("hq")
    assert len(v.search(query="lobby")) == 1
    assert len(v.search(tag="dfir")) == 1
    assert "hq" in v.tags()


def test_burn_notes_prune_and_shred_file(tmp_path):
    keep = core.new_from_template("quick", "Keep Me", burn_seconds=0)
    burn = core.new_from_template("quick", "Self Destruct", burn_seconds=10, now_epoch=1000)
    v = core.NotesVault(notes=[keep, burn])
    assert not burn.is_expired(now_epoch=1005)
    assert burn.is_expired(now_epoch=1010)
    removed = v.prune_expired(now_epoch=1010)
    assert removed == [burn.id]
    assert [n.id for n in v.notes] == [keep.id]

    target = tmp_path / "secret.md"
    target.write_text("burn after reading", encoding="utf-8")
    assert core.shred_file(target) is True
    assert not target.exists()
    assert core.shred_file(target) is False


def test_transcript_and_attachment_hooks(tmp_path):
    f = tmp_path / "meeting.txt"
    f.write_text("Channel 6 rogue AP spotted", encoding="utf-8")
    att = core.build_attachment_from_file(f, kind="transcript")
    assert att.name == "meeting.txt"
    assert att.bytes == f.stat().st_size
    assert "rogue AP" in att.preview

    note = core.build_transcript_note("Voice Memo 1", "Verified perimeter", source="KaeruVoice", burn_seconds=600)
    assert "KaeruVoice" in note.body
    assert "transcript" in note.tags
    assert len(note.attachments) == 1


def test_search_shows_pinned_then_newest_first():
    import kaeru_notes_core as core
    vault = core.NotesVault(name="t", notes=[
        core.NoteEntry(title=day, pinned=pin, updated_utc=f"{day}T00:00:00Z")
        for day, pin in (("2026-01-01", False), ("2026-03-01", False), ("2025-01-01", True))])
    assert [n.title for n in vault.search()] == ["2025-01-01", "2026-03-01", "2026-01-01"]


def test_sweep_expired_burn_notes_sanitized_and_file(tmp_path):
    import json

    keep = core.new_from_template("quick", "Keep Persistent", burn_seconds=0)
    future = core.new_from_template("quick", "Future Burn", burn_seconds=600, now_epoch=1000)
    expired_a = core.new_from_template("incident", "TOP-SECRET-ALPHA", burn_seconds=60, now_epoch=1000)
    expired_a.body = "classified payload alpha"
    expired_b = core.new_from_template("quick", "TOP-SECRET-BETA", burn_seconds=1, now_epoch=1059)
    expired_b.body = "classified payload beta"

    vault = core.NotesVault(name="Sweep Test", notes=[keep, future, expired_a, expired_b])
    summary = core.sweep_expired_burn_notes(vault, now_epoch=1060)
    assert summary["swept_count"] == 2
    assert summary["burned_ids"] == [expired_a.id, expired_b.id]
    assert summary["remaining_count"] == 2
    assert summary["checked_epoch"] == 1060
    assert [n.id for n in vault.notes] == [keep.id, future.id]

    # Purged titles and bodies MUST never leak in summary
    dumped = json.dumps(summary)
    for forbidden in ("TOP-SECRET-ALPHA", "TOP-SECRET-BETA", "classified payload"):
        assert forbidden not in dumped

    # In-memory objects zeroized
    assert expired_a.title == "" and set(expired_a.body) == {"\x00"}
    assert expired_b.title == "" and set(expired_b.body) == {"\x00"}

    # File-level sweep persists atomically with mode 0600 and refuses symlinks
    vp = tmp_path / "notes.knv"
    file_vault = core.NotesVault(
        notes=[
            core.new_from_template("quick", "Stay", burn_seconds=0),
            core.new_from_template("quick", "SECRET-BURN", burn_seconds=5, now_epoch=2000),
        ]
    )
    core.save_notes_file(vp, file_vault, "sweep-pass", iterations=1000)
    res_none = core.sweep_burn_notes_file(vp, "sweep-pass", now_epoch=2004)
    assert res_none["swept_count"] == 0 and res_none["saved"] is False
    res_one = core.sweep_burn_notes_file(vp, "sweep-pass", now_epoch=2005)
    assert res_one["swept_count"] == 1 and res_one["saved"] is True
    assert "SECRET-BURN" not in json.dumps(res_one)
    assert (vp.stat().st_mode & 0o777) == 0o600
    reloaded = core.load_notes_file(vp, "sweep-pass")
    assert [n.title for n in reloaded.notes] == ["Stay"]

    sym = tmp_path / "link.knv"
    sym.symlink_to(vp)
    with pytest.raises(ValueError, match="symlink"):
        core.sweep_burn_notes_file(sym, "sweep-pass", now_epoch=3000)


def test_sweep_burn_notes_file_preserves_dual_slot_sibling(tmp_path):
    vp = tmp_path / "dual.knv"
    real = core.NotesVault(
        name="Real",
        notes=[
            core.new_from_template("quick", "RealKeep", burn_seconds=0),
            core.new_from_template("quick", "RealBurn", burn_seconds=10, now_epoch=5000),
        ],
    )
    decoy = core.NotesVault(
        name="Decoy",
        notes=[core.new_from_template("quick", "DecoyKeep", burn_seconds=0)],
    )
    core.save_notes_with_duress(vp, real, "real-pass", decoy, "decoy-pass", iterations=1000)
    res = core.sweep_burn_notes_file(vp, "real-pass", now_epoch=5010)
    assert res["swept_count"] == 1 and res["saved"] is True
    assert "RealBurn" not in str(res)

    real_after = core.load_notes_open(vp, "real-pass")
    assert not real_after.is_duress
    assert [n.title for n in real_after.vault.notes] == ["RealKeep"]

    decoy_after = core.load_notes_open(vp, "decoy-pass")
    assert decoy_after.is_duress
    assert [n.title for n in decoy_after.vault.notes] == ["DecoyKeep"]
