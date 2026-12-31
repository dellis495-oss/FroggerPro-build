# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Host unit tests & cross-protocol vector verification for kaeru_drop_core (KDRP1)."""
import os
from pathlib import Path
import sys
import threading

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_drop_core as drop  # noqa: E402

# Cross-protocol KDRP1 test vector shared verbatim with Android DropCryptoTest.kt
VEC_S_PRIV = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
VEC_R_PRIV = bytes.fromhex("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb")
VEC_S_PUB = bytes.fromhex("8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")
VEC_R_PUB = bytes.fromhex("de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f")
VEC_SS = bytes.fromhex("4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742")
VEC_ENC_KEY = bytes.fromhex("a8d68e530564c2c54b947cb9fc8270d317b0038db70e16d328821d772c8b5032")
VEC_NONCE_PFX = bytes.fromhex("d63f8ed5")
VEC_SAS = "438587"
VEC_PT = "Ryū KaeruDrop KDRP1 cross-OS test vector!".encode("utf-8")
VEC_CT = bytes.fromhex(
    "e825adfee1f77582843341ecd44e6898c6d1173b6ef32c30705576933db6f128"
    "ea3ad4e2071024088024c9cef930f271460bf2df31a23862c166"
)


def test_kdrp1_rfc7748_and_cross_os_vector():
    assert drop.x25519_public_from_private(VEC_S_PRIV) == VEC_S_PUB
    assert drop.x25519_public_from_private(VEC_R_PRIV) == VEC_R_PUB
    ss_a = drop.x25519_shared(VEC_S_PRIV, VEC_R_PUB)
    ss_b = drop.x25519_shared(VEC_R_PRIV, VEC_S_PUB)
    assert ss_a == VEC_SS == ss_b

    keys = drop.derive_session_keys(ss_a, VEC_S_PUB, VEC_R_PUB)
    assert keys.enc_key == VEC_ENC_KEY
    assert keys.nonce_prefix == VEC_NONCE_PFX
    assert keys.sas_code == VEC_SAS

    ct = drop.encrypt_chunk(keys, 0, True, VEC_PT)
    assert ct == VEC_CT
    assert drop.decrypt_chunk(keys, 0, True, VEC_CT) == VEC_PT


def test_gcm_tamper_and_aad_rejection():
    keys = drop.derive_session_keys(VEC_SS, VEC_S_PUB, VEC_R_PUB)
    bad = bytearray(VEC_CT)
    bad[-1] ^= 0x01
    with pytest.raises(drop.DropError):
        drop.decrypt_chunk(keys, 0, True, bytes(bad))
    with pytest.raises(drop.DropError):
        drop.decrypt_chunk(keys, 1, True, VEC_CT)
    with pytest.raises(drop.DropError):
        drop.decrypt_chunk(keys, 0, False, VEC_CT)


def test_uri_roundtrip_and_validation():
    uri = drop.format_drop_uri("192.168.42.7", 47821, VEC_R_PUB, "abc123", name="notes.md", size=512)
    assert uri.startswith("kaerudrop://v1?")
    parsed = drop.parse_drop_uri(uri)
    assert parsed.host == "192.168.42.7"
    assert parsed.port == 47821
    assert parsed.pub_raw == VEC_R_PUB
    assert parsed.session_id == "abc123"
    assert parsed.name == "notes.md"
    assert parsed.size == 512

    with pytest.raises(drop.DropError):
        drop.parse_drop_uri("https://example.com/")
    with pytest.raises(drop.DropError):
        drop.parse_drop_uri("kaerudrop://v1?host=127.0.0.1&port=99999&pub=AA&id=x")


def test_sanitize_filename():
    assert drop.sanitize_filename("../../etc/passwd") == "passwd"
    assert drop.sanitize_filename("C:\\temp\\secret.txt") == "secret.txt"
    assert drop.sanitize_filename("..") == "kaerudrop.bin"


def test_loopback_multi_chunk_transfer(tmp_path):
    src = tmp_path / "payload.bin"
    payload = os.urandom(150_000)  # > 2 chunks at 64 KiB
    src.write_bytes(payload)
    dst_dir = tmp_path / "recv"

    ready = threading.Event()
    port_box = {}
    recv_box = {}
    err_box = {}

    def on_listen(_host, port, pub):
        port_box["port"] = port
        port_box["pub"] = pub
        ready.set()

    def server():
        try:
            recv_box["res"] = drop.receive_one(
                dst_dir, bind_host="127.0.0.1", port=0, on_listening=on_listen, timeout=10.0
            )
        except Exception as exc:
            err_box["exc"] = exc

    t = threading.Thread(target=server, daemon=True)
    t.start()
    assert ready.wait(timeout=5.0)

    sent = drop.send_file(
        "127.0.0.1",
        port_box["port"],
        src,
        expected_receiver_pub=port_box["pub"],
        chunk_size=40_000,
    )
    t.join(timeout=5.0)
    assert "exc" not in err_box
    rec = recv_box["res"]
    assert rec.sas_code == sent.sas_code
    assert rec.sha256 == sent.sha256
    assert rec.size == len(payload)
    assert rec.path.read_bytes() == payload


def test_loopback_empty_file_transfer(tmp_path):
    src = tmp_path / "empty.txt"
    src.write_bytes(b"")
    dst_dir = tmp_path / "recv_empty"
    ready = threading.Event()
    port_box = {}
    recv_box = {}

    def on_listen(_h, p, pub):
        port_box["port"], port_box["pub"] = p, pub
        ready.set()

    t = threading.Thread(
        target=lambda: recv_box.setdefault(
            "res", drop.receive_one(dst_dir, bind_host="127.0.0.1", port=0, on_listening=on_listen, timeout=10.0)
        ),
        daemon=True,
    )
    t.start()
    assert ready.wait(timeout=5.0)
    sent = drop.send_file("127.0.0.1", port_box["port"], src, expected_receiver_pub=port_box["pub"])
    t.join(timeout=5.0)
    assert recv_box["res"].size == 0
    assert recv_box["res"].sha256 == sent.sha256
    assert recv_box["res"].path.read_bytes() == b""


class Receiver:
    """receive_one in a thread; `port` and `pub` are known once it listens."""

    def __init__(self, folder, **kwargs):
        self.result = self.error = None
        ready = threading.Event()

        def listening(_host, port, pub):
            self.port, self.pub = port, pub
            ready.set()

        def run():
            try:
                self.result = drop.receive_one(folder, bind_host="127.0.0.1", port=0, timeout=10.0,
                                               on_listening=listening, **kwargs)
            except Exception as exc:
                self.error = exc

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        assert ready.wait(5.0)


@pytest.fixture
def note(tmp_path):
    path = tmp_path / "Ryū note.txt"
    path.write_text("hello")
    return path


def test_receiver_sees_the_offer_and_can_refuse(tmp_path, note):
    offers = []
    receiver = Receiver(tmp_path / "in", accept=lambda offer: offers.append(offer) or False)
    with pytest.raises(drop.DropError, match="declined"):
        drop.send_file("127.0.0.1", receiver.port, note, expected_receiver_pub=receiver.pub)
    receiver.thread.join(5.0)
    assert (offers[0].name, offers[0].size, len(offers[0].sas_code)) == ("Ryū note.txt", 5, 6)
    assert list((tmp_path / "in").iterdir()) == []


def test_unpinned_sender_must_confirm_and_strangers_do_not_end_the_session(tmp_path, note):
    receiver = Receiver(tmp_path / "in")
    for confirm in (None, lambda code: False):
        with pytest.raises(drop.DropError, match="not confirmed"):
            drop.send_file("127.0.0.1", receiver.port, note, confirm_sas=confirm)
    with drop.socket.create_connection(("127.0.0.1", receiver.port)) as stray:
        stray.sendall(b"GET / HTTP/1.1\r\n\r\n")
    codes = []
    sent = drop.send_file("127.0.0.1", receiver.port, note, confirm_sas=lambda code: codes.append(code) or True)
    receiver.thread.join(5.0)
    assert receiver.error is None
    assert receiver.result.name == "Ryū note.txt"
    assert codes == [sent.sas_code] == [receiver.result.sas_code]


def test_sender_key_is_fixed_before_the_receiver_answers(tmp_path):
    receiver = Receiver(tmp_path / "in")
    first, second = drop.generate_keypair()[1], drop.generate_keypair()[1]
    with drop.socket.create_connection(("127.0.0.1", receiver.port), timeout=3) as conn:
        drop.send_frame(conn, drop.MSG_COMMIT, drop.PROTOCOL_MAGIC + drop.commitment(first))
        assert drop.recv_frame(conn)[0] == drop.MSG_HELLO_RECEIVER
        drop.send_frame(conn, drop.MSG_HELLO_SENDER, drop.PROTOCOL_MAGIC + second + b"\0")
        assert drop.recv_frame(conn)[0] == drop.MSG_ERROR


def test_received_bytes_never_exceed_the_announced_size(tmp_path, note, monkeypatch):
    receiver = Receiver(tmp_path / "in")
    dumps = drop.json.dumps
    monkeypatch.setattr(drop.json, "dumps", lambda obj: dumps({**obj, "size": 2} if "size" in obj else obj))
    with pytest.raises((drop.DropError, OSError)):
        drop.send_file("127.0.0.1", receiver.port, note, expected_receiver_pub=receiver.pub)
    receiver.thread.join(5.0)
    assert "More data" in str(receiver.error)
    assert list((tmp_path / "in").iterdir()) == []


def test_only_local_peers():
    for ip in ("192.168.1.4", "10.0.0.9", "172.20.1.1", "169.254.3.4", "100.80.1.2", "127.0.0.1", "fe80::1", "fd00::1"):
        assert drop.is_local_peer(ip), ip
    for ip in ("8.8.8.8", "172.32.0.1", "100.128.0.1", "2001:4860:4860::8888", "::ffff:8.8.8.8"):
        assert not drop.is_local_peer(ip), ip


def test_names_and_addresses():
    assert drop.sanitize_filename("a\nb\0.txt") == "ab.txt"
    assert drop.sanitize_filename(".bashrc") == "bashrc"
    long = drop.sanitize_filename("ū" * 300 + ".txt")
    assert len(long.encode()) <= 200 and long.endswith(".txt")
    assert drop.pick_lan_addresses([("lo", "127.0.0.1"), ("rmnet0", "10.44.1.2"), ("tun0", "10.8.0.2"),
                                    ("wlan0", "192.168.1.5"), ("docker0", "172.17.0.1")]) == ["192.168.1.5", "10.8.0.2"]


def test_parse_drop_uri_does_not_double_unquote_name():
    _, pub = drop.generate_keypair()
    uri = drop.format_drop_uri("192.168.1.2", 47821, pub, "abc123", name="report%20100%.txt")
    parsed = drop.parse_drop_uri(uri)
    assert parsed.name == "report%20100%.txt"


def test_airgap_kqr1_file_roundtrip(tmp_path):
    src = tmp_path / "handoff.txt"
    payload = "Ryū air-gapped handoff payload\n".encode("utf-8") * 40
    src.write_bytes(payload)
    frames = drop.encode_airgap_file(src, passphrase="drop-airgap-passphrase", chunk_bytes=200)
    assert len(frames) >= 2
    assert all(f.startswith("KQR1|") for f in frames)
    with pytest.raises(drop.DropError):
        drop.decode_airgap_frames(frames)
    verified = drop.decode_airgap_frames(list(reversed(frames)), passphrase="drop-airgap-passphrase")
    assert verified.data == payload
    assert verified.filename == "handoff.txt"
    assert verified.encrypted
    saved = drop.save_airgap_payload(verified, tmp_path / "out")
    assert saved.read_bytes() == payload


def test_airgap_kqa1_multi_file_roundtrip(tmp_path):
    f1 = tmp_path / "one.txt"
    f2 = tmp_path / "two.bin"
    f1.write_text("first air-gap file\n", encoding="utf-8")
    f2.write_bytes(bytes(range(0, 64)))
    frames = drop.encode_airgap_archive([f1, f2], passphrase="multi-file-passphrase", chunk_bytes=128)
    assert len(frames) >= 2
    with pytest.raises(drop.DropError):
        drop.decode_airgap_archive(frames)
    entries = drop.decode_airgap_archive(list(reversed(frames)), passphrase="multi-file-passphrase")
    assert [e.name for e in entries] == ["one.txt", "two.bin"]
    paths = drop.save_airgap_archive(entries, tmp_path / "extracted")
    assert paths[0].read_text(encoding="utf-8") == "first air-gap file\n"
    assert paths[1].read_bytes() == bytes(range(0, 64))

    sym = tmp_path / "link.txt"
    sym.symlink_to(f1)
    with pytest.raises(drop.DropError, match="regular file"):
        drop.encode_airgap_archive([sym])


# Shared Python <-> Kotlin KCV1 test vector (pinned verbatim with CoverCarrierTest.kt)
VEC_KCV1_COVER_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQ21EAAAImAT/Khul4AAAAAElFTkSuQmCC"
)
VEC_KCV1_CARRIER_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQ21EAAAImAT/Khul4AAAAkGthRXJLQ1Yx"
    "AAAnEAARIjNEVWZ3iJmqu8zd7v8QIDBAUGBwgJCgsMCgvYqHkQLkG35zyopV4qVJOQLsJXbNtlDnQrC9aLKXkO3IKrzT"
    "16VNRt4drn4jouKXdV7qshjL2w87fLSxNLcfhY0uZRDb5C1dx4VZRpO94LfYtmSbyAEi+Ox+2GPS9YWosPzSZcma0o1j"
    "O3m8JGLhAAAAAElFTkSuQmCC"
)
VEC_KCV1_PAYLOAD_SHA = "acc812d8b7d5effe18a18d547417aaefbeae825dba9ba739bb1bb9cd07211391"
VEC_KCV1_CARRIER_SHA = "6509dde388acd097cb3b31cbed67abbd9bbf0a9d496a1cce992500f2c85e4cee"


def test_kcv1_png_cover_carrier_shared_vector_and_security(tmp_path):
    import base64
    import stat as _stat
    import struct
    import zlib

    cover = base64.b64decode(VEC_KCV1_COVER_B64)
    expected_carrier = base64.b64decode(VEC_KCV1_CARRIER_B64)
    payload = b"Ryu KaeruDrop KCV1 PNG cover carrier vector!"
    salt = bytes.fromhex("00112233445566778899aabbccddeeff")
    nonce = bytes.fromhex("102030405060708090a0b0c0")

    packed = drop.pack_cover_png(
        cover, payload, "kcv1-test-pass",
        filename="secret.txt", salt=salt, nonce=nonce, iterations=10_000,
    )
    assert packed == expected_carrier

    # Confirm kaEr sits strictly before IEND and no trailing bytes exist
    chunks = drop._iter_png_chunks(packed)
    assert [c[0] for c in chunks] == [b"IHDR", b"IDAT", b"kaEr", b"IEND"]

    unpacked = drop.unpack_cover_png(expected_carrier, "kcv1-test-pass")
    assert unpacked.filename == "secret.txt"
    assert unpacked.data == payload
    assert unpacked.payload_sha256 == VEC_KCV1_PAYLOAD_SHA
    assert unpacked.cover_sha256 == VEC_KCV1_CARRIER_SHA
    assert unpacked.iterations == 10_000

    # Fail-closed checks
    with pytest.raises(drop.DropError, match="authentication"):
        drop.unpack_cover_png(expected_carrier, "wrong-pass")
    with pytest.raises(drop.DropError, match="No KCV1"):
        drop.unpack_cover_png(cover, "kcv1-test-pass")
    with pytest.raises(drop.DropError, match="Trailing garbage"):
        drop.unpack_cover_png(expected_carrier + b"\x00", "kcv1-test-pass")
    with pytest.raises(drop.DropError, match="already contains"):
        drop.pack_cover_png(expected_carrier, payload, "p", iterations=10_000)
    with pytest.raises(drop.DropError, match="Unsafe"):
        drop.pack_cover_png(cover, payload, "p", filename="../evil.txt", iterations=10_000)
    with pytest.raises(drop.DropError, match="limit"):
        drop.pack_cover_png(cover, b"x" * (drop.MAX_COVER_PAYLOAD_BYTES + 1), "p", iterations=10_000)

    # Corrupt CRC rejected
    bad_crc = bytearray(expected_carrier)
    bad_crc[-16] ^= 0x01
    with pytest.raises(drop.DropError, match="CRC-32"):
        drop.unpack_cover_png(bytes(bad_crc), "kcv1-test-pass")

    # Duplicate kaEr chunk rejected
    extra_data = b"\x00" * 40
    extra_chunk = struct.pack(">I", len(extra_data)) + b"kaEr" + extra_data + struct.pack(
        ">I", zlib.crc32(b"kaEr" + extra_data) & 0xFFFFFFFF
    )
    dup_png = expected_carrier[:-12] + extra_chunk + expected_carrier[-12:]
    with pytest.raises(drop.DropError, match="Duplicate"):
        drop.unpack_cover_png(dup_png, "kcv1-test-pass")

    # File-level O_NOFOLLOW + 0600 atomic write check
    cover_f = tmp_path / "cover.png"
    payload_f = tmp_path / "msg.txt"
    out_f = tmp_path / "carrier.png"
    cover_f.write_bytes(cover)
    payload_f.write_bytes(payload)
    saved = drop.pack_cover_png_files(cover_f, payload_f, out_f, "file-pass", iterations=10_000)
    assert _stat.S_IMODE(saved.stat().st_mode) == 0o600

    verified, extracted = drop.unpack_cover_png_file(saved, tmp_path / "extracted", "file-pass")
    assert verified.data == payload and verified.filename == "msg.txt"
    assert _stat.S_IMODE(extracted.stat().st_mode) == 0o600
    assert extracted.read_bytes() == payload

    sym = tmp_path / "sym.png"
    sym.symlink_to(cover_f)
    with pytest.raises(drop.DropError, match="regular file"):
        drop.pack_cover_png_files(sym, payload_f, tmp_path / "out2.png", "p", iterations=10_000)
    with pytest.raises(drop.DropError, match="symlink"):
        drop.pack_cover_png_files(cover_f, payload_f, sym, "p", iterations=10_000)
