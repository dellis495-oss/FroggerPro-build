<!--
SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
SPDX-License-Identifier: GPL-3.0-only
-->
# RyuKaeruOS Waves 3–12 Add-ons Reference

Operator reference for the cross-OS security, air-gap, tactical field, recovery, USB field-kit, UI, and shared-library consolidation features landed across:
- **Wave 3**: `FB bf06d6d`, `FP 0b9a02d`
- **Wave 4**: `FB 9b3448f`, `FP 0d935a5`
- **Wave 5–6**: `FB 816464a` / `57d0d6b`, `FP 032ce6b` / `3464c82`
- **Audit fixes**: `FB 596aebe`, `FP 49c627e` / `454993c`
- **Wave 7**: `FB ee3a7f0`, `FP 64a545f`
- **Wave 8**: `FB 22f0cb8`, `FP d52cee1`
- **Wave 10**: `FB b2edec7`, `FP f08fc11`
- **Wave 11**: `FB 4876c84`, `FP 27182a0`
- **Wave 12**: final consolidation, cross-OS parity vectors, and calm GTK4/shell cleanup

## 1. Linux Kaeru App Suite (16 Apps)

`nethunter-ryu/apps/install.sh` stages **16 GTK 4 / libadwaita apps** for NetHunter Pro and Ryu Arch (plain NetHunter still receives `kaeru-camera` only via `--camera`). `arch-ryu/customize.sh` rewrites `Icon=org.froggerpro.<app>` for all 16 apps to pick up the Arch cyan-mint scalable icons under `arch-ryu/look/icons/ryu/scalable/apps/`.

| Binary | Desktop ID | Highlights |
| --- | --- | --- |
| `kaeru-files` | `org.froggerpro.kaerufiles` | Encrypted `.kaeru` files, LUKS2 vaults, `ryu-shared` handoff |
| `kaeru-assistant` | `org.froggerpro.kaeruassistant` | Local GGUF / OpenAI-compatible chat + offline tools (`ryu_health`, `recon_diff`, `net_explain`, `voice_to_notes`, `ir_runbook`) |
| `kaeru-camera` | `org.froggerpro.kaerucamera` | Multi-lens capture, Forensic Mode receipt, GPS/metadata privacy audit diff, `.kcase` export |
| `kaeru-qr` | `org.froggerpro.kaeruqr` | Offline QR scanner/maker, `ryu-luks-recovery://v1` redaction + no-history retention, `KQR1` |
| `kaeru-privacy` | `org.froggerpro.kaeruprivacy` | Host exposure checks and mitigations |
| `kaeru-pass` | `org.froggerpro.kaerupass` | `KPV1`/`KPV2` vault, YubiKey bind/unlock, `ryu_shared` sync, duress decoy slot, TOTP/SSH tools |
| `kaeru-notes` | `org.froggerpro.kaerunotes` | `KNV1`/`KNV2` Markdown notebook, Burn Notes, YubiKey bind/unlock, sync, duress decoy slot, clipboard bridge |
| `kaeru-net` | `org.froggerpro.kaerunet` | Profiles (`Normal`/`Stealth`/`Tor-Strict`/`Airgap-Hardened`), WireGuard validator, killswitch generator, offline PCAP/PCAPNG leak inspector |
| `kaeru-drop` | `org.froggerpro.kaerudrop` | LAN/encrypted transfer + air-gapped `KQR1` / `KQA1` tab |
| `kaeru-recon` | `org.froggerpro.kaerurecon` | Wi-Fi/BLE baseline diff, anomaly watch, correlated UTC incident timeline, `.kcase` export |
| `kaeru-dolphy` | `org.froggerpro.kaerudolphy` | Field companion utility |
| `kaeru-voice` | `org.froggerpro.kaeruvoice` | Voice capture/transcription bridge |
| `kaeru-sdr` | `org.froggerpro.kaerusdr` | ISM/sub-GHz/aviation/emergency presets, RF burst anomaly detector, `.kcase` export |
| `kaeru-glyph` | `org.froggerpro.kaeruglyph` | Glyph LED controls and tactical cue preview |
| `kaeru-osint` | `org.froggerpro.kaeruosint` | Offline dorks/composer, IOC/hash/IP/domain/JWT/JPEG EXIF analyzers, AES-256-GCM casebook, `.kcase` import/export |
| `kaeru-control` | `org.froggerpro.kaerucontrol` | Services, `ryu-doctor` audit, USB gadget switcher (`ryu-usb-gadget`), YubiKey enrollment hint (`sudo ryu-yubikey enroll-luks ryu-shared`), `ryu_shared` handoff, Switch to Android. The clipboard card only shows where `ryu-shared.sh` exists. It makes no recovery QR: the earlier one held a random key that was never enrolled in LUKS |

## 2. Cross-OS Duress / Decoy Vaults & Panic Handler

- **Dual-slot `KPV2` / `KNV2` wire format** (`lib/kaeru_duress.py`, `KaeruPass/.../DuressEnvelope.kt`, `KaeruNotes/.../NotesDuressEnvelope.kt`):
  - `magic(4) | header_len(4 BE) | sorted_compact_json({"iterations":N,"slots":[{"len":L,"salt":"<b64 16B>"},{"len":L,"salt":"<b64 16B>"}],"version":2,[yubikey]}) | slot0 | slot1`
  - Each slot: `nonce(12) | AES-256-GCM(role(1) | payload_len(4 BE) | utf8_json | 0x00_pad)` with `role` `0x01` (primary) or `0x02` (decoy), and `AAD = header_bytes || u8(slot_idx) || nonce(12)`.
  - Equal padded slot sizes (at least 64 KiB, and room for twice the content, so the decoy can grow; 512 B block). Older files with smaller slots still open, randomized placement, chaff slot mode, constant-flow auth over all slots, zero plaintext duress indicators, uniform failure errors.
  - Backwards-compatible with single-slot `KPV1`/`KPV2` and `KNV1`/`KNV2`.
  - Both Linux and Android UIs silently open the decoy vault, suppress duress setup UI during decoy sessions, check symlinks before reading, and warn with confirmation before binding a single-slot YubiKey envelope over a dual-slot file.
- **Panic & dead-man's lock** (`FP/security-modes/kaeru-panic.sh`, registered in `Android.bp` as `kaeru_panic`):
  - Usage: `kaeru-panic [--trigger|--status|--heartbeat|--deadman-status|--deadman-check --timeout-sec <N>] [--dry-run] [--covert|--quiet] [--root <dir>] [--glyph-cue <cue>]`
  - `--heartbeat` writes `state/deadman.ts` atomically (`0600`, symlink-refused).
  - `--deadman-check --timeout-sec <N>` fails closed on expiry, corrupted/non-numeric state, symlink, or future-timestamp tamper (`> now + 60`).
  - `--dry-run` verifies actions without destructive changes; `--root <dir>` enables host testing.

## 3. Cross-OS GF(256) Shamir Recovery Split (`KSS1`)

- **Implementations**: `FB/nethunter-ryu/apps/lib/kaeru_shamir.py`, `FB/nethunter-ryu/apps/bin/kaeru-pass`, `FP/apps/KaeruPass/core/.../ShamirSplit.kt`, `FP/apps/KaeruPass/src/.../ShamirDialog.kt`.
- **Share format** (AES irreducible polynomial `0x11B`):
  - `KSS1|<set_id_8hex>|<threshold>-<total>|<share_idx>|<sha256_prefix_8hex>|<b64url_share_bytes>`
  - Unpadded canonical base64url; bounds `2 <= threshold <= total <= 16`, secret `1..4096` bytes.
  - Rejects duplicate indices, mixed `set_id`/threshold/total, malformed padding, inconsistent extra shares, and SHA-256 prefix mismatches.
  - Android `ShamirDialog` masks input, wipes buffers on dismiss/`onDispose`, and copies with `EXTRA_IS_SENSITIVE=true` (45s auto-clear).

## 4. Air-Gapped Animated QR (`KQR1`) & Multi-File Archive (`KQA1`)

- **Implementations**: `FB/nethunter-ryu/apps/lib/kaeru_qr_stream.py`, `kaeru_drop_core.py`, `bin/kaeru-drop`, `FP/apps/KaeruQR/`, `FP/apps/KaeruDrop/`.
- **Frame format**: `KQR1|<transfer_id>|<index>/<total>|<crc32_hex>|<sha256_prefix>|<b64url_chunk>` (IEEE CRC-32, 16-hex SHA-256 prefix of envelope, `MAX_PAYLOAD_BYTES = 256 KiB`, `MAX_CHUNKS = 2048`).
- **Envelopes**:
  - `KQE0` (plain): `KQE0 | u16be(name_len) | name_utf8 | u32be(len) | sha256(payload) | payload`
  - `KQE1` (encrypted): `KQE1 | u32be(iter) | salt(16) | nonce(12) | u32be(ct_len) | AES-256-GCM(KQE0)` (PBKDF2-HMAC-SHA256, 200k default, header bound in AAD)
- **`KQA1` multi-file archive** (carried inside `KQE0`/`KQE1` payload):
  - `KQA1 | u16be(file_count) | repeated(u16be(name_len) | name_utf8 | u32be(data_len) | sha256(data) | data)`
  - Max 64 files, max 256 KiB total, strict safe-filename checks, per-file SHA-256 verification, `O_EXCL|O_NOFOLLOW` `0600` extraction.
- `KQR1|` frames and `ryu-luks-recovery://v1` URIs are excluded from QR history and copied as sensitive.

## 5. Network OpSec, Killswitch & Offline PCAP Leak Inspector

- **Implementations**: `FB/nethunter-ryu/apps/lib/kaeru_net_core.py`, `bin/kaeru-net`, `FP/apps/KaeruNet/core/.../{NetOpSec,PcapLeakInspector}.kt`, `MainActivity.kt`.
- **Profiles**: `Normal`, `Stealth` (MAC randomization + DoT + plaintext DNS drop), `Tor-Strict` (drop non-Tor egress), `Airgap-Hardened` (loopback-only egress/radios audit).
- **WireGuard validator**: checks key format, `Address`, `AllowedIPs`, IPv6 leak risk, `Endpoint`, `DNS`, and missing `PostUp` killswitch rules without logging `PrivateKey`/`PresharedKey`.
- **Killswitch generator**: pure `nftables`/`iptables` rule generator (own chains `KAERU_KS_IN/FWD/OUT`, so the system firewall stays; it only writes the rules, the user loads them) with strict interface/UID validation plus rogue-AP / captive-portal risk scoring (0–100).
- **Offline PCAP / PCAPNG leak inspector**: pure binary parser (no root, no external tools; `MAX_PCAP_BYTES = 16 MiB`, `MAX_PCAP_PACKETS = 50_000`) covering classic PCAP (LE/BE, µs/ns) and PCAPNG (SHB/IDB/EPB) for Ethernet/802.1Q, Raw IP, and Linux SLL v1/v2. Flags plaintext DNS (port 53), cleartext HTTP (never emitting `Authorization`/`Cookie`), legacy cleartext ports (FTP/Telnet/SMTP/POP3/IMAP), and non-allowlisted public IPs; outputs risk score (0–100) and optional `.kcase` export.

## 6. Tactical Field, Forensics, `.kcase`, Glyph & Assistant

- **`.kcase` bundle format** (`kaeru_casebook.py`, `FieldCaseBundle.kt`, `KcaseExporter.kt`, `SdrKcaseBundle.kt`, `ForensicCustody.kt`):
  - `KCASE1\x00\x00` (8 B) + salt (16 B) + nonce (12 B) + AES-256-GCM(ZIP with `manifest.json` and items), `AAD` = 36-byte header, PBKDF2-HMAC-SHA256 210,000 iterations.
  - Allowlisted kinds: `camera_receipt`, `recon_baseline`, `sdr_capture`, `osint`, `voice_note`, `mbtiles_ref`.
  - Both string and numeric epoch `created_at` values are accepted cross-OS.
- **Recon / SDR anomaly watch & correlated UTC timeline**: Evil Twin (same SSID / new BSSID / security downgrade), hidden/rogue APs, persistent BLE trackers across distinct windows, RF burst/power-spike detection, scanner profiles (`ism`, `subghz`, `aviation`, `emergency`), and 120s correlation scoring (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`) recommending Glyph alert states.
- **Camera forensic chain-of-custody**: canonical sorted JSON receipt (UTC timestamp, SHA-256, `exif_scrubbed`, optional constant-time HMAC-SHA256 seal; no GPS/IMEI/device IDs), fail-closed APP1/APP13/COM scrubbing, and pre/post GPS/XMP/ICC/COM/SOF privacy diff (boolean GPS presence only — never extracts/logs raw coordinates).
- **Glyph tactical alerts** (`FP/apps/KaeruGlyph/.../GlyphTelemetryHud.kt`): `EVIL_TWIN`, `BLE_TRACKER`, `RF_ANOMALY`, `DURESS_COVERT`, `KILLSWITCH_TRIP`. `DURESS_COVERT` is highest priority and strictly covert (no red LED, brightness ≤ 28, ≤ 4 rim LEDs, `"HUD: Normal"` status).
- **Assistant offline tools & IR runbooks** (`kaeru_assistant_core.py`, `KaeruAssistant/.../OfflineTools.kt`): zero API key / zero network read-only tools (`ryu_health`, `recon_diff`, `net_explain`, `voice_to_notes`, `ir_runbook`) with runbooks `evil_twin`, `ble_tracker`, `duress_recovery`, `usb_rogue`, and `killswitch_trip`.

## 7. `ryu-shared.sh` Clipboard Bridge, Encrypted Vault Backups & RyuHeart Hub

In `FP/chroots/ryu-shared.sh` (surfaced in `FP/apps/RyuHeart/`; the Linux `ryu-shared` tool has no clipboard commands yet):

- **Ephemeral HMAC clipboard bridge** (`$MNT/handoff/clip-<slot>.json`, key `.clip.key` mode `0600`, stdin-only, max 65536 B, TTL `1..3600` s):
  - `ryu-shared.sh clip-put [--slot <name>] [--ttl <sec>] [--once] [--origin <android|linux>] [--label <label>]`
  - `ryu-shared.sh clip-get [--slot <name>] [--once] [--raw]`
  - `ryu-shared.sh clip-clear [--slot <name>]`
- **Encrypted vault backup & snapshot manager** (`$MNT/backups/<app>/<id>.bak` + `.manifest.json`, key `.backup.key` mode `0600`, max 64 MiB, allowlisted apps `kaeru-pass`, `kaeru-notes`, `kaeru-osint`, `kaeru-camera`, `kaeru-recon`, `kaeru-sdr`, `vault`):
  - `ryu-shared.sh backup-put --app <app> [--origin <android|linux>] [--id <id>] [--file <path>]`
  - `ryu-shared.sh backup-list [--app <app>]`
  - `ryu-shared.sh backup-verify [--app <app>] [--id <id>]`
  - `ryu-shared.sh backup-prune --app <app> --keep <N>` (`N` in `1..1000`)
- **RyuHeart Control Hub** (`FP/apps/RyuHeart/.../AddonPanels.kt`): unifies `kaeru-doctor` audit badge, USB ConfigFS gadget switcher, YubiKey status/enrollment, `kaeru-panic` status/`--dry-run`, handoff + ephemeral clipboard bridge (`IS_SENSITIVE=true`), and Vault Backups card.

## 8. Ryu Recovery Stage 1 Polish & Stage 2 / 2.5

Under `FP/recovery/ryu/` (strictly never mounting/reading `/data` or starting KeyMint; `bootable/recovery/` and `kaeru-burn-wipe.sh` untouched):

- **Stage 1 polish**: failed-update slot confirmation before `ActivateSlot`, unsigned-package warning mentions Linux, live sideload completion/status updates, and atomic `PowerRebootGuard` resetting the 7-power-press counter on touch / suppressing during wipes.
- **Single-image flash policy**: allowlists `boot`, `init_boot`, `vendor_boot`, `dtbo`, `recovery` only; validates bounds, magic (`ANDROID!`, `VNDRBOOT`, DTBO/FDT), and `AVBf` footer; hard-refuses `persist`, `modem`, `firmware`, `ryu_linux`; requires explicit target slot confirmation.
- **In-place Android update guard**: confirms Android slot (refuses Linux slot), enforces ≥50% battery when known, requires `recovery` and `vbmeta` last, shows no-rollback warning.
- **Rescue safe-mode**: KernelSU/module safe-mode guidance alongside symlink-safe crash-log collection.
- **USB / `/tmp` SHA-256 browser**: mounts USB `nosuid,nodev,noexec,noatime` (+ `MS_RDONLY` when RO), rejects traversal/symlinks/forbidden data paths, computes OpenSSL `EVP_sha256`.
- **Verified raw boot-partition backup** (`boot_backup.{h,cpp}`): streams allowlisted partitions (`boot`, `init_boot`, `vendor_boot`, `dtbo`, `recovery` + `_a`/`_b`) atomically (`0600`) with canonical `manifest.json` (`format: "ryu-boot-backup-v1"`) and fail-closed `VerifyBackupManifest`.
- **Appearance & accessibility settings** (`settings.{h,cpp}`): `font_scale` (`NORMAL`/`LARGE`/`XL`), `brightness_pct` (`15..100`), and `high_contrast` palette, persisted safely at `/tmp/ryu-recovery-settings.conf` (`O_NOFOLLOW`).

## 9. Wave 7 & Wave 8 Additions

### 9.1 Field USB Recovery Kit (`ryu-field-kit-v1`)
- **Builder**: `FB/make-field-usb-kit.py` (also via `FB/ryukaeru.sh field-usb-kit ...`)
  - Flags: `--linux-dir <dir>`, `--android-ota <zip>`, `--android-images-dir <dir>`, `--out <usb_dir>`, `--label <suffix>`, `--split-mb 3500` (FAT32-safe `.part00`/`.part01` splitting of `ryu_linux.simg`), `--verify <kit_dir>`, `--allow-unset-password`.
  - Validates Linux bundle `SHA256SUMS`, refuses unset `PUBLIC.txt` login password unless `--allow-unset-password`, enforces allowlists (`vbmeta` strictly last for Linux; `recovery` and `vbmeta` strictly last for Android), writes canonical sorted `manifest.json` (`format: "ryu-field-kit-v1"`) + `SHA256SUMS` atomically (`O_NOFOLLOW`).
- **Ryu Recovery installer** (`FP/recovery/ryu/{usb_install,sparse_flash,rescue_bundle,preflight}.{h,cpp}`):
  - Discovers `KaeruOS/field-kit*`, verifies every file's size + SHA-256 BEFORE writing a single byte, streams sparse `.simg` or `.part00..NN` chunks with `fsync` + read-back check, enforces `by-name` symlink checks and slot safety, and runs preflight checks before flashing.
  - Verified end-to-end by live Python `make-field-usb-kit.py` -> C++20 `usb_install` + `sparse_flash` harness in `FB/tests/test_cross_os_interop.py`.

### 9.2 Change Linux from USB inside Android
- **Native sparse writer**: `FP/security-modes/ryu_sparse_write.cpp` (Soong `ryu-sparse-write`, pure C++20 zero-dep Android sparse `0xed26ff3a` stream writer supporting single `.simg` or `.part00..NN`, `RAW`/`FILL`/`DONT_CARE`/`CRC32`, `O_NOFOLLOW`, `fsync` + `BLKFLSBUF` read-back verification).
- **Root script**: `FP/security-modes/kaeru-usb-linux.sh` (Soong `kaeru_usb_linux`, POSIX `sh`/`mksh` + `sha256sum` only — no `openssl`, no `python3`):
  - `--list [--usb-root <dir>]`: scans `/mnt/media_rw/*` and `/storage/*` for `KaeruOS/field-kit*`.
  - `--verify <kit_dir>`: validates `ryu-field-kit-v1` manifest, refuses symlinks/traversal/forbidden partitions/unset passwords, re-hashes every file via `sha256sum`.
  - `--install <kit_dir> [--dry-run] [--root <fake_root>] [--slot-suffix _a]`: refuses active Android slot or mounted `ryu_linux`/`ryu_shared`, verifies `by-name` links match partition names, streams `ryu_linux.simg`/parts via `ryu-sparse-write`, flashes allowlisted Linux boot images with `vbmeta` strictly last and SHA-256 read-back verification.
- **RyuHeart UI** (`FP/apps/RyuHeart/src/org/froggerpro/ryuheart/{AddonPanels,AddonRules}.kt`, `assets/scripts/kaeru-usb-linux`):
  - **Change Linux from USB** card (Scan, Verify, Dry-Run Preflight, confirmed Install Linux to Slot B, Boot into Linux shortcut).
  - **Unified `DeviceReadiness` Scorecard** combining real outputs from `kaeru-doctor`, `kaeru-panic --deadman-status`, `ryu-shared backup-verify`, and `KaeruPrivacyAudit` baseline JSON (never fakes unchecked states).

### 9.3 Cross-OS App Upgrades (Waves 7–8)
- **KaeruVoice** (`kaeru_voice_core.py`, `bin/kaeru-voice`, `FP/apps/KaeruVoice/.../VoiceForensic.kt`): strict 16-bit PCM WAV span redaction (silence or deterministic 1 kHz beep), canonical acoustic custody receipt JSON (optional constant-time HMAC-SHA256), `.kcase` export (`kind="voice_note"`), `ryu_shared` LWW index sync (`0600` `.bak`), and Wave 8 PII auto-redaction.
- **KaeruDolphy** (`kaeru_dolphy_core.py`, `bin/kaeru-dolphy`, `FP/apps/KaeruDolphy/.../DolphySignalAudit.kt`): offline `.sub`/`.ir`/`.nfc`/`.rfid` parser, fixed vs rolling classifier, weak MIFARE Classic key flagging, signal fingerprint & diff, static DuckyScript risk auditor (`0..100`), `.kcase` export.
- **KaeruFiles** (`kaeru_files_core.py`, `bin/kaeru-files`, `FP/apps/KaeruFiles/.../BinaryTriage.kt`): magic-byte vs extension mismatch detector, JPEG/PNG/PDF polyglot trailing-payload detector, 4 KiB sliding-window Shannon entropy profiler, pure-binary ELF32/64 hardening inspector (PIE/NX/RELRO/stripped), and canonical `ryu-wipe-receipt-v1` secure-wipe receipts.
- **KaeruPrivacyAudit** (`kaeru_privacy_core.py`, `bin/kaeru-privacy`, `FP/apps/KaeruPrivacyAudit/.../PostureBaseline.kt`): canonical `KPA1` posture baseline snapshot, hardening scorecard (`0..100`), typed drift alerts (`NEW_DANGEROUS_PERM`, `NEW_TRACKER`, `NEW_USER_CA`, `CLEARTEXT_REGRESSION`, `SCORE_DROP` on Android; `NEW_LISTENING_SOCKET`, `SSH_HARDENING_REGRESSION`, `NEW_SUID_BINARY`, `FIREWALL_DISABLED`, `SYSCTL_REGRESSION`, `SCORE_DROP` on Linux), atomic `0600` symlink-refused storage, and `.kcase` export (`kind="recon_baseline"`).
- **KaeruNet** (`kaeru_net_core.py`, `bin/kaeru-net`, `FP/apps/KaeruNet/core/.../CertInspector.kt`): pure-DER X.509 certificate inspector added alongside PCAP/PCAPNG leak inspector.
- **KaeruQR** (`kaeru_qr_stream.py`, `FP/apps/KaeruQR/core/.../QrStreamCodec.kt`): resumable `KQR1` stream sessions.
- **KaeruSDR** (`kaeru_sdr_core.py`, `bin/kaeru-sdr`, `FP/apps/KaeruSDR/core/.../RfAnomalyDetector.kt`): SDR spectrum capture replay.
- **KaeruKeyboard** (`FP/apps/KaeruKeyboard/core/.../OpSecPasteHygiene.kt`): URL tracker stripper, zero-width/bidi homograph detector, ephemeral Diceware helper.
- **KaeruLauncher** (`FP/apps/KaeruLauncher/core/.../TacticalProfile.kt`): `DAILY`/`TRAVEL`/`FIELD` drawer visibility profiles.
- **KaeruControl** (`kaeru_control_core.py`, `bin/kaeru-control`): live backups & posture cards.
- **Slot B Recovery QR** (`FB/slotb-crypt/recovery_qr.py`): `split_recovery_uri` / `reconstruct_recovery_uri` (`KSS1` M-of-N shares) + `split`/`reconstruct` CLI subcommands.
- **Performance Gate** (`FB/ryu-perf.py`): `--compare <baseline.json> <current.json>` regression detector and `--report-md` Markdown summary.

### 9.4 Unified Verification
- `FB/tests/test_cross_os_interop.py`: 10/10 cross-OS compatibility tests pinning `KPV2`/`KNV2`, `KSS1`, `KQR1`/`KQA1`, `.kcase` (+ live `kotlinc`), `ryu-shared.sh` HMAC clip & backup, live Python -> C++20 `ryu-field-kit-v1` single & FAT32-split installs, `KaeruVoice` WAV redaction & receipt, `KaeruDolphy` signal fingerprints & DuckyScript, `KaeruFiles` triage & wipe receipt, `KaeruPrivacyAudit` `KPA1` `.kcase`, and `slotb-crypt` `KSS1`.

## 10. Waves 10–12 Additions & Consolidation

### 10.1 Cross-OS Security & Recovery Additions
- **USB Vault Backup / Restore & Field Kit Verifier**: `kaeru-usb-backup.sh` (`FP/security-modes/`) and `discover_usb_field_kits` / `verify_usb_field_kit` in `kaeru_control_core.py` + `bin/kaeru-control` (plus `triage_directory` / `export_triage_kcase` in `kaeru_files_core.py` and `bin/kaeru-files`).
- **AVB Rollback Guard**: `FP/recovery/ryu/rollback_guard.{h,cpp}` checks anti-rollback invariants before flashing/updating boot images in Ryu Recovery.
- **`KCV1` PNG Cover Carrier**: `kaeru_drop_core.py` + `FP/apps/KaeruDrop/core/.../CoverCarrier.kt` embed AES-256-GCM payloads inside a CRC-verified `kaEr` PNG chunk strictly before `IEND` (`36 B` header AAD: `KCV1 | iter | salt(16) | nonce(12)`), rejecting duplicate chunks, trailing garbage, and traversal filenames.
- **`VaultHealthAudit` & `KOTP1` Encrypted TOTP Ring**: `kaeru_pass_core.py` + `FP/apps/KaeruPass/core/.../{VaultHealthAudit,TotpRingCodec}.kt` score vault reuse/weak-entropy/staleness/missing-TOTP via per-audit ephemeral HMAC-SHA256 (zero plaintext leaks) and export/import `KOTP1\x00` containers (`38 B` header AAD, atomic `0600`). Hidden during duress sessions.
- **Deterministic `BurnSweep`**: `sweep_expired_burn_notes` / `sweep_burn_notes_file` (`kaeru_notes_core.py`, `bin/kaeru-notes`, `NotesVault.kt`) purge expired burn notes while preserving dual-slot `KNV2` sibling slots and never returning purged titles or bodies.
- **`IocCorrelator`**: `kaeru_osint_core.py` + `FP/apps/KaeruOSINT/src/org/froggerpro/osint/IocCorrelator.kt` extract, refang, correlate, and emit byte-for-byte canonical defanged JSON and Markdown overlap reports across cases.

### 10.2 Shared-Library Consolidation & Calm UX
- **Android `KaeruCommon`**: centralized `KaeruCaseBundle.kt`, `KaeruQrStream.kt`, and `KaeruDuressEnvelope.kt`, eliminating duplicated codecs across `KaeruPass`, `KaeruNotes`, `KaeruPrivacyAudit`, `KaeruQR`, `KaeruDrop`, `KaeruDolphy`, `KaeruOSINT`, `KaeruRecon`, `KaeruSDR`, `KaeruCamera`, and `KaeruVoice` (-1,074 net LOC in `FP 27182a0`).
- **Linux `kaeru_fs.py`**: zero-dep shared helper (`read_regular_bytes`, `atomic_write_0600`, `safe_rel_path`, `zeroize_bytes`) adopted across all Linux Kaeru cores (completing with `kaeru_casebook.py`, `kaeru_pass_core.py`, and `kaeru_notes_core.py` in Wave 12).
- **Android POSIX `kaeru-shell-lib.sh`**: zero-dep `sh`/`mksh` + `sha256sum` safe-file helper sourced by `kaeru-usb-linux.sh`, `kaeru-usb-backup.sh`, and `kaeru-panic.sh`.
- **Recovery `ryu_common.h`**: header-only deduplication across 9 C++ files plus `ToolsPage()` grouped into 4 sub-menus (`Install & Flash`, `Backups & Verify`, `Files & USB`, `System & Settings`).
- **Calm UI declutter**: secondary/advanced panels folded into `Gtk.Expander(..., expanded=False)` in Linux GTK4 apps, `AddonAccordionGroup` in `RyuHeart`, and `<details>` CLI drawers in `reapingonline.org` (`site/index.html`, `site/downloads.html`).

### 10.3 Cross-OS Interop Suite (`18/18`)
- `FB/tests/test_cross_os_interop.py` expands from 10 to **18** cross-OS tests, adding `CertInspector` DER X.509, `KaeruVoice` PII auto-redaction, live `kaeru-usb-linux.sh` list/verify/dry-run, `KOTP1` exact SHA-256, `VaultHealthAudit` parity, `BurnSweep` no-leak parity, `KCV1` PNG Cover Carrier exact SHA-256 (`6509dde3...`), and `IocCorrelator` canonical defanged JSON parity.

## 11. Known Notes / Next Steps

- Run a Soong build of `KaeruDrop` to refresh its `classpath.rsp` with the newly added `Aperture_com.google.zxing_core` dependency (verified compiling cleanly when supplied from `KaeruQR`'s `classpath.rsp`).
- On-device validation is pending for Ryu Recovery Stage 2/2.5 target screens, `kaeru-usb-linux.sh` live flashing on hardware, and Wave 3–8 Android/Linux UI flows (all host unit tests, ASan/UBSan C++ suites, sequential `typecheck-app.sh`, `offline-tests.sh`, and cross-OS vector tests pass).
- Firewall tests in `FP/security-modes/tests/run-host-tests.sh` skip on hosts without `iptables`/`ip6tables`/`ip`/`ping`/`unshare`.
