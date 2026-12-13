// Synthetic input only. Link the original hardware.cpp against a read-only
// in-memory filesystem.
#include "robotscope/collectors.hpp"
#include <iostream>
namespace scope {
std::vector<fs::path> order;
std::map<std::string, std::string> fields;
int64_t mono_ms() {
  static int64_t t = 0;
  return t += 40000;
}
Json number_file(const fs::path &p) {
  return p.parent_path().filename() == "npuB" ? 400000000 : 950000000;
}
std::optional<std::string> read_text(const fs::path &p, size_t) {
  if (p.filename() == "name")
    return p.parent_path().filename();
  if (p.filename() == "load" && fields.count(p.parent_path().filename()))
    return fields.at(p.parent_path().filename());
  return {};
}
std::vector<fs::path> entries(const fs::path &p, std::error_code &) {
  return p.filename() == "devfreq" ? order : std::vector<fs::path>{};
}
} // namespace scope
int main() {
  using namespace scope;
  order = {"npuA", "gpu0"};
  for (const auto &s : {"100@950000000Hz", "0@300000000Hz", "1: 93%", "30.8%",
                        "-1%", "101", "950000000", "Core0: 93%", ""}) {
    fields = {{"npuA", s}, {"gpu0", s}};
    auto j = hardware();
    std::cout << "fixture " << s << " npu=" << j["npu"]["load_pct"]
              << " gpu=" << j["gpu"]["load_pct"] << "\n";
  }
  fields = {{"npuA", "75@950000000Hz"}, {"npuB", "4@400000000Hz"}};
  for (auto nodes : {std::vector<fs::path>{"npuA", "npuB"},
                     std::vector<fs::path>{"npuB", "npuA"}}) {
    order = nodes;
    auto j = hardware();
    std::cout << "fixture " << nodes[0] << " " << nodes[1] << " -> " << j["npu"]
              << "\n";
  }
  fields.erase("npuA");
  std::cout << "fixture unreadable last -> " << hardware()["npu"] << "\n";
}
