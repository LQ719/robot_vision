#pragma once
#include <cstdint>
namespace rs_trace {
struct Cycle {
  int64_t previous = -1, misses = 0, streak = 0, max_ns = 0, count = 0;
  template <typename E>
  void sample(E& e, int64_t period, int64_t release = -1,
              int64_t deadline = -1) noexcept {
    auto elapsed = e.end - e.start;
    if (period <= 0 || elapsed < 0) return;
    e.add("target_period_ms", period / 1e6);
    if (previous >= 0 && e.start >= previous) {
      auto actual = e.start - previous;
      e.add("period_ms", actual / 1e6);
      e.add("jitter_ms", (actual - period) / 1e6);
      e.add("period_overrun", actual > period);
    }
    previous = e.start;
    if (elapsed > max_ns) max_ns = elapsed;
    e.add("max_observed_ms", max_ns / 1e6);
    e.add("execution_overrun", elapsed > period);
    if (release >= 0 && release <= e.start) {
      e.add("scheduling_delay_ms", (e.start - release) / 1e6);
      e.add("response_ms", (e.end - release) / 1e6);
    }
    if (deadline >= 0) {
      const bool missed = e.end > deadline;
      misses += missed;
      streak = missed ? streak + 1 : 0;
      e.add("deadline_miss", missed);
      e.add("deadline_miss_count", misses);
      e.add("deadline_miss_rate", double(misses) / ++count);
      e.add("consecutive_misses", streak);
    }
  }
};
}  // namespace rs_trace
