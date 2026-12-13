#pragma once
#include <map>
#include <set>

#include "common.hpp"

namespace scope {
class SystemCollector {
 public:
  Json sample(const fs::path& disk_path = "/");

 private:
  std::map<std::string, std::pair<uint64_t, uint64_t>> cpu_;
};
struct TaskStat {
  int id{}, parent{}, priority{}, nice{}, threads{}, policy{}, rt_priority{};
  std::string name, state;
  uint64_t ticks{}, start{}, vbytes{}, minor{}, major{};
  int64_t rss_pages{};
};
std::optional<TaskStat> parse_stat(const std::string& line);
class ProcessCollector {
 public:
  explicit ProcessCollector(Config cfg, fs::path proc = "/proc");
  Json sample(int64_t now, Json& events);

 private:
  struct Tick {
    uint64_t start{}, ticks{};
    int64_t time{};
  };
  struct Instance {
    Tick main;
    std::map<int, Tick> threads;
    Json fds;
    int64_t fd_at{}, growth_at{}, rss_base{};
    bool fd_alert{}, thread_alert{}, exit_seen{}, critical{};
    Json command_line = nullptr;
  };
  Config cfg_;
  fs::path proc_;
  std::map<int, Instance> tracked_;
  std::set<int> named_;
  unsigned cycle_ = 0;
  long hz_, page_size_;
  std::optional<int64_t> boot_epoch_s_;
};
class NetworkCollector {
 public:
  Json sample(int64_t now, Json& events);

 private:
  struct Link {
    uint64_t rx{}, tx{}, errors{}, drops{};
    std::string state;
  };
  std::map<std::string, Link> previous_;
  int64_t previous_ms_ = 0;
};
Json hardware();
Json hardware_at(const fs::path& sys_class, const fs::path& debug, const fs::path& snapshot);
Json metadata(const Config& cfg);
}  // namespace scope
