#include "robotscope/common.hpp"

#include <unistd.h>

#include <algorithm>
#include <array>
#include <fstream>
#include <set>

namespace scope {
static_assert(std::atomic<bool>::is_always_lock_free, "signal handler needs a lock-free flag");
std::atomic<bool> interrupted{false};
static void signal_stop(int) { interrupted.store(true, std::memory_order_relaxed); }
void install_signals() {
  struct sigaction action{};
  action.sa_handler = signal_stop;
  sigemptyset(&action.sa_mask);
  sigaction(SIGINT, &action, nullptr);
  sigaction(SIGTERM, &action, nullptr);
  std::signal(SIGPIPE, SIG_IGN);
}
int64_t mono_ms() {
  return std::chrono::duration_cast<Millis>(Clock::now().time_since_epoch()).count();
}
int64_t wall_ms() {
  return std::chrono::duration_cast<Millis>(std::chrono::system_clock::now().time_since_epoch())
      .count();
}
std::optional<std::string> read_text(const fs::path& p, size_t limit) {
  std::ifstream stream(p, std::ios::binary);
  if (!stream) return {};
  std::string value;
  std::array<char, 4096> chunk;
  while (stream) {
    stream.read(chunk.data(), chunk.size());
    value.append(chunk.data(), static_cast<size_t>(stream.gcount()));
    if (value.size() > limit) return {};
  }
  if (!stream.eof()) return {};
  while (!value.empty() && (value.back() == '\n' || value.back() == '\0')) value.pop_back();
  return value;
}
Json number_file(const fs::path& p) {
  auto raw = read_text(p, 256);
  if (raw) {
    try {
      return std::stoll(*raw);
    } catch (const std::exception&) {
    }
  }
  return nullptr;
}
std::vector<fs::path> entries(const fs::path& path, std::error_code& ec) {
  std::vector<fs::path> out;
  for (fs::directory_iterator it(path, ec), end; !ec && it != end; it.increment(ec))
    out.push_back(it->path());
  return out;
}
bool numeric(const std::string& s) {
  return !s.empty() && s.find_first_not_of("0123456789") == std::string::npos;
}
Json event(std::string type, std::string level, std::string detail, int pid) {
  return {{"type", type},
          {"level", level},
          {"detail", detail},
          {"pid", pid ? Json(pid) : Json(nullptr)}};
}
Json counter_rate(uint64_t cur, uint64_t prev, double sec) {
  if (sec <= 0 || cur < prev) return nullptr;
  return (cur - prev) / sec;
}
Json cpu_percent(uint64_t total, uint64_t idle, uint64_t old_total, uint64_t old_idle) {
  if (total <= old_total || idle < old_idle || idle - old_idle > total - old_total) return nullptr;
  return 100.0 * (1.0 - double(idle - old_idle) / (total - old_total));
}
Config configure(const Json& j) {
  if (!j.is_object()) throw std::invalid_argument("configuration must be an object");
  Config c;
  char host[256]{};
  gethostname(host, sizeof(host) - 1);
  c.device = j.value("device", std::string(host));
  c.host = j.value("host", c.host);
  c.disk_path = j.value("disk_path", c.disk_path);
  c.ros_file = j.value("ros_file", c.ros_file);
  c.names = j.value("names", c.names);
  c.pids = j.value("pids", c.pids);
  c.critical_pids = j.value("critical_pids", c.critical_pids);
  c.critical_names = j.value("critical_names", c.critical_names);
  c.command_lines = j.value("command_lines", false);
  c.self = j.value("self", c.self);
  c.adaptive = j.value("adaptive", c.adaptive);
  std::set<std::string> known{"device",        "host",           "disk_path",    "ros_file",
                              "names",         "pids",           "self",         "adaptive",
                              "critical_pids", "critical_names", "command_lines"};
  auto integer = [&](const char* name, int& field, int lo, int hi) {
    known.insert(name);
    if (!j.contains(name)) return;
    if (!j[name].is_number_integer()) throw std::invalid_argument(name);
    auto n = j[name].get<int64_t>();
    if (n < lo || n > hi) throw std::invalid_argument(name);
    field = static_cast<int>(n);
  };
  integer("port", c.port, 1, 65535);
  integer("interval_ms", c.interval_ms, 100, 60000);
  integer("hardware_every", c.hardware_every, 1, 600);
  integer("fd_every", c.fd_every, 1, 600);
  integer("discover_every", c.discover_every, 1, 600);
  integer("fd_warn", c.fd_warn, 1, 1000000);
  integer("thread_warn", c.thread_warn, 1, 100000);
  integer("rss_growth_mib", c.rss_growth_mib, 1, 1000000);
  integer("growth_seconds", c.growth_seconds, 1, 86400);
  integer("cpu_warn", c.cpu_warn, 1, 100);
  integer("cpu_seconds", c.cpu_seconds, 1, 86400);
  integer("queue", c.queue, 1, 128);
  for (const auto& item : j.items())
    if (!known.count(item.key())) throw std::invalid_argument("unknown option: " + item.key());
  for (int pid : c.critical_pids)
    if (std::find(c.pids.begin(), c.pids.end(), pid) == c.pids.end()) c.pids.push_back(pid);
  for (const auto& name : c.critical_names)
    if (std::find(c.names.begin(), c.names.end(), name) == c.names.end()) c.names.push_back(name);
  if (c.device.empty() || c.device.size() > 100 || c.names.size() + c.pids.size() > 64 ||
      std::any_of(c.pids.begin(), c.pids.end(), [](int p) { return p <= 0; }))
    throw std::invalid_argument("invalid device or process targets");
  return c;
}
}  // namespace scope
