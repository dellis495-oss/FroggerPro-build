#!/bin/sh
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# KaeruFiles and Kaeru Assistant for the Linux slot.
#   install.sh DIR      into an image staging tree (used by customize.sh)
#   install.sh --user   into ~/.local, to try them on a running phone without sudo. No vaults.
#   install.sh --user --remove
set -eu
cd "$(dirname "$0")"
files="lib/kaeru_ui.py lib/kaeru_icons.py lib/LICENSE.lucide lib/kaeru_files_core.py lib/kaeru_assistant_core.py"
case ${1:-} in
    --user)
        [ "$(id -u)" != 0 ] || { echo "Run --user as your normal account" >&2; exit 1; }
        prefix=$HOME/.local
        if [ "${2:-}" = --remove ]; then
            for f in $files; do rm -f "$prefix/lib/ryukaeru/${f#lib/}"; done
            rm -f "$prefix/bin/kaeru-files" "$prefix/bin/kaeru-assistant" \
                "$prefix/share/applications/org.froggerpro.kaerufiles.desktop" \
                "$prefix/share/applications/org.froggerpro.kaeruassistant.desktop" \
                "$prefix/share/icons/hicolor/scalable/apps/org.froggerpro.kaerufiles.svg" \
                "$prefix/share/icons/hicolor/scalable/apps/org.froggerpro.kaeruassistant.svg" \
                "$prefix/share/ryukaeru/icons/org.froggerpro.kaerufiles.svg" \
                "$prefix/share/ryukaeru/icons/org.froggerpro.kaeruassistant.svg" \
                "$prefix/share/mime/packages/kaeru-encrypted.xml"
            echo "Removed. Your files and chats were not touched."
            exit 0
        fi ;;
    "") echo "usage: install.sh DIR | --user [--remove]" >&2; exit 2 ;;
    *)
        [ -d "$1" ] && [ ! "$1" -ef / ] || { echo "Expected a staging directory" >&2; exit 1; }
        prefix=$(realpath "$1")/usr ;;
esac
for f in $files; do install -Dm644 "$f" "$prefix/lib/ryukaeru/${f#lib/}"; done
for f in bin/*; do install -Dm755 "$f" "$prefix/$f"; done
# The launchers name the ryukaeru copy by its full path, like the other Kaeru launchers. An icon theme cache
# made before this step would hide the hicolor copy, which is only for the task switcher.
for f in icons/*.svg; do
    install -Dm644 "$f" "$prefix/share/icons/hicolor/scalable/apps/${f#icons/}"
    install -Dm644 "$f" "$prefix/share/ryukaeru/icons/${f#icons/}"
done
for f in desktop/*.desktop; do install -Dm644 "$f" "$prefix/share/applications/${f#desktop/}"; done
install -Dm644 desktop/kaeru-encrypted.xml "$prefix/share/mime/packages/kaeru-encrypted.xml"
if [ "$1" = --user ]; then
    # Launchers don't always have ~/.local/bin on PATH.
    sed -i "s|^Exec=|Exec=$prefix/bin/|; s|^Icon=/usr/|Icon=$prefix/|" "$prefix"/share/applications/org.froggerpro.kaeru[fa][is]*.desktop
    update-mime-database "$prefix/share/mime" 2>/dev/null || true
    echo "Installed. Open KaeruFiles and Kaeru Assistant from the app grid."
else
    install -Dm755 libexec/kaeru-vault "$prefix/libexec/kaeru-vault"
    install -Dm644 libexec/org.froggerpro.kaeru.vault.policy \
        "$prefix/share/polkit-1/actions/org.froggerpro.kaeru.vault.policy"
fi
