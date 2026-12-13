#include <mntent.h>

#include <cstdio>
#include <memory>

#include "robotscope/collectors.hpp"

namespace scope {
static std::optional<fs::path> debug_mount() {
  std::unique_ptr<FILE, decltype(&endmntent)> mounts(
      setmntent("/proc/self/mounts", "r"), endmntent);
  if (!mounts) return {};
  while (auto* mount = getmntent(mounts.get()))
    if (std::string(mount->mnt_type) == "debugfs")
      return fs::path(mount->mnt_dir);
  return {};
}
Json hardware() {
  Json result, thermal = Json::array(), cooling = Json::array();
  // Only topology and static driver names are cached. Re-probe after hotplug.
  using Names = std::vector<std::pair<fs::path, std::string>>;
  static thread_local Names zones, accelerators;
  static thread_local int64_t refresh = 0;
  if (mono_ms() >= refresh) {
    zones.clear();
    accelerators.clear();
    std::error_code ec;
    for (const auto& p : entries("/sys/class/thermal", ec)) {
      if (auto name = read_text(p / "type", 256); name && zones.size() < 512)
        zones.emplace_back(p, *name);
    }
    ec.clear();
    for (const auto& p : entries("/sys/class/devfreq", ec)) {
      if (accelerators.size() < 128)
        accelerators.emplace_back(
            p, read_text(p / "name", 256).value_or(p.filename().string()));
    }
    refresh = mono_ms() + 30000;
  }
  for (const auto& [p, type] : zones) {
    if (p.filename().string().rfind("thermal_zone", 0) == 0) {
      Json raw = number_file(p / "temp");
      thermal.push_back(
          {{"zone", type},
           {"celsius",
            raw.is_number() ? Json(raw.get<double>() / 1000) : Json(nullptr)}});
    } else if (p.filename().string().rfind("cooling_device", 0) == 0) {
      cooling.push_back({{"name", type},
                         {"state", number_file(p / "cur_state")},
                         {"max", number_file(p / "max_state")}});
    }
  }
  result["temperatures"] = std::move(thermal);
  result["cooling"] = std::move(cooling);
  for (const char* name : {"npu", "gpu"})
    result[name] = {{"hz", nullptr},
                    {"load_pct", nullptr},
                    {"reason", "no matching devfreq device"}};
  for (const auto& [p, name] : accelerators) {
    for (const char* kind : {"npu", "gpu"}) {
      if (name.find(kind) == std::string::npos) continue;
      Json load = nullptr;
      auto value = read_text(p / "load", 256);
      int pct;
      if (value && std::sscanf(value->c_str(), "%d", &pct) == 1 && pct >= 0 &&
          pct <= 100)
        load = pct;
      auto hz = number_file(p / "cur_freq");
      result[kind] = {
          {"name", name},
          {"hz", hz},
          {"load_pct", load},
          {"source", p.string()},
          {"reason", load.is_null() || hz.is_null()
                         ? Json("driver field missing or unreadable")
                         : Json(nullptr)}};
    }
  }
  if (result["npu"].contains("name")) {
    static const auto debug = debug_mount();
    const auto load =
        debug ? read_text(*debug / "rknpu/load", 1024) : std::nullopt;
    result["npu"]["vendor_core_load"] = load ? Json(*load) : Json(nullptr);
    result["npu"]["vendor_reason"] =
        load ? Json(nullptr)
             : Json(debug ? "debugfs rknpu/load missing or unreadable"
                          : "debugfs not mounted");
  }
  result["driver_faults"] = nullptr;
  result["driver_faults_reason"] = "kernel log requires on-demand access";
  return result;
}
}  // namespace scope
