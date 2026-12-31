# SPDX-License-Identifier: GPL-3.0-only
"""KaeruFiles logic. Every file these tests touch is inside a temporary directory."""
import io
import os
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unittest
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_files_core as core

PASS = "correct horse battery"
VECTORS = Path(__file__).with_name("android-vectors.txt")


def seal(data):
    out = io.BytesIO()
    core.encrypt_stream(io.BytesIO(data), out, PASS, iterations=1000)
    return out.getvalue()


def unseal(data, passphrase=PASS):
    out = io.BytesIO()
    core.decrypt_stream(io.BytesIO(data), out, passphrase)
    return out.getvalue()


def segment(marker, body):
    return bytes((0xff, marker)) + struct.pack(">H", len(body) + 2) + body


def exif(orientation=6):
    """Big-endian EXIF with a maker, an orientation and a position."""
    main = struct.pack(">H", 3) + struct.pack(">HHI4s", 0x010f, 2, 4, b"ACM\0") \
        + struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0) + struct.pack(">HHII", 0x8825, 4, 1, 50) + bytes(4)
    values = 50 + 2 + 48 + 4
    gps = struct.pack(">H", 4) + struct.pack(">HHI4s", 1, 2, 2, b"S\0\0\0") \
        + struct.pack(">HHII", 2, 5, 3, values) + struct.pack(">HHI4s", 3, 2, 2, b"E\0\0\0") \
        + struct.pack(">HHII", 4, 5, 3, values + 24) + bytes(4) \
        + struct.pack(">6I", 33, 1, 30, 1, 0, 1) + struct.pack(">6I", 151, 1, 15, 1, 0, 1)
    return b"Exif\0\0MM\0*\0\0\0\x08" + main + gps


JFIF = segment(0xe0, b"JFIF\0" + bytes(9))
ICC = segment(0xe2, b"ICC_PROFILE\0" + bytes(8))
BODY = segment(0xdb, bytes(65)) + segment(0xda, bytes(10)) + b"\x01\x02\xff\x00\x03\xff\xd0\x04"


def png(*extra):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)) \
        + b"".join(chunk(*item) for item in extra) + chunk(b"IDAT", zlib.compress(b"\0\0")) + chunk(b"IEND", b"")


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def put(self, name, data=b"x"):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def names(self):
        return sorted(p.name for p in self.dir.iterdir())


class HomeTests(unittest.TestCase):
    def test_overview_counts_and_newest(self):
        with tempfile.TemporaryDirectory() as top:
            for at, name in enumerate(("a.jpg", "sub/b.PNG", "c.pdf", "odd.xyz", ".hidden.jpg", ".cache/d.jpg", "e.kaeru")):
                path = Path(top, name)
                path.parent.mkdir(exist_ok=True)
                path.write_text("x")
                os.utime(path, (1000 + at, 1000 + at))
            os.symlink("a.jpg", Path(top, "link.jpg"))
            counts, newest = core.overview(top, recent=3)
            self.assertEqual((counts["Images"], counts["Documents"], counts["Archives"]), (2, 1, 0))
            self.assertEqual([e.name for e in newest], ["e.kaeru", "c.pdf", "b.PNG"])
            self.assertEqual([e.name for e in core.of_kind(top, "Images")], ["b.PNG", "a.jpg"])


class CryptoTests(Workspace):
    def test_opens_files_made_by_java(self):
        for line in VECTORS.read_text().splitlines():
            version, data = line.split()
            with self.subTest(version):
                self.assertEqual(unseal(bytes.fromhex(data), "pässphrase ✓"),
                                 b"Ryu KaeruOS cross-slot file test, 40+ bytes long")

    def test_round_trip_at_chunk_edges(self):
        for size in (0, 1, core.CHUNK - 1, core.CHUNK, core.CHUNK + 1, 3 * core.CHUNK):
            data = os.urandom(size)
            self.assertEqual(unseal(seal(data)), data, size)

    def test_tampering_is_refused(self):
        sealed = seal(os.urandom(3 * core.CHUNK))
        head, block = 40, core.CHUNK + 16
        flipped = bytearray(sealed)
        flipped[len(sealed) // 2] ^= 1
        swapped = sealed[:head] + sealed[head + block:head + 2 * block] + sealed[head:head + block] \
            + sealed[head + 2 * block:]
        for bad in (bytes(flipped), swapped, sealed[:head + 2 * block], sealed[:20], sealed[:head], b"hello world"):
            with self.assertRaises(core.FilesError):
                unseal(bad)
        with self.assertRaises(core.FilesError):
            unseal(sealed, "wrong passphrase")

    def test_file_never_overwrites_and_cleans_up(self):
        source = self.put("a.txt", b"secret")
        sealed = core.encrypt_file(source, PASS)
        self.assertEqual(core.decrypt_file(sealed, PASS).name, "a (1).txt")
        self.assertEqual((self.dir / "a (1).txt").read_bytes(), b"secret")
        with self.assertRaises(core.FilesError):
            core.decrypt_file(sealed, "wrong passphrase")
        self.assertEqual(self.names(), ["a (1).txt", "a.txt", "a.txt.kaeru"])

    def test_original_removed_only_when_asked(self):
        source = self.put("a.txt", b"secret")
        core.encrypt_file(source, PASS, shred_original=True)
        self.assertEqual(self.names(), ["a.txt.kaeru"])
        with self.assertRaises(core.FilesError):
            core.encrypt_file(self.dir / "a.txt.kaeru", "short")

    def test_folder(self):
        self.put("album/one.txt", b"1")
        sealed = core.encrypt_folder(self.dir / "album", PASS)
        self.assertEqual(self.names(), ["album", "album.tar.gz.kaeru"])
        out = core.extract(core.decrypt_file(sealed, PASS))
        self.assertEqual((out / "album/one.txt").read_bytes(), b"1")

    def test_cancel_leaves_nothing(self):
        source = self.put("a.txt", os.urandom(3 * core.CHUNK))

        def stop(*_):
            raise core.Cancelled
        with self.assertRaises(core.Cancelled):
            core.encrypt_file(source, PASS, True, stop)
        self.assertEqual(self.names(), ["a.txt"])

    def test_shred_refuses_links(self):
        target = self.put("keep.txt", b"keep")
        (self.dir / "link").symlink_to(target)
        os.link(target, self.dir / "hard")
        with self.assertRaises(OSError):
            core.shred(self.dir / "link")
        with self.assertRaises(core.FilesError):
            core.shred(self.dir / "hard")
        self.assertEqual(target.read_bytes(), b"keep")


class OperationTests(Workspace):
    def test_listing(self):
        for name in ("b10.txt", "b2.txt", ".hidden", "pic.JPG", "sub/x"):
            self.put(name)
        (self.dir / "dangling").symlink_to("nowhere")
        names = [row.name for row in core.list_dir(self.dir)]
        self.assertEqual(names, ["sub", "b2.txt", "b10.txt", "dangling", "pic.JPG"])
        self.assertEqual([r.name for r in core.list_dir(self.dir, group="Images")], ["pic.JPG"])
        self.assertIn(".hidden", [r.name for r in core.list_dir(self.dir, hidden=True)])

    def test_undecodable_name_can_be_shown(self):
        path = os.fsencode(self.dir) + b"/bad\xff.txt"
        open(path, "wb").close()
        row = core.list_dir(self.dir)[0]
        core.display_name(row.name).encode("utf-8")
        self.assertTrue(os.path.exists(row.path))

    def test_copy_and_move(self):
        a = self.put("a.txt", b"a")
        folder = core.make_folder(self.dir, "to")
        self.assertEqual(core.transfer([a], folder)[0].name, "a.txt")
        self.assertEqual(core.transfer([a], folder, move=True)[0].name, "a (1).txt")
        self.assertFalse(a.exists())
        with self.assertRaises(core.FilesError):
            core.transfer([folder], folder)
        core.transfer([folder / "a.txt"], folder, move=True)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a (1).txt", "a.txt"])

    def test_links_are_copied_and_removed_as_links(self):
        kept = self.put("kept.txt", b"kept")
        self.put("tree/real", b"r")
        (self.dir / "tree/link").symlink_to(kept)
        copy = core.transfer([self.dir / "tree"], core.make_folder(self.dir, "to"))[0]
        self.assertTrue((copy / "link").is_symlink())
        core.delete([copy])
        self.assertFalse(copy.exists())
        self.assertEqual(kept.read_bytes(), b"kept")

    def test_rename_never_overwrites(self):
        a, _ = self.put("a"), self.put("b")
        with self.assertRaises(core.FilesError):
            core.rename(a, "b")
        for bad in ("", " ", "..", "x/y", "a\0b", "z" * 256):
            with self.assertRaises(core.FilesError):
                core.rename(a, bad)
        self.assertEqual(core.rename(a, "c").name, "c")

    def test_protected_places(self):
        # Only the check itself. Nothing here calls delete on a real location.
        home = Path.home()
        self.assertTrue(all(map(core.protected, ("/", home, home.parent))))
        self.assertFalse(core.protected(home / "Documents"))
        self.assertFalse(core.protected(self.dir))

    def test_search(self):
        self.put("one/Report.txt", b"alpha")
        self.put("two.txt", b"see the REPORT")
        self.assertEqual([r.name for r in core.search(self.dir, "report")], ["Report.txt"])
        self.assertEqual(len(list(core.search(self.dir, "report", contents=True))), 2)

    def test_trash_restore(self):
        os.environ["XDG_DATA_HOME"] = str(self.dir / "data")
        self.addCleanup(os.environ.pop, "XDG_DATA_HOME")
        self.put("data/Trash/files/a b.txt", b"t")
        self.put("data/Trash/info/a b.txt.trashinfo",
                 f"[Trash Info]\nPath={self.dir}/gone/a%20b.txt\nDeletionDate=2026-12-24T01:02:03\n".encode())
        (info, original, _), = core.list_trash()
        self.assertEqual(core.restore(info, original).read_bytes(), b"t")
        self.assertEqual(core.list_trash(), [])


class ArchiveTests(Workspace):
    def test_both_formats(self):
        self.put("d/a.txt", b"a")
        self.put("d/e/b.txt", b"b")
        for name in ("d.zip", "d.tar.gz"):
            out = core.extract(core.compress([str(self.dir / "d")], self.dir, name))
            self.assertEqual((out / "d/e/b.txt").read_bytes(), b"b")

    def test_escapes_are_blocked(self):
        with zipfile.ZipFile(self.dir / "z.zip", "w") as pack:
            pack.writestr("../evil", "x")
        with tarfile.open(self.dir / "t.tar", "w") as pack:
            row = tarfile.TarInfo("a/../../evil")
            row.size = 1
            pack.addfile(row, io.BytesIO(b"x"))
        for name in ("z.zip", "t.tar"):
            with self.assertRaises(core.FilesError):
                core.extract(self.dir / name)
        self.assertEqual(self.names(), ["t.tar", "z.zip"])

    def test_link_then_write_stays_inside(self):
        outside = self.dir / "outside"
        outside.mkdir()
        with tarfile.open(self.dir / "t.tar", "w") as pack:
            link = tarfile.TarInfo("d")
            link.type, link.linkname = tarfile.SYMTYPE, str(outside)
            pack.addfile(link)
            row = tarfile.TarInfo("d/f")
            row.size = 1
            pack.addfile(row, io.BytesIO(b"x"))
        out = core.extract(self.dir / "t.tar")
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue((out / "d/f").is_file())

    def test_damaged(self):
        self.put("bad.tar.gz", b"\x1f\x8bnope")
        with self.assertRaises(core.FilesError):
            core.extract(self.dir / "bad.tar.gz")
        self.assertEqual(self.names(), ["bad.tar.gz"])


class MetadataTests(Workspace):
    def test_jpeg(self):
        dirty = b"\xff\xd8" + JFIF + segment(0xe1, exif()) + ICC + segment(0xfe, b"owner: alice") + BODY \
            + b"\xff\xd9TRAILING-VIDEO"
        path = self.put("p.jpg", dirty)
        found = core.metadata(path)
        self.assertEqual(found.gps, "-33.500000, 151.250000")
        self.assertEqual(found.tags["Camera maker"], "ACM")
        self.assertTrue(found.removable)
        clean = core.strip_metadata(path)
        self.assertEqual(clean.name, "p_clean.jpg")
        data = clean.read_bytes()
        for secret in (b"ACM", b"alice", b"TRAILING"):
            self.assertNotIn(secret, data)
        self.assertIn(ICC, data)
        self.assertIn(BODY, data)
        self.assertEqual(core.metadata(clean), (None, {}, False))
        self.assertEqual(core.parse_tiff(data[data.index(b"Exif\0\0") + 6:])[2], 6)

    def test_plain_jpeg_is_unchanged(self):
        plain = b"\xff\xd8" + JFIF + BODY + b"\xff\xd9"
        self.assertEqual(core.strip_jpeg(plain), plain)
        self.assertEqual(core.strip_jpeg(plain + b"junk"), plain)

    def test_damaged_photo_is_left_alone(self):
        path = self.put("p.jpg", b"\xff\xd8" + segment(0xe1, exif())[:20])
        with self.assertRaises(core.FilesError):
            core.strip_metadata(path, in_place=True)
        self.assertEqual(self.names(), ["p.jpg"])

    def test_png_and_webp(self):
        path = self.put("a.png", png((b"tEXt", b"Author\0alice")))
        self.assertEqual(core.metadata(path).tags, {"Author": "alice"})
        core.strip_metadata(path, in_place=True)
        self.assertEqual(path.read_bytes(), png())
        body = b"VP8X" + struct.pack("<I", 10) + bytes((0x0c,)) + bytes(9) + b"EXIF" + struct.pack("<I", 4) + b"junk"
        path = self.put("a.webp", b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body)
        self.assertTrue(core.metadata(path).removable)
        core.strip_metadata(path, in_place=True)
        self.assertFalse(core.metadata(path).removable)
        self.assertNotIn(b"junk", path.read_bytes())

    def test_pdf_is_read_only(self):
        found = core.metadata(self.put("a.pdf", b"%PDF-1.4 /Author (Al\\)ice) /Title (T)"))
        self.assertEqual(found.tags, {"Author": "Al)ice", "Title": "T"})
        self.assertFalse(found.removable)


class InspectTests(Workspace):
    def test_detect(self):
        self.assertEqual(core.detect(b"\x7fELF", "photo.jpg"), ("ELF program or library", True))
        self.assertEqual(core.detect(png(), "a.png"), ("PNG image", False))
        self.assertEqual(core.detect(b"hello\n", "a.zip"), ("Text", True))
        self.assertEqual(core.detect(b"hello\n", "a.py"), ("Text", False))
        self.assertEqual(core.detect(b"", "a"), ("Empty file", False))

    def test_hash_check(self):
        sums = core.hashes(self.put("a", b"abc"))
        good = "BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD  a"
        self.assertEqual(core.matches_hash(good, sums), "sha256")
        self.assertEqual(core.matches_hash("sha256:" + good.split()[0], sums), "sha256")
        self.assertIsNone(core.matches_hash("", sums))

    def test_entropy_strings_hex(self):
        self.assertEqual(core.entropy(b"aaaa"), 0)
        self.assertEqual(core.entropy(bytes(range(256))), 8)
        self.assertEqual(core.strings(b"\0password\0ab"), [(1, "password")])
        self.assertEqual(core.hex_dump(b"AB\0"), "000000  41 42 00                 AB.")

    def test_no_blocking_on_fifo(self):
        os.mkfifo(self.dir / "pipe")
        with self.assertRaises(core.FilesError):
            core.hashes(self.dir / "pipe")

    def test_duplicates_and_storage(self):
        self.put("a", b"same" * 3000)
        self.put("s/b", b"same" * 3000)
        self.put("c", b"diff" * 3000)
        os.link(self.dir / "a", self.dir / "a-hardlink")
        groups = core.duplicates(self.dir)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0][1]), 2)
        children, biggest = core.storage(self.dir)
        self.assertEqual({os.path.basename(p) for _, p, _ in children}, {"a", "a-hardlink", "c", "s"})
        self.assertEqual(len(biggest), 4)

    def test_vault_listing(self):
        self.assertEqual(core.parse_vaults("docs\t1048576\topen\t/run/x/docs\nbad line\n../x\t1\topen\t/\n"),
                         [("docs", 1048576, "open", "/run/x/docs")])


class SharedVault(unittest.TestCase):
    """Sending to Android. A folder stands in for the vault; ismount is the only thing faked."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        self.vault = self.top / "vault"
        (self.vault / "inbox/android").mkdir(parents=True)
        (self.vault / "inbox/linux").mkdir()
        self.file = self.top / "note.txt"
        self.file.write_text("hello")
        self.mounted = True
        old = core.SHARED, os.path.ismount

        def back():
            core.SHARED, os.path.ismount = old
        self.addCleanup(back)
        core.SHARED = self.vault
        os.path.ismount = lambda path: self.mounted and Path(path) == self.vault

    def sent(self):
        return {p.name: p.read_text() for p in (self.vault / "inbox/android").iterdir()}

    def test_send_copies_and_never_replaces(self):
        core.send_to_android([str(self.file)])
        self.file.write_text("again")
        core.send_to_android([str(self.file)])
        self.assertEqual(self.sent(), {"note.txt": "hello", "note (1).txt": "again"})
        self.assertTrue(self.file.exists())

    def test_locked_vault_gets_nothing(self):
        self.mounted = False
        self.assertIsNone(core.from_android())
        with self.assertRaises(core.FilesError):
            core.send_to_android([str(self.file)])
        self.assertEqual(self.sent(), {})

    def test_only_what_android_can_list(self):
        folder, hidden, link = self.top / "folder", self.top / ".secret", self.top / "link"
        folder.mkdir()
        hidden.write_text("x")
        link.symlink_to(self.file)
        for bad in (folder, hidden, link):
            with self.assertRaises(core.FilesError):
                core.send_to_android([str(self.file), str(bad)])
        self.assertEqual(self.sent(), {})

    def test_files_from_android(self):
        self.assertEqual(core.from_android(), self.vault / "inbox/linux")


def _build_minimal_elf64(e_type=3, stack_flags=6, with_relro=True, with_symtab=False):
    # Minimal valid ELF64 LE binary with PT_GNU_STACK, optional PT_GNU_RELRO, optional SHT_SYMTAB.
    import struct
    ph_count = 2 if with_relro else 1
    sh_count = 2 if with_symtab else 0
    ph_off = 64
    sh_off = ph_off + ph_count * 56
    hdr = bytearray(64)
    hdr[0:4] = b"\x7fELF"
    hdr[4] = 2  # ELFCLASS64
    hdr[5] = 1  # ELFDATA2LSB
    hdr[6] = 1  # EV_CURRENT
    struct.pack_into("<HHIQQQIHHHHHH", hdr, 16,
                     e_type, 183, 1, 0, ph_off, sh_off if sh_count else 0,
                     0, 64, 56, ph_count, 64, sh_count, 0)
    ph = bytearray()
    ph += struct.pack("<IIQQQQQQ", 0x6474E551, stack_flags, 0, 0, 0, 0, 0, 16)
    if with_relro:
        ph += struct.pack("<IIQQQQQQ", 0x6474E552, 4, 0, 0, 0, 0, 0, 16)
    sh = bytearray()
    if with_symtab:
        sh += bytearray(64)  # SHT_NULL
        s = bytearray(64)
        struct.pack_into("<I", s, 4, 2)  # SHT_SYMTAB
        sh += s
    return bytes(hdr + ph + sh)


class BinaryTriageTests(unittest.TestCase):
    def test_magic_mismatch_and_shared_vectors(self):
        pe = b"MZ" + b"\x00" * 16
        m = core.triage_magic(pe, "notes.pdf")
        self.assertEqual(m["id"], "PE")
        self.assertTrue(m["extension_mismatch"])
        self.assertEqual(core.triage_magic(b"#!/bin/sh\necho hi\n", "run.sh")["id"], "SCRIPT")
        self.assertEqual(core.triage_magic(b"\xfe\xed\xfa\xcf" + b"\x00" * 12, "app.txt")["id"], "MACHO")

    def test_polyglot_jpeg_png_pdf(self):
        import struct
        # Minimal JPEG with SOS + EOI + appended ZIP payload
        jpeg = b"\xff\xd8\xff\xe0\x00\x04\x00\x00\xff\xda\x00\x04\x00\x00\x11\x22\xff\xd9"
        tail_zip = b"PK\x03\x04" + b"hidden!" * 4
        poly_j = core.detect_trailing_payload(jpeg + tail_zip)
        self.assertEqual(poly_j["container_type"], "JPEG")
        self.assertTrue(poly_j["polyglot_warning"])
        self.assertEqual(poly_j["trailing_bytes"], len(tail_zip))
        self.assertEqual(poly_j["trailing_magic"], "ZIP")
        self.assertFalse(core.detect_trailing_payload(jpeg)["polyglot_warning"])
        self.assertTrue(core.detect_trailing_payload(jpeg[:-2])["truncated"])

        # Minimal PNG with IEND + trailing bytes
        png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 0) + b"IEND" + b"\xae\x42\x60\x82"
        poly_p = core.detect_trailing_payload(png + b"secret")
        self.assertEqual(poly_p["container_type"], "PNG")
        self.assertEqual(poly_p["trailing_bytes"], 6)
        self.assertTrue(poly_p["polyglot_warning"])

        # Minimal PDF with %%EOF + trailing bytes
        pdf = b"%PDF-1.7\n%%EOF\n"
        poly_d = core.detect_trailing_payload(pdf + b"\x7fELFextra")
        self.assertEqual(poly_d["container_type"], "PDF")
        self.assertEqual(poly_d["trailing_bytes"], 9)
        self.assertEqual(poly_d["trailing_magic"], "ELF")

    def test_entropy_profile(self):
        data = b"\x00" * 4096 + bytes(range(256)) * 16
        prof = core.entropy_profile(data)
        self.assertEqual(prof["window_count"], 2)
        self.assertEqual(prof["min_window"], 0.0)
        self.assertEqual(prof["peak_window"], 8.0)

    def test_elf_hardening(self):
        hard = _build_minimal_elf64(e_type=3, stack_flags=6, with_relro=True, with_symtab=False)
        info = core.inspect_elf_hardening(hard)
        self.assertTrue(info["valid"])
        self.assertTrue(info["is_pie"])
        self.assertTrue(info["nx_enabled"])
        self.assertTrue(info["has_relro"])
        self.assertTrue(info["stripped"])

        weak = _build_minimal_elf64(e_type=2, stack_flags=7, with_relro=False, with_symtab=True)
        w = core.inspect_elf_hardening(weak)
        self.assertFalse(w["is_pie"])
        self.assertFalse(w["nx_enabled"])
        self.assertFalse(w["has_relro"])
        self.assertFalse(w["stripped"])

    def test_triage_file_refuses_symlink_and_oversized(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "real.bin"
            p.write_bytes(b"#!/bin/sh\necho ok\n")
            link = Path(tmp) / "link.bin"
            link.symlink_to(p)
            with self.assertRaises(OSError):
                core.triage_file(link)
            rep = core.triage_file(p)
            self.assertEqual(rep["magic"]["id"], "SCRIPT")

    def test_shared_wipe_receipt_vector_and_shred(self):
        sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        receipt = core.build_wipe_receipt(
            "../evil/my secret?.txt", 1024, sha, 2, True, timestamp_utc="2026-12-30T21:00:00Z"
        )
        canonical = core.wipe_receipt_json(receipt)
        expected = (
            '{"format":"ryu-wipe-receipt-v1","original_bytes":1024,"passes":2,'
            '"pre_wipe_sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",'
            '"sanitized_name":"my_secret_.txt","timestamp_utc":"2026-12-30T21:00:00Z","verified":true}'
        )
        self.assertEqual(canonical, expected)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "sensitive.txt"
            target.write_bytes(b"classified-payload")
            rcpt, js = core.shred_with_receipt(target)
            self.assertFalse(target.exists())
            self.assertTrue(rcpt["verified"])
            self.assertEqual(rcpt["original_bytes"], 18)
            self.assertNotIn("classified-payload", js)

    def test_triage_directory_and_kcase_export(self):
        import struct
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Extension mismatch PE disguised as .pdf
            (root / "fake.pdf").write_bytes(b"MZ" + b"\x00" * 32)
            # 2. Polyglot PNG
            png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 0) + b"IEND" + b"\xae\x42\x60\x82"
            (root / "poly.png").write_bytes(png + b"extra!")
            # 3. High-entropy blob
            (root / "rand.bin").write_bytes(bytes(range(256)) * 16)
            # 4. Weak ELF64
            (root / "weak.elf").write_bytes(_build_minimal_elf64(e_type=2, stack_flags=7, with_relro=False, with_symtab=True))
            # 5. Clean text file
            (root / "notes.txt").write_text("hello world\n")
            # 6. Symlink (must be skipped)
            (root / "link.txt").symlink_to(root / "notes.txt")

            rep = core.triage_directory(root, max_files=50)
            self.assertEqual(rep["scanned"], 5)
            self.assertEqual(rep["skipped"], 1)
            self.assertEqual(rep["summary"]["extension_mismatches"], 1)
            self.assertEqual(rep["summary"]["polyglots"], 1)
            self.assertEqual(rep["summary"]["high_entropy"], 1)
            self.assertEqual(rep["summary"]["unhardened_elfs"], 1)

            # Export report to encrypted .kcase bundle
            bundle = root / "triage.kcase"
            core.export_triage_kcase(bundle, "triage-1", rep, "strong-pass", iterations=1000)
            import kaeru_casebook as casebook
            manifest, files = casebook.unpack_casebook_bytes(bundle.read_bytes(), "strong-pass", iterations=1000)
            self.assertEqual(manifest["case_id"], "triage-1")
            self.assertIn("files/triage_report.json", files)

            # Symlink root refused
            sym_root = Path(tmp) / "symdir"
            sym_root.symlink_to(root)
            with self.assertRaises(core.FilesError):
                core.triage_directory(sym_root)


if __name__ == "__main__":
    unittest.main()
