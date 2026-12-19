#include "autonomous_exploration/sensors.hpp"

namespace ae {
// 查找包围扫描时刻的相邻位姿，按比例插值。时间不在历史范围内时返回空值。
std::optional<Pose> poseAt(const std::deque<TimedPose>& history, double stamp, double max_gap) {
  auto after = std::lower_bound(history.begin(), history.end(), stamp,
                                [](const TimedPose& sample, double t) { return sample.stamp < t; });
  if (after == history.end())
    return {};
  if (after->stamp == stamp)
    return after->pose;
  if (after == history.begin())
    return {};
  auto before = std::prev(after);
  const double gap = after->stamp - before->stamp;
  if (gap <= 0 || gap > max_gap)
    return {};
  return interpolate(before->pose, after->pose, (stamp - before->stamp) / gap);
}

std::optional<double> travelAt(const std::deque<TimedPose>& history, double t, double max_gap) {
  auto next = std::lower_bound(history.begin(), history.end(), t,
                                [](const TimedPose& s, double at) { return s.stamp < at; });
  if (next == history.end()) return {};
  if (next->stamp == t) return next->travel;
  if (next == history.begin()) return {};
  const auto& prev = *std::prev(next);
  const double dt = next->stamp - prev.stamp;
  if (dt <= 0 || dt > max_gap) return {};
  return prev.travel + (next->travel - prev.travel) * ((t - prev.stamp) / dt);
}

// 把驱动的量程上限、无穷、过近及无效读数映射成不同回波语义，供投图和近障保护分别使用。
Reading decodeRange(double raw, double sensor_min, double sensor_max, const Config& cfg) {
  const double limit = std::min(sensor_max, cfg.lidar_max_range);
  if (raw == infinity)
    return {Echo::Clear, limit, false};
  if (!std::isfinite(raw) || raw < 0 || raw > sensor_max)
    return {Echo::Invalid, 0, false};
  if (raw < std::max(sensor_min, cfg.lidar_min_range))
    return {Echo::Invalid, 0, true};
  if (raw > limit || (raw == sensor_max && cfg.max_range_is_clear))
    return {Echo::Clear, limit, false};
  return {Echo::Hit, raw, false};
}
}  // namespace ae
