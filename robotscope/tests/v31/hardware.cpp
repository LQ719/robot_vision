#include "robotscope/collectors.hpp"
#include <fstream>
#include <iostream>
#include <unistd.h>
using namespace scope;
void require(bool ok, const char *label) {
  if (!ok)
    throw std::runtime_error(label);
  std::cout << "PASS " << label << "\n";
}
void put(const fs::path &p, const std::string &t) {
  fs::create_directories(p.parent_path());
  std::ofstream(p) << t;
}
int main() {
  char prefix[] = "/tmp/rs-hw-XXXXXX";
  fs::path base = mkdtemp(prefix), n = base / "devfreq/27700000.npu",
           g = base / "devfreq/27800000.gpu", vendor = base / "load";
  auto hw = [&]() { return hardware_at(base, vendor, {}); };
  put(n / "cur_freq", "950000000");
  put(n / "load", "100@950000000Hz");
  put(n / "available_frequencies", "950000000 800000000");
  put(n / "device/of_node/compatible", "rockchip,rk3576-rknpu");
  put(n / "device/of_node/interrupt-names",
      std::string("npu0_irq\0npu1_irq", 17));
  put(g / "load", "0@300000000Hz");
  put(g / "cur_freq", "300000000");
  put(g / "device/of_node/compatible", "arm,mali-bifrost");
  auto a = hw();
  require(a["npu"]["load_pct"] == nullptr && a["npu"]["quality"] == "missing" &&
              a["npu"]["age_ms"] == nullptr && a["npu"]["max_hz"] == 950000000,
          "A01 missing source preserves frequency");
  require(a["gpu"]["load_pct"] == 0, "GPU real zero");
  put(vendor, "NPU load: Core1: 0%, Core0: 0%,");
  require(hw()["npu"]["load_pct"] == 0, "A01 idle");
  put(vendor, "NPU load:  Core0:  9%, Core1: 100%,");
  a = hw()["npu"];
  require(a["load_pct"] == 54.5 && a["max_core_pct"] == 100 &&
              a["valid_cores"] == 2,
          "A01 arithmetic and real 100");
  put(vendor, "NPU load: Core0: 25%,");
  a = hw()["npu"];
  require(a["quality"] == "partial" && a["load_pct"] == nullptr &&
              a["valid_cores"] == 1,
          "A01 partial");
  for (const auto &t :
       {"??", "NPU load: Core1: 101%,", "NPU load: Core0: 99%, Core0: 30%,",
        "NPU load: Core8: 7%,", "NPU load: Core0: 0%, Core1: 0%,x"}) {
    put(vendor, t);
    a = hw()["npu"];
    require(a["quality"] == "parse_error" && a["load_pct"] == nullptr,
            "A01 malformed");
  }
  if (geteuid() != 0) {
    fs::permissions(vendor, fs::perms::none);
    require(hw()["npu"]["quality"] == "permission_denied",
            "A01 permission denied");
    fs::permissions(vendor, fs::perms::owner_all);
  }
  put(g / "load", "Core1: 7%");
  require(hw()["gpu"]["quality"] == "parse_error", "A03 strict syntax");
  fs::create_directory_symlink(n, base / "devfreq/alias.npu");
  require(hw()["npu"]["hz"] == 950000000, "A02 alias dedup");
  put(base / "devfreq/000.npu/load", "4@300Hz");
  a = hw();
  require(a["npu"]["quality"] == "invalid" && a["npu"]["hz"] == nullptr &&
              a["accelerators"].size() == 3,
          "A02 distinct nodes not combined");
  fs::remove_all(base / "devfreq/000.npu");
  require(hw()["npu"]["hz"] == 950000000, "A02 removal");
  put(base / "thermal/thermal_zone2/type", "soc");
  put(base / "thermal/thermal_zone1/type", "soc");
  a = hw();
  require(a["temperatures"].size() == 2 &&
              a["temperatures"][0]["source"] != a["temperatures"][1]["source"],
          "A02 distinct thermals");
  // Real sysfs entries are symlinks. The link label need not be the target's
  // basename.
  fs::rename(g, base / "27800000.gpu");
  fs::create_directory_symlink(base / "27800000.gpu",
                               base / "devfreq/alias.gpu");
  put(base / "27800000.gpu/load", "3@300000000Hz");
  require(hw()["gpu"]["hz"] == 300000000 && hw()["gpu"]["load_pct"] == 3,
          "A02 only alias with different basename");
  fs::remove_all(base);
}
