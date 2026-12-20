#pragma once

#include <cmath>
#include <map>
#include "common.hpp"

namespace scope {
// All decisions are made on the sampling thread. An absent measurement never
// turns into a zero FPS measurement or a deadline miss.
class Protection {
 public:
  int level = 0;
  const char* name() const {
    static const char* names[] = {"NORMAL", "CAUTION", "THROTTLED", "MINIMAL"};
    return names[level];
  }
  bool update(const Config& c, int64_t now, bool high, bool clear) {
    if (!c.adaptive) return false;
    bad_ = high ? bad_ + 1 : 0;
    good_ = !high && clear ? good_ + 1 : 0;
    if (now < hold_) return false;
    if (bad_ >= c.trigger && level < 3)
      ++level;
    else if (good_ >= c.recover && level > 0)
      --level;
    else
      return false;
    bad_ = good_ = 0;
    hold_ = now + c.dwell_ms;
    return true;
  }

 private:
  int bad_ = 0, good_ = 0;
  int64_t hold_ = 0;
};

struct Pressure {
  std::string reason;
  bool clear = true;
  void threshold(const Json& value, double limit, const char* key, bool low = false) {
    if (!limit || !value.is_number()) return;
    double x = value.get<double>();
    if (low ? x < limit * 1.1 : x >= limit * .9) clear = false;
    if ((low ? x < limit : x >= limit) && reason.empty()) reason = key;
  }
  void inspect(Json& sample, const Config& c, size_t depth, std::optional<double> own_cpu, bool control) {
    const auto now = sample.at("mono_ms").get<int64_t>();
    threshold(100.0 * depth / c.queue, 75, "queue");
    // Account for the periodic collectors and the cost of sending each batch
    // over several Lite collection cycles, including on a downclocked CPU.
    if (own_cpu) threshold(agent_.update(*own_cpu, now, 5000.), c.agent_warn, "agent_cpu");
    if (control) threshold(1, 1, "control");
    auto& sys = sample["system"];
    if (sys.is_object()) {
      threshold(sys["cpu_pct"], c.cpu_warn, "cpu");
      threshold(sys["mem_pct"], c.mem_warn, "memory");
      const auto cpu_at = sys.value("cpu_mono_ms", now);
      for (auto& core : sys["cores"]) {
        const auto& id = core.at("name").get_ref<const std::string&>();
        if (core["pct"].is_number())
          threshold(cores_[id].update(core["pct"].get<double>(), cpu_at, 2000.), c.core_warn, "core");
        auto& count = core["throttle_count"];
        if (count.is_number_integer()) {
          auto n = count.get<int64_t>();
          if (throttle_.count(id) && n > throttle_[id]) threshold(1, 1, "throttling");
          throttle_[id] = n;
        }
      }
      for (auto& psi : sys["pressure"])
        if (psi.is_object()) threshold(psi["some_avg10_pct"], c.psi_warn, "psi");
    }
    auto& hw = sample["hardware"];
    if (hw.is_object()) {
      for (auto& t : hw["temperatures"]) {
        auto name = t.value("zone", "");
        if (name.find("core") != std::string::npos || name.find("cpu") != std::string::npos ||
            name.find("soc") != std::string::npos)
          threshold(t["celsius"], c.temp_warn, "temperature");
      }
      for (auto& dev : hw["cooling"])
        if (dev.value("name", "").find("cpufreq") != std::string::npos)
          threshold(dev["state"], 1, "cooling");
    }
    auto& ros = sample["ros"];
    if (!ros.is_object() || ros["available"] != true) return;
    auto fresh = [&](const std::string& topic) {
      if (!ros.contains("rates") || !ros["rates"].contains(topic)) return false;
      auto& rate = ros["rates"][topic];
      return rate.is_object() && rate["age_s"].is_number() &&
             rate["age_s"].get<double>() + ros["age_ms"].get<int64_t>() / 1000. <= 2;
    };
    if (ros.contains("vision"))
      for (auto& entry : ros["vision"].items())
        if (fresh(entry.key()) && entry.value().contains("detection_fps"))
          threshold(entry.value()["detection_fps"], c.fps_min, "vision_fps", true);
    if (fresh("/exploration/status") && ros.contains("values") &&
        ros["values"].contains("/exploration/status")) {
      auto& v = ros["values"]["/exploration/status"];
      if (v.contains("last_plan_ms")) threshold(v["last_plan_ms"], c.plan_warn_ms, "planning");
      if (v.contains("control_period_ms"))
        threshold(v["control_period_ms"], c.control_warn_ms, "control");
      if (v.contains("deadline_miss")) threshold(v["deadline_miss"], 1, "deadline");
    }
  }

 private:
  // Track each CPU separately. Bursts migrating between cores must not
  // look like one continuously saturated CPU. Use elapsed time so cached
  // samples and changes to the collection interval do not distort the mean.
  struct Utilization {
    int64_t at = -1;
    double mean = 0;
    double update(double pct, int64_t now, double time_constant_ms) {
      if (at < 0)
        mean = pct;
      else if (now > at)
        mean += -std::expm1(-(now - at) / time_constant_ms) * (pct - mean);
      at = now;
      return mean;
    }
  };
  Utilization agent_;
  std::map<std::string, Utilization> cores_;
  std::map<std::string, int64_t> throttle_;
};
}  // namespace scope
