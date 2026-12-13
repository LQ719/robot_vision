#include <arpa/inet.h>

#include <fstream>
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
    if (opt == "--config") {
      if (i != 1) throw std::invalid_argument("--config must come first");
      std::ifstream(value) >> cfg;
    } else if (opt == "--pid")
      cfg["pids"].push_back(std::stoi(value));
    else if (opt == "--critical-pid")
      cfg["critical_pids"].push_back(std::stoi(value));
    else if (opt == "--name")
      cfg["names"].push_back(value);
    else if (opt == "--device" || opt == "--host")
      cfg[opt.substr(2)] = value;
    else if (opt == "--ros-file")
      cfg["ros_file"] = value;
    else if (opt == "--port")
      cfg["port"] = std::stoi(value);
    else if (opt == "--interval-ms")
      cfg["interval_ms"] = std::stoi(value);
    else
      throw std::invalid_argument("unknown argument " + opt);
  }
  return cfg;
}
Json ros_snapshot(const std::string& file, int64_t now) {
  if (file.empty())
    return {{"available", false}, {"reason", "adapter disabled"}};
  auto input = read_text(file, 192 * 1024);
  if (!input)
    return {{"available", false},
            {"reason", "snapshot missing, unreadable or oversized"}};
  auto data = Json::parse(*input);
  auto age = now - data.at("mono_ms").get<int64_t>();
  if (age < 0 || age > 4000)
    return {{"available", false}, {"reason", "adapter snapshot stale"}};
  data["available"] = true;
  data["age_ms"] = age;
  return data;
}
void collect(const Config& cfg, BoundedQueue<Frame>& output,
             const LinkStats& link) {
  SystemCollector system;
  Json hardware_cache;
  int64_t collected_at = 0;
  ProcessCollector processes(cfg);
  NetworkCollector network;
  int64_t high_since = 0, oversized = 0;
  bool alerted = false;
  bool slow = false;
  int64_t low_since = 0;
  auto due = Clock::now();
  for (uint64_t seq = 1; !interrupted; ++seq) {
    const auto begin = Clock::now();
    auto now = mono_ms();
    Json sample = {
        {"mono_ms", now}, {"wall_ms", wall_ms()}, {"events", Json::array()}};
    auto& events = sample["events"];
    bool degraded = false;
    auto run = [&](const char* key, auto&& fn) {
      try {
        sample[key] = fn();
      } catch (const std::exception& e) {
        degraded = true;
        sample[key] = nullptr;
        events.push_back(event("collector_error", "WARN",
                               std::string(key) + ": " + e.what()));
      }
    };
    run("system", [&] { return system.sample(cfg.disk_path); });
    run("processes", [&] { return processes.sample(now, events); });
    run("network", [&] { return network.sample(now, events); });
    run("hardware", [&] {
      if (hardware_cache.is_null() || (seq - 1) % cfg.hardware_every == 0) {
        hardware_cache = hardware();
        collected_at = mono_ms();
      }
      auto fresh = hardware_cache;
      const auto at = mono_ms();
      fresh["age_ms"] = at - collected_at;
      fresh["sample_mono_ms"] = collected_at;
      fresh["interval_ms"] = int64_t(cfg.interval_ms) * cfg.hardware_every * (slow ? 2 : 1);
      auto age = [at](Json& node) {
        if (!node.contains("sample_mono_ms") || !node.at("sample_mono_ms").is_number_integer()) return;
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
    run("ros", [&] { return ros_snapshot(cfg.ros_file, now); });
    auto& sys = sample["system"];
    if (sys.is_object() && sys["cpu_pct"].is_number() &&
        sys["cpu_pct"].get<double>() >= cfg.cpu_warn) {
      if (!high_since) high_since = now;
      if (!alerted && now - high_since >= cfg.cpu_seconds * 1000LL) {
        events.push_back(event("cpu_high", "WARN",
                               "system utilization above configured duration"));
        alerted = true;
      }
    } else {
      high_since = 0;
      alerted = false;
    }
    auto [depth, dropped] = output.stats();
    if (cfg.adaptive && sys.is_object() && sys["cpu_pct"].is_number()) {
      bool cool =
          sys["cpu_pct"].get<double>() < std::max(1, cfg.cpu_warn - 10) &&
          depth < static_cast<size_t>(cfg.queue / 2 + 1);
      low_since = cool ? (low_since ? low_since : now) : 0;
      if (!slow &&
          (alerted || depth * 4 >= static_cast<size_t>(cfg.queue) * 3)) {
        slow = true;
        events.push_back(event("monitor_throttled", "WARN",
                               "CPU or telemetry queue pressure"));
      } else if (slow && low_since && now - low_since >= 5000) {
        slow = false;
        events.push_back(
            event("monitor_restored", "INFO", "CPU and queue recovered"));
      }
    }
    const int interval =
        slow ? std::min(60000, cfg.interval_ms * 2) : cfg.interval_ms;
    sample["agent"] = {
        {"state", degraded || !link.connected ? "DEGRADED" : "RUNNING"},
        {"queue_depth", depth},
        {"interval_ms", interval},
        {"queue_dropped", dropped},
        {"oversize_dropped", oversized},
        {"jitter_ms",
         std::chrono::duration<double, std::milli>(begin - due).count()},
        {"collect_ms",
         std::chrono::duration<double, std::milli>(Clock::now() - begin)
             .count()},
        {"rtt_ms", link.connected && link.rtt_ms >= 0 ? Json(link.rtt_ms.load())
                                                      : Json(nullptr)},
        {"heartbeats", link.heartbeats.load()},
        {"reconnects", link.reconnects.load()},
        {"recovery_ms",
         link.recovery_ms >= 0 ? Json(link.recovery_ms.load()) : Json(nullptr)},
        {"send_errors", link.send_errors.load()}};
    auto body = sample.dump(-1, ' ', false, Json::error_handler_t::replace);
    if (body.size() > max_body) {
      for (auto& p : sample["processes"]) {
        p.erase("tasks");
        p["tasks_partial"] = true;
      }
      body = sample.dump(-1, ' ', false, Json::error_handler_t::replace);
    }
    if (body.size() <= max_body)
      output.push({Kind::Sample, seq, std::move(body)});
    else
      ++oversized;
    due += Millis(interval);
    if (due < Clock::now()) due = Clock::now() + Millis(interval);
    while (!interrupted && Clock::now() < due)
      std::this_thread::sleep_until(std::min(due, Clock::now() + Millis(50)));
  }
}
}  // namespace
int main(int argc, char** argv) {
  if (argc == 2 && std::string(argv[1]) == "--help") {
    std::cout
        << "robotscope-agent [--config FILE] [--device ID] [--host IPv4] "
           "[--port PORT] "
           "[--pid PID] [--name COMM] [--ros-file FILE] [--interval-ms MS]\n";
    return 0;
  }
  try {
    auto settings = arguments(argc, argv);
    auto cfg = configure(settings);
    in_addr addr{};
    if (!inet_pton(AF_INET, cfg.host.c_str(), &addr))
      throw std::invalid_argument("host must be numeric IPv4");
    install_signals();
    auto meta = metadata(cfg);
    meta["parameters"] = settings;
    auto uuid = read_text("/proc/sys/kernel/random/uuid");
    if (!uuid) throw std::runtime_error("cannot allocate agent instance UUID");
    Json identity = {
        {"device", cfg.device}, {"instance", *uuid}, {"metadata", meta}};
    BoundedQueue<Frame> outbox(cfg.queue);
    LinkStats link;
    std::atomic<bool> running{true};
    std::thread sender(transmit, std::cref(cfg), std::cref(identity),
                       std::ref(outbox), std::cref(running), std::ref(link));
    std::thread trace;
    std::exception_ptr error;
    try {
      if (auto name = std::getenv("ROBOTSCOPE_TRACE"); name && *name)
        trace = std::thread(forward_trace, name, std::cref(cfg), identity,
                            std::cref(running));
      collect(cfg, outbox, link);
    } catch (...) {
      error = std::current_exception();
    }
    running = false;
    outbox.close();
    sender.join();
    if (trace.joinable()) trace.join();
    if (error) std::rethrow_exception(error);
    return 0;
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
