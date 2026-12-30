# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Host unit tests & cross-OS vector verification for kaeru_qr_stream (KQR1)."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_qr_stream as qs  # noqa: E402

VEC_PT = "Ryū KQR1 cross-OS test vector!\x00".encode("utf-8") + bytes(range(128, 200))
VEC_PAYLOAD_SHA = "e81e0e17036bbadff7a245e936b073f8264d5a3fb32a5cc82ff5338022a773ee"

VEC_PLAIN_ENV_SHA = "8bf6f203c112fe8471a3e12287fbbc7448fdf5e83b6ef587a51492fee42da97a"
VEC_PLAIN_FRAMES = [
    "KQR1|0123456789abcdef|1/4|049a7b8a|8bf6f203c112fe84|S1FFMAALcnl1X3ZlYy5iaW4AAABo6B4OFwNrut_3okXpNrBz-CZNWj-zKlzIL_Uz",
    "KQR1|0123456789abcdef|2/4|6c864acb|8bf6f203c112fe84|gCKnc-5SecWrIEtRUjEgY3Jvc3MtT1MgdGVzdCB2ZWN0b3IhAICBgoOEhYaHiImK",
    "KQR1|0123456789abcdef|3/4|f9377143|8bf6f203c112fe84|i4yNjo-QkZKTlJWWl5iZmpucnZ6foKGio6SlpqeoqaqrrK2ur7CxsrO0tba3uLm6",
    "KQR1|0123456789abcdef|4/4|b90556a3|8bf6f203c112fe84|u7y9vr_AwcLDxMXGxw",
]

VEC_ENC_ENV_SHA = "89dfc1750bd30635c3c0242fb6a92fd1e947eba73eb144288d31df474b0d4bc7"
VEC_ENC_SALT = bytes.fromhex("00112233445566778899aabbccddeeff")
VEC_ENC_NONCE = bytes.fromhex("0102030405060708090a0b0c")
VEC_ENC_PASS = "correct-horse-ryu-battery"
VEC_ENC_FRAMES = [
    "KQR1|fedcba9876543210|1/4|ecffc433|89dfc1750bd30635|S1FFMQAAJxAAESIzRFVmd4iZqrvM3e7_AQIDBAUGBwgJCgsMAAAAsW-l5FqUhkijmt2sRiwYEBi2D2ESzXCJOA",
    "KQR1|fedcba9876543210|2/4|6f9eaf72|89dfc1750bd30635|AMsRrYjsaTbD_EWTGBlxnLwHeGU1594QSXndAgoOjZZ2HLhILWP1ybCUQ057U22uVT6pT2Eg3S2OM5faTtYrsg",
    "KQR1|fedcba9876543210|3/4|c54703ad|89dfc1750bd30635|aJy9zNfavvPKnWx0cssAVV0-pJrGw1fPZ35gGZPbElkUICb7PmHIzcossvALPTbeCahy9DF6-yZnxvySMC-e2Q",
    "KQR1|fedcba9876543210|4/4|b82b8a4d|89dfc1750bd30635|pow7AzEWu65rXD-mnw0JB2myOchiqJn9iw",
]


def test_cross_os_plain_vector_exact():
    frames = qs.encode_stream(VEC_PT, filename="ryu_vec.bin", chunk_bytes=48, transfer_id="0123456789abcdef")
    assert frames == VEC_PLAIN_FRAMES
    # Out-of-order + duplicate tolerant
    asm = qs.StreamReassembler()
    assert asm.add_frame(frames[2]).status == "ACCEPTED"
    assert asm.add_frame(frames[2]).status == "DUPLICATE"
    assert asm.add_frame(frames[0]).status == "ACCEPTED"
    assert not asm.is_complete
    assert asm.missing_indices == [2, 4]
    asm.add_frame(frames[3])
    assert asm.add_frame(frames[1]).complete
    res = asm.assemble()
    assert res.filename == "ryu_vec.bin"
    assert res.data == VEC_PT
    assert res.payload_sha256 == VEC_PAYLOAD_SHA
    assert res.envelope_sha256 == VEC_PLAIN_ENV_SHA
    assert not res.encrypted
    assert res.total_chunks == 4


def test_cross_os_encrypted_vector_exact():
    frames = qs.encode_stream(
        VEC_PT,
        filename="secret_note.bin",
        chunk_bytes=64,
        transfer_id="fedcba9876543210",
        passphrase=VEC_ENC_PASS,
        salt=VEC_ENC_SALT,
        nonce=VEC_ENC_NONCE,
        iterations=10000,
    )
    assert frames == VEC_ENC_FRAMES
    res = qs.decode_stream(list(reversed(frames)), passphrase=VEC_ENC_PASS)
    assert res.filename == "secret_note.bin"
    assert res.data == VEC_PT
    assert res.payload_sha256 == VEC_PAYLOAD_SHA
    assert res.envelope_sha256 == VEC_ENC_ENV_SHA
    assert res.encrypted

    with pytest.raises(qs.QrStreamError, match="Passphrase required"):
        qs.decode_stream(frames)
    with pytest.raises(qs.QrStreamError, match="Decryption failed"):
        qs.decode_stream(frames, passphrase="wrong-password")


def test_fail_closed_tamper_crc_and_conflict():
    frames = list(VEC_PLAIN_FRAMES)
    # 1. Tampered payload byte breaks CRC
    bad_crc = frames[0][:-1] + ("A" if frames[0][-1] != "A" else "B")
    with pytest.raises(qs.QrStreamError):
        qs.parse_frame(bad_crc)

    # 2. Valid CRC on mutated chunk breaks SHA-256 prefix / payload SHA-256
    parsed = qs.parse_frame(frames[0])
    mutated = bytearray(parsed.data)
    mutated[-1] ^= 0x01
    forged_frame = (
        f"KQR1|{parsed.transfer_id}|{parsed.index}/{parsed.total}|"
        f"{qs.crc32_hex(bytes(mutated))}|{parsed.sha256_prefix}|{qs.b64url_encode(bytes(mutated))}"
    )
    with pytest.raises(qs.QrStreamError, match="prefix"):
        qs.decode_stream([forged_frame, frames[1], frames[2], frames[3]])

    # 3. Conflicting duplicate chunk rejected
    asm = qs.StreamReassembler()
    asm.add_frame(frames[0])
    with pytest.raises(qs.QrStreamError, match="Conflicting data"):
        asm.add_frame(forged_frame)

    # 4. Conflicting transfer_id rejected
    with pytest.raises(qs.QrStreamError, match="Conflicting transfer_id"):
        asm.add_frame(VEC_ENC_FRAMES[0])


def test_bounds_and_filename_safety():
    for bad_name in ("../evil", "a/b", "a\\b", ".hidden", "..", "", "bad\x00.txt", "a\u202eb.txt"):
        with pytest.raises(qs.QrStreamError):
            qs.validate_filename(bad_name)
    assert qs.sanitize_filename("../../secret.txt") == "secret.txt"
    assert qs.sanitize_filename(".bashrc") == "bashrc"

    with pytest.raises(qs.QrStreamError, match="exceeds maximum"):
        qs.encode_stream(b"x" * (qs.MAX_PAYLOAD_BYTES + 1), filename="big.bin")
    with pytest.raises(qs.QrStreamError, match="exceeds maximum"):
        qs.encode_stream(b"a" * 70_000, filename="many.bin", chunk_bytes=32)

    # Non-canonical leading zeros & padding rejected
    with pytest.raises(qs.QrStreamError):
        qs.parse_frame("KQR1|0123456789abcdef|01/4|049a7b8a|8bf6f203c112fe84|S1FF")
    with pytest.raises(qs.QrStreamError):
        qs.parse_frame(VEC_PLAIN_FRAMES[3] + "==")


def test_write_received_payload_no_overwrite_no_symlink(tmp_path):
    res = qs.decode_stream(VEC_PLAIN_FRAMES)
    p1 = qs.write_received_payload(res, tmp_path)
    p2 = qs.write_received_payload(res, tmp_path)
    assert p1.name == "ryu_vec.bin"
    assert p2.name == "ryu_vec (2).bin"
    assert p1.read_bytes() == VEC_PT
    assert p2.read_bytes() == VEC_PT

    sym_dir = tmp_path / "sym"
    sym_dir.symlink_to(tmp_path)
    with pytest.raises(qs.QrStreamError, match="symlink"):
        qs.write_received_payload(res, sym_dir)


def test_is_qr_stream_frame_and_empty_payload():
    assert qs.is_qr_stream_frame(VEC_PLAIN_FRAMES[0])
    assert not qs.is_qr_stream_frame("https://example.com")
    empty_frames = qs.encode_stream(b"", filename="empty.bin", transfer_id="aaaabbbbccccdddd")
    res = qs.decode_stream(empty_frames)
    assert res.data == b""
    assert res.filename == "empty.bin"


def test_qrencode_zbarimg_roundtrip_if_available():
    if not (shutil.which("qrencode") and shutil.which("zbarimg")):
        pytest.skip("qrencode or zbarimg not installed")
    png = qs.render_frame_png_bytes(VEC_PLAIN_FRAMES[0], module_px=4)
    done = subprocess.run(
        ["zbarimg", "--raw", "-q", "-"],
        input=png,
        capture_output=True,
        check=False,
        timeout=5.0,
    )
    if done.returncode != 0:
        pytest.skip("zbarimg stdin mode unavailable")
    decoded = done.stdout.decode("utf-8").strip()
    assert decoded == VEC_PLAIN_FRAMES[0]


VEC_KQA1_SHA = "a115e959f5f7a3f7b8b9c28219312e6c318ef8644cd5b13192cdb791e6bb53eb"
VEC_KQA1_B64 = (
    "S1FBMQACAAlhbHBoYS50eHQAAAAS_MGJu6GjSUxGOC-wFVBXmbeA1p-W_uf2fKi1kay8-CZSecWrIEtRQTEgZW50cnkgMQoA"
    "CGJldGEuYmluAAAABqHYdI0NvgyfT2dpNG57FPjFfL1jbvQN1AohuW1-eKo5AAF_gP7_"
)
VEC_KQA1_FRAMES = [
    "KQR1|1122334455667788|1/2|1981ef0d|2ce2dd0964a2f133|S1FFMAAJcGFjay5rcWExAAAAe6EV6Vn196P3uLnCghkxLmwxjvhkTNWxMZLNt5Hmu1PrS1FBMQACAAlhbHBoYS50eHQAAAAS_MGJu6GjSUxGOC-wFVBXmbeA1p-W_uf2",
    "KQR1|1122334455667788|2/2|d9b9c650|2ce2dd0964a2f133|fKi1kay8-CZSecWrIEtRQTEgZW50cnkgMQoACGJldGEuYmluAAAABqHYdI0NvgyfT2dpNG57FPjFfL1jbvQN1AohuW1-eKo5AAF_gP7_",
]


def test_kqa1_archive_cross_os_vector_and_validation(tmp_path):
    files = [
        ("alpha.txt", "Ryū KQA1 entry 1\n".encode("utf-8")),
        ("beta.bin", bytes([0x00, 0x01, 0x7F, 0x80, 0xFE, 0xFF])),
    ]
    blob = qs.pack_archive(files)
    assert qs.is_archive_payload(blob)
    assert qs.sha256_hex(blob) == VEC_KQA1_SHA
    assert qs.b64url_encode(blob) == VEC_KQA1_B64

    frames = qs.encode_archive_stream(files, archive_name="pack.kqa1", chunk_bytes=96, transfer_id="1122334455667788")
    assert frames == VEC_KQA1_FRAMES
    entries = qs.decode_archive_stream(list(reversed(frames)))
    assert [(e.name, e.data) for e in entries] == files
    assert entries[0].sha256 == "fcc189bba1a3494c46382fb015505799b780d69f96fee7f67ca8b591acbcf826"
    assert entries[1].sha256 == "a1d8748d0dbe0c9f4f6769346e7b14f8c57cbd636ef40dd40a21b96d7e78aa39"

    # Safe extract (no overwrite, no symlink)
    out = tmp_path / "kqa_out"
    written = qs.write_archive_entries(entries, out)
    assert [p.name for p in written] == ["alpha.txt", "beta.bin"]
    assert written[1].read_bytes() == files[1][1]
    sym = tmp_path / "sym"
    sym.symlink_to(out)
    with pytest.raises(qs.QrStreamError, match="symlink"):
        qs.write_archive_entries(entries, sym)

    # Reject empty, duplicate, traversal, >64 files, >MAX_PAYLOAD_BYTES
    with pytest.raises(qs.QrStreamError):
        qs.pack_archive([])
    with pytest.raises(qs.QrStreamError, match="Duplicate"):
        qs.pack_archive([("a.txt", b"1"), ("A.txt", b"2")])
    with pytest.raises(qs.QrStreamError):
        qs.pack_archive([("../escape.txt", b"x")])
    with pytest.raises(qs.QrStreamError, match="maximum 64"):
        qs.pack_archive([(f"f{i}.txt", b"x") for i in range(65)])
    with pytest.raises(qs.QrStreamError, match="exceeds maximum"):
        qs.pack_archive([("big.bin", b"x" * qs.MAX_PAYLOAD_BYTES)])

    # Reject tamper, truncation, trailing bytes
    bad_blob = bytearray(blob)
    bad_blob[-1] ^= 0x01
    with pytest.raises(qs.QrStreamError, match="SHA-256 mismatch"):
        qs.unpack_archive(bytes(bad_blob))
    with pytest.raises(qs.QrStreamError):
        qs.unpack_archive(blob[:-1])
    with pytest.raises(qs.QrStreamError, match="Trailing"):
        qs.unpack_archive(blob + b"\x00")


def test_resumable_session_save_load_and_tamper_rejection(tmp_path):
    asm = qs.StreamReassembler()
    asm.add_frame(VEC_PLAIN_FRAMES[2])
    asm.add_frame(VEC_PLAIN_FRAMES[0])
    sess_file = tmp_path / "kqr.session.json"
    qs.save_session(asm, sess_file)
    assert (sess_file.stat().st_mode & 0o777) == 0o600

    # Resume from saved partial state -> finish transfer
    restored = qs.load_session(sess_file)
    assert restored.transfer_id == "0123456789abcdef"
    assert restored.total == 4
    assert restored.missing_indices == [2, 4]
    restored.add_frame(VEC_PLAIN_FRAMES[1])
    assert restored.add_frame(VEC_PLAIN_FRAMES[3]).complete
    verified = restored.assemble()
    assert verified.data == VEC_PT
    assert verified.payload_sha256 == VEC_PAYLOAD_SHA

    # Symlink refusal
    sym = tmp_path / "sym.json"
    sym.symlink_to(sess_file)
    with pytest.raises(qs.QrStreamError):
        qs.load_session(sym)
    with pytest.raises(qs.QrStreamError, match="symlink"):
        qs.save_session(asm, sym)

    # Empty session rejected
    with pytest.raises(qs.QrStreamError, match="empty"):
        qs.save_session(qs.StreamReassembler(), tmp_path / "empty.json")

    # Tampered chunk CRC inside JSON rejected fail-closed
    raw_json = sess_file.read_text(encoding="utf-8")
    tampered_crc = raw_json.replace("049a7b8a", "deadbeef")
    with pytest.raises(qs.QrStreamError, match="CRC-32"):
        qs.load_session_json(tampered_crc)

    # Mismatched header transfer_id rejected fail-closed
    tampered_tid = raw_json.replace('"transfer_id":"0123456789abcdef"', '"transfer_id":"aaaaaaaaaaaaaaaa"')
    with pytest.raises(qs.QrStreamError, match="mismatch"):
        qs.load_session_json(tampered_tid)
