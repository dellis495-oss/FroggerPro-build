#!/bin/sh
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# The Kaeru apps for the Linux systems: Files, Crybaby (kaeru-assistant), Camera, QR and Privacy.
#   install.sh DIR      into an image staging tree (used by customize.sh)
#   install.sh --camera DIR   the same with Kaeru Camera alone (plain NetHunter)
#   install.sh --user   into ~/.local, to try them on a running phone without sudo. No vaults.
#   install.sh --user --remove
set -eu
cd "$(dirname "$0")"
apps="kaeru-files kaeru-assistant kaeru-camera kaeru-qr kaeru-privacy kaeru-pass kaeru-notes kaeru-net kaeru-drop kaeru-recon kaeru-dolphy kaeru-voice kaeru-sdr kaeru-glyph kaeru-osint kaeru-control"
files=$(ls lib/*.py lib/LICENSE.lucide lib/kaeru_wordlist.txt)
if [ "${1:-}" = --camera ]; then
    shift
    apps=kaeru-camera
    files="lib/kaeru_ui.py lib/kaeru_icons.py lib/LICENSE.lucide lib/kaeru_camera_core.py lib/kaeru_camera_device.py lib/kaeru_casebook.py lib/kaeru_fs.py lib/kaeru_qr_core.py"
fi
case ${1:-} in
    --user)
        [ "$(id -u)" != 0 ] || { echo "Run --user as your normal account" >&2; exit 1; }
        prefix=$HOME/.local
        if [ "${2:-}" = --remove ]; then
            for f in $files; do rm -f "$prefix/lib/ryukaeru/${f#lib/}"; done
            for app in $apps; do
                id=org.froggerpro.$(echo "$app" | tr -d -)
                rm -f "$prefix/bin/$app" "$prefix/share/applications/$id.desktop" \
                    "$prefix/share/icons/hicolor/scalable/apps/$id.svg" "$prefix/share/ryukaeru/icons/$id.svg"
            done
            rm -f "$prefix/share/mime/packages/kaeru-encrypted.xml"
            echo "Removed. Your files and chats were not touched."
            exit 0
        fi ;;
    "") echo "usage: install.sh [--camera] DIR | --user [--remove]" >&2; exit 2 ;;
    *)
        [ -d "$1" ] && [ ! "$1" -ef / ] || { echo "Expected a staging directory" >&2; exit 1; }
        prefix=$(realpath "$1")/usr ;;
esac
for f in $files; do install -Dm644 "$f" "$prefix/lib/ryukaeru/${f#lib/}"; done
# The launchers name the ryukaeru copy by its full path, like the other Kaeru launchers. An icon theme cache
# made before this step would hide the hicolor copy, which is only for the task switcher.
for app in $apps; do
    id=org.froggerpro.$(echo "$app" | tr -d -)
    install -Dm755 "bin/$app" "$prefix/bin/$app"
    install -Dm644 "icons/$id.svg" "$prefix/share/icons/hicolor/scalable/apps/$id.svg"
    install -Dm644 "icons/$id.svg" "$prefix/share/ryukaeru/icons/$id.svg"
    install -Dm644 "desktop/$id.desktop" "$prefix/share/applications/$id.desktop"
    # Launchers don't always have ~/.local/bin on PATH.
    [ "$1" != --user ] || sed -i "s|^Exec=|Exec=$prefix/bin/|; s|^Icon=/usr/|Icon=$prefix/|" "$prefix/share/applications/$id.desktop"
done
[ "$apps" != kaeru-camera ] || exit 0
install -Dm644 desktop/kaeru-encrypted.xml "$prefix/share/mime/packages/kaeru-encrypted.xml"
if [ "$1" = --user ]; then
    update-mime-database "$prefix/share/mime" 2>/dev/null || true
    echo "Installed. Open the Kaeru apps from the app grid. Camera also needs its sensor table and picture library (see README)."
else
    install -Dm755 libexec/kaeru-vault "$prefix/libexec/kaeru-vault"
    install -Dm644 libexec/org.froggerpro.kaeru.vault.policy \
        "$prefix/share/polkit-1/actions/org.froggerpro.kaeru.vault.policy"
fi
