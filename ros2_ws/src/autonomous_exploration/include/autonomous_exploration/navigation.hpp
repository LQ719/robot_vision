#pragma once
#include "autonomous_exploration/grid.hpp"
namespace ae {
// A* 用于单目标，Dijkstra 距离场用于一次比较多个前沿；二者使用完全相同的通行边。
// 将直接求路、格心替代与连续落点尝试分别记录，离线才能看到失败发生在哪一步。
struct PlanReport {
  std::string direct_failure;
  std::string final_failure;
  int safe_candidates{};
  int tested_candidates{};
  int continuous_candidates{};
  bool used_tolerance{};
  bool used_continuous{};
};
std::vector<Point> plan(const Grid&, Point start, Point goal, std::string* failure = nullptr);
// 在原目标的位置容差内寻找安全可达的格心或连续落点，不改变最终到达判定。
std::vector<Point> planWithinTolerance(const Grid&, Point start, Point goal, double tolerance,
                                       PlanReport* report = nullptr);
// 回溯目标受阻时，寻找不同方位、可视目标的安全观察路线；落点不是回溯目标。
std::vector<Point> planReobservation(const Grid&, Point start, Point goal, const Config&);
std::vector<double> travelCosts(const Grid&, Point start);
std::vector<Frontier> frontiers(const Grid&, Point start, const Config&,
                                const std::vector<double>& costs,
                                const std::vector<Point>& tried_views = {});
// next 保存跨控制周期的路径进度，返回的引导信息交给速度控制器。
Guidance followRoute(const Grid&, const std::vector<Point>&, std::size_t& next, Pose, const Config&,
                     std::optional<double> final_yaw = {});
// 验证当前及制动期间的完整占据栅格扫掠，不接受未知格。
bool safelyStoppable(const Grid&, Pose, const Config&, Velocity previous, Velocity requested,
                     double measured_speed, double map_age);
struct ControlResult {
  Velocity velocity;
  bool emergency{};
};
// 以同一制动包络验证整速与降速命令。当前实测速度已无法安全制动时直接拒绝。
bool limitBrakingSpeed(const Grid&, Pose, const Config&, Velocity previous, Velocity& requested,
                       double measured, double map_age, double dt, std::string& reason);
// 控制层独立使用最新雷达。规划线程滞后时仍可根据实际制动距离停车。
ControlResult control(const Guidance&, Pose, const Scan&, Footprint, const Config&, Velocity previous,
                      double dt, double measured_speed = 0.0);
}  // namespace ae
