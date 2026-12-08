// 原房间的二维独立传感器夹具。真值栅格仅由此可执行文件持有，Explorer 的输入始终是
// 新合成的 LaserScan 射线和里程计。理想定位、无轮滑，不能代替 Fortress 物理联测。
#include "autonomous_exploration/explorer.hpp"
#include <yaml-cpp/yaml.h>
#include <fstream>
#include <iomanip>
#include <iostream>

namespace {
using namespace ae;
// Reference 持有独立房间几何，为仿真读数和评价提供参照。
class Reference {
 public:
  explicit Reference(const std::filesystem::path& meta) {
    const auto spec = YAML::LoadFile(meta.string());
    const auto origin = spec["origin"];
    x0 = origin[0].as<double>();
    y0 = origin[1].as<double>();
    r = spec["resolution"].as<double>();
    if (origin[2].as<double>() != 0 || r <= 0)
      throw std::runtime_error("参考图几何无效");
    std::ifstream in(meta.parent_path() / spec["image"].as<std::string>(), std::ios::binary);
    std::string magic;
    int high;
    in >> magic >> w >> h >> high;
    in.get();
    if (!in || magic != "P5" || w <= 0 || h <= 0 || high != 255)
      throw std::runtime_error("PGM 格式无效");
    data.resize(static_cast<std::size_t>(w) * h);
    in.read(reinterpret_cast<char*>(data.data()), data.size());
    if (!in)
      throw std::runtime_error("PGM 数据缺失");
  }
  Cell cell(Point p) const {
    return {static_cast<int>(std::floor((p.x - x0) / r)), static_cast<int>(std::floor((p.y - y0) / r))};
  }
  bool free(Cell c) const {
    return c.x >= 0 && c.x < w && c.y >= 0 && c.y < h && data[(h - 1 - c.y) * w + c.x] == 254;
  }
  bool collides(Point p, double radius) const {
    Cell a = cell({p.x - radius, p.y - radius}), b = cell({p.x + radius, p.y + radius});
    for (int y = a.y; y <= b.y; ++y)
      for (int x = a.x; x <= b.x; ++x) {
        if (free({x, y}))
          continue;
        double dx = std::max(0., std::abs(p.x - (x0 + (x + .5) * r)) - r / 2);
        double dy = std::max(0., std::abs(p.y - (y0 + (y + .5) * r)) - r / 2);
        if (std::hypot(dx, dy) <= radius)
          return true;
      }
    return false;
  }
  double ray(Point p, double angle, double limit) const {
    const double dx = std::cos(angle), dy = std::sin(angle);
    const int sx = dx > 0 ? 1 : -1, sy = dy > 0 ? 1 : -1;
    Cell c = cell(p);
    const double tx = std::abs(dx) > 1e-12 ? r / std::abs(dx) : infinity;
    const double ty = std::abs(dy) > 1e-12 ? r / std::abs(dy) : infinity;
    double ax = std::isfinite(tx) ? (x0 + (c.x + (sx > 0)) * r - p.x) / dx : infinity;
    double ay = std::isfinite(ty) ? (y0 + (c.y + (sy > 0)) * r - p.y) / dy : infinity;
    double d = 0;
    while (d < limit && free(c)) {
      if (ax < ay) {
        d = ax;
        ax += tx;
        c.x += sx;
      } else {
        d = ay;
        ay += ty;
        c.y += sy;
      }
    }
    return std::clamp(d, 0., limit);
  }

 private:
  double x0{}, y0{}, r{};
  int w{}, h{};
  std::vector<unsigned char> data;
};
// 沿真值地图投射每条光束，只把生成的扫描交给探索器。
Scan scanAt(const Reference& ref, Pose pose, double t, double range) {
  Scan scan;
  scan.base = pose;
  scan.stamp = t;
  scan.reliable = true;
  const auto lidar = transform(pose, {.015, 0});
  for (int i = 0; i < 360; ++i) {
    const double angle = pose.yaw + i * pi / 180;
    const double d = ref.ray(lidar, angle, range);
    scan.rays.push_back({lidar, along(lidar, angle, d), angle, d, d < range ? Echo::Hit : Echo::Clear});
  }
  return scan;
}
}  // namespace
// 将快照输出放在指定目录，用固定起点比较状态、轨迹与可重复的终止条件。
int main(int argc, char** argv) {
  if (argc != 7) {
    std::cerr << "Usage: room_replay REFERENCE_DIR CONFIG.yaml START_X START_Y START_YAW OUTPUT_DIR\n";
    return 2;
  }
  using namespace ae;
  const std::filesystem::path refs(argv[1]), out(argv[6]);
  const auto params = YAML::LoadFile(argv[2])["autonomous_exploration"]["ros__parameters"];
  const Reference lidar(refs / "lidar_truth.yaml"), floor(refs / "body_truth.yaml");
  const Footprint body{.355, .2275};  // 已归档原 URDF 的外接包络
  Pose pose{{std::stod(argv[3]), std::stod(argv[4])}, std::stod(argv[5])};
  const Pose spawn = pose;
  if (floor.collides(pose.p, body.radius))
    throw std::runtime_error("夹具起点有碰撞");
  Config cfg;
#define AE_PARAM(type, name, value) cfg.name = params[#name].as<type>(cfg.name);
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  Explorer robot(cfg, body);
  std::filesystem::create_directories(out);
  std::ofstream truth(out / "truth.csv");
  truth.exceptions(std::ios::badbit | std::ios::failbit);
  truth << "x_m,y_m\n" << std::setprecision(12) << pose.p.x << ',' << pose.p.y << '\n';
  std::string why;
  Scan scan = scanAt(lidar, pose, 1, cfg.lidar_max_range);
  robot.ingest(scan);
  if (!robot.start(1, why)) {
    std::cerr << why << '\n';
    return 2;
  }
  Velocity speed;
  constexpr double dt = .05;
  constexpr int max_steps = 72000;  // 1 h 仿真时间上限，超时如实记为不完整
  int collisions = 0;
  for (int i = 1; i <= max_steps && !terminal(robot.state()); ++i) {
    const double t = 1 + i * dt;
    if (i % 2 == 0) {
      scan = scanAt(lidar, pose, t, cfg.lidar_max_range);
      robot.ingest(scan);
    }
    if (i % 3 == 0)
      robot.tick(t);
    auto u = control(robot.guidance(), pose, scan, body, cfg, speed, dt, speed.linear);
    if (u.emergency) {
      robot.emergency("合成激光紧停", true);
      break;
    }
    const Velocity requested = u.velocity;
    if (robot.guidance().active) {
      std::string reason;
#ifdef AE_BASELINE_CONTROL
      const bool safe =
          safelyStoppable(*robot.grid(), pose, cfg, speed, requested, speed.linear, t - scan.stamp);
#else
      const bool safe = limitBrakingSpeed(*robot.grid(), pose, cfg, speed, u.velocity, speed.linear,
                                          t - scan.stamp, dt, reason);
#endif
      if (!safe) {
#ifdef AE_BASELINE_CONTROL
        robot.requestSafetyReplan(t);
#else
        robot.requestSafetyReplan({t, t - scan.stamp, speed.linear, pose, speed, requested, reason});
#endif
        u.velocity = {};
      }
    }
    speed = u.velocity;
    pose.p = along(pose.p, pose.yaw + speed.angular * dt / 2, speed.linear * dt);
    pose.yaw = wrap(pose.yaw + speed.angular * dt);
    if (i % 2 == 0)
      truth << pose.p.x << ',' << pose.p.y << '\n';
    if (floor.collides(pose.p, body.radius)) {
      ++collisions;
      break;
    }
  }
  truth << pose.p.x << ',' << pose.p.y << '\n';
  truth.close();
  robot.save(out);
  YAML::Node reference_metrics;
  reference_metrics["collisions"] = collisions;
  reference_metrics["spawn_error_m"] = distance(pose.p, spawn.p);
  reference_metrics["true_final_yaw_error_rad"] = std::abs(wrap(pose.yaw - spawn.yaw));
  reference_metrics["termination"] =
      collisions
          ? "collision"
          : (terminal(robot.state())
                 ? "mission_terminal"
                 : (robot.state() == State::EmergencyStop ? "emergency_stop" : "fixture_time_limit"));
  std::ofstream independent(out / "truth_metrics.yaml");
  independent.exceptions(std::ios::badbit | std::ios::failbit);
  independent << reference_metrics << '\n';
  independent.close();
  std::cout << stateName(robot.state()) << " collisions=" << collisions
            << " distance_m=" << robot.statistics().distance
            << " elapsed_s=" << robot.statistics().elapsed << " reason=" << robot.reason() << '\n';
  // 闭环回归还用独立真值确认默认返航，不能只看管理器报告的状态。
  const bool reached_spawn =
      params["return_to_initial_node"].as<bool>(true) ||
      (distance(pose.p, spawn.p) <= cfg.goal_position_tolerance &&
       (!params["require_home_yaw"].as<bool>(true) ||
        std::abs(wrap(pose.yaw - spawn.yaw)) <= cfg.goal_yaw_tolerance));
  return robot.state() == State::Completed && !collisions && reached_spawn ? 0 : 1;
}
