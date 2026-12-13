#include "robotscope/realtime.hpp"

#include <chrono>
#include <map>
#include <string>
#include <thread>
struct Test {
  int64_t start, end;
  std::map<std::string, double> values{};
  void add(const char* k, double v) { values[k] = v; }
};
int main() {
  constexpr int64_t ms = 1000000;
  rs_trace::Cycle stats;
  Test a{1 * ms, 6 * ms};
  stats.sample(a, 10 * ms, 0, 10 * ms);
  if (a.values.count("jitter_ms") || a.values.at("scheduling_delay_ms") != 1 ||
      a.values.at("response_ms") != 6)
    return 1;
  Test b{12 * ms, 20 * ms};
  stats.sample(b, 10 * ms, 10 * ms, 20 * ms);
  if (b.values.at("deadline_miss") != 0 || b.values.at("jitter_ms") != 1)
    return 2;
  Test c{23 * ms, 31 * ms};
  stats.sample(c, 10 * ms, 20 * ms, 30 * ms);
  if (c.values.at("deadline_miss") != 1 || c.values.at("execution_overrun"))
    return 3;
  const auto t = std::chrono::steady_clock::now();
  std::this_thread::sleep_for(std::chrono::milliseconds(15));
  Test d{32 * ms,
         32 * ms + std::chrono::duration_cast<std::chrono::nanoseconds>(
                       std::chrono::steady_clock::now() - t)
                       .count()};
  stats.sample(d, 10 * ms, 30 * ms, 40 * ms);
  if (d.values.at("consecutive_misses") != 2 ||
      !d.values.at("execution_overrun") ||
      d.values.at("deadline_miss_rate") != .5)
    return 4;
  Test e{55 * ms, 56 * ms};
  stats.sample(e, 10 * ms);
  if (e.values.count("deadline_miss") || e.values.count("scheduling_delay_ms"))
    return 5;
}
