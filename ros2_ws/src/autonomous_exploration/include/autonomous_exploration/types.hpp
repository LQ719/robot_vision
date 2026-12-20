#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace ae {
constexpr double pi = 3.14159265358979323846;
constexpr double infinity = std::numeric_limits<double>::infinity();
// Point 和 Pose 使用固定坐标系下的米与弧度，Cell 保存离散格子的整数下标。
struct Point {
  double x{}, y{};
};
struct Pose {
  Point p;
  double yaw{};
};
struct Cell {
  int x{}, y{};
};
inline bool operator==(Cell a, Cell b) { return a.x == b.x && a.y == b.y; }
inline double distance(Point a, Point b) { return std::hypot(a.x - b.x, a.y - b.y); }
inline double wrap(double a) { return std::remainder(a, 2 * pi); }
inline double bearing(Point a, Point b) { return std::atan2(b.y - a.y, b.x - a.x); }
inline Point along(Point p, double a, double d) {
  return {p.x + d * std::cos(a), p.y + d * std::sin(a)};
}
inline Point transform(Pose pose, Point local) {
  const double c = std::cos(pose.yaw), s = std::sin(pose.yaw);
  return {pose.p.x + c * local.x - s * local.y, pose.p.y + s * local.x + c * local.y};
}
// 角度沿跨越正负 π 的短弧插值，避免相邻姿态被解释为反向旋转一整圈。
inline Pose interpolate(Pose a, Pose b, double t) {
  return {{a.p.x + t * (b.p.x - a.p.x), a.p.y + t * (b.p.y - a.p.y)},
          wrap(a.yaw + t * wrap(b.yaw - a.yaw))};
}
// width 是完整碰撞外形的横向投影，radius 是围绕转动中心的保守外接半径。
struct Footprint {
  double width{}, radius{};
  void validate() const;
};
// 同一份参数表被用于生成成员、声明 ROS 参数和保存配置，新增字段必须保持三处含义一致。
struct Config {
#define AE_PARAM(type, name, value) type name = value;
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  void validate() const;
};
struct Velocity {
  double linear{}, angular{};
};
// carrot 是跟踪前视点，remaining 是沿余下路线的长度，最后一段还能约束航向。
struct Guidance {
  bool active{};
  Point carrot;
  double remaining{};
  std::optional<double> final_yaw;
  double tolerance{};  // 接近历史节点容差圆内的替代落点时使用更小的跟踪误差
};
enum class Echo { Invalid, Clear, Hit };
// 每束都有自己的起点和终点，可表达车辆转动期间不同采样时刻的投影。
struct Ray {
  Point origin, end;
  double angle{}, range{};
  Echo echo{Echo::Invalid};
};
// 与全局位姿对时的里程计样本，distance 为 odom 累计弧长。
struct LocalMotion {
  Pose pose;
  double distance{};
};
inline Pose advance(Pose global, Pose from, Pose to) {
  return {transform({global.p, global.yaw - from.yaw}, {to.p.x-from.p.x, to.p.y-from.p.y}),
          wrap(global.yaw + wrap(to.yaw-from.yaw))};
}
struct Scan {
  Pose base;
  double stamp{};
  std::vector<Ray> rays;
  bool reliable{}, near_return{};
  std::optional<LocalMotion> local{};
};
// 对相同物理运动比较两个坐标系的残差，避免把正常转弯当成闭环。
inline bool corrected(const Scan& a, const Scan& b, const Config& cfg) {
  if (!a.local || !b.local) return false;
  auto predicted = advance(a.base, a.local->pose, b.local->pose);
  return distance(predicted.p, b.base.p) >= cfg.correction_distance ||
         std::abs(wrap(predicted.yaw - b.base.yaw)) >= cfg.correction_angle;
};
struct Entrance {
  Point center, goal;
  double angle{}, width{};
};
struct Signature {
  // 里程计系下按方位分箱，机器人转向后仍可直接对齐；缺测的区间记为负数。
  std::array<double, 16> ranges{};
  std::uint16_t openings{}, free_mask{}, known_mask{};
};
struct Frontier {
  Point boundary, view;
  int cells{};
  double gain{}, cost{};
  bool reachable{};
  std::string reason;
  std::optional<double> normal;
  bool touches_map_border{};  // 所邻接的未知连通域是否延伸至当前地图边界
  bool occluded_pocket{};  // 已穷尽可达观察格，封闭未知域或与车体隔绝的图边区域均受实测障碍限制
  std::vector<Point> boundary_points;
  double score{};
};
}  // namespace ae
