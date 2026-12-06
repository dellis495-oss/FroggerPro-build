// SPDX-License-Identifier: Apache-2.0
// Ryū KaeruOS AERA Recovery Plugin: Hardware & Radio Probe (kaeru-hwcheck)
// Live USB Wi-Fi, USB-Serial, USB-OTG, USB Gadget, battery/thermals & storage headroom.
#include "../common/aera_sdk.hpp"

using namespace kaeru_aera;

namespace {

enum ActionId : uint32_t {
  kActRefresh = 1,
  kActNetTest = 2,
};

std::string FreeSpaceSummary(const char *path, uint32_t &used_permille) {
  struct statvfs sv{};
  if (statvfs(path, &sv) != 0 || sv.f_blocks == 0) {
    used_permille = 0;
    return "Not mounted";
  }
  const uint64_t total = static_cast<uint64_t>(sv.f_blocks) * sv.f_frsize;
  const uint64_t avail = static_cast<uint64_t>(sv.f_bavail) * sv.f_frsize;
  const uint64_t used = total > avail ? total - avail : 0;
  used_permille = static_cast<uint32_t>((used * 10000ULL) / total);
  return FmtBytes(used) + " used / " + FmtBytes(avail) + " free";
}

void RenderHome(Client &c, const std::string &net_test = "") {
  const std::string wlan_if = Trim(RunShell("ls /sys/class/net 2>/dev/null | grep -E '^(wlan|wlx|ra|ath)' | tr '\\n' ' '").output);
  const std::string wlan_ip = Trim(RunShell("ip -4 -o addr show 2>/dev/null | awk '$2 != \"lo\" {print $2\": \"$4}' | tr '\\n' ' '").output);
  const std::string serial = Trim(RunShell("ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | tr '\\n' ' '").output);
  const std::string usb_devs = Trim(RunShell(
      "for d in /sys/bus/usb/devices/*/product; do [ -r \"$d\" ] && cat \"$d\"; done 2>/dev/null | head -n 4 | tr '\\n' ',' | sed 's/,$//'").output);
  const std::string gadget = Trim(RunShell("ls /config/usb_gadget/g1/configs/b.1 2>/dev/null | grep -v '^strings$' | tr '\\n' ' '").output);
  const std::string otg = Trim(RunShell("grep -E 'usb_otg|/mnt/media_rw' /proc/mounts 2>/dev/null | awk '{print $2}' | tr '\\n' ' '").output);

  const std::string batt_cap = Trim(ReadFile("/sys/class/power_supply/battery/capacity"));
  const std::string batt_stat = Trim(ReadFile("/sys/class/power_supply/battery/status"));
  // Zone numbers move between kernels (zone17 is sys-therm-0, a board thermistor, on this one):
  // find the CPU subsystem sensor by type instead.
  const std::string cpu_temp = Trim(RunShell(
      "for z in /sys/class/thermal/thermal_zone*; do "
      "  case \"$(cat \"$z/type\" 2>/dev/null)\" in cpuss-0|cpu-0-0-0|cpu0-*) cat \"$z/temp\"; exit 0 ;; esac; "
      "done").output);
  std::string temp_str = "n/a";
  if (!cpu_temp.empty()) {
    int mc = std::atoi(cpu_temp.c_str());
    char b[32];
    std::snprintf(b, sizeof(b), "%.1f C", mc > 1000 ? mc / 1000.0 : static_cast<double>(mc));
    temp_str = b;
  }

  uint32_t data_pm = 0;
  const std::string data_str = FreeSpaceSummary("/data", data_pm);

  c.BeginPage("Ry\u016b KaeruOS Hardware",
              "Recovery radio, USB peripheral, gadget, thermal, and storage diagnostics.");

  uint32_t mid = 1;
  c.Section("Network & Wireless");
  c.Metric(mid++, "Wi-Fi interfaces", wlan_if.empty() ? "None loaded" : wlan_if,
           wlan_if.empty() ? kMetricWarning : kMetricGood);
  c.Metric(mid++, "IPv4 addresses", wlan_ip.empty() ? "Not connected" : wlan_ip,
           wlan_ip.empty() ? kNone : kMetricGood);
  if (!net_test.empty()) {
    const bool ok = net_test.find("OK") != std::string::npos;
    c.Metric(mid++, "Connectivity test", net_test, ok ? kMetricGood : kMetricWarning);
  }

  c.Section("USB Peripherals & Gadget");
  c.Metric(mid++, "USB Gadget active", gadget.empty() ? "None" : gadget, kMetricAccent);
  c.Metric(mid++, "USB Serial bridges", serial.empty() ? "None attached" : serial,
           serial.empty() ? kNone : kMetricGood);
  c.Metric(mid++, "USB devices", usb_devs.empty() ? "Host-only / none" : usb_devs, kNone);
  c.Metric(mid++, "USB-OTG mounts", otg.empty() ? "Not mounted" : otg,
           otg.empty() ? kNone : kMetricGood);

  c.Section("Vitals & Storage");
  c.Metric(mid++, "Battery & CPU temp",
           (batt_cap.empty() ? "?" : batt_cap + "%") + " (" +
               (batt_stat.empty() ? "?" : batt_stat) + ")  |  CPU " + temp_str,
           kNone);
  c.Progress(mid++, "/data usage", data_pm, data_str,
             data_pm > 8800 ? kMetricWarning : kMetricGood);

  c.Tile(kActNetTest, Icon::kNetwork, "Test Network & GitHub",
         "Ping gateway and verify DNS / AERA Plugin Store reachability", kPrimary);
  c.Tile(kActRefresh, Icon::kRefresh, "Refresh Hardware Probe",
         "Re-scan Wi-Fi, USB peripherals, battery, and storage");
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
      if (msg.request_id == kActNetTest) {
        client.Status("Testing network connectivity...");
        auto r = RunShell(
            "if ping -c 1 -W 3 1.1.1.1 >/dev/null 2>&1; then "
            "  if ping -c 1 -W 3 raw.githubusercontent.com >/dev/null 2>&1; then echo 'OK (IP + DNS + GitHub reachable)'; "
            "  else echo 'Partial (IP OK, DNS failed)'; fi; "
            "else echo 'Offline (connect Wi-Fi in AERA first)'; fi");
        RenderHome(client, Trim(r.output));
      } else {
        RenderHome(client);
      }
    }
  }
  return 0;
}
