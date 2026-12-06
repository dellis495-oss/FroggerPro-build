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

bool IsDataMountedWritable() {
  const std::string mounts = ReadFile("/proc/mounts", 65536);
  bool mounted = false;
  size_t pos = 0;
  while (pos < mounts.size()) {
    size_t nl = mounts.find('\n', pos);
    std::string line = (nl == std::string::npos) ? mounts.substr(pos) : mounts.substr(pos, nl - pos);
    pos = (nl == std::string::npos) ? mounts.size() : nl + 1;
    size_t sp1 = line.find(' ');
    if (sp1 == std::string::npos) continue;
    size_t sp2 = line.find(' ', sp1 + 1);
    if (sp2 == std::string::npos) continue;
    if (line.compare(sp1 + 1, sp2 - sp1 - 1, "/data") == 0) {
      mounted = true;
      break;
    }
  }
  if (!mounted) return false;
  if (IsDir("/data/local")) return access("/data/local", W_OK | X_OK) == 0;
  return access("/data", W_OK | X_OK) == 0;
}

std::string ReadSmallFile(const std::string &path) {
  int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC);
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
      "hashed=0; "
      "for p in boot init_boot vendor_boot dtbo vbmeta vbmeta_system; do "
      "  dev=\"/dev/block/by-name/${p}${slot}\"; "
      "  [ -b \"$dev\" ] || dev=\"/dev/block/by-name/${p}\"; "
      "  [ -b \"$dev\" ] || continue; "
      "  name=$(basename \"$dev\"); "
      "  h=$(sha256sum \"$dev\" 2>/dev/null | awk '{print $1}'); "
      "  if [ -n \"$h\" ]; then echo \"$h  $name\"; hashed=$((hashed+1)); fi; "
      "done; "
      "[ \"$hashed\" -gt 0 ]";
}

void RenderHome(Client &c, const std::string &note = "") {
  const std::string slot = GetProp("ro.boot.slot_suffix");
  const std::string vboot = GetProp("ro.boot.verifiedbootstate");
  const std::string locked = GetProp("ro.boot.flash.locked");
  const std::string mode = ReadSmallFile(std::string(kKaeruDir) + "/mode");
  const bool unlocked = IsDataMountedWritable();
  const auto vaults = ListVaultFiles();
  const bool hasTrustedBaseline = PathExists(kBaselinePath);
  const bool hasFallbackBaseline = PathExists(kFallbackBaseline);
  const bool hasBaseline = hasTrustedBaseline || hasFallbackBaseline;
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
           hasTrustedBaseline
               ? std::string(kBaselinePath)
               : (hasFallbackBaseline
                      ? std::string("UNTRUSTED EXTERNAL COPY (") + kFallbackBaseline + ")"
                      : "Not recorded yet"),
           hasTrustedBaseline ? kMetricGood : kMetricWarning);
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
  const std::string target = IsDataMountedWritable() ? kBaselinePath : kFallbackBaseline;
  std::string copyCmd;
  if (target != kFallbackBaseline) {
    copyCmd = "mkdir -p /sdcard/AERA 2>/dev/null || true; "
              "cp -f '" + target + "' '" + std::string(kFallbackBaseline) + "' 2>/dev/null || true; ";
  }
  auto r = RunShell(
      "mkdir -p /data/local/kaeru /sdcard/AERA 2>/dev/null || true; "
      "tmp='" + target + ".tmp'; "
      "if { " + ComputePartitionHashesScript() + "; } > \"$tmp\" && [ -s \"$tmp\" ]; then "
      "  chmod 600 \"$tmp\" 2>/dev/null || true; "
      "  mv -f \"$tmp\" '" + target + "' || { rm -f \"$tmp\"; exit 1; }; " +
      copyCmd +
      "  cat '" + target + "'; "
      "else "
      "  rm -f \"$tmp\"; echo 'ERROR: 0 critical partitions hashed'; exit 1; "
      "fi");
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
  const bool usingFallback = !PathExists(kBaselinePath) && PathExists(kFallbackBaseline);
  const std::string base = PathExists(kBaselinePath) ? std::string(kBaselinePath)
                                                     : std::string(kFallbackBaseline);
  auto r = RunShell(
      "if [ ! -f '" + base + "' ]; then echo 'NO_BASELINE'; exit 2; fi; "
      "slot=$(getprop ro.boot.slot_suffix); "
      "ok=0; bad=0; "
      "while read -r want part extra; do "
      "  [ -n \"$want\" ] || continue; "
      "  if [ -z \"$part\" ] || [ -n \"$extra\" ]; then "
      "    echo \"INVALID_LINE $want $part\"; bad=$((bad+1)); continue; "
      "  fi; "
      "  if ! printf '%s\\n' \"$want\" | grep -Eq '^[0-9a-fA-F]{64}$'; then "
      "    echo \"INVALID_HASH $part\"; bad=$((bad+1)); continue; "
      "  fi; "
      "  want=$(printf '%s' \"$want\" | tr 'A-F' 'a-f'); "
      "  if ! printf '%s\\n' \"$part\" | grep -Eq '^(boot|init_boot|vendor_boot|dtbo|vbmeta|vbmeta_system)(_[ab])?$'; then "
      "    echo \"DISALLOWED_PART $part\"; bad=$((bad+1)); continue; "
      "  fi; "
      "  case \"$part\" in "
      "    *_a|*_b) "
      "      if [ -n \"$slot\" ]; then "
      "        case \"$part\" in *\"$slot\") ;; *) echo \"WRONG_SLOT $part (active=$slot)\"; bad=$((bad+1)); continue ;; esac; "
      "      fi ;; "
      "  esac; "
      "  dev=\"/dev/block/by-name/$part\"; "
      "  if [ ! -b \"$dev\" ]; then echo \"MISSING_BLOCKDEV $part\"; bad=$((bad+1)); continue; fi; "
      "  got=$(sha256sum \"$dev\" 2>/dev/null | awk '{print $1}' | tr 'A-F' 'a-f'); "
      "  if [ -n \"$got\" ] && [ \"$got\" = \"$want\" ]; then echo \"OK $part\"; ok=$((ok+1)); "
      "  else echo \"MODIFIED $part\"; bad=$((bad+1)); fi; "
      "done < '" + base + "'; "
      "echo \"SUMMARY ok=$ok bad=$bad\"; "
      "[ \"$ok\" -gt 0 ] && [ \"$bad\" -eq 0 ]");

  const bool passed = (r.code == 0);
  c.BeginPage("Integrity Verification",
              passed
                  ? (usingFallback
                         ? "WARNING: Checked against UNTRUSTED EXTERNAL COPY on /sdcard."
                         : "All checked partitions match trusted /data baseline.")
                  : "Mismatch or error detected!");
  c.BackAction(kActHome);
  c.Section("Partition Results",
            "After every flash or OTA, save a new baseline: the old one describes the previous "
            "images (and slot), so it reports MODIFIED or WRONG_SLOT even when nothing was tampered with.");
  c.Metric(1, "Baseline source",
           usingFallback ? ("UNTRUSTED EXTERNAL COPY: " + base) : base,
           usingFallback ? kMetricWarning : kMetricGood);
  c.Metric(2, "Overall",
           passed
               ? (usingFallback
                      ? "UNTRUSTED COPY MATCH (decrypt /data to verify trusted baseline)"
                      : "VERIFIED OK")
               : "MISMATCH / TAMPER WARNING",
           passed ? (usingFallback ? kMetricWarning : kMetricGood) : kMetricCritical);
  std::string out = Trim(r.output);
  if (out.size() > 900) out.resize(900);
  c.Metric(3, "Details", out.empty() ? "(no output)" : out, kNone);
  c.Tile(kActHome, Icon::kBack, "Back to Security", "Return to dashboard", kPrimary);
  c.Commit();
  c.Status(passed ? (usingFallback ? "Untrusted copy match" : "Verified") : "Warning");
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
      struct stat st{};
      const std::string full = std::string(kKaeruDir) + "/vaults/" + v;
      const std::string sz = (lstat(full.c_str(), &st) == 0 && S_ISREG(st.st_mode))
                                 ? FmtBytes(static_cast<uint64_t>(st.st_size))
                                 : "?";
      c.Metric(mid++, v, "LOCKED  |  " + sz, kMetricGood);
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
