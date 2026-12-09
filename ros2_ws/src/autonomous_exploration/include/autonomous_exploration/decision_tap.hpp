#pragma once
#include <array>
#include <atomic>
#include <memory>
#include <thread>

#include "autonomous_exploration/types.hpp"
#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"

namespace ae {
// Laser distances stay measured from the laser; bin azimuth is relative to the scan midpoint base.
struct DecisionScan {
  int64_t stamp_ns{};
  double midpoint{}, minimum{infinity};
  std::array<float, 360> ranges{};
  std::array<uint8_t, 360> mask{};  // 0 missing, 1 clear to sensor limit, 2 hit.
};
std::shared_ptr<const DecisionScan> decisionScan(const Scan&, int64_t source_ns);

struct Decision {
  std::shared_ptr<const DecisionScan> scan;
  int64_t episode{}, source_ns{}, mono_ns{};
  uint64_t seq{};
  double odom_stamp{}, dt{}, elapsed_ms{};
  Pose pose;
  Point goal, carrot;
  Velocity measured, requested, prelimit;
  bool active{}, braking{}, emergency{};
};

// Diagnostic trials only. Single timer producer, written to disk after executor shutdown.
class ControlTiming {
 public:
  explicit ControlTiming(std::string file) : file_(std::move(file)) {}
  ~ControlTiming();
  void take(std::chrono::steady_clock::time_point start);

 private:
  std::string file_;
  std::array<std::array<int64_t, 2>, 32768> rows_;
  size_t count_{}, dropped_{};
};
struct ControlProbe {
  ControlTiming* timing;
  std::chrono::steady_clock::time_point start;
  ~ControlProbe() {
    if (timing) timing->take(start);
  }
};

// Only the mutually exclusive control timer produces. One private worker consumes.
class DecisionTap {
 public:
  DecisionTap(rclcpp::Node&, const std::string& fixed, const std::string& base);
  ~DecisionTap();
  void offer(Decision&&);
  void begin();
  int64_t episode() const { return episode_.load(std::memory_order_relaxed); }
  uint64_t dropped() const { return dropped_.load(std::memory_order_relaxed); }
  int64_t firstDrop() const { return first_drop_.load(std::memory_order_relaxed); }
  int64_t lastDrop() const { return last_drop_.load(std::memory_order_relaxed); }

 private:
  void drain();
  const std::string fixed_, base_;
  using Pub = rclcpp::Publisher<std_msgs::msg::String>::SharedPtr;
  Pub samples_, scans_;
  std::array<Decision, 128> ring_;
  std::atomic<uint64_t> head_{0}, tail_{0}, dropped_{0};
  uint64_t sequence_{};
  std::atomic<int64_t> episode_{0}, first_drop_{0}, last_drop_{0};
  std::atomic<bool> stop_{false};
  std::thread worker_;
};
}  // namespace ae
