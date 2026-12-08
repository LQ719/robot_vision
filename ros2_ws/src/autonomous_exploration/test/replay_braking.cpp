// 离线隔离末次回溯的规划、跟踪和制动。冻结故障地图并用理想差速运动积分，
// 这里生成的扫描、控制周期与速度只用于敏感性实验，不能还原缺失的在线控制输入。
#include "autonomous_exploration/navigation.hpp"
#include <yaml-cpp/yaml.h>
#include <fstream>
#include <iomanip>
#include <iostream>

using namespace ae;
namespace {
// 按冻结栅格沿 360 个方向采样，让控制器能在固定地图和指定图龄下重复运行。
Scan syntheticScan(const Grid& map, Pose pose, double stamp, const Config& cfg) {
  Scan scan;
  scan.stamp = stamp;
  scan.base = pose;
  scan.reliable = true;
  for (int i = 0; i < 360; ++i) {
    const double a = pose.yaw + i * pi / 180;
    double d = 0;
    while (d < cfg.lidar_max_range && map.at(map.cell(along(pose.p, a, d))) == Space::Free)
      d += map.resolution() / 2;
    scan.rays.push_back(
        {pose.p, along(pose.p, a, d), a, d, d < cfg.lidar_max_range ? Echo::Hit : Echo::Clear});
  }
  return scan;
}
}  // namespace
// 用快照中的足迹、原目标与现场位姿重放，输出逐周期轨迹以定位首次制动拒绝。
int main(int argc, char** argv) {
  if (argc != 4) {
    std::cerr << "Usage: replay_braking SNAPSHOT MAP_AGE_S OUTPUT_TRAJECTORY.csv\n";
    return 2;
  }
  const std::filesystem::path dir(argv[1]);
  const auto summary = YAML::LoadFile((dir / "summary.yaml").string());
  const auto params = YAML::LoadFile((dir / "algorithm_parameters.yaml").string());
  Config cfg;
#define AE_PARAM(type, name, value) cfg.name = params[#name].as<type>(cfg.name);
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  const Footprint body{summary["footprint_width_m"].as<double>(),
                       summary["rotation_radius_m"].as<double>()};
  auto map = Grid::loadSnapshot(cfg, body, dir, summary["map_clipped"].as<bool>());
  const auto failure = summary["last_failure"];
  Pose pose{{failure["robot_x"].as<double>(), failure["robot_y"].as<double>()},
            failure["robot_yaw"].as<double>()};
  const Point target{failure["goal_x"].as<double>(), failure["goal_y"].as<double>()};
  const double age = std::stod(argv[2]), dt = 1 / cfg.control_frequency;
  if (!std::isfinite(age) || age < 0 || age > cfg.scan_timeout)
    return 2;
  Velocity previous;
  std::vector<Point> route;
  int attempts = 0, rejects = 0, limited = 0;
  std::size_t next = 0;
  double traveled = 0;
  std::ofstream out(argv[3]);
  out.exceptions(std::ios::failbit | std::ios::badbit);
  out << "t_s,x_m,y_m,yaw_rad,linear_mps,angular_radps\n" << std::setprecision(12);
  Scan scan;
  const int max_steps = static_cast<int>(cfg.mission_stall_timeout / dt);
  for (int step = 0; step < max_steps; ++step) {
    if (distance(pose.p, target) <= cfg.goal_position_tolerance && map->clearFootprint(pose.p))
      break;
    if (route.empty()) {
      if (attempts >= cfg.max_path_retry)
        break;
      ++attempts;
      PlanReport report;
      route = planWithinTolerance(*map, pose.p, target, cfg.goal_position_tolerance, &report);
      if (route.empty())
        continue;
      next = route.size() > 1 ? 1 : 0;
    }
    if (step % 2 == 0 || scan.rays.empty())
      scan = syntheticScan(*map, pose, step * dt, cfg);
    const auto guide = followRoute(*map, route, next, pose, cfg);
    auto result = control(guide, pose, scan, body, cfg, previous, dt, previous.linear);
    if (result.emergency)
      break;
    const double full_speed = result.velocity.linear;
    std::string why;
#ifdef AE_BASELINE_CONTROL
    const bool safe = safelyStoppable(*map, pose, cfg, previous, result.velocity, previous.linear, age);
#else
    const bool safe =
        limitBrakingSpeed(*map, pose, cfg, previous, result.velocity, previous.linear, age, dt, why);
#endif
    if (!guide.active || !safe) {
      ++rejects;
      route.clear();
      previous = {};
      continue;
    }
    limited += result.velocity.linear < full_speed;
    previous = result.velocity;
    const auto point = along(pose.p, pose.yaw + previous.angular * dt / 2, previous.linear * dt);
    if (!map->clearSegment(pose.p, point))
      throw std::runtime_error("轨迹足迹无净空");
    traveled += distance(pose.p, point);
    pose = {point, wrap(pose.yaw + previous.angular * dt)};
    out << step * dt << ',' << pose.p.x << ',' << pose.p.y << ',' << pose.yaw << ',' << previous.linear
        << ',' << previous.angular << '\n';
  }
  const double error = distance(pose.p, target);
  std::cout << "age_s=" << age << " plans=" << attempts << " rejected=" << rejects
            << " speed_limited=" << limited << " traveled_m=" << traveled << " parent_error_m=" << error
            << " reached=" << (error <= cfg.goal_position_tolerance) << '\n';
  return error <= cfg.goal_position_tolerance ? 0 : 1;
}
