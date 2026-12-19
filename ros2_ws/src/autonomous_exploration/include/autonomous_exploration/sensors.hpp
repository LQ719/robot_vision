#pragma once
#include "autonomous_exploration/types.hpp"
#include <deque>

namespace ae {
// 供里程计、EKF 或扫描匹配适配器共用。保存时间有界的平面位姿，跨越缺测不外推。
// 位姿历史以传感器时间排序，扫描每一束的几何计算依赖它覆盖对应时刻。
struct TimedPose {
  double stamp;
  Pose pose;
  double travel{};
};
std::optional<Pose> poseAt(const std::deque<TimedPose>& history, double stamp, double max_gap);
std::optional<double> travelAt(const std::deque<TimedPose>& history, double stamp, double max_gap);
struct Reading {
  Echo echo;
  double range;
  bool near;
};
Reading decodeRange(double raw, double sensor_min, double sensor_max, const Config&);
}  // namespace ae
