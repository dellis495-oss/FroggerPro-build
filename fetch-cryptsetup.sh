#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Fetch Alpine Linux's aarch64 cryptsetup and exactly its runtime libraries (musl), verify them,
# and stage them as a ROM prebuilt so kaeru-vault can make LUKS2 vaults without any chroot.
#
#   frogger-build/fetch-cryptsetup.sh           # fetch + verify + stage + generate Android.bp
#   frogger-build/fetch-cryptsetup.sh --check   # re-verify what is staged against the pins
#
# Trust: packages come over HTTPS from Alpine's CDN; each .apk's control segment is checked
# against the Q1 (SHA-1) checksum in APKINDEX, and every staged file against SHA256SUMS. On the
# first run SHA256SUMS is written (review it, then commit it); later runs refuse any change.
# Output: device/nothing/FroggerPro/prebuilts/cryptsetup/ (files, SHA256SUMS, SOURCE.md,
# Android.bp). On the phone:
#   /system_ext/bin/cryptsetup                       wrapper (sh)
#   /system_ext/bin/kaeru-cryptsetup/{ld-musl-aarch64.so.1,cryptsetup}
#   /system_ext/etc/kaeru-cryptsetup/*.so*           Alpine's libs (never loaded by bionic)
set -euo pipefail

ALPINE=v3.24
REPO="https://dl-cdn.alpinelinux.org/alpine/$ALPINE/main/aarch64"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$ROOT/device/nothing/FroggerPro/prebuilts/cryptsetup"
WORK="$ROOT/out/fetch-cryptsetup"
CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

die() { echo "ERROR: $*" >&2; exit 1; }

if [ "$CHECK_ONLY" = 1 ]; then
    [ -s "$DEST/SHA256SUMS" ] || die "no $DEST/SHA256SUMS"
    (cd "$DEST/files" && sha256sum -c --quiet ../SHA256SUMS) || die "staged files do not match SHA256SUMS"
    echo "OK: staged cryptsetup matches SHA256SUMS"
    exit 0
fi

mkdir -p "$WORK/apk" "$DEST"
cd "$WORK"
echo "== APKINDEX ($REPO)"
curl -fsSL --proto '=https' --tlsv1.2 -o APKINDEX.tar.gz "$REPO/APKINDEX.tar.gz"
tar -xzf APKINDEX.tar.gz APKINDEX

# Resolve cryptsetup's runtime closure from APKINDEX (D: deps, p: provides).
python3 -I - "$WORK/APKINDEX" > pkgs.txt <<'PY'
import sys
recs, cur = [], {}
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.rstrip("\n")
    if not line:
        if cur: recs.append(cur); cur = {}
        continue
    k, _, v = line.partition(":")
    cur.setdefault(k, []).append(v)
if cur: recs.append(cur)
by_name, provider = {}, {}
for r in recs:
    name = r["P"][0]
    by_name[name] = r
    for p in " ".join(r.get("p", [])).split():
        provider.setdefault(p.split("=")[0], name)
want, todo = [], ["cryptsetup"]
while todo:
    n = todo.pop()
    if n in want: continue
    if n not in by_name: sys.exit(f"package {n} not in APKINDEX")
    want.append(n)
    for d in " ".join(by_name[n].get("D", [])).split():
        if d.startswith("!"): continue
        d = d.split("=")[0].split(">")[0].split("<")[0]
        todo.append(provider.get(d, d) if d not in by_name else d)
for n in sorted(want):
    r = by_name[n]
    print(n, r["V"][0], r["C"][0])
PY
echo "  closure: $(awk '{print $1}' pkgs.txt | tr '\n' ' ')"

rm -rf stage && mkdir -p stage/bin stage/lib
while read -r name ver csum; do
    f="$name-$ver.apk"
    [ -s "apk/$f" ] || curl -fsSL --proto '=https' --tlsv1.2 -o "apk/$f" "$REPO/$f"
    # APKINDEX C: is "Q1" + base64(SHA-1) of the .apk's control segment (its 2nd gzip member).
    python3 -I - "apk/$f" "$csum" <<'PY' || die "checksum mismatch for $f"
import base64, hashlib, sys, zlib
data = open(sys.argv[1], "rb").read()
members, pos = [], 0
while pos < len(data):
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    d.decompress(data[pos:])
    end = len(data) - len(d.unused_data)
    members.append(data[pos:end]); pos = end
if len(members) < 3: sys.exit("not a signed .apk (expected signature, control, data)")
want = sys.argv[2]
if not want.startswith("Q1"): sys.exit("unsupported checksum " + want)
got = "Q1" + base64.b64encode(hashlib.sha1(members[1]).digest()).decode()
sys.exit(0 if got == want else f"{got} != {want}")
PY
    echo "  verified $f"
    mkdir -p "x/$name" && tar -xzf "apk/$f" -C "x/$name" 2>/dev/null || true
    for so in "x/$name"/lib/*.so* "x/$name"/usr/lib/*.so*; do
        [ -e "$so" ] || continue
        cp -L "$so" "stage/lib/$(basename "$so")"
    done
    [ -x "x/$name/sbin/cryptsetup" ] && cp "x/$name/sbin/cryptsetup" stage/bin/cryptsetup
    [ -x "x/$name/usr/sbin/cryptsetup" ] && cp "x/$name/usr/sbin/cryptsetup" stage/bin/cryptsetup
done < pkgs.txt
[ -s stage/bin/cryptsetup ] || die "cryptsetup binary not found in the packages"
[ -s stage/lib/ld-musl-aarch64.so.1 ] || die "musl loader not found"
mv stage/lib/ld-musl-aarch64.so.1 stage/bin/ld-musl-aarch64.so.1
# libc.musl-aarch64.so.1 is the same file as the loader in Alpine; cryptsetup's NEEDED uses it.
[ -e stage/lib/libc.musl-aarch64.so.1 ] || cp stage/bin/ld-musl-aarch64.so.1 stage/lib/libc.musl-aarch64.so.1

rm -rf "$DEST/files" && mkdir -p "$DEST/files" && cp -a stage/bin stage/lib "$DEST/files/"
NEW_SUMS=$(cd "$DEST/files" && find . -type f | sort | xargs sha256sum)
if [ -s "$DEST/SHA256SUMS" ]; then
    [ "$NEW_SUMS" = "$(cat "$DEST/SHA256SUMS")" ] || die "fetched files differ from the pinned SHA256SUMS (new Alpine release?): review, then delete SHA256SUMS to re-pin"
    echo "  matches pinned SHA256SUMS"
else
    echo "$NEW_SUMS" > "$DEST/SHA256SUMS"
    echo "  wrote $DEST/SHA256SUMS (first run: review and commit it)"
fi

{
    echo "# cryptsetup for kaeru-vault (Alpine Linux $ALPINE, aarch64, musl)"
    echo
    echo "Fetched by \`frogger-build/fetch-cryptsetup.sh\` from $REPO, each package checked against"
    echo "APKINDEX's control checksum and every file pinned in SHA256SUMS. GPL-2.0+ (cryptsetup,"
    echo "LVM2 libdevmapper) and other licenses as listed by each package; sources: the Alpine aports"
    echo "tree for these exact versions, https://gitlab.alpinelinux.org/alpine/aports ."
    echo
    echo "| package | version |"
    echo "|---|---|"
    awk '{print "| " $1 " | " $2 " |"}' "$WORK/pkgs.txt"
} > "$DEST/SOURCE.md"

python3 -I - "$DEST" <<'PY'
import os, sys
dest = sys.argv[1]
libs = sorted(os.listdir(os.path.join(dest, "files", "lib")))
out = ["// SPDX-License-Identifier: GPL-2.0-or-later",
       "// Generated by frogger-build/fetch-cryptsetup.sh: Alpine's cryptsetup + its musl libraries.",
       "// Run only through Alpine's loader (see cryptsetup.sh); bionic never loads these files.", ""]
names = []
for b in ("ld-musl-aarch64.so.1", "cryptsetup"):
    n = "kaeru_cs_bin_" + b.replace(".", "_").replace("-", "_")
    names.append(n)
    out += ["cc_prebuilt_binary {", f'    name: "{n}",', f'    srcs: ["files/bin/{b}"],',
            f'    stem: "{b}",', '    relative_install_path: "kaeru-cryptsetup",',
            "    check_elf_files: false,", "    strip: { none: true },",
            "    system_ext_specific: true,", "}", ""]
for l in libs:
    n = "kaeru_cs_lib_" + l.replace(".", "_").replace("-", "_").replace("+", "p")
    names.append(n)
    out += ["prebuilt_etc {", f'    name: "{n}",', f'    src: "files/lib/{l}",',
            f'    filename: "{l}",', '    relative_install_path: "kaeru-cryptsetup",',
            "    system_ext_specific: true,", "}", ""]
out += ["sh_binary {", '    name: "kaeru_cryptsetup",', '    src: "cryptsetup.sh",',
        '    filename: "cryptsetup",', "    system_ext_specific: true,",
        "    required: [" + ", ".join(f'"{n}"' for n in names) + "],", "}", ""]
open(os.path.join(dest, "Android.bp"), "w").write("\n".join(out))
PY

cat > "$DEST/cryptsetup.sh" <<'SH'
#!/system/bin/sh
# Alpine cryptsetup (musl) for kaeru-vault: run through Alpine's own loader and libraries.
D=/system_ext/bin/kaeru-cryptsetup
exec "$D/ld-musl-aarch64.so.1" --library-path /system_ext/etc/kaeru-cryptsetup "$D/cryptsetup" "$@"
SH
echo "== Staged in $DEST (add kaeru_cryptsetup to PRODUCT_PACKAGES)"
