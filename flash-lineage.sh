#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Flash a FroggerPro LineageOS build over stock (or another ROM) by fastboot.
#
#   frogger-build/flash-lineage.sh --check            # preflight only, touches nothing
#   frogger-build/flash-lineage.sh [--debug] [--wipe] [--with-chroots] # flash
#
#   Leaves the phone in fastboot when done (no automatic reboot); run `fastboot reboot`.
#
#   --with-chroots  after the phone boots, build the Kali and BlackArch chroot images over adb
#                   (frogger-build/finish-chroots.sh chroots; existing images are kept)
#
#   --debug  flash vendor_boot-debug.img (adb on early in boot, no auth, adb root)
#   --wipe   format userdata + metadata. Required when coming from stock Nothing OS
#            (different encryption keys); it erases everything on the phone.
#
# Writes to the phone's current slot and wipes super (also removes the other slot's
# stock system/vendor/etc), so there is no automatic A/B fallback to stock afterwards.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$ROOT/out/target/product/FroggerPro"
FB="$(command -v fastboot || echo "$ROOT/out/host/linux-x86/bin/fastboot")"
ADB="$(command -v adb || echo "$ROOT/out/host/linux-x86/bin/adb")"

CHECK_ONLY=0 DEBUG=0 WIPE=0 WITH_CHROOTS=0
for a in "$@"; do
    case "$a" in
        --check) CHECK_ONLY=1 ;;
        --debug) DEBUG=1 ;;
        --wipe)  WIPE=1 ;;
        --with-chroots) WITH_CHROOTS=1 ;;
        *) echo "unknown option: $a" >&2; exit 2 ;;
    esac
done

fail() { echo "PREFLIGHT FAIL: $*" >&2; exit 1; }
ok()   { echo "  ok  $*"; }

PHYSICAL=(boot init_boot dtbo vendor_boot recovery vbmeta vbmeta_system vbmeta_vendor pvmfw)
LOGICAL=(system system_ext product vendor odm system_dlkm vendor_dlkm)

echo "== Preflight: $OUT"
for p in "${PHYSICAL[@]}" "${LOGICAL[@]}" super_empty; do
    [ -s "$OUT/$p.img" ] || fail "missing $p.img"
done
[ "$DEBUG" -eq 0 ] || [ -s "$OUT/vendor_boot-debug.img" ] || fail "missing vendor_boot-debug.img"
ok "all images present ($(date -r "$OUT/vendor_dlkm.img" '+%F %T') vendor_dlkm)"

# Rollback protection: the phone stores the highest rollback index it has booted and refuses
# anything lower, so every boot-chain image must carry this build's index (never 0, never an
# older stock index). A mismatch here would brick the phone until a matching image is flashed.
AVB="$ROOT/out/host/linux-x86/bin/avbtool"
[ -x "$AVB" ] || fail "avbtool missing ($AVB)"
rb_of() { "$AVB" info_image --image "$1" 2>/dev/null | sed -n 's/^ *Rollback Index: *//p' | head -n 1; }
RB_BOOT=$(rb_of "$OUT/boot.img")
[[ "$RB_BOOT" =~ ^[1-9][0-9]*$ ]] || fail "boot.img rollback index is '${RB_BOOT:-none}'"
for v in recovery vbmeta vbmeta_system vbmeta_vendor; do
    RB=$(rb_of "$OUT/$v.img")
    [ "$RB" = "$RB_BOOT" ] || fail "$v.img rollback index ${RB:-none} != boot.img $RB_BOOT (stale or hand-made image)"
done
ok "rollback indexes match across boot, recovery, and vbmeta ($RB_BOOT)"

# pvmfw: vbmeta must carry a hash descriptor for this build's own pvmfw, and that image is
# flashed below. A self-signed vbmeta without one, next to stock pvmfw, makes ABL refuse to
# boot the slot within seconds (2026-11-26; see PRODUCT_BUILD_PVMFW_IMAGE in ryukaeruos_FroggerPro.mk).
VBMETA_INFO=$("$AVB" info_image --image "$OUT/vbmeta.img" 2>/dev/null || true)
printf '%s\n' "$VBMETA_INFO" | grep >/dev/null -E "Partition Name: +pvmfw$" \
    || fail "vbmeta.img has no pvmfw descriptor (PRODUCT_BUILD_PVMFW_IMAGE := false again?)"
if ! VBMETA_VERIFY=$("$AVB" verify_image --image "$OUT/vbmeta.img" --follow_chain_partitions 2>&1); then
    printf '%s\n' "$VBMETA_VERIFY" >&2
    fail "AVB verification failed for the boot chain or one of its partitions"
fi
printf '%s\n' "$VBMETA_VERIFY" | grep >/dev/null -E "Successfully verified sha256 hash of (.*/)?pvmfw\.img " \
    || fail "pvmfw.img does not match the hash vbmeta.img records for it"
ok "AVB chain verified, including the pvmfw image"

ML="$OUT/vendor_dlkm/lib/modules/modules.load"
[ -s "$ML" ] || fail "no $ML"
fr=$(grep -nE '^qti-fixed-regulator(\.ko)?$' "$ML" | cut -d: -f1 || true)
dr=$(grep -nE '^msm_drm(\.ko)?$' "$ML" | cut -d: -f1 || true)
[ -n "$fr" ] && [ -n "$dr" ] && [ "$fr" -lt "$dr" ] \
    || fail "qti-fixed-regulator.ko (line ${fr:-none}) must load before msm_drm.ko (line ${dr:-none}) - display dvdd_en fix"
ok "qti-fixed-regulator #$fr before msm_drm #$dr"

total=$(wc -l < "$ML")
[ "$dr" -lt "$((total - 10))" ] || fail "msm_drm is at #$dr of $total: it fell through to the stock-list tail (broken name in kernel-modules.mk?)"
fp=$(grep -nE '^frpc-adsprpc(\.ko)?$' "$ML" | cut -d: -f1 || true)
[ -n "$fp" ] && [ "$fp" -lt "$((total - 10))" ] || fail "frpc-adsprpc is at #${fp:-none} of $total: it fell through to the stock-list tail"
ok "msm_drm #$dr and frpc-adsprpc #$fp are in their declared place, not the tail"

LOADED=$( { cat "$ML" "$OUT/vendor_ramdisk/lib/modules/modules.load"; find "$OUT/system_dlkm" -name modules.load -exec cat {} +; } 2>/dev/null | sed 's/\.ko$//; s|.*/||' | sort -u)
DROPPED=$(grep -v '^#' "$ROOT/device/nothing/FroggerPro/kernel-modules.mk" | grep -oE '[A-Za-z0-9_.-]+\.ko' | sed 's/\.ko$//' | sort -u \
    | comm -23 - <(echo "$LOADED") | grep -vxE 'awinic_haptic' || true)
[ -z "$DROPPED" ] || fail "declared in kernel-modules.mk but not in any built load list: $(echo $DROPPED)"
ok "every module named in kernel-modules.mk made it into a load list"

KREL=$(modinfo -F vermagic "$OUT/vendor_dlkm/lib/modules/msm_drm.ko" | awk '{print $1}')
for m in machine_dlkm btfm_slim_codec qti-fixed-regulator focaltech_fts qrtr; do
    f=$(find "$OUT/vendor_dlkm/lib/modules" "$OUT/vendor_ramdisk/lib/modules" -name "$m.ko" 2>/dev/null | head -1 || true)
    [ -n "$f" ] || fail "$m.ko not packaged"
    v=$(modinfo -F vermagic "$f" | awk '{print $1}')
    [ "$v" = "$KREL" ] || fail "$m.ko is built for $v, kernel modules are $KREL (stale module)"
done
ok "machine_dlkm, btfm_slim_codec, qti-fixed-regulator, focaltech_fts, qrtr built for $KREL"

RL="$OUT/vendor_ramdisk/lib/modules/modules.load.recovery"
[ -s "$RL" ] && [ "$(wc -l < "$RL")" -ge 300 ] \
    || fail "vendor_ramdisk modules.load.recovery missing or short ($( [ -s "$RL" ] && wc -l < "$RL" || echo 0) entries): recovery/fastbootd will come up without display/USB"
for m in msm_drm dwc3-msm i2c-msm-geni; do grep -qx "$m" "$RL" || fail "$m not in modules.load.recovery"; done
diff -q <(sed 's/\.ko$//' "$ROOT/device/nothing/FroggerPro/configs/kernel/recovery-modules.load") <(sed 's/\.ko$//' "$RL") >/dev/null \
    || fail "modules.load.recovery differs from configs/kernel/recovery-modules.load (stock order); stale vendor_boot?"
ok "modules.load.recovery: $(wc -l < "$RL") modules in stock order (recovery/fastbootd)"

shopt -s nullglob  # Ryu Recovery has no drivers of its own
# Recovery ramdisk lands on top of vendor_ramdisk, so its lib/modules/*.ko win.
# Walk every concatenated newc segment as the kernel does; the last copy of a path wins.
RT=$(mktemp -d); trap 'rm -rf "$RT"' EXIT
"$ROOT/out/host/linux-x86/bin/unpack_bootimg" --boot_img "$OUT/recovery.img" --out "$RT/u" > "$RT/u.txt"
"$ROOT/out/host/linux-x86/bin/unpack_bootimg" --boot_img "$OUT/boot.img" --out "$RT/b" > "$RT/b.txt"
# The bootloader hands KeyMint the boot header's os_version / os_patch_level, before any prop is read.
hdr() { sed -n "s/^$2: *//p" "$1" | head -n 1; }
REC_OSV=$(hdr "$RT/u.txt" 'os version'); REC_SPL=$(hdr "$RT/u.txt" 'os patch level')
BOOT_OSV=$(hdr "$RT/b.txt" 'os version'); BOOT_SPL=$(hdr "$RT/b.txt" 'os patch level')
[ -n "$REC_OSV" ] && [ -n "$REC_SPL" ] && [ -n "$BOOT_OSV" ] && [ -n "$BOOT_SPL" ] \
    || fail "could not read os version / patch level from recovery.img or boot.img headers"
[ "$(printf '%s\n%s\n' "$REC_OSV" "$BOOT_OSV" | sort -V | tail -n 1)" = "$BOOT_OSV" ] \
    && [ "$(printf '%s\n%s\n' "$REC_SPL" "$BOOT_SPL" | sort | tail -n 1)" = "$BOOT_SPL" ] \
    || fail "recovery.img header reports os $REC_OSV / $REC_SPL, newer than boot.img $BOOT_OSV / $BOOT_SPL: booting it would break /data encryption keys (bootimg.mk pins these)"
ok "recovery.img header os $REC_OSV / $REC_SPL <= boot.img $BOOT_OSV / $BOOT_SPL (KeyMint-safe)"
"$ROOT/out/host/linux-x86/bin/lz4" -dc "$RT/u/ramdisk" > "$RT/rd.cpio" 2>/dev/null || fail "recovery.img ramdisk is not lz4"
python3 -I - "$RT/rd.cpio" "$RT/ko" <<'PY' || fail "could not parse recovery ramdisk"
import os, sys
data, out, pos, last = open(sys.argv[1], 'rb').read(), sys.argv[2], 0, {}
while True:
    pos = data.find(b'070701', pos)
    if pos < 0: break
    h = data[pos:pos+110]
    if len(h) < 110: break
    mode, fsize, nsize = int(h[14:22], 16), int(h[54:62], 16), int(h[94:102], 16)
    name = data[pos+110:pos+110+nsize-1].decode(errors='replace')
    body = (pos + 110 + nsize + 3) & ~3
    if name == 'TRAILER!!!':
        pos = (body + fsize + 3) & ~3
        continue
    if mode & 0o170000 == 0o100000 and (
            (name.startswith('lib/modules/') and name.endswith('.ko'))
            or name in ('prop.default', 'system/etc/prop.default')):
        last[name] = data[body:body+fsize]
    pos = (body + fsize + 3) & ~3
os.makedirs(out)
props = last.pop('system/etc/prop.default', None) or last.pop('prop.default', None)
last.pop('prop.default', None)
if props is not None: open(os.path.join(os.path.dirname(out), 'prop.default'), 'wb').write(props)
for n, b in last.items(): open(os.path.join(out, os.path.basename(n)), 'wb').write(b)
PY
for f in "$RT"/ko/*.ko; do
    v=$(modinfo -F vermagic "$f" | awk '{print $1}')
    [ "$v" = "$KREL" ] || fail "recovery.img lib/modules/$(basename "$f") is built for $v, kernel is $KREL (the module overlay of bootimg.mk is missing)"
done
ok "recovery.img lib/modules: $(ls "$RT/ko" | wc -l) modules, all $KREL"
shopt -u nullglob

# Recovery's KeyMint reports recovery's version/patch to the TEE before anything can fix
# the props. If any is HIGHER than the ROM's, it upgrades the rollback-resistant /data
# metadata key and Android can never unlock /data again (INVALID_KEY_BLOB -33; 2026-11-20).
[ -s "$RT/prop.default" ] || fail "no prop.default in recovery.img ramdisk"
python3 -I - "$RT/prop.default" "$OUT/system/build.prop" "$OUT/vendor/build.prop" <<'PY' \
    || fail "recovery reports a newer Android version/patch than the ROM: booting it would break /data encryption keys. Rebuild recovery.img (check recovery/kaeru-recovery-props.py and BoardConfig.mk PLATFORM_VERSION / *_SECURITY_PATCH)"
import re, sys
def props(p):
    d = {}
    for line in open(p, errors='replace'):
        if '=' in line and not line.lstrip().startswith('#'):
            k, v = line.rstrip('\n').split('=', 1); d[k.strip()] = v.strip()
    return d
rec, sysp, ven = (props(p) for p in sys.argv[1:4])
def ver(s): return tuple(int(x) for x in re.findall(r'\d+', s)) or (0,)
checks = [('ro.build.version.release', sysp, ver),
          ('ro.build.version.security_patch', sysp, str),
          ('ro.vendor.build.security_patch', ven, str)]
bad = 0
for key, rom, conv in checks:
    r, o = rec.get(key), rom.get(key)
    if r is None or o is None:
        print(f"  missing {key}: recovery={r} rom={o}", file=sys.stderr); bad = 1; continue
    if conv(r) > conv(o):
        print(f"  {key}: recovery {r} > ROM {o}", file=sys.stderr); bad = 1
    else:
        print(f"  ok  {key}: recovery {r} <= ROM {o}")
sys.exit(bad)
PY
ok "recovery version/patch levels do not exceed the ROM's (KeyMint-safe)"

if [ -f "$SCRIPT_DIR/check-ryu-recovery.py" ]; then
    python3 -I "$SCRIPT_DIR/check-ryu-recovery.py" "$OUT/recovery.img" --out "$OUT" --boot "$OUT/boot.img" --vendor-boot "$OUT/vendor_boot.img" \
        || fail "Ryu Recovery check failed ($OUT/recovery.img); fix the reported issues before flashing"
    ok "Ryu Recovery image check passed"
fi

IC=$(find "$OUT/vendor_dlkm/lib/modules" -name icnss2.ko | head -1)
[ -n "$IC" ] && ! strings "$IC" | grep >/dev/null 'ASSERT at line' \
    || fail "icnss2.ko built with CONFIG_ICNSS2_DEBUG (ICNSS_ASSERT -> BUG): recovery panics at ~22s on missing DMS MAC"
ok "icnss2.ko is a production build (no debug BUG asserts)"

QRTR=$(find "$OUT/vendor_ramdisk/lib/modules" -name qrtr.ko 2>/dev/null | head -1 || true)
[ -n "$QRTR" ] && grep -q 'QRTR client node exceeds max lookup limit' "$QRTR" \
    || fail "qrtr.ko missing or unpatched in vendor_boot ramdisk"
ok "qrtr.ko present in vendor_boot ramdisk"

# Standalone `m libc` builds libc.vendor_ramdisk / libc.ramdisk into vendor_ramdisk/system/lib64
# and ramdisk/system/lib64, which mkbootfs then sweeps into vendor_boot.img / init_boot.img.
# Neither ramdisk has any dynamically linked executables, and leaked Android 17 bionic libs
# (hardened_malloc + 16 KiB __stack_chk_guard) collide with recovery's own init/linker64.
for rd in vendor_ramdisk ramdisk; do
    STRAY=$(find "$OUT/$rd/system/lib64" -maxdepth 1 -name '*.so' 2>/dev/null || true)
    [ -z "$STRAY" ] || fail "stray shared libs in $rd/system/lib64 (left over from 'm libc'?): $(echo $STRAY) — rm -rf $OUT/$rd/system/lib64 and rebuild"
done
ok "no stray bionic .so libs in vendor_ramdisk or init_boot ramdisk"

# SystemConfig skips permission files not ending in .xml; a skipped privapp allowlist makes
# system_server refuse to start (boot loop at the animation, seen 2026-11-22 with F-Droid/NetHunter).
NONXML=$(find "$OUT"/{system,system_ext,product,vendor,odm}/etc/permissions -maxdepth 1 -type f ! -name '*.xml' 2>/dev/null || true)
[ -z "$NONXML" ] || fail "permission files without .xml (Android ignores them; use filename_from_src): $(echo $NONXML)"
ok "all etc/permissions files are .xml"

# GKI 6.6 boot safety: enabling Yama/Landlock prepends them ahead of SELinux in CONFIG_LSM
# (breaking Android/KernelSU-Next ptrace & LSM hook ordering), and INIT_ON_FREE_DEFAULT_ON
# breaks Qualcomm sm7750 DMA/KGSL blobs.
KCFG="$OUT/obj/KERNEL_OBJ/.config"
if [ -f "$KCFG" ]; then
    BAD_KCFG=$(grep -E '^(CONFIG_SECURITY_YAMA|CONFIG_SECURITY_LANDLOCK|CONFIG_INIT_ON_FREE_DEFAULT_ON)=y$' "$KCFG" || true)
    [ -z "$BAD_KCFG" ] || fail "non-GKI kernel security config enabled (causes boot animation hang): $(echo $BAD_KCFG)"
    ok "kernel .config is GKI-safe (no Yama/Landlock/INIT_ON_FREE)"
fi

# Android never extracts compressed JNI .so libraries for non-updated APKs on read-only
# /system, /system_ext, or /product partitions; shipping them without an extracted lib/ dir
# guarantees UnsatisfiedLinkError crashes (and Direct Boot failures).
BAD_APKS=$(python3 -I - "$OUT" <<'PY'
import os, sys, zipfile
out = sys.argv[1]
bad = []
for part in ("system", "system_ext", "product"):
    for sub in ("app", "priv-app"):
        base = os.path.join(out, part, sub)
        if not os.path.isdir(base):
            continue
        for root, _, files in os.walk(base):
            for fn in files:
                if not fn.endswith(".apk"):
                    continue
                p = os.path.join(root, fn)
                if os.path.isdir(os.path.join(root, "lib")):
                    continue
                try:
                    with zipfile.ZipFile(p) as z:
                        comp = sum(1 for zi in z.infolist() if zi.filename.startswith("lib/") and zi.filename.endswith(".so") and zi.compress_type != 0)
                    if comp > 0:
                        bad.append(f"{os.path.relpath(p, out)}({comp} compressed .so)")
                except Exception as exc:
                    bad.append(f"{os.path.relpath(p, out)}(unreadable:{type(exc).__name__})")
if bad:
    print(" ".join(bad))
PY
)
[ -z "$BAD_APKS" ] || fail "read-only partition APKs with unextracted compressed .so libs (stage via prebuilt_etc + post-boot pm install): $BAD_APKS"
ok "no read-only partition APKs with unextracted compressed .so libs"

# Ryū KaeruOS Security OS suite check (non-fatal notice if an older pre-security build is checked).
KAERU_MISSING=()
for bin in kaeru-mode kaeru-vault kaeru-bfu kaeru-glyph kaeru-compartment; do
    [ -x "$OUT/system_ext/bin/$bin" ] || KAERU_MISSING+=("$bin")
done
if [ "${#KAERU_MISSING[@]}" -eq 0 ] && [ -f "$OUT/system_ext/etc/init/init.kaeru-security.rc" ]; then
    ok "Ryū KaeruOS security suite present (kaeru-mode/vault/bfu/glyph/compartment + init rc)"
else
    echo "  note: Ryū KaeruOS security suite not yet in this out/ build (missing: ${KAERU_MISSING[*]:-init.kaeru-security.rc})"
fi
if [ -f "$OUT/product/etc/kaeru-apps/apps.list" ]; then
    [ -x "$OUT/system_ext/bin/kaeru-preinstall-apps.sh" ] && [ -f "$OUT/system_ext/etc/init/init.kaeru-apps.rc" ] \
        || fail "kaeru-apps staged in /product/etc/kaeru-apps/ without kaeru-preinstall-apps.sh / init.kaeru-apps.rc"
    PRE_CNT=$(grep -vcE '^(#|$)' "$OUT/product/etc/kaeru-apps/apps.list" || echo 0)
    ok "post-boot /data/app preinstaller ready ($PRE_CNT APK(s) in /product/etc/kaeru-apps)"
fi
if [ -f "$OUT/product/etc/security/adb_keys" ]; then
    echo "  note: host adb_keys baked into /product (use KAERU_RELEASE_HARDEN=true for shareable builds)"
else
    ok "no baked host adb_keys (release-hardened ADB posture)"
fi

AVB_FLAGS=$(printf '%s\n' "$VBMETA_INFO" | awk '/Flags:/{print $2; exit}' || true)
if [ "$AVB_FLAGS" = "0" ]; then
    ok "vbmeta.img AVB verification enabled (Flags: 0)"
elif [ -n "$AVB_FLAGS" ]; then
    echo "  note: vbmeta.img has Flags: $AVB_FLAGS (use KAERU_RELEASE_HARDEN=true / user build for Flags: 0)"
fi

BUILD_TYPE=$(awk -F= '$1=="ro.build.type"{print $2; exit}' "$OUT/system/build.prop" 2>/dev/null || true)
if [ "$BUILD_TYPE" = "user" ]; then
    ok "build variant: user"
elif [ -n "$BUILD_TYPE" ]; then
    echo "  note: build variant is $BUILD_TYPE (use 'lunch ryukaeruos_FroggerPro-cp2a-user' for public release)"
fi

# Verify vbmeta.img is not signed with AOSP's public AVB testkey on release-hardened builds.
VBMETA_KEY=$(printf '%s\n' "$VBMETA_INFO" | awk '/Public key \(sha1\):/{print tolower($NF); exit}' || true)
case "$VBMETA_KEY" in
    cdbb77177f731920bbe0a0f94f84d9038ae0617d|6474a3f23259eaee2a5d885fa0869b0baba63712|2597c218aae470a130f61162feaae70afd97f011|5227b569de003adc7f8ec3fc03e05dfbd969abad)
        if [ "$BUILD_TYPE" = "user" ] || { [ "$AVB_FLAGS" = "0" ] && [ ! -f "$OUT/product/etc/security/adb_keys" ]; }; then
            fail "vbmeta.img is signed with a public AOSP AVB testkey ($VBMETA_KEY) — configure a private BOARD_AVB_KEY_PATH before release!"
        else
            echo "  WARNING: vbmeta.img is signed with a public AOSP AVB testkey ($VBMETA_KEY) — do not lock bootloader or ship!" >&2
        fi
        ;;
    "")
        echo "  note: could not read vbmeta.img signing key SHA-1"
        ;;
    *)
        ok "vbmeta.img signed with non-testkey AVB key (${VBMETA_KEY:0:12}...)"
        ;;
esac

if [ -f "$OUT/system_ext/etc/init/init.frogger-lastkmsg.rc" ]; then
    echo "  note: init.frogger-lastkmsg.rc present (omitted when KAERU_RELEASE_HARDEN=true)"
else
    ok "no adb-shell pstore dump (init.frogger-lastkmsg.rc omitted)"
fi

[ "$CHECK_ONLY" -eq 1 ] && { echo "== Preflight passed (no changes made)."; exit 0; }

echo
echo "== Device"
SERIAL=${ANDROID_SERIAL:-}
if "$ADB" get-state >/dev/null 2>&1; then
    adb_serial=$("$ADB" get-serialno) || fail "could not identify the adb device"
    [ -n "$adb_serial" ] && [ "$adb_serial" != unknown ] || fail "adb reported an unknown serial"
    [ -z "$SERIAL" ] || [ "$SERIAL" = "$adb_serial" ] || fail "adb device does not match ANDROID_SERIAL"
    SERIAL=$adb_serial
    adb_product=$("$ADB" -s "$SERIAL" shell getprop ro.product.device </dev/null | tr -d '\r') ||
        fail "cannot identify Android device before reboot"
    [[ ${adb_product,,} == froggerpro ]] || fail "connected phone is not FroggerPro"
    echo "  adb device found, rebooting to bootloader"
    "$ADB" -s "$SERIAL" reboot bootloader
fi
wait_fastboot() {
    local devices candidates=()
    for _ in $(seq 1 30); do
        devices=$("$FB" devices) || fail "could not enumerate fastboot devices"
        mapfile -t candidates < <(awk -v serial="$SERIAL" '$2 == "fastboot" && (serial == "" || $1 == serial) { print $1 }' <<< "$devices")
        if [ "${#candidates[@]}" -gt 1 ]; then
            fail "multiple fastboot devices found; set ANDROID_SERIAL to the phone you intend to flash"
        fi
        if [ "${#candidates[@]}" -eq 1 ]; then
            SERIAL=${candidates[0]}
            return 0
        fi
        sleep 2
    done
    fail "no matching fastboot device found after waiting 60s"
}
wait_fastboot
fb() { "$FB" -s "$SERIAL" "$@"; }
PRODUCT=$(fb getvar product 2>&1 | tr -d '\r' | awk '/^product:/{print $2; exit}')
[[ ${PRODUCT,,} == froggerpro ]] || fail "bootloader product mismatch"
UNLOCKED=$(fb getvar unlocked 2>&1 | tr -d '\r' | awk '/unlocked:/{print $2; exit}')
[ "$UNLOCKED" = yes ] || fail "bootloader is not unlocked (got '${UNLOCKED:-unknown}')"
SLOT=$(fb getvar current-slot 2>&1 | tr -d '\r' | awk '/current-slot:/{print $2; exit}')
[[ "$SLOT" = a || "$SLOT" = b ]] || fail "invalid current slot: '${SLOT:-unknown}'"
[[ -z ${RYU_EXPECT_SLOT:-} || $SLOT == "$RYU_EXPECT_SLOT" ]] || fail "active slot changed before Android flash"
echo "  device $SERIAL unlocked, current slot: $SLOT"

if [ "$WIPE" -eq 0 ]; then
    echo "  WARNING: no --wipe. Booting Lineage on top of stock Nothing OS data will not work."
fi
echo
echo "About to flash device $SERIAL on slot $SLOT, wipe super$( [ "$WIPE" -eq 1 ] && echo ', and FORMAT userdata + metadata (erases the phone)')."
read -r -p "Continue flashing? [y/N]: " ans
case "$ans" in y|Y) ;; *) echo "aborted"; exit 1 ;; esac

VB=vendor_boot.img; [ "$DEBUG" -eq 1 ] && VB=vendor_boot-debug.img

# Logical partitions go in as one super.img flashed from the bootloader, so a broken
# recovery/fastbootd can't block the install. Layout mirrors super_empty.img.
# Built BEFORE anything is flashed: if lpmake fails, the phone is untouched.
OTHER=a; [ "$SLOT" = a ] && OTHER=b
SUPER="$OUT/super-flash-$SLOT.img"
echo "== Building $SUPER"

# Size of the partition an image fills. Android sparse images (ext4 from older sideload builds,
# erofs with -s) are smaller on disk than expanded, so read total_blks * blk_sz from the
# sparse header (magic 0xed26ff3a; blk_sz u32 at offset 12, total_blks u32 at offset 16).
img_size() {
    local magic blk blks
    magic=$(od -An -tx4 -N4 "$1" | tr -d ' ')
    if [ "$magic" = ed26ff3a ]; then
        blk=$(od -An -tu4 -j12 -N4 "$1" | tr -d ' ')
        blks=$(od -An -tu4 -j16 -N4 "$1" | tr -d ' ')
        echo $(( blk * blks ))
    else
        stat -c %s "$1"
    fi
}

args=(--metadata-size 65536 --super-name super --metadata-slots 3 --virtual-ab
      --device super:9663676416
      --group "qualcomm_dynamic_partitions_$SLOT:9659482112"
      --group "qualcomm_dynamic_partitions_$OTHER:9659482112")
for p in "${LOGICAL[@]}"; do
    sz=$(img_size "$OUT/$p.img")
    [ "$sz" -gt 0 ] || fail "could not size $p.img"
    args+=(--partition "${p}_$SLOT:readonly:$sz:qualcomm_dynamic_partitions_$SLOT"
           --image "${p}_$SLOT=$OUT/$p.img"
           --partition "${p}_$OTHER:readonly:0:qualcomm_dynamic_partitions_$OTHER")
done
"$ROOT/out/host/linux-x86/bin/lpmake" "${args[@]}" --sparse --output "$SUPER" \
    || fail "lpmake could not build $SUPER; nothing has been flashed"

if [ "$WIPE" -eq 1 ]; then
    echo "== Formatting userdata and metadata"
    fb -w
    fb erase metadata || fail "metadata erase failed after the userdata wipe"
fi

echo "== Bootloader: physical partitions (slot $SLOT)"
for p in boot init_boot dtbo recovery vbmeta vbmeta_system vbmeta_vendor pvmfw; do
    fb flash "${p}_$SLOT" "$OUT/$p.img"
done
fb flash "vendor_boot_$SLOT" "$OUT/$VB"
fb set_active "$SLOT"

echo "== Rebooting bootloader before super wipe/flash"
fb reboot bootloader
sleep 3
wait_fastboot

echo "== Bootloader: wipe and flash super"
fb erase super || echo "  note: bootloader declined erase super; overwriting via flash super"
fb flash super "$SUPER"
fb set_active "$SLOT"
# No automatic reboot: the phone stays in fastboot on slot $SLOT so it can be checked first.
echo "== Done. The phone is still in fastboot (slot $SLOT active)."
echo "   Reboot it yourself when ready: fastboot -s $SERIAL reboot   (first boot can take several minutes)"
if [ "$WITH_CHROOTS" -eq 1 ]; then
    echo
    echo "== Chroots (Kali + BlackArch) over adb: waiting for you to reboot the phone"
    [ "$WIPE" -eq 1 ] && echo "   After the wipe, enable USB debugging on the phone and tap Allow when it asks."
    ANDROID_SERIAL="$SERIAL" "$ROOT/frogger-build/finish-chroots.sh" chroots
fi
