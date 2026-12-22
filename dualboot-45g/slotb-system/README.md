# Slot b system fixes (2026-12-17)
Applied live on slot b. To port into nethunter-ryu/customize.sh.
- Masked: lightdm (competes with Phosh, failed every boot), plymouth-{start,quit,read-write,reboot,poweroff,halt,kexec,switch-root} (plymouthd segfaults on this panel). Packages left installed.
- `/etc/systemd/journald.conf.d/70-ryukaeru.conf` <- `70-ryukaeru-journald.conf` (was SystemMaxUse=32M; old copy in /root/70-ryukaeru.conf.bak on the phone).
- `/etc/systemd/pstore.conf.d/70-ryukaeru.conf` <- `70-ryukaeru-pstore.conf` (crash console log saved to /var/lib/systemd/pstore).
- Containers (podman 5.8 + crun + fuse-overlayfs from Kali): `50-froggerpro-containers.conf` -> `/etc/containers/containers.conf.d/` (pidns=host, pids_limit=0: kernel has no PID/user namespaces or pids cgroup); `storage.conf` -> `/etc/containers/storage.conf` (fuse-overlayfs: the kernel overlayfs needs CAP_SYS_ADMIN for nested copy-up inside a container).
- `ryu-box` (source `ryu-linux/ryu-linux-base/bin/ryu-box`) -> `/usr/bin/ryu-box`. `ryu-control` gained a Containers page (backup of the previous phone copy: `/root/ryu-control.before-containers`).
