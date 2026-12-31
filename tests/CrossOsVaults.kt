// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only
// Android half of test_cross_os_interop.py: writes every shared file type with the real app code, or
// opens the ones Linux wrote. Usage: CrossOsVaultsKt write|read <dir>
import java.io.File
import org.froggerpro.camera.core.CameraCaseBundle
import org.froggerpro.camera.core.ForensicCustody
import org.froggerpro.common.YubiKeyVaultHeader
import org.froggerpro.drop.core.CoverCarrier
import org.froggerpro.drop.core.QrStreamCodec
import org.froggerpro.notes.core.NoteEntry
import org.froggerpro.notes.core.NotesVault
import org.froggerpro.notes.core.NotesVaultCodec
import org.froggerpro.notes.core.NotesYubiKey
import org.froggerpro.notes.core.YubiKeyMeta
import org.froggerpro.pass.core.PassEntry
import org.froggerpro.pass.core.PassVault
import org.froggerpro.pass.core.PassVaultCodec
import org.froggerpro.pass.core.Totp
import org.froggerpro.pass.core.TotpRingCodec

private const val PW = "real-pässword-1"
private const val DECOY = "decoy-password-2"
private const val ROUNDS = 10_000
private const val TEXT = "Ryū \"quoted\" \\ line\nnext 🐸"
private const val OTP = "otpauth://totp/Ry%C5%AB:me?secret=JBSWY3DPEHPK3PXP&issuer=Ry%C5%AB"
private val HMAC = ByteArray(20) { (it + 1).toByte() }
private val CHALLENGE = "ab".repeat(32)
private val PHOTO = byteArrayOf(-1, 0xD8.toByte(), -1, 0xDA.toByte(), 0, 2, -1, 0xD9.toByte())
private const val STAMP = "2026-12-31T00:00:00Z"

private fun pass(title: String) = PassVault(entries = listOf(PassEntry(title = title, password = TEXT, totpUri = OTP)))
private fun notes(title: String) = NotesVault(notes = listOf(NoteEntry(title = title, body = TEXT)))

private fun checkPass(v: PassVault, title: String) {
    check(v.entries.single().title == title && v.entries.single().password == TEXT) { "pass $title: ${v.entries}" }
}
private fun checkNotes(v: NotesVault, title: String) {
    check(v.notes.single().title == title && v.notes.single().body == TEXT) { "notes $title: ${v.notes}" }
}

private fun write(d: File) {
    fun out(name: String, data: ByteArray) = File(d, name).writeBytes(data)
    for ((tag, serial) in listOf("serial" to "12345678", "noserial" to "")) {
        val yk = YubiKeyVaultHeader(serial, 2, CHALLENGE)
        val meta = YubiKeyMeta(serial.toLongOrNull(), 2, CHALLENGE)
        out("pass-yk-$tag", PassVaultCodec.encryptWithYubiKey(pass("real"), PW, yk, HMAC, ROUNDS))
        out("pass-dual-yk-$tag", PassVaultCodec.encryptWithDuress(pass("real"), PW, pass("decoy"), DECOY, ROUNDS, yk, HMAC))
        out("notes-yk-$tag", NotesYubiKey.encryptKnv2(notes("real"), PW, meta, HMAC, ROUNDS))
        out("notes-dual-yk-$tag", NotesYubiKey.encryptWithDuress(notes("real"), PW, notes("decoy"), DECOY, ROUNDS, meta, HMAC))
    }
    out("pass-plain", PassVaultCodec.encrypt(pass("real"), PW, ROUNDS))
    out("pass-dual", PassVaultCodec.encryptWithDuress(pass("real"), PW, pass("decoy"), DECOY, ROUNDS))
    out("notes-plain", NotesVaultCodec.encrypt(notes("real"), PW, ROUNDS))
    out("notes-dual", NotesYubiKey.encryptWithDuress(notes("real"), PW, notes("decoy"), DECOY, ROUNDS))
    val frames = QrStreamCodec.encodeStream(TEXT.toByteArray(), "Ryū.txt", passphrase = PW, iterations = ROUNDS)
    out("kqr1", frames.reversed().joinToString("\n").toByteArray())
    val part = QrStreamCodec.StreamReassembler()
    part.addFrame(QrStreamCodec.encodeStream(ByteArray(900) { it.toByte() }, "part.bin", 240, "0123456789abcdef")[1])
    out("kqr1-session", QrStreamCodec.saveSessionJson(part).toByteArray())
    out("kqa1", QrStreamCodec.encodeArchiveStream(listOf("a.txt" to TEXT.toByteArray(), "b.bin" to PHOTO), passphrase = PW, iterations = ROUNDS)
        .joinToString("\n").toByteArray())
    val receipt = ForensicCustody.generateReceipt(PHOTO, timestampUtc = STAMP, note = "Ryū", hmacKey = PW.toByteArray())
    out("camera.kcase", CameraCaseBundle.packCapture("case-Ryū", PHOTO, receipt, PW.toCharArray(), iterations = ROUNDS))
    out("carrier.png", CoverCarrier.pack(File(d, "cover.png").readBytes(), TEXT.toByteArray(), PW, "Ryū.txt", iterations = ROUNDS))
    out("ring.kotp", TotpRingCodec.exportSpecs(listOf(Totp.parseOtpAuth(OTP)), PW, ROUNDS))
}

private fun read(d: File) {
    fun data(name: String) = File(d, name).readBytes()
    fun lines(name: String) = File(d, name).readText().lines().filter { it.isNotEmpty() }
    for (tag in listOf("serial", "noserial")) {
        checkPass(PassVaultCodec.decryptWithYubiKey(data("pass-yk-$tag"), PW, HMAC), "real")
        checkNotes(NotesYubiKey.decryptKnv2(data("notes-yk-$tag"), PW, HMAC), "real")
    }
    checkPass(PassVaultCodec.decryptOpen(data("pass-plain"), PW).vault, "real")
    checkNotes(NotesYubiKey.decryptOpen(data("notes-plain"), PW, null).vault, "real")
    for ((tag, hmac) in listOf("dual" to null, "dual-yk-serial" to HMAC, "dual-yk-noserial" to HMAC)) {
        val p = data("pass-$tag")
        val real = PassVaultCodec.decryptOpen(p, PW, hmac)
        val decoy = PassVaultCodec.decryptOpen(p, DECOY, hmac)
        check(!real.isDuress && decoy.isDuress)
        checkPass(real.vault, "real")
        checkPass(decoy.vault, "decoy")
        check(runCatching { PassVaultCodec.decryptOpen(p, "wrong", hmac) }.isFailure)
        // Saving the decoy must leave the real slot readable on the other OS.
        File(d, "pass-$tag.saved").writeBytes(PassVaultCodec.updateDualSlot(p, decoy, pass("edited"), DECOY, hmac))
        val n = data("notes-$tag")
        val nDecoy = NotesYubiKey.decryptOpen(n, DECOY, hmac)
        checkNotes(NotesYubiKey.decryptOpen(n, PW, hmac).vault, "real")
        checkNotes(nDecoy.vault, "decoy")
        File(d, "notes-$tag.saved").writeBytes(NotesYubiKey.updateDualSlot(n, nDecoy, notes("edited"), DECOY, hmac))
    }
    val stream = QrStreamCodec.decodeStream(lines("kqr1"), PW)
    check(stream.filename == "Ryū.txt" && stream.data.decodeToString() == TEXT)
    val part = QrStreamCodec.loadSessionJson(File(d, "kqr1-session").readText())
    check(part.receivedCount == 1 && 1 in part.missingIndices)
    val files = QrStreamCodec.decodeArchiveStream(lines("kqa1"), PW)
    check(files.map { it.name } == listOf("a.txt", "b.bin") && files[1].data.contentEquals(PHOTO))
    val case = CameraCaseBundle.unpackAndVerify(data("camera.kcase"), PW.toCharArray(), ROUNDS)
    val receipt = ForensicCustody.parseReceiptJson(case.files.getValue("camera/receipt.json").decodeToString())
    val photo = case.files.entries.single { it.key != "camera/receipt.json" }.value
    val seal = ForensicCustody.verifyReceipt(receipt, photo, PW.toByteArray(), requireSeal = true)
    check(seal.valid) { "receipt: ${seal.errors}" }
    val hidden = CoverCarrier.unpack(data("carrier.png"), PW)
    check(hidden.filename == "Ryū.txt" && hidden.data.decodeToString() == TEXT)
    check(TotpRingCodec.importSpecs(data("ring.kotp"), PW).single().toUri() == Totp.parseOtpAuth(OTP).toUri())
}

fun main(args: Array<String>) {
    when (args[0]) {
        "write" -> write(File(args[1]))
        "read" -> read(File(args[1]))
        else -> error("write or read")
    }
    println("KOTLIN_OK")
}
