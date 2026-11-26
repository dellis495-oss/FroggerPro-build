// SPDX-License-Identifier: GPL-3.0-only
// Ryū KaeruOS AERA Recovery Plugin: Offline Security & Integrity Suite (kaeru-security)
// Computes/verifies SHA-256 hashes of critical boot partitions (boot, init_boot, vendor_boot,
// dtbo, vbmeta) completely offline in recovery, inspects encrypted vaults and OS posture,
// forces Hardened posture on next boot, and performs emergency Dark artifact scrub.
#include "../common/aera_sdk.hpp"

#include <ctime>

using namespace kaeru_aera;

namespace {

constexpr const char *kKaeruDir = "/data/local/kaeru";
constexpr const char *kBaselinePath = "/data/local/kaeru/integrity-baseline.sha256";
constexpr const char *kFallbackBaseline = "/sdcard/AERA/kaeru-integrity.sha256";

enum ActionId : uint32_t {
  kActHome = 1,
  kActRefresh = 2,
  kActVerifyIntegrity = 10,
  kActSaveBaseline = 11,
  kActForceHardened = 20,
  kActScrubDark = 21,
  kActListVaults = 30,
};

std::string ActiveBaselinePath() {
  if (PathExists(kBaselinePath)) return kBaselinePath;
  if (PathExists(kFallbackBaseline)) return kFallbackBaseline;
  return IsDir("/data/local") ? kBaselinePath : kFallbackBaseline;
}

std::string ReadSmallFile(const std::string &path) {
  int fd = open(path.c_str(), O_RDONLY);
  if (fd < 0) return "";
  char buf[256];
  ssize_t n = read(fd, buf, sizeof(buf) - 1);
  close(fd);
  if (n <= 0) return "";
  buf[n] = '\0';
  return Trim(std::string(buf));
}

std::vector<std::string> ListVaultFiles() {
  std::vector<std::string> out;
  for (const auto &name : ListDir(std::string(kKaeruDir) + "/vaults")) {
    if (name.size() > 5 && name.substr(name.size() - 5) == ".luks") out.push_back(name);
  }
  std::sort(out.begin(), out.end());
  return out;
}

std::string ComputePartitionHashesScript() {
  return
      "slot=$(getprop ro.boot.slot_suffix); "
      "for p in boot init_boot vendor_boot dtbo vbmeta vbmeta_system; do "
      "  dev=\"/dev/block/by-name/${p}${slot}\"; "
      "  [ -e \"$dev\" ] || dev=\"/dev/block/by-name/${p}\"; "
      "  [ -e \"$dev\" ] || continue; "
      "  h=$(sha256sum \"$dev\" 2>/dev/null | awk '{print $1}'); "
      "  [ -n \"$h\" ] && echo \"$h  ${p}${slot}\"; "
      "done";
}

void RenderHome(Client &c, const std::string &note = "") {
  const std::string slot = GetProp("ro.boot.slot_suffix");
  const std::string vboot = GetProp("ro.boot.verifiedbootstate");
  const std::string locked = GetProp("ro.boot.flash.locked");
  const std::string mode = ReadSmallFile(std::string(kKaeruDir) + "/mode");
  const bool unlocked = IsDir("/data/local");
  const auto vaults = ListVaultFiles();
  const bool hasBaseline = PathExists(kBaselinePath) || PathExists(kFallbackBaseline);
  const bool hasDarkRemnant = PathExists(std::string(kKaeruDir) + "/dark-tmp") ||
                              PathExists(std::string(kKaeruDir) + "/dark-overlay");

  c.BeginPage("Ry\u016b Security",
              "Offline partition integrity, encrypted vaults, and recovery-side lockdown.");

  uint32_t mid = 1;
  c.Section("Security Posture");
  c.Metric(mid++, "Active slot", slot.empty() ? "(unknown)" : slot, kMetricAccent);
  c.Metric(mid++, "Verified boot",
           (vboot.empty() ? "?" : vboot) + std::string("  |  bootloader ") +
               (locked == "1" ? "LOCKED" : "unlocked"),
           vboot == "green" ? kMetricGood : kMetricWarning);
  c.Metric(mid++, "Saved OS mode",
           unlocked ? (mode.empty() ? "ops (default)" : mode) : "/data locked",
           mode == "hardened" ? kMetricGood : kMetricAccent);
  c.Metric(mid++, "Integrity baseline",
           hasBaseline ? ActiveBaselinePath() : "Not recorded yet",
           hasBaseline ? kMetricGood : kMetricWarning);
  {
    char buf[96];
    std::snprintf(buf, sizeof(buf), "%zu encrypted container(s)", vaults.size());
    c.Metric(mid++, "LUKS2 vaults", unlocked ? buf : "/data locked",
             vaults.empty() ? kNone : kMetricGood);
  }
  c.Metric(mid++, "Dark remnants",
           hasDarkRemnant ? "Present on /data/local/kaeru" : "Clean",
           hasDarkRemnant ? kMetricWarning : kMetricGood);
  if (!note.empty()) c.Metric(mid++, "Result", note, kMetricAccent);

  c.Tile(kActVerifyIntegrity, Icon::kInfo, "Verify Partition Integrity",
         "Compare SHA-256 of boot, init_boot, vendor_boot, dtbo & vbmeta against baseline",
         hasBaseline ? kPrimary : kDisabled);
  c.Tile(kActSaveBaseline, Icon::kDownload, "Record Integrity Baseline",
         "Hash active boot/vbmeta partitions now and save known-good baseline",
         kPrimary);
  c.Tile(kActForceHardened, Icon::kSettings, "Force Hardened Mode on Boot",
         "Set /data/local/kaeru/mode = hardened and clear Dark remnants",
         unlocked ? kNone : kDisabled);
  c.Tile(kActListVaults, Icon::kStorage, "Inspect Encrypted Vaults",
         "List LUKS2 containers in /data/local/kaeru/vaults/",
         unlocked ? kNone : kDisabled);
  c.Tile(kActScrubDark, Icon::kStop, "Scrub Dark Artifacts",
         "Delete any dark-tmp / dark-overlay directories offline",
         (unlocked && hasDarkRemnant) ? kDestructive : kDisabled);
  c.Tile(kActRefresh, Icon::kRefresh, "Refresh", "Re-scan security state");
  c.Commit();
  c.Status("Ready");
}

void DoSaveBaseline(Client &c) {
  c.Status("Hashing boot, init_boot, vendor_boot, dtbo, vbmeta...");
  const std::string target = IsDir("/data/local") ? kBaselinePath : kFallbackBaseline;
  auto r = RunShell(
      "mkdir -p /data/local/kaeru /sdcard/AERA 2>/dev/null || true; "
      "{ " + ComputePartitionHashesScript() + "; } > '" + target + "' && "
      "chmod 600 '" + target + "' 2>/dev/null || true; "
      "cp -f '" + target + "' '" + kFallbackBaseline + "' 2>/dev/null || true; "
      "cat '" + target + "'");
  c.BeginPage("Integrity Baseline Saved",
              r.code == 0 ? "SHA-256 baseline recorded." : "Failed to compute hashes.");
  c.BackAction(kActHome);
  c.Section("Recorded Partitions");
  c.Metric(1, "Baseline file", target, r.code == 0 ? kMetricGood : kMetricCritical);
  std::string out = Trim(r.output);
  if (out.size() > 900) out.resize(900);
  c.Metric(2, "SHA-256", out.empty() ? "(no partitions hashed)" : out, kNone);
  c.Tile(kActHome, Icon::kBack, "Back to Security", "Return to dashboard", kPrimary);
  c.Commit();
  c.Status(r.code == 0 ? "Baseline saved" : "Error");
}

void DoVerifyIntegrity(Client &c) {
  c.Status("Verifying boot partition SHA-256 hashes...");
  const std::string base = ActiveBaselinePath();
  auto r = RunShell(
      "if [ ! -f '" + base + "' ]; then echo 'NO_BASELINE'; exit 2; fi; "
      "ok=0; bad=0; "
      "while read -r want part; do "
      "  [ -n \"$want\" ] && [ -n \"$part\" ] || continue; "
      "  dev=\"/dev/block/by-name/$part\"; "
      "  if [ ! -e \"$dev\" ]; then echo \"MISSING $part\"; bad=$((bad+1)); continue; fi; "
      "  got=$(sha256sum \"$dev\" 2>/dev/null | awk '{print $1}'); "
      "  if [ \"$got\" = \"$want\" ]; then echo \"OK $part\"; ok=$((ok+1)); "
      "  else echo \"MODIFIED $part\"; bad=$((bad+1)); fi; "
      "done < '" + base + "'; "
      "echo \"SUMMARY ok=$ok bad=$bad\"; "
      "[ \"$bad\" -eq 0 ]");

  c.BeginPage("Integrity Verification",
              r.code == 0 ? "All checked partitions match baseline." : "Mismatch or error detected!");
  c.BackAction(kActHome);
  c.Section("Partition Results");
  c.Metric(1, "Overall", r.code == 0 ? "VERIFIED OK" : "MISMATCH / TAMPER WARNING",
           r.code == 0 ? kMetricGood : kMetricCritical);
  std::string out = Trim(r.output);
  if (out.size() > 900) out.resize(900);
  c.Metric(2, "Details", out.empty() ? "(no output)" : out, kNone);
  c.Tile(kActHome, Icon::kBack, "Back to Security", "Return to dashboard", kPrimary);
  c.Commit();
  c.Status(r.code == 0 ? "Verified" : "Warning");
}

void RenderVaults(Client &c) {
  const auto vaults = ListVaultFiles();
  c.BeginPage("Encrypted Vaults", "LUKS2 containers in /data/local/kaeru/vaults/");
  c.BackAction(kActHome);
  c.Section("Containers");
  uint32_t mid = 1;
  if (vaults.empty()) {
    c.Metric(mid++, "Vaults", "None created yet (use: su -c kaeru-vault create <name> <mb>)", kNone);
  } else {
    for (const auto &v : vaults) {
      if (mid > 48) break;
      auto r = RunShell("ls -lh '/data/local/kaeru/vaults/" + v + "' 2>/dev/null | awk '{print $5}'");
      c.Metric(mid++, v, "LOCKED  |  " + (Trim(r.output).empty() ? "?" : Trim(r.output)), kMetricGood);
    }
  }
  c.Tile(kActHome, Icon::kBack, "Back to Security", "Return to dashboard", kPrimary);
  c.Commit();
  c.Status("Ready");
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
        case kActSaveBaseline: DoSaveBaseline(client); break;
        case kActVerifyIntegrity: DoVerifyIntegrity(client); break;
        case kActListVaults: RenderVaults(client); break;
        case kActForceHardened: {
          auto r = RunShell(
              "mkdir -p /data/local/kaeru && chmod 700 /data/local/kaeru && "
              "echo hardened > /data/local/kaeru/mode && "
              "rm -rf /data/local/kaeru/dark-tmp /data/local/kaeru/dark-overlay");
          RenderHome(client, r.code == 0 ? "Next boot forced to Hardened mode" : "Failed");
          break;
        }
        case kActScrubDark: {
          auto r = RunShell("rm -rf /data/local/kaeru/dark-tmp /data/local/kaeru/dark-overlay");
          RenderHome(client, r.code == 0 ? "Dark remnants scrubbed" : "Failed");
          break;
        }
        default: RenderHome(client); break;
      }
    }
  }
  return 0;
}
