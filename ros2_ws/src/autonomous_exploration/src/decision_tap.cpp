#include "autonomous_exploration/decision_tap.hpp"

#include <chrono>
#include <cstdio>
#include <iomanip>
#include <sstream>

namespace ae {
void ControlTiming::take(std::chrono::steady_clock::time_point start) {
  if (count_ == rows_.size()) {
    ++dropped_;
    return;
  }
  using Ns = std::chrono::nanoseconds;
  rows_[count_++] = {std::chrono::duration_cast<Ns>(start.time_since_epoch()).count(),
                     std::chrono::duration_cast<Ns>(std::chrono::steady_clock::now() - start).count()};
}
ControlTiming::~ControlTiming() {
  if (auto f = std::fopen(file_.c_str(), "wx")) {
    std::fprintf(f, "# dropped=%zu\nstart_mono_ns,work_ns\n", dropped_);
    for (size_t i = 0; i < count_; ++i)
      std::fprintf(f, "%lld,%lld\n", static_cast<long long>(rows_[i][0]),
                   static_cast<long long>(rows_[i][1]));
    std::fclose(f);
  } else
    RCLCPP_WARN(rclcpp::get_logger("robotscope_timing"), "could not create timing report");
}
std::shared_ptr<const DecisionScan> decisionScan(const Scan& scan, int64_t stamp) {
  auto out = std::make_shared<DecisionScan>();
  out->stamp_ns = stamp;
  out->midpoint = scan.stamp;
  for (const auto& ray : scan.rays) {
    if (ray.echo == Echo::Invalid) continue;
    const auto idx = (std::lround((wrap(ray.angle - scan.base.yaw) + pi) * 180 / pi) + 360) % 360;
    const auto val = static_cast<float>(ray.range);
    if (!out->mask[idx] || val < out->ranges[idx] ||
        (val == out->ranges[idx] && ray.echo == Echo::Hit)) {
      out->ranges[idx] = val;
      out->mask[idx] = ray.echo == Echo::Hit ? 2 : 1;
    }
    if (ray.echo == Echo::Hit) out->minimum = std::min(out->minimum, ray.range);
  }
  return out;
}
DecisionTap::DecisionTap(rclcpp::Node& node, const std::string& fixed, const std::string& base)
    : fixed_(fixed), base_(base) {
  samples_ =
      node.create_publisher<std_msgs::msg::String>("/robotscope/decision", rclcpp::SensorDataQoS());
  scans_ = node.create_publisher<std_msgs::msg::String>("/robotscope/decision_scan",
                                                        rclcpp::SensorDataQoS());
  worker_ = std::thread(&DecisionTap::drain, this);
}
DecisionTap::~DecisionTap() {
  stop_ = true;
  worker_.join();
}
void DecisionTap::begin() {
  episode_ = std::chrono::duration_cast<std::chrono::nanoseconds>(
                 std::chrono::system_clock::now().time_since_epoch())
                 .count();
}
void DecisionTap::offer(Decision&& d) {
  d.seq = ++sequence_;
  const auto head = head_.load(std::memory_order_relaxed);
  if (head - tail_.load(std::memory_order_acquire) >= ring_.size()) {
    if (dropped_.fetch_add(1, std::memory_order_relaxed) == 0) first_drop_ = d.mono_ns;
    last_drop_ = d.mono_ns;
    return;
  }
  ring_[head % ring_.size()] = std::move(d);
  head_.store(head + 1, std::memory_order_release);
}
void DecisionTap::drain() {
  int64_t previous_scan = -1, previous_episode = -1;
  while (!stop_.load() || tail_.load() != head_.load()) {
    const auto tail = tail_.load(std::memory_order_relaxed);
    if (tail == head_.load(std::memory_order_acquire)) {
      std::this_thread::sleep_for(std::chrono::milliseconds(10));
      continue;
    }
    auto d = std::move(ring_[tail % ring_.size()]);
    tail_.store(tail + 1, std::memory_order_release);
    if (!d.scan || !rclcpp::ok()) continue;
    try {
      const auto& s = *d.scan;
      if (s.stamp_ns != previous_scan || d.episode != previous_episode) {
        std::ostringstream scan;
        scan << std::setprecision(8) << "{\"episode\":\"nav-" << d.episode
             << "\",\"scan_ns\":" << s.stamp_ns << ",\"ranges\":[";
        for (size_t i = 0; i < s.ranges.size(); ++i) {
          if (i) scan << ',';
          scan << s.ranges[i];
        }
        scan << "],\"mask\":\"";
        for (auto m : s.mask) scan << char('0' + m);
        scan << "\",\"min_hit_m\":";
        if (std::isfinite(s.minimum))
          scan << s.minimum;
        else
          scan << "null";
        scan << "}";
        std_msgs::msg::String msg;
        msg.data = scan.str();
        scans_->publish(msg);
        previous_scan = s.stamp_ns;
        previous_episode = d.episode;
      }
      std::ostringstream row;
      row << std::setprecision(16) << std::boolalpha << "{\"version\":1,\"episode\":\"nav-" << d.episode
          << "\",\"seq\":" << d.seq << ",\"source_ns\":" << d.source_ns << ",\"mono_ns\":" << d.mono_ns
          << ",\"scan_ns\":" << s.stamp_ns << ",\"scan_mid_s\":" << s.midpoint
          << ",\"odom_s\":" << d.odom_stamp << ",\"frame\":" << std::quoted(fixed_)
          << ",\"base_frame\":" << std::quoted(base_) << ",\"pose\":[" << d.pose.p.x << ','
          << d.pose.p.y << ',' << d.pose.yaw << "],\"goal\":[" << d.goal.x << ',' << d.goal.y
          << "],\"carrot\":[" << d.carrot.x << ',' << d.carrot.y << "],\"velocity\":["
          << d.measured.linear << ',' << d.measured.angular << "],\"requested\":[" << d.requested.linear
          << ',' << d.requested.angular << "],\"prelimit\":[" << d.prelimit.linear << ','
          << d.prelimit.angular << "],\"active\":" << d.active << ",\"internal_braking\":" << d.braking
          << ",\"emergency\":" << d.emergency << ",\"period_ms\":" << d.dt * 1000
          << ",\"work_ms\":" << d.elapsed_ms << ",\"queue_dropped\":" << dropped()
          << ",\"first_drop_mono_ns\":" << firstDrop() << ",\"last_drop_mono_ns\":" << lastDrop()
          << "}";
      std_msgs::msg::String msg;
      msg.data = row.str();
      samples_->publish(msg);
    } catch (const std::exception& e) {
      RCLCPP_WARN(rclcpp::get_logger("robotscope_decision"), "decision publication failed: %s",
                  e.what());
    }
  }
}
}  // namespace ae
