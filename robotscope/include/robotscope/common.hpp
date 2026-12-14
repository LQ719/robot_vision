#pragma once
#include <atomic>
#include <chrono>
#include <csignal>
#include <filesystem>
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <vector>

namespace scope {
using Json = nlohmann::json;
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
using Millis = std::chrono::milliseconds;
extern std::atomic<bool> interrupted;
void install_signals();
int stop_fd();
void wait_stop(int64_t ms);
int64_t mono_ms();
int64_t wall_ms();
std::optional<std::string> read_text(const fs::path& path, size_t limit = 65536);
Json number_file(const fs::path& path);
std::vector<fs::path> entries(const fs::path& dir, std::error_code& ec);
bool numeric(const std::string& s);
Json event(std::string type, std::string level, std::string detail, int pid = 0);
Json counter_rate(uint64_t current, uint64_t previous, double seconds);
Json cpu_percent(uint64_t total, uint64_t idle, uint64_t old_total, uint64_t old_idle);
struct Config {
  std::string host = "127.0.0.1", device, ros_file, disk_path = "/";
  int port = 9411, interval_ms = 1000, hardware_every = 1, fd_every = 5, discover_every = 10;
  int fd_warn = 512, thread_warn = 128, rss_growth_mib = 64, growth_seconds = 60;
  int cpu_warn = 95, cpu_seconds = 30, queue = 16;
  std::vector<int> pids, critical_pids;
  std::vector<std::string> names, critical_names;
  bool command_lines = false;
  bool self = true;
  bool adaptive = false, standalone = false, compression = true;
  std::string status_file;
  int cpu_every = 1, memory_every = 1, process_every = 1, network_every = 1;
  int thermal_every = 1, threads_every = 1, sockets_every = 1, disk_every = 1;
  int batch_ms = 100, batch_bytes = 65536, batch_frames = 16;
  int retry_ms = 100, max_age_ms = 5000, alerts = 8, compress_min = 1024;
  int trigger = 3, recover = 6, dwell_ms = 10000, temp_warn = 80;
  int psi_warn = 20, mem_warn = 90, core_warn = 98, agent_warn = 5;
  int fps_min = 0, plan_warn_ms = 0, control_warn_ms = 0;
  int diagnostic_seconds = 0;
};
Config configure(const Json& settings);
}  // namespace scope
