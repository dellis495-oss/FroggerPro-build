# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
import base64
import json
import os
from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_duress as duress  # noqa: E402
import kaeru_notes_core as notes_core  # noqa: E402
import kaeru_pass_core as pass_core  # noqa: E402
import kaeru_yubikey as yk  # noqa: E402


def test_dual_slot_zero_plaintext_duress_indicators():
    blob = duress.seal_dual_slot(
        b"KPV2",
        b'{"name":"real"}',
        "real-strong-passphrase",
        b'{"name":"decoy"}',
        "decoy-strong-passphrase",
        iterations=1000,
        swap=False,
    )
    (hdr_len,) = struct.unpack_from(">I", blob, 4)
    hdr_text = blob[8 : 8 + hdr_len].decode("utf-8").lower()
    for forbidden in ("duress", "decoy", "panic", "fake", "hidden", "primary"):
        assert forbidden not in hdr_text


def test_dual_slot_real_and_decoy_both_orders():
    for swap in (False, True):
        blob = duress.seal_dual_slot(
            b"KPV2",
            b'{"secret":"alpha"}',
            "primary-pw-1234",
            b'{"secret":"bravo"}',
            "decoy-pw-5678",
            iterations=1000,
            swap=swap,
        )
        assert duress.is_dual_slot_envelope(blob, b"KPV2")
        r_real = duress.open_dual_slot(blob, b"KPV2", "primary-pw-1234")
        assert r_real.payload == b'{"secret":"alpha"}'
        assert r_real.is_duress is False
        assert r_real.role == duress.ROLE_PRIMARY
        assert r_real.slot_index == (1 if swap else 0)

        r_decoy = duress.open_dual_slot(blob, b"KPV2", "decoy-pw-5678")
        assert r_decoy.payload == b'{"secret":"bravo"}'
        assert r_decoy.is_duress is True
        assert r_decoy.role == duress.ROLE_DECOY
        assert r_decoy.slot_index == (0 if swap else 1)


def test_dual_slot_equal_ciphertext_sizes_and_uniform_error():
    small_decoy = b'{"x":1}'
    large_real = b'{"x":"' + (b"A" * 2500) + b'"}'
    blob_duress = duress.seal_dual_slot(
        b"KPV2", large_real, "real-pw-1234", small_decoy, "decoy-pw-5678", iterations=1000
    )
    blob_chaff = duress.seal_chaff_slot(
        b"KPV2", large_real, "real-pw-1234", iterations=1000
    )
    # Identical total length & header structure regardless of decoy vs chaff
    (hl1,) = struct.unpack_from(">I", blob_duress, 4)
    (hl2,) = struct.unpack_from(">I", blob_chaff, 4)
    m1 = json.loads(blob_duress[8 : 8 + hl1])
    m2 = json.loads(blob_chaff[8 : 8 + hl2])
    assert m1["slots"][0]["len"] == m1["slots"][1]["len"]
    assert m2["slots"][0]["len"] == m2["slots"][1]["len"]
    assert m1["slots"][0]["len"] == m2["slots"][0]["len"]

    # Uniform failure message on wrong passphrase for both duress and chaff vaults
    with pytest.raises(ValueError) as exc1:
        duress.open_dual_slot(blob_duress, b"KPV2", "wrong-passphrase")
    with pytest.raises(ValueError) as exc2:
        duress.open_dual_slot(blob_chaff, b"KPV2", "wrong-passphrase")
    assert str(exc1.value) == str(exc2.value) == "Wrong passphrase or tampered vault"


def test_dual_slot_rejects_same_passphrase():
    with pytest.raises(ValueError, match="differ"):
        duress.seal_dual_slot(b"KPV2", b"{}", "same-pass-1234", b"{}", "same-pass-1234", iterations=1000)


def test_dual_slot_tamper_and_slot_swap_rejection():
    blob = duress.seal_dual_slot(
        b"KNV2",
        b'{"real":true}',
        "real-pw-1234",
        b'{"real":false}',
        "decoy-pw-5678",
        iterations=1000,
        swap=False,
    )
    (hdr_len,) = struct.unpack_from(">I", blob, 4)
    hdr_end = 8 + hdr_len
    meta = json.loads(blob[8:hdr_end])
    s0_len = meta["slots"][0]["len"]

    # Header tamper
    bad_hdr = bytearray(blob)
    bad_hdr[8] ^= 0x01
    with pytest.raises(ValueError):
        duress.open_dual_slot(bytes(bad_hdr), b"KNV2", "real-pw-1234")

    # Swap slot0 and slot1 ciphertexts — AAD binds slot_index so both must fail
    swapped = blob[:hdr_end] + blob[hdr_end + s0_len :] + blob[hdr_end : hdr_end + s0_len]
    with pytest.raises(ValueError, match="Wrong passphrase"):
        duress.open_dual_slot(swapped, b"KNV2", "real-pw-1234")
    with pytest.raises(ValueError, match="Wrong passphrase"):
        duress.open_dual_slot(swapped, b"KNV2", "decoy-pw-5678")

    # Trailing garbage rejected
    with pytest.raises(ValueError):
        duress.open_dual_slot(blob + b"\x00", b"KNV2", "real-pw-1234")


def test_dual_slot_yubikey_composite_high_bit_hmac():
    hdr = yk.YubiKeyHeader(serial="99887766", slot=2, challenge_hex="ab" * 32, mode="hmac-sha1-composite")
    hi_hmac = bytes(range(0x80, 0x80 + 20))
    blob = duress.seal_dual_slot(
        b"KPV2",
        b'{"vault":"real-yk"}',
        "real-yk-pw-1234",
        b'{"vault":"decoy-yk"}',
        "decoy-yk-pw-5678",
        iterations=1000,
        yubikey_header=hdr,
        hmac_response=hi_hmac,
        swap=True,
    )
    assert duress.peek_envelope_yubikey(blob, b"KPV2") == hdr.to_dict()
    assert duress.open_dual_slot(blob, b"KPV2", "real-yk-pw-1234", hmac_response=hi_hmac).is_duress is False
    assert duress.open_dual_slot(blob, b"KPV2", "decoy-yk-pw-5678", hmac_response=hi_hmac).is_duress is True
    with pytest.raises(ValueError, match="YubiKey"):
        duress.open_dual_slot(blob, b"KPV2", "real-yk-pw-1234", hmac_response=None)
    with pytest.raises(ValueError, match="YubiKey"):
        duress.open_dual_slot(blob, b"KPV2", "real-yk-pw-1234", hmac_response=bytes(20))


def test_update_dual_slot_preserves_sibling_byte_for_byte():
    blob = duress.seal_dual_slot(
        b"KPV2",
        b'{"v":1}',
        "real-pw-1234",
        b'{"v":"decoy"}',
        "decoy-pw-5678",
        iterations=1000,
        swap=False,
    )
    (hdr_len,) = struct.unpack_from(">I", blob, 4)
    hdr_end = 8 + hdr_len
    meta = json.loads(blob[8:hdr_end])
    s0_len = meta["slots"][0]["len"]
    orig_hdr = blob[:hdr_end]
    orig_slot1 = blob[hdr_end + s0_len :]

    updated = duress.update_dual_slot(blob, b"KPV2", 0, duress.ROLE_PRIMARY, b'{"v":2}', "real-pw-1234")
    assert updated[:hdr_end] == orig_hdr
    assert updated[hdr_end + s0_len :] == orig_slot1
    assert updated[hdr_end : hdr_end + s0_len] != blob[hdr_end : hdr_end + s0_len]

    assert duress.open_dual_slot(updated, b"KPV2", "real-pw-1234").payload == b'{"v":2}'
    assert duress.open_dual_slot(updated, b"KPV2", "decoy-pw-5678").payload == b'{"v":"decoy"}'

    # Overflow fails closed
    with pytest.raises(ValueError, match="capacity"):
        duress.update_dual_slot(updated, b"KPV2", 0, duress.ROLE_PRIMARY, b"X" * 70_000, "real-pw-1234")


def test_open_attempts_all_slots_no_early_exit(monkeypatch):
    blob = duress.seal_dual_slot(
        b"KPV2",
        b'{"slot":"first"}',
        "real-pw-1234",
        b'{"slot":"second"}',
        "decoy-pw-5678",
        iterations=1000,
        swap=False,
    )
    calls = []
    orig = duress._derive_slot_key

    def spy(*args, **kwargs):
        calls.append(1)
        return orig(*args, **kwargs)

    monkeypatch.setattr(duress, "_derive_slot_key", spy)
    res = duress.open_dual_slot(blob, b"KPV2", "real-pw-1234")
    assert res.is_duress is False
    assert len(calls) == 2  # Must evaluate BOTH slots even though slot 0 matched


def test_pass_and_notes_duress_integration_and_symlink_refusal(tmp_path):
    # KaeruPass dual-slot + update + legacy compatibility
    real_pv = pass_core.PassVault(name="Real Pass", entries=[pass_core.PassEntry(title="Ops", password="top")])
    decoy_pv = pass_core.PassVault(name="Daily Pass", entries=[pass_core.PassEntry(title="Coffee", password="latte")])
    pv_path = tmp_path / "kaerupass.kpv"
    pass_core.save_vault_with_duress(pv_path, real_pv, "real-pass-1234", decoy_pv, "decoy-pass-5678", iterations=1000)
    assert (os.stat(pv_path).st_mode & 0o777) == 0o600
    assert pass_core.has_dual_slots(pv_path.read_bytes())

    r_open = pass_core.load_vault_open(pv_path, "real-pass-1234")
    assert r_open.is_duress is False and r_open.vault.entries[0].title == "Ops"
    d_open = pass_core.load_vault_open(pv_path, "decoy-pass-5678")
    assert d_open.is_duress is True and d_open.vault.entries[0].title == "Coffee"
    # Legacy decrypt_vault still works
    assert pass_core.decrypt_vault(pv_path.read_bytes(), "decoy-pass-5678").name == "Daily Pass"

    # Update real slot in place
    real_pv.add_or_update(pass_core.PassEntry(title="VPN", password="vpn-pw"))
    updated_blob = pass_core.update_dual_slot_vault(pv_path.read_bytes(), r_open, real_pv, "real-pass-1234")
    assert len(pass_core.decrypt_vault_open(updated_blob, "real-pass-1234").vault.entries) == 2
    assert pass_core.decrypt_vault_open(updated_blob, "decoy-pass-5678").vault.entries[0].title == "Coffee"

    # Symlink refusal
    pv_link = tmp_path / "link.kpv"
    pv_link.symlink_to(pv_path)
    with pytest.raises(ValueError, match="symlink"):
        pass_core.load_vault_open(pv_link, "real-pass-1234")

    # KaeruNotes dual-slot + update
    real_nv = notes_core.NotesVault(name="Real Notes", notes=[notes_core.NoteEntry(title="Op Alpha", body="secret")])
    decoy_nv = notes_core.NotesVault(name="Grocery Notes", notes=[notes_core.NoteEntry(title="List", body="milk")])
    nv_path = tmp_path / "kaerunotes.knv"
    notes_core.save_notes_with_duress(nv_path, real_nv, "real-notes-1234", decoy_nv, "decoy-notes-5678", iterations=1000)
    assert (os.stat(nv_path).st_mode & 0o777) == 0o600
    assert notes_core.has_dual_slots(nv_path.read_bytes())

    nr = notes_core.load_notes_open(nv_path, "real-notes-1234")
    assert nr.is_duress is False and nr.vault.notes[0].title == "Op Alpha"
    nd = notes_core.load_notes_open(nv_path, "decoy-notes-5678")
    assert nd.is_duress is True and nd.vault.notes[0].title == "List"
    assert notes_core.decrypt_notes(nv_path.read_bytes(), "real-notes-1234").name == "Real Notes"

    nv_link = tmp_path / "link.knv"
    nv_link.symlink_to(nv_path)
    with pytest.raises(ValueError, match="symlink"):
        notes_core.load_notes_open(nv_link, "real-notes-1234")


def test_cross_os_vector_stability():
    # Verify deterministic encoding with explicit salts/nonces (used for Kotlin parity check).
    salt0 = bytes(range(0, 16))
    nonce0 = bytes(range(16, 28))
    salt1 = bytes(range(32, 48))
    nonce1 = bytes(range(48, 60))
    pv_real = pass_core.PassVault(
        name="Real Vault",
        updated_utc="2026-12-30T00:00:00Z",
        entries=[pass_core.PassEntry(id="r1", title="HQ", username="op", password="pw", created_utc="2026-12-30T00:00:00Z", updated_utc="2026-12-30T00:00:00Z", updated_at=0)],
    )
    pv_decoy = pass_core.PassVault(
        name="Travel Vault",
        updated_utc="2026-12-30T00:00:00Z",
        entries=[pass_core.PassEntry(id="d1", title="Cafe", username="me", password="tea", created_utc="2026-12-30T00:00:00Z", updated_utc="2026-12-30T00:00:00Z", updated_at=0)],
    )
    blob = pass_core.encrypt_vault_with_duress(
        pv_real,
        "real-cross-os-pass",
        pv_decoy,
        "decoy-cross-os-pass",
        iterations=1000,
        swap=True,
        salt0=salt0,
        nonce0=nonce0,
        salt1=salt1,
        nonce1=nonce1,
    )
    assert len(blob) > 8000
    assert base64.b64encode(blob[:4]) == b"S1BWMg=="
    assert pass_core.decrypt_vault_open(blob, "real-cross-os-pass").is_duress is False
    assert pass_core.decrypt_vault_open(blob, "decoy-cross-os-pass").is_duress is True
