# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
import base64
from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_pass_core as core  # noqa: E402


def test_kpv1_encrypt_decrypt_roundtrip_and_tamper():
    vault = core.PassVault(
        name="Ops Vault",
        entries=[
            core.PassEntry(
                title="GitHub",
                username="reaper",
                password="s3cr3t!Password",
                url="https://github.com",
                totp_uri="otpauth://totp/GitHub:reaper?secret=JBSWY3DPEHPK3PXP&issuer=GitHub",
                ssh_key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl reaper@frogger",
                notes="Primary key",
                group="Dev",
                tags=["git", "2fa"],
            )
        ],
    )
    blob = core.encrypt_vault(vault, "correct horse battery staple", iterations=1000)
    assert blob[:4] == b"KPV1"
    loaded = core.decrypt_vault(blob, "correct horse battery staple")
    assert loaded.name == "Ops Vault"
    assert len(loaded.entries) == 1
    assert loaded.entries[0].password == "s3cr3t!Password"
    assert loaded.entries[0].tags == ["git", "2fa"]

    with pytest.raises(ValueError):
        core.decrypt_vault(blob, "wrong passphrase")

    # Tamper with header AAD (iteration byte)
    bad = bytearray(blob)
    bad[8] ^= 0x01
    with pytest.raises(ValueError):
        core.decrypt_vault(bytes(bad), "correct horse battery staple")

    # Tamper with ciphertext
    bad2 = bytearray(blob)
    bad2[-1] ^= 0xFF
    with pytest.raises(ValueError):
        core.decrypt_vault(bytes(bad2), "correct horse battery staple")


def test_kpv1_default_200k_iterations():
    vault = core.PassVault(entries=[core.PassEntry(title="Default200k", password="pw")])
    blob = core.encrypt_vault(vault, "master-pass")
    version, iters = struct.unpack(">BI", blob[4:9])
    assert version == 1
    assert iters == 600_000
    assert core.decrypt_vault(blob, "master-pass").entries[0].title == "Default200k"


def test_save_and_load_vault_file(tmp_path):
    p = tmp_path / "vaults" / "test.kpv"
    v = core.PassVault(entries=[core.PassEntry(title="Alpha", username="u", password="p")])
    core.save_vault_file(p, v, "hunter2!", iterations=1000)
    assert p.is_file()
    got = core.load_vault_file(p, "hunter2!")
    assert got.entries[0].title == "Alpha"


def test_csv_and_keepass_xml_roundtrip():
    v = core.PassVault(
        name="Export Test",
        entries=[
            core.PassEntry(
                title="Mail",
                username="ops@example.com",
                password="p,w\"quoted",
                url="https://mail.example.com",
                totp_uri="otpauth://totp/Mail:ops?secret=JBSWY3DPEHPK3PXP",
                notes="line1\nline2",
                group="Work",
                tags=["email", "critical"],
            )
        ],
    )
    csv_text = core.export_csv(v)
    parsed_csv = core.import_csv(csv_text)
    assert len(parsed_csv) == 1
    assert parsed_csv[0].password == "p,w\"quoted"
    assert parsed_csv[0].tags == ["email", "critical"]

    xml_text = core.export_keepass_xml(v)
    parsed_xml = core.import_keepass_xml(xml_text)
    assert len(parsed_xml) == 1
    assert parsed_xml[0].title == "Mail"
    assert parsed_xml[0].username == "ops@example.com"
    assert parsed_xml[0].totp_uri.startswith("otpauth://totp/")
    assert parsed_xml[0].group == "Work"


def test_rfc6238_totp_vectors_and_otpauth():
    # RFC 6238 Appendix B test secret "12345678901234567890" (Base32)
    secret = base64.b32encode(b"12345678901234567890").decode("ascii").rstrip("=")
    code, rem = core.totp_code(secret, timestamp=59, digits=8, algorithm="SHA1")
    assert code == "94287082"
    assert rem == 1

    code6, rem6 = core.totp_code(secret, timestamp=1111111109, digits=6, algorithm="SHA1")
    assert code6 == "081804"
    assert rem6 == 1

    code6b, rem6b = core.totp_code(secret, timestamp=1111111111, digits=6, algorithm="SHA1")
    assert code6b == "050471"
    assert rem6b == 29

    spec = core.parse_otpauth("otpauth://totp/Kaeru:alice%40example.com?secret=JBSWY3DPEHPK3PXP&issuer=Kaeru&digits=6&period=30")
    assert spec.issuer == "Kaeru"
    assert spec.account == "alice@example.com"
    assert "secret=JBSWY3DPEHPK3PXP" in spec.to_uri()

    with pytest.raises(ValueError):
        core.parse_otpauth("https://example.com")


def test_ssh_key_inspector():
    ed_pub = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl reaper@frogger"
    info = core.inspect_ssh_key(ed_pub)
    assert info.key_type == "ssh-ed25519"
    assert info.bits == 256
    assert info.fingerprint_sha256.startswith("SHA256:")
    assert info.comment == "reaper@frogger"
    assert not info.is_private

    priv = core.inspect_ssh_key("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----")
    assert priv.is_private
    assert priv.warning


def test_password_diceware_and_entropy():
    pw, bits = core.generate_password(24, symbols=True, avoid_ambiguous=True)
    assert len(pw) == 24
    assert bits > 100
    assert not (set(pw) & core.AMBIGUOUS)

    phrase, dw_bits = core.generate_diceware(5)
    assert len(phrase.split("-")) == 5
    assert dw_bits > 35

    weak_bits, weak_tier = core.estimate_entropy("aaaa")
    strong_bits, strong_tier = core.estimate_entropy("K9!vX2#pQ8$mL4@zR7")
    assert weak_tier == "Weak" and weak_bits < 28
    assert strong_tier in ("Strong", "Very Strong") and strong_bits >= 64


def test_generated_phrases_are_rated_by_their_real_randomness():
    _, bits = core_module().generate_diceware(5)
    if bits < 45:
        assert core_module().tier(bits) == "Fair"
    assert core_module().generate_diceware()[1] > 58


def test_existing_vault_is_never_hidden_by_the_shared_folder(tmp_path, monkeypatch):
    core = core_module()
    shared, own = tmp_path / "shared", tmp_path / "own"
    shared.mkdir(), own.mkdir()
    monkeypatch.setattr(core, "DEFAULT_VAULT_DIR", shared / "vaults")
    monkeypatch.setattr(core, "DEFAULT_VAULT_FILE", shared / "vaults/kaerupass.kpv")
    monkeypatch.setattr(core, "FALLBACK_VAULT_DIR", own)
    assert core.default_vault_path().parent.parent == shared
    (own / "kaerupass.kpv").write_bytes(b"x")
    assert core.default_vault_path().parent == own


def test_import_keepass_xml_rejects_dtd_and_entities():
    core = core_module()
    import pytest
    for bad in ('<!DOCTYPE x [<!ENTITY a "b">]><KeePassFile/>', '<!ENTITY foo "bar"><KeePassFile/>'):
        with pytest.raises(ValueError, match="DTD|entity"):
            core.import_keepass_xml(bad)


def core_module():
    import kaeru_pass_core
    return kaeru_pass_core


def test_audit_vault_health_flags_and_no_plaintext():
    now = 1_750_000_000
    old_utc = "2024-01-01T00:00:00Z"  # > 180 days before `now`
    fresh_utc = "2025-06-15T00:00:00Z"
    shared_pw = "Reused!Pass99"
    weak_pw = "abc123"
    strong_pw = "K9!vX2#pQ8$mL4@zR7&tN1"
    vault = core.PassVault(
        entries=[
            core.PassEntry(
                id="e1",
                title="Bank",
                password=shared_pw,
                totp_uri="otpauth://totp/Bank:ops?secret=JBSWY3DPEHPK3PXP&issuer=Bank",
                updated_utc=old_utc,
            ),
            core.PassEntry(
                id="e2",
                title="Portal",
                password=shared_pw,
                totp_uri="",
                updated_utc=fresh_utc,
            ),
            core.PassEntry(
                id="e3",
                title="Legacy",
                password=weak_pw,
                totp_uri="",
                updated_utc=fresh_utc,
            ),
            core.PassEntry(
                id="e4",
                title="Healthy",
                password=strong_pw,
                totp_uri="otpauth://totp/Healthy:ops?secret=GEZDGNBVGY3TQOJQ&issuer=Healthy",
                updated_utc=fresh_utc,
            ),
            core.PassEntry(
                id="e5",
                title="DeletedEntry",
                password=weak_pw,
                deleted=True,
                updated_utc=old_utc,
            ),
        ]
    )
    report = core.audit_vault_health(vault, now_epoch=now)
    assert report["total_entries"] == 4
    assert report["reused_count"] == 2
    assert len(report["reused_groups"]) == 1
    assert [m["id"] for m in report["reused_groups"][0]["entries"]] == ["e1", "e2"]
    assert any(w["id"] == "e3" for w in report["weak_entries"])
    assert all(w["id"] != "e5" for w in report["weak_entries"])
    assert [s["id"] for s in report["stale_entries"]] == ["e1"]
    assert [m["id"] for m in report["missing_totp_entries"]] == ["e3", "e2"]
    assert 0 <= report["score"] < 100
    assert report["rating"] in ("Strong", "Good", "Fair", "Weak")

    # Zero plaintext passwords anywhere in serialized report
    import json
    dumped = json.dumps(report)
    for secret in (shared_pw, weak_pw, strong_pw, "JBSWY3DPEHPK3PXP"):
        assert secret not in dumped

    # Empty vault scores 100 / Strong
    empty_report = core.audit_vault_health(core.PassVault(entries=[]), now_epoch=now)
    assert empty_report["score"] == 100
    assert empty_report["rating"] == "Strong"

    # Bad HMAC key rejected
    with pytest.raises(ValueError):
        core.audit_vault_health(vault, hmac_key=b"short")


def test_kotp1_roundtrip_tamper_and_symlink(tmp_path):
    salt = bytes.fromhex("00112233445566778899aabbccddeeff")
    nonce = bytes.fromhex("102030405060708090a0b0c0")
    vault = core.PassVault(
        entries=[
            core.PassEntry(
                title="GitHub",
                totp_uri="otpauth://totp/GitHub:reaper?secret=JBSWY3DPEHPK3PXP&issuer=GitHub",
            ),
            core.PassEntry(
                title="Proton",
                totp_uri="otpauth://totp/Proton:ops%40example.com?secret=GEZDGNBVGY3TQOJQ&issuer=Proton&algorithm=SHA256&digits=8&period=60",
            ),
            core.PassEntry(
                title="Deleted",
                totp_uri="otpauth://totp/Gone:x?secret=MFRGGZDFMZTWQ2LK",
                deleted=True,
            ),
            core.PassEntry(title="NoTOTP", password="pw"),
        ]
    )
    blob = core.export_totp_ring(vault, "kotp-passphrase", iterations=10_000, salt=salt, nonce=nonce)
    assert blob[:6] == b"KOTP1\x00"
    assert struct.unpack(">I", blob[6:10])[0] == 10_000
    assert blob[10:26] == salt
    assert blob[26:38] == nonce

    # Deterministic output for same inputs
    blob2 = core.export_totp_ring(vault, "kotp-passphrase", iterations=10_000, salt=salt, nonce=nonce)
    assert blob == blob2

    specs = core.import_totp_ring(blob, "kotp-passphrase")
    assert len(specs) == 2
    assert specs[0].issuer == "GitHub"
    assert specs[0].account == "reaper"
    assert specs[0].secret == "JBSWY3DPEHPK3PXP"
    assert specs[1].issuer == "Proton"
    assert specs[1].algorithm == "SHA256"
    assert specs[1].digits == 8
    assert specs[1].period == 60

    # Wrong passphrase fails closed
    with pytest.raises(ValueError):
        core.import_totp_ring(blob, "wrong-pass")
    # Empty passphrase rejected
    with pytest.raises(ValueError):
        core.export_totp_ring(vault, "", iterations=10_000)
    # Tampered header AAD fails
    bad_hdr = bytearray(blob)
    bad_hdr[12] ^= 0x01
    with pytest.raises(ValueError):
        core.import_totp_ring(bytes(bad_hdr), "kotp-passphrase")
    # Tampered ciphertext fails
    bad_ct = bytearray(blob)
    bad_ct[-1] ^= 0xFF
    with pytest.raises(ValueError):
        core.import_totp_ring(bytes(bad_ct), "kotp-passphrase")
    # Wrong magic / truncated fail
    with pytest.raises(ValueError):
        core.import_totp_ring(b"KOTP9\x00" + blob[6:], "kotp-passphrase")
    with pytest.raises(ValueError):
        core.import_totp_ring(blob[:20], "kotp-passphrase")
    # Empty TOTP export rejected
    with pytest.raises(ValueError):
        core.export_totp_ring(core.PassVault(entries=[core.PassEntry(title="None")]), "pw", iterations=10_000)

    # Default iterations == 210_000
    default_blob = core.export_totp_ring(vault, "default-pass")
    assert struct.unpack(">I", default_blob[6:10])[0] == 210_000

    # File save/load mode 0600 and symlink refusal
    out = tmp_path / "ring.kotp"
    core.save_totp_ring_file(out, vault, "file-pass", iterations=10_000)
    assert (out.stat().st_mode & 0o777) == 0o600
    loaded = core.load_totp_ring_file(out, "file-pass")
    assert [s.issuer for s in loaded] == ["GitHub", "Proton"]

    sym = tmp_path / "ring-link.kotp"
    sym.symlink_to(out)
    with pytest.raises(ValueError, match="symlink|unsafe"):
        core.load_totp_ring_file(sym, "file-pass")
    with pytest.raises(ValueError, match="symlink"):
        core.save_totp_ring_file(sym, vault, "file-pass", iterations=10_000)


def test_import_aegis_plain_and_encrypted():
    here = Path(__file__).parent
    plain, secret = (here / "aegis_plain.json").read_bytes(), (here / "aegis_encrypted.json").read_bytes()
    assert not core.import_needs_password(plain) and core.import_needs_password(secret)
    found, notes = core.import_file(plain)
    assert [e.title for e in found] == ["Deno", "SPDX", "Airbnb"]
    assert "Issuu" in notes[0] and "Boeing" in notes[0]
    again, _ = core.import_file(secret, "test")
    assert [e.totp_uri for e in again] == [e.totp_uri for e in found]
    with pytest.raises(core.WrongImportPassword):
        core.import_file(secret, "nope")
    vault = core.PassVault(entries=found)
    assert core.missing_entries(vault, again) == []


def test_import_kdbx_says_what_to_do():
    with pytest.raises(ValueError, match="Android"):
        core.import_file(bytes.fromhex("03d9a29a67fb4bb5") + b"\0" * 20)
