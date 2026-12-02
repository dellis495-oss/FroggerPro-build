// SPDX-License-Identifier: Apache-2.0
// Ryū KaeruOS AERA Recovery Plugin: Rescue & KernelSU Safe Mode (kaeru-rescue)
// Bootloop diagnostics, KernelSU-Next module safe-mode toggle, pstore/lastkmsg viewer & export.
#include "../common/aera_sdk.hpp"

#include <ctime>

using namespace kaeru_aera;

namespace {

constexpr const char *kKsuModules = "/data/adb/modules";
constexpr const char *kLastKmsgDir = "/data/misc/frogger_lastkmsg";

enum ActionId : uint32_t {
  kActHome = 1,
  kActRefresh = 2,
  kActModulesPage = 10,
  kActDisableAllKsu = 11,
  kActEnableAllKsu = 12,
  kActExportDiag = 20,
  kActViewPstore = 21,
  kActClearChrootsOverlay = 30,
};

struct KsuStats {
  int total = 0;
  int enabled = 0;
  int disabled = 0;
  std::vector<std::pair<std::string, bool>> list;
};

KsuStats ScanKsu() {
  KsuStats s;
  for (const auto &name : ListDir(kKsuModules)) {
    const std::string dir = std::string(kKsuModules) + "/" + name;
    if (!IsDir(dir)) continue;
    const bool dis = PathExists(dir + "/disable");
    s.total++;
    if (dis) s.disabled++; else s.enabled++;
    s.list.emplace_back(name, !dis);
  }
  return s;
}

std::string FindChrootsDataOverlay() {
  auto r = RunShell("ls -d /data/app/*/org.froggerpro.ryuheart-* /data/app/org.froggerpro.ryuheart-* 2>/dev/null | head -n 1");
  return Trim(r.output);
}

void RenderHome(Client &c, const std::string &note = "") {
  const std::string slot = GetProp("ro.boot.slot_suffix");
  const std::string ver = GetProp("ro.build.version.release");
  const std::string sec = GetProp("ro.build.version.security_patch");
  const bool unlocked = IsDir("/data/adb") || IsDir("/data/media/0");
  const auto ksu = ScanKsu();
  const auto pstore = ListDir("/sys/fs/pstore");
  const auto lastkmsg = ListDir(kLastKmsgDir);
  const std::string overlay = FindChrootsDataOverlay();

  c.BeginPage("Ry\u016b KaeruOS Rescue",
              "Bootloop recovery, KernelSU-Next module safe mode, and crash log export.");

  uint32_t mid = 1;
  c.Section("Boot & ROM State");
  c.Metric(mid++, "Active slot", slot.empty() ? "(unknown)" : slot, kMetricAccent);
  c.Metric(mid++, "Recovery props",
           "Android " + (ver.empty() ? "?" : ver) + "  |  SPL " + (sec.empty() ? "?" : sec), kNone);
  c.Metric(mid++, "/data state", unlocked ? "Decrypted" : "Encrypted / locked",
           unlocked ? kMetricGood : kMetricWarning);
  if (!note.empty()) c.Metric(mid++, "Note", note, kMetricAccent);

  c.Section("KernelSU-Next & Crash Logs");
  {
    char buf[128];
    std::snprintf(buf, sizeof(buf), "%d total  (%d active, %d disabled)",
                  ksu.total, ksu.enabled, ksu.disabled);
    c.Metric(mid++, "KSU modules", ksu.total ? buf : "None installed",
             ksu.enabled > 0 ? kMetricGood : kNone);
  }
  {
    char buf[128];
    std::snprintf(buf, sizeof(buf), "%zu pstore  |  %zu frogger_lastkmsg",
                  pstore.size(), lastkmsg.size());
    c.Metric(mid++, "Crash logs", buf,
             (!pstore.empty() || !lastkmsg.empty()) ? kMetricWarning : kMetricGood);
  }
  c.Metric(mid++, "RyuHeart /data overlay",
           overlay.empty() ? "None (ROM copy active)" : overlay,
           overlay.empty() ? kMetricGood : kMetricWarning);

  c.Tile(kActModulesPage, Icon::kSettings, "KernelSU-Next Modules",
         "Inspect modules or toggle Safe Mode without wiping /data",
         ksu.total > 0 ? kPrimary : kNone);
  c.Tile(kActDisableAllKsu, Icon::kStop, "Safe Mode: Disable All KSU Modules",
         "Touch 'disable' in every /data/adb/modules/* to escape a bootloop",
         ksu.enabled > 0 ? kDestructive : kDisabled);
  c.Tile(kActExportDiag, Icon::kDownload, "Export Boot Diagnostics",
         "Save pstore, frogger_lastkmsg, dmesg & recovery.log to /sdcard/AERA/",
         kPrimary);
  c.Tile(kActViewPstore, Icon::kInfo, "View Last Kernel Crash Log",
         "Show tail of /sys/fs/pstore or frogger_lastkmsg");
  c.Tile(kActClearChrootsOverlay, Icon::kFolder, "Remove Stale RyuHeart /data Overlay",
         "Delete hand-installed RyuHeart APK in /data/app so ROM copy runs",
         overlay.empty() ? kDisabled : kDestructive);
  c.Tile(kActRefresh, Icon::kRefresh, "Refresh", "Re-scan slot, modules, and crash logs");
  c.Commit();
  c.Status("Ready");
}

void RenderModules(Client &c, const std::string &note = "") {
  const auto ksu = ScanKsu();
  c.BeginPage("KernelSU-Next Modules",
              "Manage /data/adb/modules directly from recovery.");
  c.BackAction(kActHome);

  uint32_t mid = 1;
  c.Section("Installed Modules");
  if (!note.empty()) c.Metric(mid++, "Action", note, kMetricAccent);
  if (ksu.list.empty()) {
    c.Metric(mid++, "Modules", "No modules found under /data/adb/modules", kNone);
  } else {
    for (const auto &[name, enabled] : ksu.list) {
      if (mid > 56) break;
      c.Metric(mid++, name, enabled ? "ENABLED" : "DISABLED",
               enabled ? kMetricGood : kMetricWarning);
    }
  }
  c.Tile(kActDisableAllKsu, Icon::kStop, "Disable All Modules (Safe Mode)",
         "Prevents KSU modules from loading on next boot",
         ksu.enabled > 0 ? kDestructive : kDisabled);
  c.Tile(kActEnableAllKsu, Icon::kRefresh, "Re-enable All Modules",
         "Remove disable markers from all modules",
         ksu.disabled > 0 ? kPrimary : kDisabled);
  c.Tile(kActHome, Icon::kBack, "Back to Rescue", "Return to rescue dashboard");
  c.Commit();
  c.Status("Ready");
}

void DoExportDiag(Client &c) {
  c.Status("Collecting pstore, lastkmsg, dmesg & recovery.log...");
  char ts[32];
  std::time_t now = std::time(nullptr);
  std::strftime(ts, sizeof(ts), "%Y%m%d-%H%M%S", std::localtime(&now));
  const std::string out = std::string("/sdcard/AERA/kaeru-diag-") + ts + ".tar.gz";
  auto r = RunShell(
      "mkdir -p /sdcard/AERA /tmp/kaeru-diag && "
      "rm -rf /tmp/kaeru-diag/* && "
      "dmesg > /tmp/kaeru-diag/dmesg.txt 2>&1; "
      "getprop > /tmp/kaeru-diag/getprop.txt 2>&1; "
      "cp -a /tmp/recovery.log /tmp/kaeru-diag/ 2>/dev/null || true; "
      "cp -a /sys/fs/pstore /tmp/kaeru-diag/pstore 2>/dev/null || true; "
      "cp -a /data/misc/frogger_lastkmsg /tmp/kaeru-diag/lastkmsg 2>/dev/null || true; "
      "tar -czf '" + out + "' -C /tmp kaeru-diag 2>&1 && "
      "rm -rf /tmp/kaeru-diag && ls -lh '" + out + "'");
  c.BeginPage("Diagnostics Export", r.code == 0 ? "Archive saved." : "Export failed.");
  c.BackAction(kActHome);
  c.Section("Archive");
  c.Metric(1, "Status", r.code == 0 ? "Saved" : "Failed",
           r.code == 0 ? kMetricGood : kMetricCritical);
  c.Metric(2, "Details", Trim(r.output).empty() ? out : Trim(r.output), kNone);
  c.Tile(kActHome, Icon::kBack, "Back to Rescue", "Return to dashboard", kPrimary);
  c.Commit();
  c.Status(r.code == 0 ? "Exported" : "Failed");
}

void DoViewPstore(Client &c) {
  c.Status("Reading last kernel log...");
  auto r = RunShell(
      "f=$(ls -t /sys/fs/pstore/console-ramoops* /data/misc/frogger_lastkmsg/* 2>/dev/null | head -n 1); "
      "if [ -z \"$f\" ]; then echo 'No pstore or frogger_lastkmsg files found.'; exit 0; fi; "
      "echo \"File: $f\"; tail -n 24 \"$f\" 2>&1");
  std::string txt = Trim(r.output);
  if (txt.size() > 960) txt = txt.substr(txt.size() - 960);
  c.BeginPage("Last Kernel Log", "Tail of most recent pstore / frogger_lastkmsg.");
  c.BackAction(kActHome);
  c.Section("Excerpt");
  c.Metric(1, "Log tail", txt.empty() ? "(empty)" : txt, kNone);
  c.Tile(kActHome, Icon::kBack, "Back to Rescue", "Return to dashboard", kPrimary);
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
        case kActModulesPage: RenderModules(client); break;
        case kActDisableAllKsu: {
          auto r = RunShell("for d in /data/adb/modules/*; do [ -d \"$d\" ] && touch \"$d/disable\"; done");
          RenderModules(client, r.code == 0 ? "All modules disabled (Safe Mode active)" : "Failed");
          break;
        }
        case kActEnableAllKsu: {
          auto r = RunShell("for d in /data/adb/modules/*; do [ -d \"$d\" ] && rm -f \"$d/disable\"; done");
          RenderModules(client, r.code == 0 ? "All modules re-enabled" : "Failed");
          break;
        }
        case kActExportDiag: DoExportDiag(client); break;
        case kActViewPstore: DoViewPstore(client); break;
        case kActClearChrootsOverlay: {
          const std::string ov = FindChrootsDataOverlay();
          if (!ov.empty()) RunShell("rm -rf '" + ov + "'");
          RenderHome(client, ov.empty() ? "No overlay found" : "Removed stale RyuHeart /data overlay");
          break;
        }
        default: RenderHome(client); break;
      }
    }
  }
  return 0;
}
