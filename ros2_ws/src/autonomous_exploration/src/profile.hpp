#pragma once
#include <array>
#include <chrono>
#include <cstdint>
namespace ae::profile {
inline int64_t now() noexcept {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}
void initialize() noexcept;
bool enabled() noexcept;
struct Scope {
  const char* stage;
  const char* pipeline;
  int64_t start = 0, end = 0, period = 0;
  uint64_t sequence = 0, id = 0;
  Scope* parent = nullptr;
  struct Field {
    const char* key = nullptr;
    double value = 0;
  };
  std::array<Field, 20> fields{};
  Scope(const char* label, const char* pipe = "planning",
        int64_t begin = 0) noexcept;
  ~Scope();
  Scope(const Scope&) = delete;
  void add(const char* key, double value) noexcept;
  void finish(int64_t at) noexcept;
  void interval(const char* name, int64_t begin, int64_t stop,
                const char* channel = nullptr) noexcept;
};
}  // namespace ae::profile
