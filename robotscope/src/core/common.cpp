#include "robotscope/common.hpp"

#include <unistd.h>
#include <poll.h>
#include <sys/eventfd.h>

#include <algorithm>
#include <array>
#include <fstream>
#include <set>

namespace scope {
static_assert(std::atomic<bool>::is_always_lock_free, "signal handler needs a lock-free flag");
std::atomic<bool> interrupted{false};
static int wake_fd = -1;
int stop_fd() { return wake_fd; }
static void signal_stop(int) {
  int saved = errno;
  interrupted.store(true, std::memory_order_relaxed);
  uint64_t one = 1;
  const auto written = write(wake_fd, &one, sizeof(one));
  (void)written;
  errno = saved;
}
void wait_stop(int64_t ms) {
  if (interrupted || ms <= 0) return;
  pollfd p{wake_fd, POLLIN, 0};
  poll(&p, 1, static_cast<int>(ms));
}
void install_signals() {
  wake_fd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
  if (wake_fd < 0) throw std::runtime_error("eventfd failed");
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
  c.standalone = j.value("standalone", false);
  c.compression = j.value("compression", true);
  c.status_file = j.value("status_file", c.status_file);
  std::set<std::string> known{"device",        "host",           "disk_path",     "ros_file",
                              "names",         "pids",           "self",          "adaptive",
                              "critical_pids", "critical_names", "command_lines", "standalone",
                              "status_file",   "compression"};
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
  c.thermal_every = c.hardware_every;
  integer("cpu_every", c.cpu_every, 1, 600);
  integer("memory_every", c.memory_every, 1, 600);
  integer("process_every", c.process_every, 1, 600);
  integer("network_every", c.network_every, 1, 600);
  integer("disk_every", c.disk_every, 1, 600);
  integer("threads_every", c.threads_every, 0, 600);
  integer("sockets_every", c.sockets_every, 0, 600);
  integer("thermal_every", c.thermal_every, 1, 600);
  integer("batch_ms", c.batch_ms, 1, 500);
  integer("batch_bytes", c.batch_bytes, 49172, 524288);
  integer("batch_frames", c.batch_frames, 1, 64);
  integer("retry_ms", c.retry_ms, 10, 500);
  integer("max_age_ms", c.max_age_ms, 100, 60000);
  integer("alerts", c.alerts, 1, 64);
  integer("compress_min", c.compress_min, 1024, 524288);
  integer("trigger", c.trigger, 1, 60);
  integer("recover", c.recover, 1, 120);
  integer("dwell_ms", c.dwell_ms, 100, 600000);
  integer("temp_warn", c.temp_warn, 30, 120);
  integer("psi_warn", c.psi_warn, 1, 100);
  integer("mem_warn", c.mem_warn, 1, 100);
  integer("core_warn", c.core_warn, 1, 100);
  integer("agent_warn", c.agent_warn, 1, 800);
  integer("fps_min", c.fps_min, 0, 1000);
  integer("plan_warn_ms", c.plan_warn_ms, 0, 60000);
  integer("control_warn_ms", c.control_warn_ms, 0, 60000);
  integer("diagnostic_seconds", c.diagnostic_seconds, 0, 3600);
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
