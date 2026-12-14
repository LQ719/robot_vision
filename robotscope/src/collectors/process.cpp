#include <unistd.h>
#include <cstdlib>

#include <algorithm>
#include <fstream>
#include <sstream>

#include "robotscope/collectors.hpp"

namespace scope {
std::optional<TaskStat> parse_stat(const std::string& row) {
  const auto left = row.find('('), right = row.rfind(')');
  if (left == std::string::npos || right == std::string::npos || left >= right) return {};
  TaskStat s;
  std::istringstream id(row.substr(0, left)), input(row.substr(right + 1));
  if (!(id >> s.id)) return {};
  s.name = row.substr(left + 1, right - left - 1);
  // Field 3 is state. Read up to RSS (24) before the optional scheduler fields.
  int64_t unused;
  if (!(input >> s.state >> s.parent >> unused >> unused >> unused >> unused >> unused >> s.minor >>
        unused >> s.major >> unused))
    return {};
  uint64_t user, system;
  if (!(input >> user >> system >> unused >> unused >> s.priority >> s.nice >> s.threads >>
        unused >> s.start >> s.vbytes >> s.rss_pages))
    return {};
  s.ticks = user + system;
  for (int field = 25; field <= 39; ++field) {
    std::string ignored;
    input >> ignored;
  }
  if (!(input >> s.rt_priority >> s.policy)) s.policy = s.rt_priority = -1;
  return s;
}
static std::optional<TaskStat> stat_at(const fs::path& dir) {
  auto text = read_text(dir / "stat", 8192);
  return text ? parse_stat(*text) : std::nullopt;
}
static Json counters(const fs::path& file, const std::vector<std::string>& keys) {
  Json out = Json::object();
  for (const auto& k : keys) out[k] = nullptr;
  std::ifstream input(file);
  std::string line;
  while (std::getline(input, line)) {
    auto cut = line.find(':');
    if (cut == std::string::npos) continue;
    if (line.compare(0, cut, "Cpus_allowed_list") != 0 &&
        std::none_of(keys.begin(), keys.end(),
                     [&](const auto& k) { return line.compare(0, cut, k) == 0; }))
      continue;
    auto key = line.substr(0, cut);
    if (key == "Cpus_allowed_list") {
      std::string list;
      if (std::istringstream(line.substr(cut + 1)) >> list) out["affinity"] = list;
      continue;
    }
    uint64_t n;
    if (out.contains(key) && std::istringstream(line.substr(cut + 1)) >> n) out[key] = n;
  }
  return out;
}
// schedstat is cumulative per task. A disabled scheduler clock is not zero latency.
static Json scheduling(const fs::path& dir, bool wait_enabled, bool deep) {
  uint64_t runtime, wait, slices;
  std::ifstream input(dir / "schedstat");
  Json s = Json::object();
  if (input >> runtime >> wait >> slices) {
    s["runtime_ns"] = runtime;
    if (wait_enabled) s["wait_ns"] = wait;
    s["slices"] = slices;
  }
  if (deep) {
    std::ifstream sched(dir / "sched");
    std::string line;
    while (std::getline(sched, line)) {
      if (line.rfind("se.nr_migrations", 0) == 0 && line.find(':') != std::string::npos) {
        uint64_t count;
        if (std::istringstream(line.substr(line.find(':') + 1)) >> count) s["migrations"] = count;
        break;
      }
    }
  }
  return s;
}

static Json descriptors(const fs::path& dir) {
  std::error_code ec;
  fs::directory_iterator it(dir / "fd", ec), end;
  if (ec) return {{"count", nullptr}, {"reason", ec.message()}};
  std::map<std::string, int> types;
  unsigned count = 0;
  for (; it != end && !ec; it.increment(ec)) {
    std::error_code err;
    const auto target = fs::read_symlink(it->path(), err).string();
    if (err == std::errc::no_such_file_or_directory) continue;
    ++count;
    if (count > 8192)
      return {{"count", nullptr}, {"at_least", 8192}, {"reason", "descriptor scan limit"}};
    std::string type = "file";
    if (err)
      type = "unknown";
    else if (target.rfind("socket:[", 0) == 0)
      type = "socket";
    else if (target.rfind("pipe:[", 0) == 0)
      type = "pipe";
    else if (target.rfind("/dev/", 0) == 0)
      type = "device";
    else if (target.rfind("anon_inode:", 0) == 0)
      type = "anon_inode";
    else if (target == dir.string() + "/fd" && dir.filename() == std::to_string(getpid())) {
      --count;
      continue;
    }
    ++types[type];
  }
  if (ec) return {{"count", nullptr}, {"reason", ec.message()}};
  return {{"count", count}, {"types", types}};
}
ProcessCollector::ProcessCollector(Config cfg, fs::path proc)
    : cfg_(std::move(cfg)),
      proc_(std::move(proc)),
      hz_(sysconf(_SC_CLK_TCK)),
      page_size_(sysconf(_SC_PAGESIZE)) {
  std::ifstream table(proc_ / "stat");
  std::string line;
  while (std::getline(table, line)) {
    int64_t epoch;
    if (line.rfind("btime ", 0) == 0 && std::istringstream(line.substr(6)) >> epoch) {
      boot_epoch_s_ = epoch;
      break;
    }
  }
}
Json ProcessCollector::sample(int64_t now, Json& events, int level) {
  std::error_code ec;
  if (!cfg_.names.empty() && cycle_ % cfg_.discover_every == 0) {
    std::set<int> found;
    for (const auto& p : entries(proc_, ec)) {
      if (!numeric(p.filename().string()) || found.size() >= 64) continue;
      auto comm = read_text(p / "comm", 256);
      if (!comm) continue;
      auto name_match = [&](const std::string& n) {
        return std::find(cfg_.names.begin(), cfg_.names.end(), n) != cfg_.names.end();
      };
      std::error_code err;
      if (name_match(*comm) || name_match(fs::read_symlink(p / "exe", err).filename().string()))
        found.insert(std::stoi(p.filename().string()));
    }
    if (!ec) named_.swap(found);
  }
  std::set<int> targets(cfg_.pids.begin(), cfg_.pids.end());
  targets.insert(named_.begin(), named_.end());
  if (cfg_.self) targets.insert(getpid());
  for (const auto& item : tracked_) targets.insert(item.first);
  const bool scan_threads = level == 0 && cfg_.threads_every && cycle_ % cfg_.threads_every == 0;
  const bool scan_metrics = cycle_ % cfg_.process_every == 0;
  const auto knob = (scan_threads || scan_metrics)
                        ? read_text(proc_ / "sys/kernel/sched_schedstats", 16)
                        : std::nullopt;
  const bool wait_enabled = knob && *knob == "1";
  static const int64_t deep_until = []() -> int64_t {
    const char* seconds = std::getenv("ROBOTSCOPE_SCHED_SECONDS");
    if (!seconds) return 0;
    char* end = nullptr;
    auto n = std::strtol(seconds, &end, 10);
    return *end || n < 1 || n > 3600 ? 0 : mono_ms() + n * 1000;
  }();
  const bool deep = !level && mono_ms() < deep_until;
  auto exit_event = [&](int pid, const Instance& prior) {
    Json e = event("process_disappeared", prior.critical ? "WARN" : "INFO",
                   "last start_ticks=" + std::to_string(prior.main.start), pid);
    e["critical"] = prior.critical;
    events.push_back(std::move(e));
  };
  Json processes = Json::array();
  for (int pid : targets) {
    const auto dir = proc_ / std::to_string(pid);
    auto stat = stat_at(dir);
    auto old = tracked_.find(pid);
    if (!stat) {
      const bool exists = fs::exists(dir, ec);
      if (!exists && !ec && old != tracked_.end()) {
        exit_event(pid, old->second);
        tracked_.erase(old);
        named_.erase(pid);
      }
      if (exists || ec)
        processes.push_back({{"pid", pid}, {"reason", "stat unreadable or changing"}});
      continue;
    }
    if (old != tracked_.end() && old->second.main.start != stat->start) {
      exit_event(pid, old->second);
      tracked_.erase(old);
    }
    if (named_.count(pid) && !tracked_.count(pid)) {
      std::error_code err;
      auto exe = fs::read_symlink(dir / "exe", err).filename().string();
      if (std::none_of(cfg_.names.begin(), cfg_.names.end(),
                       [&](const auto& n) { return n == stat->name || n == exe; }))
        named_.erase(pid);
    }
    bool selected = named_.count(pid) || (cfg_.self && pid == getpid()) ||
                    std::find(cfg_.pids.begin(), cfg_.pids.end(), pid) != cfg_.pids.end();
    if (!selected) {
      tracked_.erase(pid);
      continue;
    }
    bool fresh = !tracked_.count(pid);
    // Stage deltas until a second stat read confirms that all files belong to this instance.
    Instance initial;
    auto& state = fresh ? initial : tracked_.at(pid);
    if (fresh) {
      std::error_code err;
      const auto exe = fs::read_symlink(dir / "exe", err).filename().string();
      state.critical =
          std::find(cfg_.critical_pids.begin(), cfg_.critical_pids.end(), pid) !=
              cfg_.critical_pids.end() ||
          std::any_of(cfg_.critical_names.begin(), cfg_.critical_names.end(),
                      [&](const auto& name) { return name == stat->name || name == exe; });
      if (cfg_.command_lines) {
        auto cmd = read_text(dir / "cmdline", 2048);
        if (cmd) {
          std::replace(cmd->begin(), cmd->end(), '\0', ' ');
          state.command_line = *cmd;
        }
      }
    }
    Json changes = Json::array();
    auto update = [&](const TaskStat& st, Tick& prev) -> Json {
      Json cpu = nullptr;
      if (prev.time && prev.start == st.start && hz_ > 0) {
        auto rate = counter_rate(st.ticks, prev.ticks, (now - prev.time) / 1000.0);
        if (rate.is_number()) cpu = 100.0 * rate.get<double>() / hz_;
      }
      prev = {st.start, st.ticks, now};
      return cpu;
    };
    const int64_t rss = std::max<int64_t>(0, stat->rss_pages) * page_size_;
    if (fresh || scan_metrics) {
      Json item = {
          {"sample_mono_ms", now},
          {"pid", pid},
          {"ppid", stat->parent},
          {"cmdline", state.command_line},
          {"critical", state.critical},
          {"name", stat->name},
          {"state", stat->state},
          {"start_ticks", stat->start},
          {"start_since_boot_s", double(stat->start) / hz_},
          {"start_epoch_ms",
           boot_epoch_s_ ? Json(*boot_epoch_s_ * 1000 + stat->start * 1000 / hz_) : Json(nullptr)},
          {"cpu_pct", update(*stat, state.main)},
          {"rss", rss},
          {"vsize", stat->vbytes},
          {"threads", stat->threads},
          {"minor_faults", stat->minor},
          {"major_faults", stat->major},
          {"io", counters(dir / "io", {"read_bytes", "write_bytes"})}};
      static const std::vector<std::string> switches{"voluntary_ctxt_switches",
                                                     "nonvoluntary_ctxt_switches"};
      item["context"] = counters(dir / "status", switches);
      item["scheduler"] = scheduling(dir, wait_enabled, deep);
      item["sched_wait_enabled"] = wait_enabled;
      item["sched_deep"] = deep;
      item["priority"] = stat->priority;
      item["policy"] = stat->policy < 0 ? Json(nullptr) : Json(stat->policy);
      state.metrics = std::move(item);
    }
    auto item = state.metrics;
    item["state"] = stat->state;
    item["age_ms"] = now - state.main.time;
    if (fresh || cycle_ % cfg_.fd_every == 0) {
      state.fds = descriptors(dir);
      state.fd_at = now;
    }
    item["fd"] = state.fds;
    item["fd"]["age_ms"] = now - state.fd_at;
    if (fresh) changes.push_back(event("process_seen", "INFO", stat->name, pid));
    if (!state.exit_seen && (stat->state == "Z" || stat->state == "X")) {
      auto e = event("process_exited", state.critical ? "WARN" : "INFO",
                     "kernel state " + stat->state, pid);
      e["critical"] = state.critical;
      changes.push_back(std::move(e));
      state.exit_seen = true;
    }
    auto warn = [&](bool above, bool& flagged, const char* code) {
      if (above && !flagged) changes.push_back(event(code, "WARN", stat->name, pid));
      flagged = above;
    };
    auto count = state.fds.at("count");
    if (!count.is_null() || state.fds.contains("at_least"))
      warn((count.is_null() ? 8192 : count.get<int>()) >= cfg_.fd_warn, state.fd_alert, "fd_high");
    warn(stat->threads >= cfg_.thread_warn, state.thread_alert, "thread_high");
    if (!fresh && now - state.growth_at >= cfg_.growth_seconds * 1000LL) {
      auto delta = rss - state.rss_base;
      item["rss_window_delta"] = delta;
      if (delta >= cfg_.rss_growth_mib * 1048576LL)
        changes.push_back(event("rss_growth", "WARN",
                                "RSS grew " + std::to_string(delta) + " bytes in window", pid));
      state.growth_at = now;
      state.rss_base = rss;
    } else if (fresh) {
      state.growth_at = now;
      state.rss_base = rss;
    }
    if (scan_threads) {
      static const std::vector<std::string> switches{"voluntary_ctxt_switches",
                                                     "nonvoluntary_ctxt_switches"};
      Json tasks = Json::array();
      std::map<int, Tick> next;
      fs::directory_iterator it(dir / "task", ec), end;
      for (; !ec && it != end && tasks.size() < 256; it.increment(ec)) {
        auto t = stat_at(it->path());
        if (!t) continue;
        Tick prev;
        auto before = state.threads.find(t->id);
        if (before != state.threads.end()) prev = before->second;
        if (state.tasks_at && (before == state.threads.end() || prev.start != t->start))
          changes.push_back(event("thread_created", "INFO", std::to_string(t->id), pid));
        tasks.push_back({{"tid", t->id},
                         {"name", t->name},
                         {"state", t->state},
                         {"start_ticks", t->start},
                         {"priority", t->priority},
                         {"policy", t->policy < 0 ? Json(nullptr) : Json(t->policy)},
                         {"rt_priority", t->rt_priority},
                         {"cpu_pct", update(*t, prev)},
                         {"minor_faults", t->minor},
                         {"major_faults", t->major},
                         {"scheduler", t->id == pid && state.main.time == now
                                           ? item["scheduler"]
                                           : scheduling(it->path(), wait_enabled, deep)},
                         {"context", t->id == pid && state.main.time == now
                                         ? item["context"]
                                         : counters(it->path() / "status", switches)}});
        next[t->id] = prev;
      }
      item["tasks_partial"] = bool(ec) || it != end;
      if (!item["tasks_partial"].get<bool>()) {
        for (auto& [tid, previous] : state.threads) {
          if (!next.count(tid) || next.at(tid).start != previous.start)
            changes.push_back(event("thread_exited", "INFO", std::to_string(tid), pid));
        }
      }
      state.threads.swap(next);
      state.tasks = std::move(tasks);
      state.tasks_at = now;
      state.partial = item["tasks_partial"].get<bool>();
    }
    const bool included =
        !level && state.tasks_at && cfg_.threads_every &&
        now - state.tasks_at <= int64_t(cfg_.interval_ms) * cfg_.threads_every * 2;
    if (included) {
      item["tasks"] = state.tasks;
      item["tasks_age_ms"] = now - state.tasks_at;
    }
    item["tasks_partial"] = !included || state.partial;
    item["tasks_enabled"] = !level && cfg_.threads_every > 0;
    if (fresh || scan_metrics || scan_threads || cycle_ % cfg_.fd_every == 0) {
      auto confirm = stat_at(dir);
      if (!confirm || confirm->start != stat->start) {
        if (!fresh && (confirm || (!fs::exists(dir, ec) && !ec))) {
          exit_event(pid, state);
          tracked_.erase(pid);
        }
        continue;
      }
    }
    if (fresh) tracked_.emplace(pid, std::move(initial));
    for (auto& e : changes)
      if (events.size() < 256) events.push_back(std::move(e));
    processes.push_back(std::move(item));
  }
  ++cycle_;
  return processes;
}
}  // namespace scope
