// SPDX-License-Identifier: Apache-2.0
// Minimal single-header C++ SDK for AERA Recovery Host API 2 plugins.
// Wire format matches bootable/recovery/aeraui/features/plugin_api/protocol.hpp.
#pragma once

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <string>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

namespace kaeru_aera {

constexpr uint32_t kMagic = 0x41325049U;  // A2PI
constexpr uint32_t kProtocolVersion = 2;
constexpr uint32_t kFeatureRequestMagic = 0xA2E20000U;

enum Features : uint32_t {
  kFeatureMetrics = 1U << 0,
  kFeatureBackNavigation = 1U << 1,
  kFeatureBackground = 1U << 2,
  kFeatureActivities = 1U << 3,
  kFeatureRichPresentation = 1U << 4,
  kFeaturePackageReview = 1U << 5,
  kFeatureReadablePresentation = 1U << 6,
};

enum class Kind : uint32_t {
  kHello = 1,
  kBeginPage = 2,
  kAddButton = 3,
  kCommitPage = 4,
  kSetStatus = 5,
  kRequestOperation = 6,
  kClose = 7,
  kAddSection = 8,
  kAddMetric = 9,
  kUpdateMetric = 10,
  kSetBackAction = 11,
  kAddProgress = 15,
  kUpdateProgress = 16,
  kAddTile = 17,
  kSetPageLayout = 18,
  kHelloAck = 64,
  kAction = 65,
  kLifecycle = 66,
};

enum class Icon : uint32_t {
  kDefault = 0,
  kHome = 1,
  kBack = 2,
  kDownload = 3,
  kFolder = 4,
  kRefresh = 5,
  kInfo = 6,
  kNetwork = 7,
  kStorage = 8,
  kImage = 9,
  kSettings = 10,
  kStop = 11,
};

enum class Lifecycle : uint32_t { kResume = 1, kPause = 2, kStop = 3 };

enum Flags : uint32_t {
  kNone = 0,
  kPrimary = 1U << 0,
  kDestructive = 1U << 1,
  kDisabled = 1U << 2,
  kMetricGood = 1U << 8,
  kMetricWarning = 1U << 9,
  kMetricCritical = 1U << 10,
  kMetricAccent = 1U << 11,
};

struct Message {
  uint32_t magic = kMagic;
  uint32_t version = kProtocolVersion;
  Kind kind = Kind::kSetStatus;
  uint32_t request_id = 0;
  uint32_t value = 0;
  uint32_t flags = 0;
  char title[96]{};
  char text[1024]{};
};

static_assert(sizeof(Message) == 1144, "AERA Host API 2 packet size must be 1144 bytes");

inline void CopyBounded(char *dst, size_t cap, const std::string &src) {
  if (!cap) return;
  size_t n = std::min(src.size(), cap - 1);
  if (n) std::memcpy(dst, src.data(), n);
  dst[n] = '\0';
}

class Client {
 public:
  explicit Client(int fd = 4) : fd_(fd) {
    if (const char *env = std::getenv("AERA_PLUGIN_FD")) {
      int parsed = std::atoi(env);
      if (parsed >= 0) fd_ = parsed;
    }
    if (fd_ >= 0) {
      int flags = fcntl(fd_, F_GETFD);
      if (flags >= 0) fcntl(fd_, F_SETFD, flags | FD_CLOEXEC);
    }
  }

  bool Send(const Message &m) {
    while (true) {
      ssize_t n = send(fd_, &m, sizeof(m), MSG_NOSIGNAL);
      if (n == static_cast<ssize_t>(sizeof(m))) return true;
      if (n < 0 && errno == EINTR) continue;
      return false;
    }
  }

  bool Recv(Message &m) {
    while (true) {
      ssize_t n = recv(fd_, &m, sizeof(m), 0);
      if (n == static_cast<ssize_t>(sizeof(m)) && m.magic == kMagic) return true;
      if (n < 0 && errno == EINTR) continue;
      return false;
    }
  }

  bool Hello(uint32_t optional_features = kFeatureRichPresentation | kFeatureReadablePresentation) {
    Message m;
    m.kind = Kind::kHello;
    m.request_id = kFeatureRequestMagic | optional_features;
    m.value = kProtocolVersion;
    m.flags = kProtocolVersion;
    if (!Send(m)) return false;
    Message ack;
    if (!Recv(ack) || ack.kind != Kind::kHelloAck) return false;
    features_ = ack.flags;
    return true;
  }

  uint32_t FeaturesMask() const { return features_; }

  bool BeginPage(const std::string &title, const std::string &subtitle = "") {
    Message m;
    m.kind = Kind::kBeginPage;
    CopyBounded(m.title, sizeof(m.title), title);
    CopyBounded(m.text, sizeof(m.text), subtitle);
    return Send(m);
  }

  bool Section(const std::string &title, const std::string &desc = "") {
    Message m;
    m.kind = Kind::kAddSection;
    CopyBounded(m.title, sizeof(m.title), title);
    CopyBounded(m.text, sizeof(m.text), desc);
    return Send(m);
  }

  bool Metric(uint32_t id, const std::string &title, const std::string &value,
              uint32_t flags = kNone) {
    Message m;
    m.kind = Kind::kAddMetric;
    m.request_id = id;
    m.flags = flags;
    CopyBounded(m.title, sizeof(m.title), title);
    CopyBounded(m.text, sizeof(m.text), value);
    return Send(m);
  }

  bool Progress(uint32_t id, const std::string &title, uint32_t permille_10k,
                const std::string &label, uint32_t flags = kMetricAccent) {
    if (!(features_ & kFeatureRichPresentation)) {
      return Metric(id, title, label, flags);
    }
    Message m;
    m.kind = Kind::kAddProgress;
    m.request_id = id;
    m.value = std::min<uint32_t>(permille_10k, 10000);
    m.flags = flags;
    CopyBounded(m.title, sizeof(m.title), title);
    CopyBounded(m.text, sizeof(m.text), label);
    return Send(m);
  }

  bool Tile(uint32_t action_id, Icon icon, const std::string &title,
            const std::string &detail = "", uint32_t flags = kNone) {
    Message m;
    m.kind = (features_ & kFeatureRichPresentation) ? Kind::kAddTile : Kind::kAddButton;
    m.request_id = action_id;
    m.value = static_cast<uint32_t>(icon);
    m.flags = flags;
    CopyBounded(m.title, sizeof(m.title), title);
    CopyBounded(m.text, sizeof(m.text), detail);
    return Send(m);
  }

  bool Button(uint32_t action_id, const std::string &title,
              const std::string &detail = "", uint32_t flags = kNone) {
    Message m;
    m.kind = Kind::kAddButton;
    m.request_id = action_id;
    m.flags = flags;
    CopyBounded(m.title, sizeof(m.title), title);
    CopyBounded(m.text, sizeof(m.text), detail);
    return Send(m);
  }

  bool BackAction(uint32_t action_id) {
    Message m;
    m.kind = Kind::kSetBackAction;
    m.request_id = action_id;
    return Send(m);
  }

  bool Commit() {
    Message m;
    m.kind = Kind::kCommitPage;
    return Send(m);
  }

  bool Status(const std::string &text) {
    Message m;
    m.kind = Kind::kSetStatus;
    CopyBounded(m.text, sizeof(m.text), text);
    return Send(m);
  }

 private:
  int fd_ = 4;
  uint32_t features_ = 0;
};

// --- Small filesystem / process helpers ---

inline std::string Trim(std::string s) {
  while (!s.empty() && (s.back() == '\n' || s.back() == '\r' || s.back() == ' ' || s.back() == '\t'))
    s.pop_back();
  size_t i = 0;
  while (i < s.size() && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r')) ++i;
  return s.substr(i);
}

inline std::string ReadFile(const std::string &path, size_t max_bytes = 8192) {
  int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0) return "";
  std::string out;
  char buf[1024];
  while (out.size() < max_bytes) {
    ssize_t n = read(fd, buf, std::min(sizeof(buf), max_bytes - out.size()));
    if (n <= 0) break;
    out.append(buf, static_cast<size_t>(n));
  }
  close(fd);
  return out;
}

inline bool PathExists(const std::string &path) {
  struct stat st{};
  return lstat(path.c_str(), &st) == 0;
}

inline bool IsDir(const std::string &path) {
  struct stat st{};
  return stat(path.c_str(), &st) == 0 && S_ISDIR(st.st_mode);
}

inline std::string FmtBytes(uint64_t b) {
  char buf[64];
  constexpr double kKiB = 1024.0;
  constexpr double kMiB = kKiB * 1024.0;
  constexpr double kGiB = kMiB * 1024.0;
  if (b >= static_cast<uint64_t>(kGiB)) {
    std::snprintf(buf, sizeof(buf), "%.2f GiB", b / kGiB);
  } else if (b >= static_cast<uint64_t>(kMiB)) {
    std::snprintf(buf, sizeof(buf), "%.1f MiB", b / kMiB);
  } else if (b >= static_cast<uint64_t>(kKiB)) {
    std::snprintf(buf, sizeof(buf), "%.1f KiB", b / kKiB);
  } else {
    std::snprintf(buf, sizeof(buf), "%llu B", static_cast<unsigned long long>(b));
  }
  return buf;
}

struct CmdResult {
  int code = -1;
  std::string output;
};

inline CmdResult RunShell(const std::string &cmd) {
  CmdResult res;
  int pipefd[2];
  if (pipe(pipefd) != 0) return res;
  fcntl(pipefd[0], F_SETFD, FD_CLOEXEC);
  fcntl(pipefd[1], F_SETFD, FD_CLOEXEC);
  pid_t pid = fork();
  if (pid == 0) {
    close(pipefd[0]);
    dup2(pipefd[1], STDOUT_FILENO);
    dup2(pipefd[1], STDERR_FILENO);
    close(pipefd[1]);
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
    return res;
  }
  char buf[1024];
  while (true) {
    ssize_t n = read(pipefd[0], buf, sizeof(buf));
    if (n > 0) {
      if (res.output.size() < 16384)
        res.output.append(buf, static_cast<size_t>(n));
    } else if (n < 0 && errno == EINTR) {
      continue;
    } else {
      break;
    }
  }
  close(pipefd[0]);
  int status = 0;
  while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
  res.code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
  return res;
}

inline std::string GetProp(const std::string &key) {
  auto r = RunShell("getprop " + key + " 2>/dev/null");
  return Trim(r.output);
}

inline std::vector<std::string> ListDir(const std::string &path) {
  std::vector<std::string> out;
  DIR *d = opendir(path.c_str());
  if (!d) return out;
  while (dirent *e = readdir(d)) {
    if (e->d_name[0] == '.' && (e->d_name[1] == '\0' || (e->d_name[1] == '.' && e->d_name[2] == '\0')))
      continue;
    out.emplace_back(e->d_name);
  }
  closedir(d);
  std::sort(out.begin(), out.end());
  return out;
}

}  // namespace kaeru_aera
