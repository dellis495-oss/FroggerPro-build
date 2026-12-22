# RyuHeart 1.4.0 for RyuKaeru NetHunter Pro

See the [build notes](README.md) for image preparation.

## Everyday use

- Home has live CPU, RAM and battery meters. Tap a tile to open a feature. Star tools to pin them and use the arrow to move a pin higher. Clear removes the recent tools list.
- Tools has Daily, Device, Privacy and Offline views. Searching checks all tools. Press and hold the launcher for Terminal, Health, Backups and Offline actions on shells that display desktop actions.
- Terminal opens an embedded GTK 4 VTE terminal as the current user. Tap + for more tabs, use the selector to switch, and swipe the key strip for navigation and font size. Sessions lists active tmux sessions. Closing a tmux tab detaches it. Type exit inside a shell to finish it. Without VTE, use the external terminal. Without tmux, closing the tab can end jobs.
- Sessions keeps a short in-memory history for commands run from the form. Saved commands persist in plain text. Never save passwords. The shell may have its own separate history.
- Backups saves regular files to an unencrypted ZIP, includes hidden files and skips symbolic links. Select a destination outside the source. It copies file contents, not permissions, ownership, empty directories, or a full system snapshot. Check ZIP tests archive integrity. Restore creates a separate folder. Settings exports contain pins and saved commands. Import requires confirmation and never runs the commands.
- Packages → Everything installs the full Kali toolset (about 30 GB) in the background. Progress and Pause are next to it, and it continues after a restart.
- Packages supports local .deb inspection, SHA-256, install review, updates, Flatpak inventory and package list export. Only install trusted packages. A calculated digest alone does not verify a publisher.
- Help provides offline instructions and reads local manuals when available. App folders, App store, hardware and privacy controls remain available.

## Platform differences and verification

Linux uses native applications, tmux, GTK and system package managers. The app does not emulate Android Binder, KernelSU, Shizuku, Android work profiles, Termux:X11, Android app intents, foreground services, or the Android chroot and embedded VNC stack. It does not add offensive automation. Android backup, device takeover and remote control workflows are outside this release.

