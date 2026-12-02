// SPDX-License-Identifier: Apache-2.0
// Ryū KaeruOS AERA Recovery Plugin: Chroots Manager (kaeru-chroots)
// Inspect, offline-fsck, fix perms, and back up/restore Kali & BlackArch ext4 images.
#include "../common/aera_sdk.hpp"

#include <sys/stat.h>

using namespace kaeru_aera;

namespace {

constexpr const char *kChrootDir = "/data/local/chroots";
constexpr const char *kBackupDir = "/sdcard/AERA/chroot-backups";

enum ActionId : uint32_t {
  kActHome = 1,
  kActRefresh = 2,
  kActFsckKali = 10,
  kActFsckArch = 11,
  kActBackupKali = 20,
  kActBackupArch = 21,
  kActRestoreKali = 30,
  kActRestoreArch = 31,
  kActFixPerms = 40,
};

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
  const auto kali = InspectImage("kali");
  const auto arch = InspectImage("blackarch");

  c.BeginPage("Ry\u016b KaeruOS Chroots",
              "Offline ext4 health check, repair, and backup for Kali & BlackArch images.");

  uint32_t mid = 1;
  c.Section("Storage & Decryption");
  c.Metric(mid++, "/data status",
           unlocked ? "Decrypted & accessible" : "Locked (decrypt /data in AERA first)",
           unlocked ? kMetricGood : kMetricWarning);
  if (!last_note.empty()) {
    c.Metric(mid++, "Last action", last_note, kMetricAccent);
  }

  c.Section("Chroot Images (/data/local/chroots)");
  if (kali.exists) {
    char buf[192];
    std::snprintf(buf, sizeof(buf), "%s sparse  |  %s on disk  (0%03o)",
                  FmtBytes(kali.apparent).c_str(), FmtBytes(kali.disk).c_str(), kali.mode);
    c.Metric(mid++, "kali.img", buf, kali.mode == 0600 ? kMetricGood : kMetricWarning);
  } else {
    c.Metric(mid++, "kali.img", "Not found", kMetricWarning);
  }
  if (arch.exists) {
    char buf[192];
    std::snprintf(buf, sizeof(buf), "%s sparse  |  %s on disk  (0%03o)",
                  FmtBytes(arch.apparent).c_str(), FmtBytes(arch.disk).c_str(), arch.mode);
    c.Metric(mid++, "blackarch.img", buf, arch.mode == 0600 ? kMetricGood : kMetricWarning);
  } else {
    c.Metric(mid++, "blackarch.img", "Not found", kMetricWarning);
  }

  c.Section("Recovery Backups (/sdcard/AERA/chroot-backups)");
  c.Metric(mid++, "Kali backup",
           kali.backup_exists ? ("Ready (" + FmtBytes(kali.backup_size) + " gzip)") : "None saved",
           kali.backup_exists ? kMetricGood : kNone);
  c.Metric(mid++, "BlackArch backup",
           arch.backup_exists ? ("Ready (" + FmtBytes(arch.backup_size) + " gzip)") : "None saved",
           arch.backup_exists ? kMetricGood : kNone);

  c.Tile(kActFsckKali, Icon::kStorage, "Check & Repair Kali (e2fsck)",
         "Safe offline ext4 repair on kali.img",
         kali.exists ? kPrimary : kDisabled);
  c.Tile(kActFsckArch, Icon::kStorage, "Check & Repair BlackArch (e2fsck)",
         "Safe offline ext4 repair on blackarch.img",
         arch.exists ? kPrimary : kDisabled);
  c.Tile(kActBackupKali, Icon::kDownload, "Backup Kali to /sdcard",
         "Compress kali.img -> /sdcard/AERA/chroot-backups/kali.img.gz",
         kali.exists ? kNone : kDisabled);
  c.Tile(kActBackupArch, Icon::kDownload, "Backup BlackArch to /sdcard",
         "Compress blackarch.img -> /sdcard/AERA/chroot-backups/blackarch.img.gz",
         arch.exists ? kNone : kDisabled);
  c.Tile(kActRestoreKali, Icon::kFolder, "Restore Kali from Backup",
         "Decompress sparse kali.img back into /data/local/chroots",
         (unlocked && kali.backup_exists) ? kNone : kDisabled);
  c.Tile(kActRestoreArch, Icon::kFolder, "Restore BlackArch from Backup",
         "Decompress sparse blackarch.img back into /data/local/chroots",
         (unlocked && arch.backup_exists) ? kNone : kDisabled);
  c.Tile(kActFixPerms, Icon::kSettings, "Fix Permissions & Detach Loops",
         "Set 0700/0600 on chroot images and detach stale loop devices",
         unlocked ? kNone : kDisabled);
  c.Tile(kActRefresh, Icon::kRefresh, "Refresh", "Re-scan chroot images and backups");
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

void DoBackup(Client &c, const std::string &name) {
  c.Status("Backing up " + name + ".img (this may take a few minutes)...");
  const std::string img = std::string(kChrootDir) + "/" + name + ".img";
  const std::string dst = std::string(kBackupDir) + "/" + name + ".img.gz";
  auto r = RunShell(
      "mkdir -p '" + std::string(kBackupDir) + "' && "
      "stat -c %s '" + img + "' > '" + dst + ".size' && "
      "gzip -1 -c '" + img + "' > '" + dst + ".part' && "
      "gzip -t '" + dst + ".part' && "
      "mv -f '" + dst + ".part' '" + dst + "' && "
      "ls -lh '" + dst + "'");
  const bool ok = (r.code == 0);
  if (!ok) RunShell("rm -f '" + dst + ".part'");
  RenderResult(c, "Backup: " + name + ".img",
               ok ? "Verified gzip backup saved to /sdcard/AERA/chroot-backups."
                  : "Backup failed (check free space on /sdcard).",
               ok, r.output);
}

void DoRestore(Client &c, const std::string &name) {
  c.Status("Verifying backup and restoring " + name + ".img (sparse write)...");
  const std::string img = std::string(kChrootDir) + "/" + name + ".img";
  const std::string src = std::string(kBackupDir) + "/" + name + ".img.gz";
  const std::string gzrc = img + ".part.gzrc";
  auto r = RunShell(
      "gzip -t '" + src + "' 2>&1 && "
      "mkdir -p '" + std::string(kChrootDir) + "' && chmod 700 '" + std::string(kChrootDir) + "' && "
      "rm -f '" + gzrc + "' && "
      "{ gzip -dc '" + src + "'; echo $? > '" + gzrc + "'; } | dd of='" + img + ".part' bs=4M conv=sparse 2>&1 && "
      "[ \"$(cat '" + gzrc + "' 2>/dev/null)\" = '0' ] && "
      "rm -f '" + gzrc + "' && "
      "if [ -f '" + src + ".size' ]; then truncate -s \"$(cat '" + src + ".size')\" '" + img + ".part'; fi && "
      "chmod 600 '" + img + ".part' && mv -f '" + img + ".part' '" + img + "' && "
      "(chcon u:object_r:frogger_chroot_image_file:s0 '" + img + "' 2>/dev/null || true) && "
      "ls -lhZ '" + img + "'");
  const bool ok = (r.code == 0);
  if (!ok) RunShell("rm -f '" + img + ".part' '" + gzrc + "'");
  RenderResult(c, "Restore: " + name + ".img",
               ok ? "Image restored (sparse) with mode 0600 and SELinux label."
                  : "Restore failed (backup corrupt or write error).",
               ok, r.output);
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
        case kActFsckKali: DoFsck(client, "kali"); break;
        case kActFsckArch: DoFsck(client, "blackarch"); break;
        case kActBackupKali: DoBackup(client, "kali"); break;
        case kActBackupArch: DoBackup(client, "blackarch"); break;
        case kActRestoreKali: DoRestore(client, "kali"); break;
        case kActRestoreArch: DoRestore(client, "blackarch"); break;
        case kActFixPerms: DoFixPerms(client); break;
        default: RenderHome(client); break;
      }
    }
  }
  return 0;
}
