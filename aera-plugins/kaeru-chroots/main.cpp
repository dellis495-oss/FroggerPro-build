// SPDX-License-Identifier: Apache-2.0
// Ryū KaeruOS AERA Recovery Plugin: Chroots Manager (kaeru-chroots)
// Inspect, offline-fsck, fix perms, and back up/restore the Kali, BlackArch, Parrot and Alpine
// ext4 images, to /sdcard or straight to/from a USB OTG drive.
#include "../common/aera_sdk.hpp"

#include <sys/stat.h>

using namespace kaeru_aera;

namespace {

constexpr const char *kChrootDir = "/data/local/chroots";
constexpr const char *kBackupDir = "/sdcard/AERA/chroot-backups";
constexpr const char *kUsbSubdir = "/KaeruOS/chroot-backups";

// Shell helpers shared by every USB action. Internal UFS storage also shows up as sda..sdf,
// so a disk only counts as USB when its sysfs path runs through the USB bus.
//   usb_dev: block devices of USB disks, partitions first, whole disk last
//   usb_mp:  prints the mount point of a USB partition, mounting the first usable one if needed
constexpr const char *kUsbSh =
    "usb_dev() { for d in /sys/block/sd*; do [ -e \"$d\" ] || continue; "
    "case \"$(readlink -f \"$d\")\" in */usb*) ;; *) continue ;; esac; b=${d##*/}; "
    "for p in /dev/block/${b}[0-9]* /dev/block/$b; do [ -b \"$p\" ] && echo \"$p\"; done; done; }; "
    "usb_mp() { for p in $(usb_dev); do m=$(awk -v d=\"$p\" '$1==d{print $2; exit}' /proc/mounts); "
    "[ -n \"$m\" ] && { echo \"$m\"; return 0; }; done; "
    "mkdir -p /mnt/kaeru-usb; for p in $(usb_dev); do for t in vfat exfat ext4; do "
    "mount -t $t -o rw,noatime \"$p\" /mnt/kaeru-usb 2>/dev/null && { echo /mnt/kaeru-usb; return 0; }; "
    "done; done; return 1; }; ";

// One entry per chroot image; the action ids are base + index into this list.
struct ChrootDef {
  const char *name;   // <name>.img in kChrootDir
  const char *label;
};
constexpr ChrootDef kChroots[] = {
    {"kali", "Kali"},
    {"blackarch", "BlackArch"},
    {"parrot", "Parrot"},
    {"alpine", "Alpine"},
};
constexpr uint32_t kChrootCount = sizeof(kChroots) / sizeof(kChroots[0]);

enum ActionId : uint32_t {
  kActHome = 1,
  kActRefresh = 2,
  kActFsckBase = 10,
  kActBackupBase = 20,
  kActRestoreBase = 30,
  kActFixPerms = 40,
  kActUsbBackupBase = 50,
  kActUsbRestoreBase = 60,
  kActUsbExportAll = 70,
  kActUsbImportAll = 71,
  kActUsbEject = 72,
};

// A USB drive as seen from recovery. dir is <mount>/KaeruOS/chroot-backups.
struct UsbInfo {
  bool present = false;  // a USB disk is attached
  bool mounted = false;  // and one of its partitions is mounted
  std::string mount, fstype, dir;
  uint64_t free = 0;
  bool fat() const { return fstype == "vfat" || fstype == "msdos"; }
};

UsbInfo InspectUsb() {
  UsbInfo u;
  auto r = RunShell(std::string(kUsbSh) +
                    "[ -n \"$(usb_dev)\" ] || exit 3; m=$(usb_mp) || exit 4; "
                    "echo \"$m\"; awk -v m=\"$m\" '$2==m{print $3; exit}' /proc/mounts");
  if (r.code == 3) return u;
  u.present = true;
  if (r.code != 0) return u;
  const std::string out = Trim(r.output);
  const size_t nl = out.find('\n');
  u.mount = Trim(out.substr(0, nl));
  u.fstype = nl == std::string::npos ? "" : Trim(out.substr(nl + 1));
  if (u.mount.empty()) return u;
  u.mounted = true;
  u.dir = u.mount + kUsbSubdir;
  struct statvfs vs{};
  if (statvfs(u.mount.c_str(), &vs) == 0) u.free = static_cast<uint64_t>(vs.f_bavail) * vs.f_frsize;
  return u;
}

// Size of a backup in dir: the single .img.gz, or the sum of its .img.gz.aa/.ab/... parts
// (backups are split into 4000 MiB parts on FAT32, which caps files at 4 GiB).
uint64_t BackupSize(const std::string &dir, const std::string &name) {
  struct stat st{};
  const std::string base = dir + "/" + name + ".img.gz";
  if (stat(base.c_str(), &st) == 0 && S_ISREG(st.st_mode)) return static_cast<uint64_t>(st.st_size);
  uint64_t total = 0;
  const std::string prefix = name + ".img.gz.";
  for (const auto &f : ListDir(dir)) {
    if (f.size() == prefix.size() + 2 && f.compare(0, prefix.size(), prefix) == 0 &&
        stat((dir + "/" + f).c_str(), &st) == 0 && S_ISREG(st.st_mode))
      total += static_cast<uint64_t>(st.st_size);
  }
  return total;
}

struct ImageInfo {
  bool exists = false;
  uint64_t apparent = 0;
  uint64_t disk = 0;
  unsigned mode = 0;
  bool backup_exists = false;
  uint64_t backup_size = 0;
};

ImageInfo InspectImage(const std::string &name) {
  ImageInfo info;
  struct stat st{};
  const std::string path = std::string(kChrootDir) + "/" + name + ".img";
  if (stat(path.c_str(), &st) == 0 && S_ISREG(st.st_mode)) {
    info.exists = true;
    info.apparent = static_cast<uint64_t>(st.st_size);
    info.disk = static_cast<uint64_t>(st.st_blocks) * 512ULL;
    info.mode = st.st_mode & 0777;
  }
  const std::string bpath = std::string(kBackupDir) + "/" + name + ".img.gz";
  if (stat(bpath.c_str(), &st) == 0 && S_ISREG(st.st_mode)) {
    info.backup_exists = true;
    info.backup_size = static_cast<uint64_t>(st.st_size);
  }
  return info;
}

bool DataUnlocked() {
  return IsDir("/data/local") && IsDir("/data/media/0");
}

void RenderHome(Client &c, const std::string &last_note = "") {
  const bool unlocked = DataUnlocked();

  c.BeginPage("Ry\u016b KaeruOS Chroots",
              "Offline ext4 health check, repair, and backup for the chroot images.");

  ImageInfo info[kChrootCount];
  for (uint32_t i = 0; i < kChrootCount; ++i) info[i] = InspectImage(kChroots[i].name);
  const UsbInfo usb = InspectUsb();
  uint64_t usb_backup[kChrootCount] = {};
  if (usb.mounted)
    for (uint32_t i = 0; i < kChrootCount; ++i) usb_backup[i] = BackupSize(usb.dir, kChroots[i].name);

  uint32_t mid = 1;
  c.Section("Storage & Decryption");
  c.Metric(mid++, "/data status",
           unlocked ? "Decrypted & accessible" : "Locked (decrypt /data in AERA first)",
           unlocked ? kMetricGood : kMetricWarning);
  if (!last_note.empty()) {
    c.Metric(mid++, "Last action", last_note, kMetricAccent);
  }

  c.Section("Chroot Images (/data/local/chroots)");
  for (uint32_t i = 0; i < kChrootCount; ++i) {
    const std::string file = std::string(kChroots[i].name) + ".img";
    if (info[i].exists) {
      char buf[192];
      std::snprintf(buf, sizeof(buf), "%s sparse  |  %s on disk  (0%03o)",
                    FmtBytes(info[i].apparent).c_str(), FmtBytes(info[i].disk).c_str(), info[i].mode);
      c.Metric(mid++, file, buf, info[i].mode == 0600 ? kMetricGood : kMetricWarning);
    } else {
      c.Metric(mid++, file, "Not found", kMetricWarning);
    }
  }

  c.Section("Recovery Backups (/sdcard/AERA/chroot-backups)",
            "/sdcard is internal storage on /data: formatting or wiping data erases these "
            "backups too. Copy them to a PC before a clean flash.");
  for (uint32_t i = 0; i < kChrootCount; ++i) {
    c.Metric(mid++, std::string(kChroots[i].label) + " backup",
             info[i].backup_exists ? ("Ready (" + FmtBytes(info[i].backup_size) + " gzip)") : "None saved",
             info[i].backup_exists ? kMetricGood : kNone);
  }

  c.Section("USB Drive (OTG)",
            "Plug in a FAT32, exFAT or ext4 USB drive. Backups go to KaeruOS/chroot-backups on the "
            "drive and survive a data format. On FAT32 they are split into 4000 MiB parts.");
  if (!usb.present) {
    c.Metric(mid++, "USB drive", "Not detected", kNone);
  } else if (!usb.mounted) {
    c.Metric(mid++, "USB drive", "Detected but could not be mounted (use FAT32, exFAT or ext4)",
             kMetricWarning);
  } else {
    c.Metric(mid++, "USB drive", usb.mount + "  (" + usb.fstype + ", " + FmtBytes(usb.free) + " free)",
             kMetricGood);
    for (uint32_t i = 0; i < kChrootCount; ++i) {
      c.Metric(mid++, std::string(kChroots[i].label) + " on USB",
               usb_backup[i] ? ("Ready (" + FmtBytes(usb_backup[i]) + " gzip)") : "None saved",
               usb_backup[i] ? kMetricGood : kNone);
    }
  }

  for (uint32_t i = 0; i < kChrootCount; ++i) {
    const std::string label = kChroots[i].label;
    const std::string file = std::string(kChroots[i].name) + ".img";
    c.Tile(kActFsckBase + i, Icon::kStorage, "Check & Repair " + label + " (e2fsck)",
           "Safe offline ext4 repair on " + file, info[i].exists ? kPrimary : kDisabled);
    c.Tile(kActBackupBase + i, Icon::kDownload, "Backup " + label + " to /sdcard",
           "Compress " + file + " -> /sdcard/AERA/chroot-backups/" + file + ".gz",
           info[i].exists ? kNone : kDisabled);
    c.Tile(kActRestoreBase + i, Icon::kFolder, "Restore " + label + " from Backup",
           "Decompress sparse " + file + " back into /data/local/chroots",
           (unlocked && info[i].backup_exists) ? kNone : kDisabled);
    c.Tile(kActUsbBackupBase + i, Icon::kDownload, "Backup " + label + " to USB",
           "Compress " + file + " straight to the USB drive",
           (info[i].exists && usb.mounted) ? kNone : kDisabled);
    c.Tile(kActUsbRestoreBase + i, Icon::kFolder, "Restore " + label + " from USB",
           "Decompress " + file + " from the USB drive into /data/local/chroots",
           (unlocked && usb.mounted && usb_backup[i]) ? kNone : kDisabled);
  }
  bool any_sd = false, any_usb = false;
  for (uint32_t i = 0; i < kChrootCount; ++i) {
    any_sd = any_sd || info[i].backup_exists;
    any_usb = any_usb || usb_backup[i];
  }
  c.Tile(kActUsbExportAll, Icon::kDownload, "Copy All /sdcard Backups to USB",
         "Verified copy of every chroot backup onto the USB drive",
         (usb.mounted && any_sd) ? kNone : kDisabled);
  c.Tile(kActUsbImportAll, Icon::kFolder, "Copy All USB Backups to /sdcard",
         "Verified copy of every chroot backup from the USB drive",
         (unlocked && usb.mounted && any_usb) ? kNone : kDisabled);
  c.Tile(kActUsbEject, Icon::kStop, "Eject USB Drive", "Flush and unmount before unplugging",
         usb.mounted ? kNone : kDisabled);
  c.Tile(kActFixPerms, Icon::kSettings, "Fix Permissions & Detach Loops",
         "Set 0700/0600 on chroot images and detach stale loop devices",
         unlocked ? kNone : kDisabled);
  c.Tile(kActRefresh, Icon::kRefresh, "Refresh", "Re-scan chroot images, backups and USB drive");
  c.Commit();
  c.Status("Ready");
}

void RenderResult(Client &c, const std::string &title, const std::string &summary,
                  bool ok, const std::string &details) {
  c.BeginPage(title, summary);
  c.BackAction(kActHome);
  c.Section("Result");
  c.Metric(1, "Status", ok ? "Success" : "Finished with warnings / error",
           ok ? kMetricGood : kMetricWarning);
  std::string trimmed = Trim(details);
  if (trimmed.size() > 960) trimmed = trimmed.substr(trimmed.size() - 960);
  c.Metric(2, "Output", trimmed.empty() ? "(no output)" : trimmed, kNone);
  c.Tile(kActHome, Icon::kBack, "Back to Chroots", "Return to chroot dashboard", kPrimary);
  c.Commit();
  c.Status(ok ? "Completed" : "Check output");
}

void DoFsck(Client &c, const std::string &name) {
  c.Status("Running e2fsck on " + name + ".img...");
  const std::string img = std::string(kChrootDir) + "/" + name + ".img";
  auto r = RunShell(
      "losetup -a 2>/dev/null | grep -q '" + img + "' && { echo 'Image attached to a loop device; detach first'; exit 2; }; "
      "e2fsck -f -p '" + img + "' 2>&1; rc=$?; echo \"e2fsck exit=$rc\"; exit $rc");
  // e2fsck returns 0 (clean) or 1 (errors corrected cleanly).
  const bool ok = (r.code == 0 || r.code == 1);
  RenderResult(c, "e2fsck: " + name + ".img",
               ok ? "Filesystem is clean." : "Filesystem check reported issues.", ok, r.output);
}

// Shell that writes the gzip stream on stdin to <dst> (one file) or, when split is set, to
// <dst>.aa, <dst>.ab, ... in 4000 MiB parts. Old copies are replaced only after the new one verifies.
// (Toybox gzip -t only tests named files; on stdin it decompresses to stdout, so streams are
// verified with gzip -dc > /dev/null.)
std::string WriteGzSh(const std::string &dst, bool split) {
  const std::string tmp = dst + ".new";
  std::string s = "rm -rf '" + tmp + "' && ";
  if (split) {
    s += "mkdir '" + tmp + "' && split -b 4000m - '" + tmp + "/p.' && "
         "cat '" + tmp + "'/p.?? | gzip -dc > /dev/null && "
         "rm -f '" + dst + "' '" + dst + "'.?? && "
         "for f in '" + tmp + "'/p.??; do mv -f \"$f\" '" + dst + ".'\"${f##*/p.}\" || exit 1; done && "
         "rmdir '" + tmp + "' && ls -l '" + dst + "'.??";
  } else {
    s += "cat > '" + tmp + "' && gzip -t '" + tmp + "' 2>&1 && "
         "rm -f '" + dst + "'.?? && mv -f '" + tmp + "' '" + dst + "' && ls -l '" + dst + "'";
  }
  return s;
}

// Shell that writes the backup of <name> in <dir> (single file or parts) to stdout.
std::string ReadGzSh(const std::string &dir, const std::string &name) {
  const std::string src = dir + "/" + name + ".img.gz";
  return "{ if [ -f '" + src + "' ]; then cat '" + src + "'; else cat '" + src + "'.??; fi; }";
}

void DoBackup(Client &c, const std::string &name, const std::string &dir, bool split,
              const std::string &where) {
  c.Status("Backing up " + name + ".img to " + where + " (this may take a few minutes)...");
  const std::string img = std::string(kChrootDir) + "/" + name + ".img";
  const std::string dst = dir + "/" + name + ".img.gz";
  auto r = RunShell(
      "mkdir -p '" + dir + "' && "
      "stat -c %s '" + img + "' > '" + dst + ".size' && "
      "gzip -1 -c '" + img + "' | { " + WriteGzSh(dst, split) + "; } && sync");
  const bool ok = (r.code == 0);
  if (!ok) RunShell("rm -rf '" + dst + ".new'");
  RenderResult(c, "Backup: " + name + ".img",
               ok ? "Verified gzip backup saved to " + dir + (split ? " (FAT32: split into 4000 MiB parts)." : ".")
                  : "Backup failed (check free space on " + where + ").",
               ok, r.output);
}

// Run cmd and write its stdout to path, seeking over all-zero 1 MiB blocks so the file stays
// sparse. Neither toybox nor busybox dd in recovery supports conv=sparse, and a chroot image
// written in full would take its whole apparent size on /data.
struct SparseResult {
  bool io_ok = false;  // every write and the final truncate/fsync succeeded
  int code = -1;       // exit code of cmd
  uint64_t bytes = 0;  // bytes in the stream
};

SparseResult SparseWriteFromShell(const std::string &cmd, const std::string &path) {
  SparseResult res;
  const int out = open(path.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
  if (out < 0) return res;
  int pipefd[2];
  if (pipe(pipefd) != 0) {
    close(out);
    return res;
  }
  fcntl(pipefd[0], F_SETFD, FD_CLOEXEC);
  fcntl(pipefd[1], F_SETFD, FD_CLOEXEC);
  const pid_t pid = fork();
  if (pid == 0) {
    dup2(pipefd[1], STDOUT_FILENO);
    const int devnull = open("/dev/null", O_WRONLY);
    if (devnull >= 0) dup2(devnull, STDERR_FILENO);
    long max_fd = sysconf(_SC_OPEN_MAX);
    if (max_fd < 0 || max_fd > 4096) max_fd = 1024;
    for (int fd = 3; fd < max_fd; ++fd) close(fd);
    execl("/system/bin/sh", "sh", "-c", cmd.c_str(), nullptr);
    execl("/sbin/sh", "sh", "-c", cmd.c_str(), nullptr);
    _exit(127);
  }
  close(pipefd[1]);
  if (pid < 0) {
    close(pipefd[0]);
    close(out);
    return res;
  }
  constexpr size_t kBlock = 1 << 20;
  std::vector<char> buf(kBlock);
  static const std::vector<char> zero(kBlock, 0);
  bool io_ok = true, eof = false;
  while (!eof) {
    size_t have = 0;  // fill a whole block so zero runs line up
    while (have < kBlock) {
      const ssize_t n = read(pipefd[0], buf.data() + have, kBlock - have);
      if (n > 0) {
        have += static_cast<size_t>(n);
      } else if (n < 0 && errno == EINTR) {
        continue;
      } else {
        eof = true;
        break;
      }
    }
    if (!have || !io_ok) continue;  // after a write error keep draining so cmd can exit
    if (std::memcmp(buf.data(), zero.data(), have) == 0) {
      io_ok = lseek(out, static_cast<off_t>(have), SEEK_CUR) >= 0;
    } else {
      for (size_t off = 0; off < have && io_ok;) {
        const ssize_t w = write(out, buf.data() + off, have - off);
        if (w > 0) off += static_cast<size_t>(w);
        else if (!(w < 0 && errno == EINTR)) io_ok = false;
      }
    }
    res.bytes += have;
  }
  close(pipefd[0]);
  // A trailing hole only exists once the size is set explicitly.
  if (io_ok && ftruncate(out, static_cast<off_t>(res.bytes)) != 0) io_ok = false;
  if (io_ok && fsync(out) != 0) io_ok = false;
  if (close(out) != 0) io_ok = false;
  int status = 0;
  while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
  res.code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
  res.io_ok = io_ok;
  return res;
}

void DoRestore(Client &c, const std::string &name, const std::string &dir) {
  c.Status("Restoring " + name + ".img (verifying and writing sparse)...");
  const std::string img = std::string(kChrootDir) + "/" + name + ".img";
  const std::string part = img + ".part";
  const std::string src = dir + "/" + name + ".img.gz";
  auto prep = RunShell("mkdir -p '" + std::string(kChrootDir) + "' && chmod 700 '" +
                       std::string(kChrootDir) + "' 2>&1");
  if (prep.code != 0) {
    RenderResult(c, "Restore: " + name + ".img", "Could not prepare /data/local/chroots.", false, prep.output);
    return;
  }
  // gzip -dc exits non-zero on a corrupt or truncated backup, so a bad stream is never installed.
  const SparseResult w = SparseWriteFromShell("set -o pipefail 2>/dev/null; " + ReadGzSh(dir, name) +
                                              " | gzip -dc", part);
  std::string note;
  bool ok = w.io_ok && w.code == 0;
  if (!w.io_ok) note = "Write to /data failed (out of space?). ";
  else if (w.code != 0) note = "Backup is corrupt or unreadable (gzip exit " + std::to_string(w.code) + "). ";
  const std::string want = Trim(ReadFile(src + ".size", 64));
  if (ok && !want.empty() && want != std::to_string(w.bytes)) {
    ok = false;
    note = "Size mismatch: backup says " + want + " bytes, stream had " + std::to_string(w.bytes) + ". ";
  }
  if (!ok) {
    RunShell("rm -f '" + part + "'");
    RenderResult(c, "Restore: " + name + ".img", "Restore failed; the existing image was not touched.",
                 false, note);
    return;
  }
  auto r = RunShell("chmod 600 '" + part + "' && mv -f '" + part + "' '" + img + "' && "
                    "(chcon u:object_r:frogger_chroot_image_file:s0 '" + img + "' 2>/dev/null || true) && "
                    "ls -lhsZ '" + img + "'");
  if (r.code != 0) RunShell("rm -f '" + part + "'");
  RenderResult(c, "Restore: " + name + ".img",
               r.code == 0 ? "Image restored (sparse, " + FmtBytes(w.bytes) + ") with mode 0600 and SELinux label."
                           : "Restore failed while installing the image.",
               r.code == 0, r.output);
}

// Copy every chroot backup between /sdcard and the USB drive. Each copy is verified with
// by fully decompressing it before it replaces an older copy at the destination.
void DoCopyAll(Client &c, const UsbInfo &u, bool to_usb) {
  const std::string from = to_usb ? std::string(kBackupDir) : u.dir;
  const std::string to = to_usb ? u.dir : std::string(kBackupDir);
  c.Status(to_usb ? "Copying chroot backups to USB..." : "Copying chroot backups from USB...");
  std::string out;
  bool ok = true;
  int copied = 0;
  for (uint32_t i = 0; i < kChrootCount; ++i) {
    const std::string name = kChroots[i].name;
    if (BackupSize(from, name) == 0) continue;
    const std::string dst = to + "/" + name + ".img.gz";
    auto r = RunShell("mkdir -p '" + to + "' && " +
                      "{ [ ! -f '" + from + "/" + name + ".img.gz.size' ] || cp -f '" + from + "/" + name +
                      ".img.gz.size' '" + dst + ".size'; } && " + ReadGzSh(from, name) + " | { " +
                      WriteGzSh(dst, to_usb && u.fat()) + "; } && sync");
    if (r.code != 0) {
      ok = false;
      RunShell("rm -rf '" + dst + ".new'");
    } else {
      ++copied;
    }
    out += name + (r.code == 0 ? ": OK\n" : ": FAILED\n" + Trim(r.output) + "\n");
  }
  if (copied == 0 && ok) out = "No chroot backups found in " + from;
  RenderResult(c, to_usb ? "Copy Backups to USB" : "Copy Backups from USB",
               ok ? (std::to_string(copied) + " backup(s) copied to " + to + ".")
                  : "Some copies failed (check free space and the drive).",
               ok && copied > 0, out);
}

void DoEject(Client &c, const UsbInfo &u) {
  c.Status("Unmounting USB drive...");
  auto r = RunShell("sync; umount '" + u.mount + "' 2>&1 && echo 'Unmounted " + u.mount + ". Safe to unplug.'");
  RenderResult(c, "Eject USB", r.code == 0 ? "USB drive unmounted." : "Unmount failed (drive busy?).",
               r.code == 0, r.output);
}

void DoFixPerms(Client &c) {
  c.Status("Fixing permissions and detaching stale loops...");
  auto r = RunShell(
      "for l in $(losetup -a 2>/dev/null | awk -F: '/chroots/{print $1}'); do losetup -d \"$l\" 2>&1; done; "
      "chmod 700 /data/local/chroots 2>&1; "
      "chmod 600 /data/local/chroots/*.img 2>&1; "
      "ls -la /data/local/chroots 2>&1");
  RenderResult(c, "Permissions & Loop Cleanup",
               r.code == 0 ? "Chroot directory permissions normalized." : "Completed with notes.",
               r.code == 0, r.output);
}

}  // namespace

int main() {
  Client client;
  if (!client.Hello()) return 1;

  bool started = false;
  Message msg;
  while (client.Recv(msg)) {
    if (msg.kind == Kind::kLifecycle) {
      auto lc = static_cast<Lifecycle>(msg.value);
      if (lc == Lifecycle::kStop) break;
      if (lc == Lifecycle::kResume && !started) {
        started = true;
        RenderHome(client);
      }
    } else if (msg.kind == Kind::kAction) {
      switch (msg.request_id) {
        case kActHome:
        case kActRefresh: RenderHome(client); break;
        case kActFixPerms: DoFixPerms(client); break;
        case kActUsbExportAll:
        case kActUsbImportAll:
        case kActUsbEject: {
          const UsbInfo usb = InspectUsb();
          if (!usb.mounted) {
            RenderHome(client, "No USB drive mounted");
          } else if (msg.request_id == kActUsbEject) {
            DoEject(client, usb);
          } else {
            DoCopyAll(client, usb, msg.request_id == kActUsbExportAll);
          }
          break;
        }
        default: {
          const uint32_t id = msg.request_id;
          if (id >= kActFsckBase && id < kActFsckBase + kChrootCount) {
            DoFsck(client, kChroots[id - kActFsckBase].name);
          } else if (id >= kActBackupBase && id < kActBackupBase + kChrootCount) {
            DoBackup(client, kChroots[id - kActBackupBase].name, kBackupDir, false, "/sdcard");
          } else if (id >= kActRestoreBase && id < kActRestoreBase + kChrootCount) {
            DoRestore(client, kChroots[id - kActRestoreBase].name, kBackupDir);
          } else if (id >= kActUsbBackupBase && id < kActUsbBackupBase + kChrootCount) {
            const UsbInfo usb = InspectUsb();
            if (usb.mounted)
              DoBackup(client, kChroots[id - kActUsbBackupBase].name, usb.dir, usb.fat(), "the USB drive");
            else
              RenderHome(client, "No USB drive mounted");
          } else if (id >= kActUsbRestoreBase && id < kActUsbRestoreBase + kChrootCount) {
            const UsbInfo usb = InspectUsb();
            if (usb.mounted)
              DoRestore(client, kChroots[id - kActUsbRestoreBase].name, usb.dir);
            else
              RenderHome(client, "No USB drive mounted");
          } else {
            RenderHome(client);
          }
          break;
        }
      }
    }
  }
  return 0;
}
