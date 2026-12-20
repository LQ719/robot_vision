#include <arpa/inet.h>

#include <fstream>
#include <sys/stat.h>
#include <ctime>
#include "robotscope/protection.hpp"
#include <iostream>
#include <thread>

#include "robotscope/collectors.hpp"
#include "robotscope/wire.hpp"

using namespace scope;
namespace {
Json arguments(int argc, char** argv) {
  Json cfg = Json::object();
  for (int i = 1; i < argc; i += 2) {
    if (i + 1 >= argc) throw std::invalid_argument("option requires a value");
    const std::string opt = argv[i], value = argv[i + 1];
    auto number = [&]() {
      if (!numeric(value)) throw std::invalid_argument("integer required for " + opt);
      return std::stoi(value);
    };
    if (opt == "--config") {
      if (i != 1) throw std::invalid_argument("--config must come first");
      std::ifstream(value) >> cfg;
    } else if (opt == "--pid")
      cfg["pids"].push_back(number());
    else if (opt == "--critical-pid")
      cfg["critical_pids"].push_back(number());
    else if (opt == "--name")
      cfg["names"].push_back(value);
    else if (opt == "--device" || opt == "--host")
      cfg[opt.substr(2)] = value;
    else if (opt == "--ros-file")
      cfg["ros_file"] = value;
    else if (opt == "--status-file")
      cfg["status_file"] = value;
    else if (opt == "--diagnostic-seconds")
      cfg["diagnostic_seconds"] = number();
    else if (opt == "--port")
      cfg["port"] = number();
    else if (opt == "--interval-ms")
      cfg["interval_ms"] = number();
    else
      throw std::invalid_argument("unknown argument " + opt);
  }
  return cfg;
}
Json ros_snapshot(const std::string& file) {
  if (file.empty()) return {{"available", false}, {"reason", "adapter disabled"}};
  auto input = read_text(file, 192 * 1024);
  if (!input)
    return {{"available", false}, {"reason", "snapshot missing, unreadable or oversized"}};
  auto data = Json::parse(*input);
  auto age = mono_ms() - data.at("mono_ms").get<int64_t>();
  if (age < 0 || age > 4000) return {{"available", false}, {"reason", "adapter snapshot stale"}};
  data["available"] = true;
  data["age_ms"] = std::max<int64_t>(0, age);
  return data;
}
void collect(const Config& cfg, BoundedQueue<Frame>& output, LinkStats& link) {
  SystemCollector system;
  Json hardware_cache, thermal_cache, network_cache;
  Protection protection;
  Pressure pressure;
  std::deque<Json> faults;
  std::string ros_id;
  int64_t ros_seq = 0;
  const auto start = mono_ms();
  std::clock_t cpu_at = 0;
  int64_t last = 0;
  int64_t collected_at = 0;
  ProcessCollector processes(cfg);
  NetworkCollector network;
  int64_t high_since = 0, oversized = 0;
  bool alerted = false;

  auto due = Clock::now();
  for (uint64_t seq = 1; !interrupted; ++seq) {
    const auto begin = Clock::now();
    auto now = mono_ms();
    // Compare two collection starts. A first sample has no observation
    // interval, and its collection cost must not be divided by startup time.
    const auto current_cpu = std::clock();
    std::optional<double> own;
    if (seq > 1 && now > last && cpu_at >= 0 && current_cpu >= cpu_at)
      own = 100000. * (current_cpu - cpu_at) / CLOCKS_PER_SEC / (now - last);
    last = now;
    cpu_at = current_cpu;
    if (cfg.diagnostic_seconds && now - start >= cfg.diagnostic_seconds * 1000LL) break;
    auto tick = [&](int period) { return period && (seq - 1) % period == 0; };
    Json sample = {{"mono_ms", now}, {"wall_ms", wall_ms()}, {"events", Json::array()}};
    auto& events = sample["events"];
    bool degraded = false;
    auto run = [&](const char* key, auto&& fn) {
      try {
        sample[key] = fn();
      } catch (const std::exception& e) {
        degraded = true;
        sample[key] = nullptr;
        events.push_back(event("collector_error", "WARN", std::string(key) + ": " + e.what()));
      }
    };
    run("system", [&] {
      return system.sample(cfg.disk_path, tick(cfg.cpu_every), tick(cfg.memory_every),
                           tick(cfg.disk_every));
    });
    run("processes", [&] { return processes.sample(now, events, protection.level); });
    run("network", [&] {
      bool sockets = !protection.level && tick(cfg.sockets_every);
      if (tick(cfg.network_every) || sockets || network_cache.is_null()) {
        network_cache = nullptr;
        network_cache = network.sample(now, events, sockets);
      }
      network_cache["age_ms"] = now - network_cache.at("sample_mono_ms").get<int64_t>();
      if (protection.level) network_cache["sockets"] = nullptr;
      return network_cache;
    });
    run("hardware", [&] {
      if (thermal_cache.is_null() || tick(cfg.thermal_every)) {
        thermal_cache = nullptr;
        thermal_cache = thermal_at("/sys/class");
      }
      if (hardware_cache.is_null() || tick(cfg.hardware_every)) {
        hardware_cache = nullptr;
        hardware_cache = hardware(false);
        collected_at = mono_ms();
      }
      auto fresh = hardware_cache;
      fresh.update(thermal_cache);
      const auto at = mono_ms();
      fresh["age_ms"] = at - collected_at;
      fresh["sample_mono_ms"] = collected_at;
      fresh["interval_ms"] =
          int64_t(cfg.interval_ms) * cfg.hardware_every * (1 << protection.level);
      auto age = [at](Json& node) {
        if (!node.contains("sample_mono_ms") || !node.at("sample_mono_ms").is_number_integer())
          return;
        auto elapsed = at - node.at("sample_mono_ms").get<int64_t>();
        node["age_ms"] = elapsed;
        if (node.contains("ttl_ms") && elapsed > node["ttl_ms"].get<int>()) {
          node["load_pct"] = nullptr;
          node["max_core_pct"] = nullptr;
          node["quality"] = "stale";
          node["reason"] = "分核快照已过期";
        }
      };
      age(fresh["npu"]);
      age(fresh["gpu"]);
      for (auto& node : fresh["accelerators"]) age(node);
      return fresh;
    });
    run("ros", [&] { return ros_snapshot(cfg.ros_file); });
    auto& sys = sample["system"];
    if (sys.is_object() && sys["cpu_pct"].is_number() &&
        sys["cpu_pct"].get<double>() >= cfg.cpu_warn) {
      if (!high_since) high_since = now;
      if (!alerted && now - high_since >= cfg.cpu_seconds * 1000LL) {
        events.push_back(event("cpu_high", "WARN", "system utilization above configured duration"));
        alerted = true;
      }
    } else {
      high_since = 0;
      alerted = false;
    }
    auto [depth, dropped] = output.stats();
    if (cfg.adaptive) {
      pressure.reason.clear();
      pressure.clear = true;
      pressure.inspect(sample, cfg, depth, own, link.control_pressure.exchange(false));
      if (protection.update(cfg, now, !pressure.reason.empty(), pressure.clear)) {
        events.push_back(event(pressure.reason.empty() ? "monitor_restored" : "monitor_throttled",
                               pressure.reason.empty() ? "INFO" : "WARN",
                               std::string(protection.name()) + " " + pressure.reason));
        link.level = protection.level;
      }
    }
    const int interval = std::min(60000, cfg.interval_ms * (1 << protection.level));
    bool urgent = false;
    auto capture = [&](const Json& e) {
      if (!e.is_object() || !e.contains("level") || e["level"] == "INFO" || e["level"] == "DEBUG")
        return;
      urgent = true;
      if (faults.size() >= size_t(cfg.alerts)) faults.pop_front();
      faults.push_back(
          {{"wall_ms", sample["wall_ms"]},
           {"mono_ms", now},
           {"event", e.dump(-1, ' ', false, Json::error_handler_t::replace).substr(0, 2048)}});
    };
    for (auto& e : events) capture(e);
    auto& ros = sample["ros"];
    if (ros.contains("events") && ros.contains("adapter_id") && ros["adapter_id"].is_string()) {
      if (ros["adapter_id"] != ros_id) {
        ros_id = ros["adapter_id"].get<std::string>();
        ros_seq = 0;
      }
      for (auto& e : ros["events"]) {
        if (e.contains("n") && e["n"].is_number_integer() && e["n"] > ros_seq) {
          ros_seq = e["n"].get<int64_t>();
          capture(e);
        }
      }
    }
    sample["agent"] = {
        {"state", cfg.standalone                ? "STANDALONE"
                  : degraded || !link.connected ? "DEGRADED"
                                                : "RUNNING"},
        {"level", protection.name()},
        {"pressure", pressure.reason},
        {"cpu_single_pct", own ? Json(*own) : Json(nullptr)},
        {"alert_dropped", output.priority_dropped()},
        {"expired", link.expired.load()},
        {"samples_sent", link.samples_sent.load()},
        {"trace_bound", link.trace_bound.load()},
        {"trace_frames", link.trace_frames.load()},
        {"trace_batches", link.trace_batches.load()},
        {"trace_discarded", link.trace_discarded.load()},
        {"trace_retries", link.trace_retries.load()},
        {"trace_errors", link.trace_errors.load()},
        {"priority", urgent},
        {"queue_depth", depth},
        {"interval_ms", interval},
        {"queue_dropped", dropped},
        {"oversize_dropped", oversized},
        {"jitter_ms", std::chrono::duration<double, std::milli>(begin - due).count()},
        {"collect_ms", std::chrono::duration<double, std::milli>(Clock::now() - begin).count()},
        {"rtt_ms", link.connected && link.rtt_ms >= 0 ? Json(link.rtt_ms.load()) : Json(nullptr)},
        {"heartbeats", link.heartbeats.load()},
        {"reconnects", link.reconnects.load()},
        {"recovery_ms", link.recovery_ms >= 0 ? Json(link.recovery_ms.load()) : Json(nullptr)},
        {"send_errors", link.send_errors.load()}};
    if (!cfg.status_file.empty()) {
      Json report = {{"mono_ms", now},
                     {"device", cfg.device},
                     {"agent", sample["agent"]},
                     {"seq", seq},
                     {"faults", faults}};
      if (cfg.standalone) report["latest"] = sample;
      auto tmp = cfg.status_file + ".tmp";
      std::ofstream stream(tmp);
      stream << report.dump(-1, ' ', false, Json::error_handler_t::replace);
      stream.close();
      if (!stream || std::rename(tmp.c_str(), cfg.status_file.c_str()))
        throw std::runtime_error("cannot write local status to " + cfg.status_file);
    }
    if (!cfg.standalone) {
      auto body = sample.dump(-1, ' ', false, Json::error_handler_t::replace);
      if (body.size() > max_body) {
        for (auto& p : sample["processes"]) {
          p.erase("tasks");
          p["tasks_partial"] = true;
        }
        body = sample.dump(-1, ' ', false, Json::error_handler_t::replace);
      }
      if (body.size() <= max_body)
        output.push({Kind::Sample, seq, std::move(body), urgent, now}, urgent);
      else
        ++oversized;
    }
    due += Millis(interval);
    if (due < Clock::now()) due = Clock::now() + Millis(interval);
    auto wait = std::chrono::ceil<Millis>(due - Clock::now()).count();
    if (cfg.diagnostic_seconds)
      wait = std::min<int64_t>(wait, start + cfg.diagnostic_seconds * 1000LL - mono_ms());
    wait_stop(wait);
  }
}
}  // namespace
int main(int argc, char** argv) {
  if (argc == 2 && std::string(argv[1]) == "--help") {
    std::cout << "robotscope-agent [--config FILE] [--device ID] [--host IPv4] "
                 "[--port PORT] "
                 "[--status-file FILE] [--diagnostic-seconds N] [--critical-pid PID] [--pid PID] "
                 "[--name COMM] [--ros-file FILE] [--interval-ms MS]\n";
    return 0;
  }
  try {
    auto settings = arguments(argc, argv);
    auto cfg = configure(settings);
    in_addr addr{};
    if (!inet_pton(AF_INET, cfg.host.c_str(), &addr))
      throw std::invalid_argument("host must be numeric IPv4");
    umask(0077);
    install_signals();
    auto meta = metadata(cfg);
    meta["parameters"] = settings;
    auto uuid = read_text("/proc/sys/kernel/random/uuid");
    if (!uuid) throw std::runtime_error("cannot allocate agent instance UUID");
    Json identity = {{"device", cfg.device}, {"instance", *uuid}, {"metadata", meta}};
    BoundedQueue<Frame> outbox(cfg.queue, cfg.alerts);
    LinkStats link;
    std::atomic<bool> running{true};
    std::thread sender;
    if (!cfg.standalone)
      sender = std::thread(transmit, std::cref(cfg), std::cref(identity), std::ref(outbox),
                           std::cref(running), std::ref(link));
    std::thread trace;
    std::exception_ptr error;
    try {
      if (auto name = std::getenv("ROBOTSCOPE_TRACE"); !cfg.standalone && name && *name)
        trace = std::thread(forward_trace, name, std::cref(cfg), identity, std::cref(running),
                            std::ref(link));
      collect(cfg, outbox, link);
    } catch (...) {
      error = std::current_exception();
    }
    running = false;
    outbox.close();
    if (sender.joinable()) sender.join();
    if (trace.joinable()) trace.join();
    if (error) std::rethrow_exception(error);
    return 0;
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
