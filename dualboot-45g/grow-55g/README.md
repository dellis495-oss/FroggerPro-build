# Grow slot b ryu_linux from 45 to 55 GiB

**From the stock table, use `ryukaeru.sh repartition`** (dry run; add `--go` to do it, `--bundle DIR` to pick
the image that goes on afterwards). It dumps the live table, builds the new one from that dump with
`make-gpt-stock.py`, writes it from slot a's recovery, reads it back, then erases and formats userdata.
Run `ryukaeru.sh flash both --wipe` straight after.

Do not reuse saved tables: the slot flags inside change, so an old dump stops matching (seen 2026-12-26).
In recovery, `repartition-55g.sh` needs `TMPDIR=/tmp`. Slot b must never find two matching Linux roots, so
userdata has to be erased when a Solo install was there.

The rest of this file is about growing the older 45 GiB table.

Why: `kali-linux-everything` ran out of room in the 44.5 GiB root. 10 GiB more comes from userdata,
the only neighbour (sda14 already ends at the last aligned block before the backup GPT).

| | 45 GiB (now) | 55 GiB |
|---|---|---|
| sda13 userdata | 2515528–49594111 (179.59 GiB) | 2515528–46972671 (169.59 GiB) |
| sda14 ryu_linux | 49594112–61390591 (11796480 blocks) | 46972672–61390591 (14417920 blocks, 1 MiB aligned) |
| nested p2 pmOS_root | 124928–11796474 | 124928–14417914 (14292987 blocks, 54.5 GiB) |

UUIDs, partition GUIDs, names and types do not change, so the slot b initramfs and `boot_b` cmdline
stay as they are.

**Destroys:** all Android data on slot a (userdata is wiped) and the Linux currently on ryu_linux
(its start moves). Back up anything you need from both first.

## Files
- `make-gpt.py OLD_P OLD_S NEW_P NEW_S`: offline; builds the 55 GiB tables from the 45 GiB ones.
  Refuses anything but the exact 45 GiB layout; changes only the two ranges and the CRCs (10 bytes per table).
- `repartition-55g.sh NEW_P NEW_S OLD_P OLD_S --yes`: on the phone, as root, from **recovery**.
  Refuses if userdata or ryu_linux is mounted or held, or if the live table is not byte-for-byte
  OLD_P/OLD_S. Reads back what it wrote. Swap the argument pairs to undo.
- `tables/` (gitignored, device-specific): `primary.45g`/`secondary.45g` are the tables written on
  2026-12-17 (`backups/ryu-45g-…/work/{primary,secondary}.new`); `*.55g` are make-gpt.py's output.
  Check `sha256sum -c SHA256SUMS` before copying them to the phone.

Tested offline (2026-12-17) on a sparse 61390848-block disk image: grow, refuse second run, undo
restores both 45 GiB tables exactly; `sfdisk --verify` clean, 251 free sectors before the backup GPT.

## Order
1. Build the 55 GiB bundle: `frogger-build/combined-build-only.sh --nethunter --build --reuse-android`
   (slot b image, `ryu_linux.img` = 59055800320 bytes). `flash-dualboot-clean.sh --nethunter --check`.
2. Back up Android data and anything on slot b.
3. Boot AERA recovery with adb root. Copy `tables/*` and `repartition-55g.sh` to `/tmp`, run
   `sha256sum -c SHA256SUMS`, then
   `sh repartition-55g.sh primary.55g secondary.55g primary.45g secondary.45g --yes`.
4. `adb reboot bootloader`; check `fastboot getvar partition-size:ryu_linux` = `0xDC0000000` (55 GiB).
5. `fastboot -w` (userdata is re-created at 169.59 GiB).
6. `frogger-build/flash-dualboot-clean.sh --nethunter --flash` (checks the 55 GiB size itself).
7. Boot slot a, then `frogger-build/verify-ryu-linux.sh BUNDLE` before using slot b.

From the stock table (no ryu_linux yet), build the tables with `make-gpt-stock.py` from a dump of the
phone and pass that dump as the old pair in step 3. Run `fastboot erase userdata` before `fastboot -w`,
so no solo Linux table is left inside userdata.

Each phone step needs the owner's go-ahead at the time.
