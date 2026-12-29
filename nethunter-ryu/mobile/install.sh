#!/bin/sh
set -eu
root=${1:?staging directory required}
[ -d "$root" ] && [ ! "$root" -ef / ] || exit 1
root=$(realpath "$root")
cd "$(dirname "$0")"
for command in ryu-layout ryu-android-confirm ryu-app-store; do
    install -Dm755 "$command" "$root/usr/bin/$command"
done
for icon in icons/*.svg; do
    install -Dm644 "$icon" "$root/usr/share/ryukaeru/icons/${icon##*/}"
done
install -Dm644 ryukaeru-gtk4.css "$root/usr/share/ryukaeru/ryukaeru-gtk4.css"
install -Dm644 ryu-nethunter-wall.jpg "$root/usr/share/backgrounds/ryukaeru/mobile.jpg"
install -Dm644 flathub.flatpakrepo "$root/usr/share/ryukaeru/flathub.flatpakrepo"
install -Dm644 flathub.flatpakrepo "$root/etc/flatpak/remotes.d/flathub.flatpakrepo"
install -Dm644 ryukaeru-folders.desktop "$root/etc/xdg/autostart/ryukaeru-folders.desktop"
install -Dm644 ryu-layout.service "$root/usr/lib/systemd/user/ryu-layout.service"
