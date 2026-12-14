#include <sys/statvfs.h>
#include <sys/utsname.h>
#include <unistd.h>

#include <array>
#include <fstream>
#include <numeric>
#include <sstream>

#include "robotscope/collectors.hpp"

namespace scope {
Json SystemCollector::sample(const fs::path& disk_path, bool cpu, bool memory, bool disk_metrics) {
  auto& result = cache_;
  std::string line, label;
  if (cpu) {
    result["cpu_mono_ms"] = mono_ms();
    Json cores = Json::array();
    result["cpu_pct"] = nullptr;
    for (const char* name : {"cpu", "memory", "io"}) {
      auto& pressure = result["pressure"][name];
      pressure = nullptr;
      std::ifstream psi(fs::path("/proc/pressure") / name);
      std::string row;
      while (std::getline(psi, row)) {
        std::istringstream fields(row);
        std::string type, key;
        double pct;
        if (fields >> type && (type == "some" || type == "full") &&
            std::getline(fields, key, '=') && key == " avg10" && fields >> pct && pct >= 0 &&
            pct <= 100)
          pressure[type + "_avg10_pct"] = pct;
      }
    }
    std::ifstream stat("/proc/stat");
    std::map<std::string, std::pair<uint64_t, uint64_t>> next;
    while (std::getline(stat, line)) {
      std::istringstream row(line);
      row >> label;
      if (label.rfind("cpu", 0) != 0) break;
      std::array<uint64_t, 8> ticks{};
      for (auto& field : ticks) row >> field;
      const auto total = std::accumulate(ticks.begin(), ticks.end(), uint64_t{});
      const auto idle = ticks[3] + ticks[4];
      const auto old = cpu_.find(label);
      Json percent = nullptr;
      if (old != cpu_.end())
        percent = cpu_percent(total, idle, old->second.first, old->second.second);
      next[label] = {total, idle};
      if (label == "cpu")
        result["cpu_pct"] = percent;
      else {
        const auto cpu_path = fs::path("/sys/devices/system/cpu") / label;
        cores.push_back(
            {{"name", label},
             {"pct", percent},
             {"online", true},
             {"governor", read_text(cpu_path / "cpufreq/scaling_governor", 128).value_or("")},
             {"khz", number_file(cpu_path / "cpufreq/scaling_cur_freq")},
             {"throttle_count", number_file(cpu_path / "thermal_throttle/core_throttle_count")}});
      }
    }
    cpu_.swap(next);
    result["cores"] = std::move(cores);
  }
  if (memory) {
    result["memory_mono_ms"] = mono_ms();
    std::ifstream mem("/proc/meminfo");
    std::map<std::string, uint64_t> values;
    while (std::getline(mem, line)) {
      std::istringstream row(line);
      uint64_t kb;
      if (row >> label >> kb) values[label] = kb * 1024;
    }
    for (auto [field, key] : {std::pair{"mem_total", "MemTotal:"},
                              {"mem_available", "MemAvailable:"},
                              {"buffers", "Buffers:"},
                              {"cached", "Cached:"},
                              {"swap_total", "SwapTotal:"},
                              {"swap_free", "SwapFree:"}})
      result[field] = values.count(key) ? Json(values.at(key)) : Json(nullptr);
    result["mem_pct"] = nullptr;
    if (values.count("MemAvailable:") && values["MemTotal:"])
      result["mem_pct"] = 100.0 * (1 - double(values["MemAvailable:"]) / values["MemTotal:"]);
  }
  if (disk_metrics) {
    result["disk_mono_ms"] = mono_ms();
    Json disks = Json::array();
    double a, b, c;
    if (std::ifstream("/proc/loadavg") >> a >> b >> c)
      result["load"] = {a, b, c};
    else
      result["load"] = nullptr;
    result["uptime_s"] = std::ifstream("/proc/uptime") >> a ? Json(a) : Json(nullptr);
    struct statvfs usage{};
    result["filesystem"] = {
        {"path", disk_path.string()}, {"total", nullptr}, {"available", nullptr}};
    if (statvfs(disk_path.c_str(), &usage) == 0) {
      result["filesystem"]["total"] = uint64_t(usage.f_blocks) * usage.f_frsize;
      result["filesystem"]["available"] = uint64_t(usage.f_bavail) * usage.f_frsize;
    }
    std::ifstream disk("/proc/diskstats");
    while (std::getline(disk, line)) {
      std::istringstream row(line);
      int major, minor;
      std::string name;
      uint64_t rd, merged, rs, ms, wr, ws;
      if (row >> major >> minor >> name >> rd >> merged >> rs >> ms >> wr >> merged >> ws)
        if (name.rfind("loop", 0) != 0 && name.rfind("ram", 0) != 0 && disks.size() < 128)
          disks.push_back({{"name", name},
                           {"reads", rd},
                           {"writes", wr},
                           {"read_bytes", rs * 512},
                           {"write_bytes", ws * 512}});
    }
    result["disks"] = std::move(disks);
  }
  return result;
}
Json metadata(const Config& cfg) {
  struct utsname u{};
  uname(&u);
  auto model = read_text("/proc/device-tree/model");
  if (!model) model = read_text("/sys/class/dmi/id/product_name");
  auto boot = read_text("/proc/sys/kernel/random/boot_id");
  std::ifstream release("/etc/os-release");
  if (!release) release.open("/usr/lib/os-release");
  Json distribution = nullptr;
  std::string line;
  while (std::getline(release, line)) {
    if (line.rfind("PRETTY_NAME=", 0) != 0) continue;
    auto value = line.substr(12);
    if (value.size() >= 2 && value.front() == value.back() &&
        (value.front() == '"' || value.front() == '\''))
      value = value.substr(1, value.size() - 2);
    if (!value.empty()) distribution = value;
    break;
  }
  return {{"kernel", u.release},
          {"os", distribution},
          {"arch", u.machine},
          {"model", model ? Json(*model) : Json(nullptr)},
          {"boot_id", boot.value_or("unavailable")},
          {"git", ROBOTSCOPE_GIT},
          {"interval_ms", cfg.interval_ms},
          {"self", cfg.self},
          {"names", cfg.names},
          {"critical_names", cfg.critical_names},
          {"critical_pids", cfg.critical_pids},
          {"command_lines", cfg.command_lines},
          {"version", "3.1"},
          {"wire_version", 1},
          {"pids", cfg.pids},
          {"fd_every", cfg.fd_every},
          {"queue_capacity", cfg.queue}};
}
}  // namespace scope
