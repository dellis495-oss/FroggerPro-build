#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Fetch, verify, and stage official signed privacy, hardened media, and encrypted-comms APKs
# for Ryū KaeruOS into device/nothing/FroggerPro/prebuilts/privacy/.
#
# Network & Anonymity:
#   - orbot       (org.torproject.android)    : Android-wide Tor VPN for Dark mode
#   - firefoxfocus (org.mozilla.focus)       : Mozilla Firefox Focus
#   - torbrowser  (org.torproject.torbrowser) : Official Tor Browser (arm64-v8a)
#   - protonvpn   (ch.protonvpn.android)      : Official ProtonVPN Android client
#
# Encrypted Line (E2EE Voice/Video/Chat) & Hardened SMS/MMS:
#   - molly       (im.molly.app)              : Hardened Signal fork (E2EE calls/chat, encrypted DB, RAM wipe, Tor SOCKS5)
#   - simplex     (chat.simplex.app)          : Zero-identifier E2EE voice/video/messaging (no phone number, Tor-ready)
#   - mms         (org.fossify.messages)      : Zero-INTERNET offline hardened SMS/MMS client
#
# Hardened Gallery & Camera:
#   - gallery     (org.fossify.gallery)       : Zero-INTERNET offline gallery (hidden/PIN folders, EXIF tools)
#   - camera      (app.grapheneos.camera)     : Zero-INTERNET hardened camera (strips EXIF by default)
#
# Optional Upstream FOSS Recon, OSINT & Privacy Power-Tools (fetch explicitly or with `extras`):
#   - pcapdroid    (com.emanuelef.remote_capture) : Packet capture, PCAP export, TLS/tracker inspection
#   - wifianalyzer (com.vrem.wifianalyzer)        : Open-source Wi-Fi spectrum & channel analyzer
#   - airguard     (de.seemoo.at_tracking_detection) : AirTag / FindMy / Tile / SmartTag BLE tracker detector
#   - keepassdx    (com.kunzisoft.keepass.libre)  : Offline KeePass password/passkey/SSH vault
#   - aegis        (com.beemdevelopment.aegis)    : Encrypted offline 2FA / TOTP / HOTP vault
#   - appmanager   (io.github.muntashirakon.AppManager) : Root-capable APK/tracker/manifest/firewall inspector
#   - urlcheck     (com.trianguloy.urlchecker)    : URL unshortener, tracker stripper & reputation checker
#   - gpstest      (com.android.gpstest.osmdroid) : GNSS constellation & raw satellite signal monitor
#   - obtainium    (dev.imranr.obtainium)         : Direct GitHub/GitLab/F-Droid release updater
#
# Terminal and API use the same pinned F-Droid signer for their shared UID.
# Install on a clean device. Existing GitHub installations cannot be updated in place.
#   - termux       (com.termux)                   : Termux terminal and package environment
#   - termuxapi    (com.termux.api)               : Termux:API, exposes device APIs to Termux scripts
#
# Usage:
#   frogger-build/fetch-privacy-apps.sh --regenerate   # re-verify staged APKs offline & rebuild Android.bp/privacy.mk
#   frogger-build/fetch-privacy-apps.sh [all|extras|nethunter|orbot|firefoxfocus|...|pcapdroid|wifianalyzer|airguard|keepassdx|aegis|appmanager|urlcheck|gpstest|obtainium|whisperplus|termux|termuxapi]
#
# Every APK (fetched or already staged) must match frogger-build/privacy-app-pins.tsv
# (package name + signer cert SHA-256) or the run fails; a rejected download never replaces
# the staged copy. Tor Browser must also carry a valid GPG signature from the Tor Browser
# Developers key. apksigner, aapt2 and (for Tor Browser) gpg are required.
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DEST="$ROOT/device/nothing/FroggerPro/prebuilts/privacy"
APKSIGNER="$(command -v apksigner || find /opt/android-sdk "$HOME/Android/Sdk" "$ROOT/out/host/linux-x86" -name apksigner 2>/dev/null | head -n 1 || true)"
AAPT2="$(command -v aapt2 || find "$ROOT/out/host/linux-x86" /opt/android-sdk "$HOME/Android/Sdk" -name aapt2 2>/dev/null | head -n 1 || true)"
ZIPALIGN="$(command -v zipalign || find "$ROOT/out/host/linux-x86" /opt/android-sdk "$HOME/Android/Sdk" -name zipalign 2>/dev/null | head -n 1 || true)"
CHECK_PREBUILT="$ROOT/build/soong/scripts/check_prebuilt_presigned_apk.py"

PINS="$ROOT/frogger-build/privacy-app-pins.tsv"
# Tor Browser Developers signing key (https://support.torproject.org/tbb/how-to-verify-signature/)
TOR_SIGNING_FPR="EF6E286DDA85EA2A4BA7DE684E2C6E8793298290"

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ -n "$APKSIGNER" ] && [ -x "$APKSIGNER" ] || die "apksigner not found: install build-tools or build the ROM host tools (signature checks are mandatory)"
[ -n "$AAPT2" ] && [ -x "$AAPT2" ] || die "aapt2 not found (needed to check package names)"
[ -s "$PINS" ] || die "missing $PINS (pinned package/signer table)"

# verify_apk <apk_path> <pinned_apk_name>
# Fails unless apksigner verifies the APK and its signer cert(s) + package name match the pin.
verify_apk() {
    local apk="$1" name="$2" row pin_pkg pin_cert out certs pkg
    row=$(awk -v n="$name" '!/^#/ && $1 == n {print $2, $3}' "$PINS")
    [ -n "$row" ] || die "$name has no pin in $PINS (add one only after checking the upstream fingerprint)"
    read -r pin_pkg pin_cert <<<"$row"
    out=$("$APKSIGNER" verify --print-certs "$apk" 2>&1) || die "apksigner verification FAILED for $name:
$out"
    certs=$(printf '%s\n' "$out" | sed -n 's/.*certificate SHA-256 digest: *\([0-9a-fA-F]\{64\}\).*/\1/p' | tr 'A-F' 'a-f' | sort -u | paste -sd, -)
    [ "$certs" = "$pin_cert" ] || die "$name signer cert mismatch
  expected: $pin_cert
  got:      ${certs:-<none>}
  Possible key rotation or a tampered release. Do not update the pin without checking upstream."
    pkg=$("$AAPT2" dump badging "$apk" 2>/dev/null | sed -n "s/^package: name='\([^']*\)'.*/\1/p")
    [ "$pkg" = "$pin_pkg" ] || die "$name package mismatch: expected $pin_pkg, got ${pkg:-<none>}"
    case "$name" in
        Termux.apk|TermuxAPI.apk|WhisperPlus.apk)
            local flags
            flags=$("$AAPT2" dump badging "$apk") || die "cannot inspect $name"
            if grep -q '^application-debuggable' <<<"$flags"; then
                die "debuggable release input: $name"
            fi
            ;;
    esac
    echo "  pinned OK: $name ($pkg, cert ${pin_cert:0:16}...)"
}

# install_verified <new_apk> <final_apk>: verify, then atomically replace the staged copy + meta.
# nethunter: copy OffSec's NetHunter app and Terminal from the installer zip's data/apps, but
# only if their SHA-256 matches the value recorded here (taken from the zip) and then the pinned
# signer. KeX (135 MB) is stored with Git LFS in prebuilts (GitHub's 100 MB file limit).
NETHUNTER_SRC="${NETHUNTER_INSTALLER_APPS:-$ROOT/kali-nethunter-installer/data/apps}"
stage_nethunter() {
    local name sha ver pkg
    while read -r name sha ver; do
        [ -n "$name" ] || continue
        [ -f "$NETHUNTER_SRC/$name" ] || die "missing $NETHUNTER_SRC/$name (set NETHUNTER_INSTALLER_APPS)"
        [ "$(sha256sum "$NETHUNTER_SRC/$name" | cut -d' ' -f1)" = "$sha" ] \
            || die "$name does not match the recorded SHA-256 ($sha); refusing to stage it"
        say "Staging $name $ver (installer zip, sha256 verified)"
        cp -f "$NETHUNTER_SRC/$name" "$DEST/$name.new"
        printf '{"repo": "", "tag": "%s", "asset": "%s", "url": "https://store.nethunter.com/repo"}\n' "$ver" "$name" > "$DEST/$name.new.meta"
        install_verified "$DEST/$name.new" "$DEST/$name"
    done <<'LIST'
NetHunter.apk 8bd29db16a06f22c3ef341849bd13b73338d0be1f4f8a75bab5d50b0fbf52f10 2026.3
NetHunterTerminal.apk f190aa87e05c5a8473644cd1bed471d4427d2ba9d30b2e50c83a5eacaa3d54d5 2025.4
NetHunterKeX.apk 768dc86613f9a8b46b09ee37ba303806283497487dc029d79226bd0a09886b4f v5.2.5-1
LIST
}

install_verified() {
    local new="$1" final="$2"
    if ! ( verify_apk "$new" "$(basename "$final")" ); then
        rm -f "$new" "$new.meta"
        die "rejected $(basename "$final"); the previously staged copy was left untouched"
    fi
    mv -f "$new.meta" "$final.meta"
    mv -f "$new" "$final"
}

RAW_ARGS=("$@")
REGENERATE_ONLY=0
WANTED=()
if [ "${#RAW_ARGS[@]}" -eq 1 ] && [ "${RAW_ARGS[0]}" = "--regenerate" ]; then
    REGENERATE_ONLY=1
elif [ "${#RAW_ARGS[@]}" -eq 0 ]; then
    WANTED=(torbrowser protonvpn molly simplex)
else
    for arg in "${RAW_ARGS[@]}"; do
        case "$arg" in
            all)    WANTED+=(torbrowser protonvpn molly simplex) ;;
            extras) WANTED+=(pcapdroid wifianalyzer airguard appmanager urlcheck obtainium) ;;
            termux|termuxapi) WANTED+=(termux) ;;
            *)      WANTED+=("$arg") ;;
        esac
    done
fi

mkdir -p "$DEST"

fetch_gh_apk() {
    local repo="$1" pattern="$2" out_apk="$3" label="$4"
    say "Fetching $label from github.com/$repo"
    python3 -I - "$repo" "$pattern" "$out_apk.new" <<'PY'
import json, re, sys, urllib.request

repo, pat, out_apk = sys.argv[1:4]
req = urllib.request.Request(
    f"https://api.github.com/repos/{repo}/releases/latest",
    headers={"Accept": "application/vnd.github+json", "User-Agent": "RyuKaeruOS-Fetcher"},
)
rel = json.loads(urllib.request.urlopen(req, timeout=30).read())
rx = re.compile(pat, re.IGNORECASE)
asset = None
for a in rel.get("assets", []):
    if rx.search(a["name"]) and a["name"].endswith(".apk"):
        asset = a
        break
if not asset:
    # No "first .apk" fallback: it could silently pick another variant signed with the same key
    # (e.g. non-FOSS Molly, a different ABI). Fix the pattern instead.
    names = ", ".join(a["name"] for a in rel.get("assets", []))
    raise SystemExit(f"No APK asset matching {pat} in {repo} release {rel.get('tag_name')} (assets: {names})")

print(f"  release: {rel.get('tag_name')} -> {asset['name']} ({asset['size'] // 1024} KiB)")
dl = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "RyuKaeruOS-Fetcher"})
data = urllib.request.urlopen(dl, timeout=300).read()
with open(out_apk, "wb") as f:
    f.write(data)
with open(out_apk + ".meta", "w") as f:
    json.dump({
        "repo": repo,
        "tag": rel.get("tag_name", ""),
        "asset": asset["name"],
        "url": asset["browser_download_url"],
    }, f, indent=2)
PY
    install_verified "$out_apk.new" "$out_apk"
}

fetch_firefox_focus() {
    local version=162.0 out_apk="$DEST/FirefoxFocus.apk" asset url
    asset="focus-${version}.multi.android-arm64-v8a.apk"
    url="https://archive.mozilla.org/pub/focus/releases/$version/android/focus-$version-android-arm64-v8a/$asset"
    say "Fetching Firefox Focus $version (arm64-v8a) from archive.mozilla.org"
    curl --fail --silent --show-error --location --max-time 300 "$url" -o "$out_apk.new"
    printf '{"repo": "", "tag": "%s", "asset": "%s", "url": "%s"}\n' \
        "$version" "$asset" "$url" > "$out_apk.new.meta"
    install_verified "$out_apk.new" "$out_apk"
}

# gpg_verify_tor <file> <file.asc>: detached signature must be a good signature whose primary
# key is the pinned Tor Browser Developers key. Uses a throwaway keyring.
gpg_verify_tor() {
    local file="$1" sig="$2" gh gpgout
    command -v gpg >/dev/null || die "gpg not found (needed to verify Tor Browser)"
    gh=$(mktemp -d); chmod 700 "$gh"
    GNUPGHOME="$gh" gpg --batch --quiet --auto-key-locate nodefault,wkd \
        --locate-keys torbrowser@torproject.org >/dev/null 2>&1 \
        || { rm -rf "$gh"; die "could not fetch the Tor Browser signing key over WKD"; }
    gpgout=$(GNUPGHOME="$gh" gpg --batch --status-fd 1 --verify "$sig" "$file" 2>/dev/null || true)
    rm -rf "$gh"
    # VALIDSIG <subkey-fpr> ... <primary-key-fpr>: the last field is the primary key.
    printf '%s\n' "$gpgout" | awk '$2 == "VALIDSIG" {print $NF}' | grep >/dev/null -x "$TOR_SIGNING_FPR" \
        || die "Tor Browser GPG signature is not a valid signature by $TOR_SIGNING_FPR"
    echo "  GPG OK: signed by Tor Browser Developers ($TOR_SIGNING_FPR)"
}

fetch_torbrowser() {
    local out_apk="$1"
    say "Fetching Tor Browser (arm64-v8a) from dist.torproject.org"
    python3 -I - "$out_apk.new" <<'PY'
import json, re, sys, urllib.request

out_apk = sys.argv[1]
idx = urllib.request.urlopen("https://dist.torproject.org/torbrowser/", timeout=30).read().decode("utf-8", "replace")
vers = sorted(
    set(re.findall(r'href="([0-9]+\.[0-9]+(?:\.[0-9]+)?)/"', idx)),
    key=lambda v: tuple(int(x) for x in v.split(".")),
    reverse=True,
)
for v in vers[:5]:
    page_url = f"https://dist.torproject.org/torbrowser/{v}/"
    page = urllib.request.urlopen(page_url, timeout=30).read().decode("utf-8", "replace")
    m = re.search(r'href="(tor-browser-android-aarch64-[^"]+\.apk)"', page)
    if m:
        url = page_url + m.group(1)
        print(f"  version: {v} -> {m.group(1)}")
        data = urllib.request.urlopen(url, timeout=300).read()
        sig = urllib.request.urlopen(url + ".asc", timeout=30).read()
        with open(out_apk, "wb") as f:
            f.write(data)
        with open(out_apk + ".asc", "wb") as f:
            f.write(sig)
        with open(out_apk + ".meta", "w") as f:
            json.dump({"repo": "torproject/tor-browser", "tag": v, "asset": m.group(1), "url": url}, f, indent=2)
        sys.exit(0)
raise SystemExit("Could not locate arm64 Tor Browser APK on dist.torproject.org")
PY
    if ! ( gpg_verify_tor "$out_apk.new" "$out_apk.new.asc" ); then
        rm -f "$out_apk.new" "$out_apk.new.asc" "$out_apk.new.meta"
        die "rejected TorBrowser.apk; the previously staged copy was left untouched"
    fi
    rm -f "$out_apk.new.asc"
    install_verified "$out_apk.new" "$out_apk"
}

# Keep the pair together. Verify both before replacing either staged APK.
fetch_termux_pair() (
    local tmp name asset version sha url
    tmp=$(mktemp -d "$DEST/.termux.XXXXXXXX")
    trap 'rm -rf -- "$tmp"' EXIT
    while read -r name asset version sha; do
        url="https://f-droid.org/repo/$asset"
        curl -fsSL --max-time 300 "$url" -o "$tmp/$name"
        echo "$sha  $tmp/$name" | sha256sum --check --status || die "$name checksum mismatch"
        verify_apk "$tmp/$name" "$name"
        printf '{"repo":"","tag":"%s","asset":"%s","url":"%s"}\n' "$version" "$asset" "$url" > "$tmp/$name.meta"
    done <<'PAIR'
Termux.apk com.termux_1002.apk 0.118.3 e6265a57eb5ca363808488e3b01955958bed93bc0c8a0d281849b363b11027ec
TermuxAPI.apk com.termux.api_1004.apk 0.54.1 db1c0f87fa09453566ed3298a505a6dbac4817b0606351a68964ab921c03baf4
PAIR
    mv -f "$tmp"/* "$DEST/"
)

if [ "$REGENERATE_ONLY" -eq 0 ]; then
for item in "${WANTED[@]}"; do
    case "$item" in
        # Plain fullperm build only: the "-fullperm-play-" assets pull in Google Play billing/GMS.
        nethunter)  stage_nethunter ;;
        orbot)      fetch_gh_apk "guardianproject/orbot-android" '-fullperm-(arm64-v8a|universal)-release\.apk$' "$DEST/Orbot.apk" "Orbot (Tor VPN)" ;;
        firefoxfocus) fetch_firefox_focus ;;
        torbrowser) fetch_torbrowser "$DEST/TorBrowser.apk" ;;
        protonvpn)  fetch_gh_apk "ProtonVPN/android-app" '^ProtonVPN-.*-vanilla-direct-release\.apk$' "$DEST/ProtonVPN.apk" "ProtonVPN" ;;
        molly)      fetch_gh_apk "mollyim/mollyim-android" 'Molly-FOSS.*(arm64|universal).*\.apk$' "$DEST/MollyFOSS.apk" "Molly FOSS (Encrypted Line)" ;;
        simplex)    fetch_gh_apk "simplex-chat/simplex-chat" 'simplex.*(aarch64|arm64|universal).*\.apk$' "$DEST/SimpleXChat.apk" "SimpleX Chat (Zero-ID Encrypted Line)" ;;
        mms)          fetch_gh_apk "FossifyOrg/Messages" 'messages-.*foss.*release\.apk$' "$DEST/FossifyMessages.apk" "Fossify Messages (Offline Hardened SMS/MMS)" ;;
        gallery)      fetch_gh_apk "FossifyOrg/Gallery" 'gallery-.*foss.*release\.apk$' "$DEST/FossifyGallery.apk" "Fossify Gallery (Offline Hardened Gallery)" ;;
        camera)       fetch_gh_apk "GrapheneOS/Camera" 'Camera-.*\.apk$' "$DEST/GrapheneCamera.apk" "GrapheneOS Camera (EXIF-Stripping Camera)" ;;
        pcapdroid)    fetch_gh_apk "emanuele-f/PCAPdroid" 'PCAPdroid.*\.apk$' "$DEST/PCAPdroid.apk" "PCAPdroid (Packet Capture & Recon)" ;;
        wifianalyzer) fetch_gh_apk "VREMSoftwareDevelopment/WiFiAnalyzer" 'WiFiAnalyzer.*\.apk$' "$DEST/WiFiAnalyzer.apk" "WiFiAnalyzer (RF/Wi-Fi Recon)" ;;
        airguard)     fetch_gh_apk "seemoo-lab/AirGuard" '^AirGuard.*\.(Github|release)\.apk$' "$DEST/AirGuard.apk" "AirGuard (BLE Tracker Detection)" ;;
        keepassdx)    fetch_gh_apk "Kunzisoft/KeePassDX" 'KeePassDX-.*libre.*\.apk$' "$DEST/KeePassDX.apk" "KeePassDX (Offline Password Vault)" ;;
        aegis)        fetch_gh_apk "beemdevelopment/Aegis" 'aegis-.*\.apk$' "$DEST/Aegis.apk" "Aegis Authenticator (Offline 2FA)" ;;
        appmanager)   fetch_gh_apk "MuntashirAkon/AppManager" 'AppManager.*\.apk$' "$DEST/AppManager.apk" "App Manager (APK/Tracker/RE Audit)" ;;
        urlcheck)     fetch_gh_apk "TrianguloY/URLCheck" 'URLCheck.*\.apk$' "$DEST/URLCheck.apk" "URLCheck (URL OSINT & Sanitizer)" ;;
        gpstest)      fetch_gh_apk "barbeau/gpstest" 'osmdroid.*\.apk$' "$DEST/GPSTest.apk" "GPSTest (GNSS Recon)" ;;
        obtainium)    fetch_gh_apk "ImranR98/Obtainium" 'app-arm64-v8a-release\.apk$' "$DEST/Obtainium.apk" "Obtainium (Direct Release Updater)" ;;
        whisperplus)
            asset=org.woheller69.whisperplus_21.apk
            url="https://f-droid.org/repo/$asset"
            target="$DEST/WhisperPlus.apk"
            curl -fsSL --max-time 180 "$url" -o "$target.new"
            echo "9bfbbfaebf9960e29c84838850c6789489160a7bcf5fd028038e7713e59b84db  $target.new" |
                sha256sum --check --status || die "Whisper+ checksum mismatch"
            printf '{"repo":"","tag":"2.1","asset":"%s","url":"%s"}\n' "$asset" "$url" > "$target.new.meta"
            install_verified "$target.new" "$target"
            ;;
        termux)       fetch_termux_pair ;;
        *)            die "unknown app '$item' (expected: --regenerate|all|extras|nethunter|orbot|firefoxfocus|torbrowser|protonvpn|molly|simplex|mms|gallery|camera|pcapdroid|wifianalyzer|airguard|keepassdx|aegis|appmanager|urlcheck|gpstest|obtainium|whisperplus|termux|termuxapi)" ;;
    esac
done
fi

say "Checking every staged APK against $PINS"
shopt -s nullglob
staged=("$DEST"/*.apk)
shopt -u nullglob
[ "${#staged[@]}" -gt 0 ] || die "no APKs staged in $DEST"
for apk in "${staged[@]}"; do verify_apk "$apk" "$(basename "$apk")"; done

say "Verifying APK signatures and generating Android.bp, privacy.mk, apps.list, and SOURCE.md"
python3 -I - "$DEST" "$APKSIGNER" "$AAPT2" "$ZIPALIGN" "$CHECK_PREBUILT" <<'PY'
import hashlib, json, os, re, subprocess, sys, tempfile, zipfile

dest, apksigner, aapt2, zipalign, check_prebuilt = sys.argv[1:6]
catalog = [
    ("MollyFOSS.apk",       "KaeruMollyFOSS",       "mollyim/mollyim-android (AGPL-3.0)"),
    ("NetHunter.apk",       "KaeruNetHunter",       "OffSec Kali NetHunter app (GPL-3.0), from the NetHunter installer"),
    ("NetHunterTerminal.apk", "KaeruNetHunterTerminal", "OffSec NetHunter Terminal (GPL-3.0), from the NetHunter installer"),
    ("NetHunterKeX.apk",    "KaeruNetHunterKeX",    "OffSec NetHunter KeX (GPL-3.0), from the NetHunter installer"),
    ("Orbot.apk",           "KaeruOrbot",           "Guardian Project / Tor Project (GPL-3.0)"),
    ("FirefoxFocus.apk",    "KaeruFirefoxFocus",    "Mozilla Firefox Focus (MPL-2.0)"),
    ("TorBrowser.apk",      "KaeruTorBrowser",      "The Tor Project (MPL-2.0 / GPL)"),
    ("ProtonVPN.apk",       "KaeruProtonVPN",       "Proton AG (GPL-3.0)"),
    ("SimpleXChat.apk",     "KaeruSimpleXChat",     "simplex-chat/simplex-chat (AGPL-3.0)"),
    ("FossifyMessages.apk", "KaeruFossifyMessages", "FossifyOrg/Messages (GPL-3.0, zero INTERNET)"),
    ("FossifyGallery.apk",  "KaeruFossifyGallery",  "FossifyOrg/Gallery (GPL-3.0, zero INTERNET)"),
    ("GrapheneCamera.apk",  "KaeruGrapheneCamera",  "GrapheneOS/Camera (Apache-2.0, zero INTERNET)"),
    ("PCAPdroid.apk",       "KaeruPCAPdroid",       "emanuele-f/PCAPdroid (GPL-3.0)"),
    ("WiFiAnalyzer.apk",    "KaeruWiFiAnalyzer",    "VREMSoftwareDevelopment/WiFiAnalyzer (GPL-3.0)"),
    ("AirGuard.apk",        "KaeruAirGuard",        "seemoo-lab/AirGuard (GPL-3.0)"),
    ("KeePassDX.apk",       "KaeruKeePassDX",       "Kunzisoft/KeePassDX (GPL-3.0)"),
    ("Aegis.apk",           "KaeruAegis",           "beemdevelopment/Aegis (GPL-3.0)"),
    ("AppManager.apk",      "KaeruAppManager",      "MuntashirAkon/AppManager (GPL-3.0)"),
    ("URLCheck.apk",        "KaeruURLCheck",        "TrianguloY/URLCheck (GPL-3.0)"),
    ("Obtainium.apk",       "KaeruObtainium",       "ImranR98/Obtainium (GPL-3.0)"),
    ("Termux.apk",          "KaeruTermux",          "Termux (GPL-3.0), F-Droid"),
    ("TermuxAPI.apk",       "KaeruTermuxAPI",       "Termux:API (MIT), F-Droid"),
    ("GrapheneApps.apk",    "KaeruGrapheneApps",    "GrapheneOS/AppStore (MIT), installs sandboxed Google Play"),
    ("WhisperPlus.apk",    "KaeruWhisperPlus",    "Whisper+ (GPL-3.0-only), offline speech input from F-Droid"),
    ("QRieux.apk",          "KaeruQRieux",          "QRieux QR/barcode scanner from F-Droid (no INTERNET)"),
]

# Replace duplicate stock LineageOS/AOSP apps when the replacement is included in the product.
MODULE_OVERRIDES = {
    "KaeruFirefoxFocus": ["Jelly", "Browser2"],
    "KaeruFossifyGallery": ["Glimpse", "Gallery2"],
    "KaeruFossifyMessages": ["messaging"],
    "KaeruGrapheneCamera": ["Aperture", "ApertureLensLauncher", "ApertureFrameworksBaseOverlay"],
}

bp_lines = [
    "// SPDX-License-Identifier: GPL-3.0-only",
    "// Auto-generated by frogger-build/fetch-privacy-apps.sh — official upstream signed APKs.",
    "//",
    "// Clean APKs (uncompressed/no JNI .so, passes check_prebuilt_presigned_apk.py, no sharedUserId)",
    "// are installed as read-only /product/app modules via android_app_import.",
    "// APKs with compressed JNI .so libraries or sharedUserId are staged in /product/etc/kaeru-apps/",
    "// and installed into /data/app post-boot by kaeru-preinstall-apps.sh so Android extracts their",
    "// native libraries properly and never touches them during early Direct Boot.",
    "",
]
mk_pkgs = []
preinstall_mods = []
apps_list_lines = [
    "# Auto-generated by frogger-build/fetch-privacy-apps.sh",
    "# Format: <apk_filename>|<package_name>",
]
obtainium_apps = []
md_rows = [
    "# Ryū KaeruOS Prebuilt Privacy, Comms & Media Apps",
    "",
    "| File | Module | Install Mode | Release | Source | SHA-256 | Signer Cert SHA-256 |",
    "|---|---|---|---|---|---|---|",
]

for apk_name, mod_name, lic in catalog:
    apk_path = os.path.join(dest, apk_name)
    if not os.path.isfile(apk_path):
        continue
    with open(apk_path, "rb") as f:
        if hasattr(hashlib, "file_digest"):
            sha = hashlib.file_digest(f, "sha256").hexdigest()
        else:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
            sha = h.hexdigest()
    if not (apksigner and os.path.isfile(apksigner)):
        raise SystemExit("apksigner not found; refusing to stage unverified APKs")
    r = subprocess.run([apksigner, "verify", "--print-certs", apk_path], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"apksigner verification FAILED for {apk_name}:\n{r.stderr}")
    certs = sorted(set(
        c.lower() for c in re.findall(r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})", r.stdout)
    ))
    if not certs:
        raise SystemExit(f"no signer certificate found for {apk_name}")
    cert = ",".join(certs)
    meta = {}
    meta_path = apk_path + ".meta"
    if os.path.isfile(meta_path):
        meta = json.load(open(meta_path))
    pkg_name = ""
    req_libs, opt_libs = [], []
    has_shared_uid = False
    if aapt2 and os.path.isfile(aapt2):
        r = subprocess.run([aapt2, "dump", "badging", apk_path], capture_output=True, text=True)
        if r.returncode == 0:
            mp = re.search(r"package: name='([^']+)'", r.stdout)
            if mp:
                pkg_name = mp.group(1)
            for m in re.finditer(r"^uses-library(-not-required)?:'(.*)'$", r.stdout, re.MULTILINE):
                target = opt_libs if m.group(1) else req_libs
                if m.group(2) not in target:
                    target.append(m.group(2))
        rx = subprocess.run([aapt2, "dump", "xmltree", apk_path, "--file", "AndroidManifest.xml"], capture_output=True, text=True)
        if rx.returncode == 0:
            has_shared_uid = bool(re.search(r"sharedUserId\(", rx.stdout))

    with zipfile.ZipFile(apk_path) as zf:
        comp_so = sum(
            1 for zi in zf.infolist()
            if zi.filename.startswith("lib/") and zi.filename.endswith(".so") and zi.compress_type != 0
        )

    fails_check_prebuilt = False
    if (
        check_prebuilt and os.path.isfile(check_prebuilt)
        and aapt2 and os.path.isfile(aapt2)
        and zipalign and os.path.isfile(zipalign)
    ):
        with tempfile.NamedTemporaryFile() as stamp:
            r = subprocess.run(
                [sys.executable, check_prebuilt, "--aapt2", aapt2, "--zipalign", zipalign, "--preprocessed", apk_path, stamp.name],
                capture_output=True, text=True,
            )
            fails_check_prebuilt = (r.returncode != 0)

    needs_data_install = (comp_so > 0) or fails_check_prebuilt or has_shared_uid

    ov = MODULE_OVERRIDES.get(mod_name, [])
    if needs_data_install:
        etc_mod = f"{mod_name}_apk"
        bp_lines += [
            "prebuilt_etc {",
            f'    name: "{etc_mod}",',
            f'    src: "{apk_name}",',
            "    filename_from_src: true,",
            '    sub_dir: "kaeru-apps",',
            "    product_specific: true,",
        ]
        if ov:
            bp_lines.append("    overrides: [")
            bp_lines += [f'        "{o}",' for o in ov]
            bp_lines.append("    ],")
        bp_lines += ["}", ""]
        preinstall_mods.append(etc_mod)
        apps_list_lines.append(f"{apk_name}|{pkg_name}")
        mode_label = "/data/app (post-boot)"
        reason = []
        if comp_so > 0:
            reason.append(f"{comp_so} compressed .so")
        if has_shared_uid:
            reason.append("sharedUserId")
        if fails_check_prebuilt and comp_so == 0:
            reason.append("preprocessed check")
        print(f"  verified {apk_name} -> {etc_mod} [post-boot /data/app: {', '.join(reason)}] (cert {cert[:16]}...)")
    else:
        bp_lines += [
            "android_app_import {",
            f'    name: "{mod_name}",',
            f'    apk: "{apk_name}",',
            "    presigned: true,",
            "    preprocessed: true,",
            "    product_specific: true,",
        ]
        if ov:
            bp_lines.append("    overrides: [")
            bp_lines += [f'        "{o}",' for o in ov]
            bp_lines.append("    ],")
        if req_libs:
            bp_lines.append("    uses_libs: [")
            bp_lines += [f'        "{lib}",' for lib in req_libs]
            bp_lines.append("    ],")
        if opt_libs:
            bp_lines.append("    optional_uses_libs: [")
            bp_lines += [f'        "{lib}",' for lib in opt_libs]
            bp_lines.append("    ],")
        bp_lines += [
            "}",
            "",
        ]
        mk_pkgs.append(mod_name)
        mode_label = "/product/app"
        print(f"  verified {apk_name} -> {mod_name} [/product/app] (cert {cert[:16]}...)")

    md_rows.append(
        f"| {apk_name} | `{mod_name}` | {mode_label} | {meta.get('tag', '?')} | {meta.get('url', lic)} | `{sha}` | `{cert}` |"
    )
    repo = meta.get("repo", "")
    if pkg_name and repo and repo != "torproject/tor-browser":
        obtainium_apps.append({
            "id": pkg_name,
            "url": f"https://github.com/{repo}",
            "author": repo.split("/")[0],
            "name": mod_name.removeprefix("Kaeru"),
            "installedVersion": meta.get("tag", ""),
            "latestVersion": meta.get("tag", ""),
            "categories": ["Ryū KaeruOS"],
        })

if preinstall_mods:
    bp_lines += [
        "prebuilt_etc {",
        '    name: "kaeru_preinstall_apps_list",',
        '    src: "apps.list",',
        "    filename_from_src: true,",
        '    sub_dir: "kaeru-apps",',
        "    product_specific: true,",
        "}",
        "",
        "prebuilt_etc {",
        '    name: "kaeru_obtainium_sources",',
        '    src: "obtainium-kaeru-apps.json",',
        "    filename_from_src: true,",
        '    sub_dir: "kaeru-apps",',
        "    product_specific: true,",
        "}",
        "",
        "sh_binary {",
        '    name: "kaeru_preinstall_apps",',
        '    src: "kaeru-preinstall-apps.sh",',
        '    filename: "kaeru-preinstall-apps.sh",',
        "    system_ext_specific: true,",
        '    init_rc: ["init.kaeru-apps.rc"],',
        "    required: [",
        '        "kaeru_preinstall_apps_list",',
        '        "kaeru_obtainium_sources",',
    ] + [f'        "{m}",' for m in preinstall_mods] + [
        "    ],",
        "}",
        "",
    ]
    mk_pkgs.append("kaeru_preinstall_apps")

if not mk_pkgs:
    raise SystemExit("No APKs found in " + dest)

open(os.path.join(dest, "obtainium-kaeru-apps.json"), "w").write(
    json.dumps({"apps": obtainium_apps}, indent=2) + "\n"
)
open(os.path.join(dest, "apps.list"), "w").write("\n".join(apps_list_lines) + "\n")
open(os.path.join(dest, "Android.bp"), "w").write("\n".join(bp_lines))
open(os.path.join(dest, "privacy.mk"), "w").write(
    "# Auto-generated by frogger-build/fetch-privacy-apps.sh\n"
    "# Superseded third-party apps removed in favor of native Kaeru suite:\n"
    "# KaeruGrapheneCamera -> KaeruCamera, KaeruQRieux -> KaeruQR,\n"
    "# KaeruWiFiAnalyzer & KaeruAirGuard -> KaeruRecon, KaeruURLCheck -> KaeruOSINT/KaeruQR,\n"
    "# NetHunter suite -> RyuHeart, AppManager -> KaeruPrivacyAudit,\n"
    "# KeePassDX & Aegis -> KaeruPass, Termux & Termux:API -> RyuHeart,\n"
    "# Firefox Focus -> KaeruBrowser, Fossify Gallery -> KaeruGallery, Orbot -> KaeruVeil,\n"
    "# Fossify Messages -> KaeruMessages, Tor Browser -> KaeruOnion,\n"
    "# Molly and SimpleX -> KaeruEcho, Proton VPN -> KaeruVeil (takes WireGuard files).\n"
    "PRODUCT_PACKAGES += \\\n" + "".join(f"    {p} \\\n" for p in mk_pkgs) + "\n"
)
open(os.path.join(dest, "SOURCE.md"), "w").write("\n".join(md_rows) + "\n")
print(f"Staged {len(mk_pkgs) - (1 if preinstall_mods else 0)} /product/app and {len(preinstall_mods)} post-boot /data/app package(s) in {dest}.")
PY
