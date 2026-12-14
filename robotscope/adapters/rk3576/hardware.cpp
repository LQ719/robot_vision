#include "robotscope/collectors.hpp"
#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <mntent.h>
#include <regex>
#include <sstream>

namespace scope {
namespace {
fs::path debug_load() {
  std::unique_ptr<FILE, decltype(&endmntent)> mounts(
      setmntent("/proc/self/mounts", "r"), endmntent);
  if (mounts)
    while (auto *mount = getmntent(mounts.get()))
      if (std::string(mount->mnt_type) == "debugfs")
        return fs::path(mount->mnt_dir) / "rknpu/load";
  return {};
}
void fail(Json &node, const std::string &status, const std::string &why) {
  node["quality"] = status;
  node["reason"] = why;
  node["load_pct"] = nullptr;
}
std::vector<fs::path> paths(const fs::path &folder) {
  std::error_code ec;
  auto list = entries(folder, ec);
  std::sort(list.begin(), list.end());
  return list;
}
Json frequency(const fs::path &path) {
  auto raw = read_text(path, 128);
  if (!raw || !numeric(*raw) || raw->size() > 16)
    return nullptr;
  auto hz = std::stoll(*raw);
  return hz > 0 ? Json(hz) : Json(nullptr);
}
// The core count comes from hardware topology, never from the number of parsed
// values.
int core_count(const fs::path &device) {
  std::istringstream names(
      read_text(device / "interrupt-names", 512).value_or(""));
  std::set<std::string> found;
  for (std::string s; std::getline(names, s, '\0');)
    found.insert(s);
  int count = 0;
  while (found.count("npu" + std::to_string(count) + "_irq"))
    ++count;
  return count <= 16 && count == static_cast<int>(found.size()) ? count : 0;
}
void decode_cores(Json &node, const std::string &raw, int count) {
  static const std::regex header(R"(^\s*NPU load:\s*)");
  static const std::regex item(
      R"(Core([0-9]{1,2}):\s*([0-9]{1,3})%\s*(,|$)\s*)");
  std::smatch match;
  auto it = raw.cbegin();
  Json cores = Json::object();
  int sum = 0, peak = 0;
  fail(node, "parse_error", "分核读数格式、编号或范围无效");
  if (!std::regex_search(it, raw.end(), match, header))
    return;
  it = match[0].second;
  while (it != raw.end()) {
    if (!std::regex_search(it, raw.end(), match, item,
                           std::regex_constants::match_continuous))
      return;
    int i = std::stoi(match[1]), pct = std::stoi(match[2]);
    auto name = "Core" + std::to_string(i);
    if (i >= count || pct > 100 || cores.contains(name))
      return;
    cores[name] = pct;
    sum += pct;
    peak = std::max(peak, pct);
    it = match[0].second;
  }
  if (cores.empty())
    return;
  node["cores_pct"] = cores;
  node["valid_cores"] = cores.size();
  node["max_observed_core_pct"] = peak;
  if (static_cast<int>(cores.size()) != count) {
    fail(node, "partial", "分核覆盖不完整，仅保留已测核心");
    return;
  }
  node["load_pct"] = double(sum) / count;
  node["max_core_pct"] = peak;
  node["quality"] = "valid";
  node["reason"] = nullptr;
}
void npu_load(Json &node, const fs::path &p, const fs::path &file,
              const fs::path &snapshot) {
  auto dt = p / "device/of_node";
  int count = core_count(dt);
  node["frequency_sample_mono_ms"] = node["sample_mono_ms"];
  node["sample_mono_ms"] = nullptr;
  node["age_ms"] = nullptr;
  node["total_cores"] = count ? Json(count) : Json(nullptr);
  node["valid_cores"] = 0;
  node["cores_pct"] = Json::object();
  node["max_core_pct"] = nullptr;
  node["vendor_core_load"] = nullptr;
  node["load_source"] = "rknpu/debugfs";
  node["access"] = snapshot.empty() ? "direct" : "snapshot";
  // A devfreq ABI alone does not identify its numerator/denominator or sampling
  // semantics.
  const auto compatible = read_text(dt / "compatible", 256).value_or("");
  if (compatible.find("rknpu") == std::string::npos || !count) {
    fail(node, "unsupported", "缺少可核验的 RKNPU 核心拓扑");
    return;
  }
  if (file.empty() && snapshot.empty()) {
    fail(node, "unsupported", "未挂载 debugfs");
    return;
  }
  errno = 0;
  auto raw = read_text(snapshot.empty() ? file : snapshot, 2048);
  auto err = errno;
  if (!raw) {
    bool denied = err == EACCES || err == EPERM;
    fail(node, denied ? "permission_denied" : "missing",
         denied ? "无权读取分核统计" : "分核统计节点不可用");
    return;
  }
  if (!snapshot.empty()) {
    try {
      auto packet = Json::parse(*raw);
      if (packet.at("source") != "/sys/kernel/debug/rknpu/load" ||
          packet.at("device") != node.at("name") ||
          packet.at("boot_id") !=
              read_text("/proc/sys/kernel/random/boot_id").value_or("")) {
        fail(node, "invalid", "负载快照设备或启动周期不匹配");
        return;
      }
      auto t = packet.at("mono_ms").get<int64_t>();
      auto ttl = packet.at("ttl_ms").get<int>();
      auto now = mono_ms();
      if (t < 0 || t > now || ttl <= 0 || ttl > 5000) {
        fail(node, "invalid", "分核快照时间无效");
        return;
      }
      node["sample_mono_ms"] = t;
      node["age_ms"] = now - t;
      node["ttl_ms"] = ttl;
      if (now - t > ttl) {
        fail(node, "stale", "分核快照已过期");
        return;
      }
      raw = packet.at("raw").get<std::string>();
    } catch (const std::exception &) {
      fail(node, "parse_error", "分核快照格式错误");
      return;
    }
  }
  if (snapshot.empty()) {
    node["sample_mono_ms"] = mono_ms();
    node["age_ms"] = 0;
  }
  node["vendor_core_load"] = *raw;
  decode_cores(node, *raw, count);
}
Json accelerator(const fs::path &p, const std::string &name,
                 const std::string &kind) {
  auto available = read_text(p / "available_frequencies", 1024);
  int64_t max_hz = 0;
  std::istringstream values(available.value_or(""));
  for (int64_t hz; values >> hz;)
    max_hz = std::max(max_hz, hz);
  auto load = read_text(p / "load", 256);
  const auto err = errno;
  Json a = {{"name", name},
            {"kind", kind},
            {"source", p.string()},
            {"hz", frequency(p / "cur_freq")},
            {"max_hz", max_hz ? Json(max_hz) : Json(nullptr)},
            {"devfreq_raw", load ? Json(*load) : Json(nullptr)},
            {"window_ms", nullptr},
            {"sample_mono_ms", mono_ms()},
            {"age_ms", 0},
            {"load_source", "devfreq/load"},
            {"quality_version", 1},
            {"load_pct", nullptr},
            {"reason", nullptr}};
  static const std::regex abi(R"(^\s*([0-9]{1,3})@([0-9]{1,16})Hz\s*$)");
  std::smatch m;
  if (!load)
    fail(a, err == EACCES || err == EPERM ? "permission_denied" : "missing",
         "无法读取驱动负载");
  else if (!std::regex_match(*load, m, abi) || std::stoi(m[1]) > 100)
    fail(a, "parse_error", "未知的驱动负载格式");
  else {
    a["reported_pct"] = std::stoi(m[1]);
    if (kind == "gpu" && read_text(p / "device/of_node/compatible", 256)
                                 .value_or("")
                                 .find("arm,mali") != std::string::npos) {
      a["load_pct"] = a["reported_pct"];
      a["quality"] = "valid";
    } else
      fail(a, "unsupported", "devfreq 忙闲统计语义未经验证");
  }
  return a;
}
} // namespace
Json thermal_at(const fs::path &sys_class) {
  Json result = {{"temperatures", Json::array()},
                 {"cooling", Json::array()},
                 {"thermal_mono_ms", mono_ms()}};
  for (const auto &p : paths(sys_class / "thermal")) {
    auto type = read_text(p / "type", 256);
    if (!type)
      continue;
    auto name = p.filename().string();
    if (name.rfind("thermal_zone", 0) == 0) {
      Json raw = number_file(p / "temp");
      result["temperatures"].push_back(
          {{"zone", *type},
           {"source", name},
           {"celsius",
            raw.is_number() ? Json(raw.get<double>() / 1000) : Json(nullptr)}});
    } else if (name.rfind("cooling_device", 0) == 0) {
      result["cooling"].push_back({{"name", *type},
                                   {"source", name},
                                   {"state", number_file(p / "cur_state")},
                                   {"max", number_file(p / "max_state")}});
    }
  }
  return result;
}
Json hardware_at(const fs::path &sys_class, const fs::path &debug,
                 const fs::path &snapshot, bool thermal) {
  Json result = thermal ? thermal_at(sys_class) : Json::object();
  result["driver_faults"] = nullptr;
  result["driver_faults_reason"] = "内核日志需单独授权读取";
  result["accelerators"] = Json::array();
  std::set<fs::path> seen;
  std::map<std::string, std::vector<Json>> groups;
  for (const auto &p : paths(sys_class / "devfreq")) {
    std::error_code ec;
    auto real = fs::canonical(p, ec);
    if (ec || !seen.insert(real).second)
      continue;
    auto name = read_text(p / "name", 256).value_or(real.filename().string());
    bool npu = name.find("npu") != std::string::npos,
         gpu = name.find("gpu") != std::string::npos;
    if (npu == gpu)
      continue;
    std::string k = npu ? "npu" : "gpu";
    // Read through the actual class entry. Canonical paths are identity keys,
    // not necessarily valid names in the class directory.
    groups[k].push_back(accelerator(p, name, k));
  }
  for (const std::string k : {"npu", "gpu"}) {
    auto &nodes = groups[k];
    if (nodes.size() == 1) {
      auto &a = nodes.front();
      if (k == "npu")
        npu_load(a, a.at("source").get<std::string>(), debug, snapshot);
      result[k] = a;
    } else {
      result[k] = {{"hz", nullptr}, {"quality_version", 1}};
      fail(result[k], nodes.empty() ? "unsupported" : "invalid",
           nodes.empty() ? "无对应调频节点" : "存在多个设备，无法唯一选择");
    }
    for (const auto &a : nodes)
      result["accelerators"].push_back(a);
  }
  return result;
}
Json hardware(bool thermal) {
  const auto debug = debug_load();
  auto path = std::getenv("ROBOTSCOPE_RKNPU_SNAPSHOT");
  return hardware_at("/sys/class", debug, path ? path : "", thermal);
}
} // namespace scope
