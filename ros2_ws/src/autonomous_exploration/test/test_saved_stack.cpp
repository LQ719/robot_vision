#include "autonomous_exploration/explorer.hpp"
#include <gtest/gtest.h>
#include <yaml-cpp/yaml.h>
#include <fstream>
#include <sstream>

// 读取真实故障版本的原始证据、三值地图和故障时已变换的扫描。
// 用晚一个周期的同一扫描验证恢复兼容性；整个测试都没有 ROS 速度发布者。
namespace {
using namespace ae;
// 用保存的失败现场和扫描重建状态机，使修订后的程序面对同一个父节点目标。
void recoverArchive(Config& cfg, Scan& scan, std::unique_ptr<Explorer>& robot) {
  const std::filesystem::path dir(SAVED_SNAPSHOT);
  const auto summary = YAML::LoadFile((dir / "summary.yaml").string());
  const auto parameters = YAML::LoadFile((dir / "algorithm_parameters.yaml").string());
#define AE_PARAM(type, name, value) cfg.name = parameters[#name].as<type>(cfg.name);
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  const Footprint body{summary["footprint_width_m"].as<double>(),
                       summary["rotation_radius_m"].as<double>()};
  const auto pose = summary["robot_pose"];
  scan.base = {{pose["x"].as<double>(), pose["y"].as<double>()}, pose["yaw"].as<double>()};
  scan.stamp = summary["last_scan_stamp"].as<double>() + .1;
  scan.reliable = true;
  std::ifstream input(dir / "scan.csv");
  std::string line;
  ASSERT_TRUE(std::getline(input, line));
  while (std::getline(input, line)) {
    std::replace(line.begin(), line.end(), ',', ' ');
    std::istringstream row(line);
    Ray ray;
    std::string echo;
    int index;
    ASSERT_TRUE(row >> index >> ray.origin.x >> ray.origin.y >> ray.end.x >> ray.end.y >> ray.angle >>
                ray.range >> echo);
    ray.echo = echo == "HIT" ? Echo::Hit : (echo == "CLEAR" ? Echo::Clear : Echo::Invalid);
    scan.rays.push_back(ray);
  }
  ASSERT_EQ(scan.rays.size(), 360u);
  robot = Explorer::recover(cfg, body, dir, scan, scan.stamp);
}

// 回放途中只改变仿真时间与输入，检查物理到达前栈顶的所有者是否保持一致。
TEST(Recovery, ArchivedBacktrackRetainsOwnerUntilPhysicalArrival) {
  Config cfg;
  Scan scan;
  std::unique_ptr<Explorer> robot;
  ASSERT_NO_FATAL_FAILURE(recoverArchive(cfg, scan, robot));
  EXPECT_FALSE(robot->homePose());  // 原程序没有保存启动航向，不能补造。
  EXPECT_EQ(robot->state(), State::Planning);
  EXPECT_EQ(robot->activePath(), 22);
  robot->tick(scan.stamp);
  EXPECT_EQ(robot->state(), State::Backtracking);
  ASSERT_FALSE(robot->route().empty());
  ASSERT_EQ(robot->topology().stack.size(), 2u);
  EXPECT_EQ(robot->topology().stack.back().node, 16);
  EXPECT_EQ(robot->topology().paths.at(22).state, PathState::Exploring);
  for (int transfer : {15, 17, 19, 21, 22}) {
    const auto& path = robot->topology().paths.at(transfer);
    EXPECT_EQ(path.entrance_id, -1);
    EXPECT_FALSE(path.passable.has_value());
  }
  EXPECT_EQ(robot->topology().paths.at(0).entrance_id, 0);
  EXPECT_EQ(robot->trajectory().size(), robot->trajectoryPhases().size());
}

// 临时重观察路线的重试次数单独计数，原回溯目标仍需要之后抵达。
TEST(Recovery, InterruptedViewRouteRetainsViewUntilItsRetryBudgetExpires) {
  Config cfg;
  Scan scan;
  std::unique_ptr<Explorer> robot;
  ASSERT_NO_FATAL_FAILURE(recoverArchive(cfg, scan, robot));
  const Point parent = robot->target();
  // 模拟新障碍挨近历史节点。节点所在格仍是自由格，但整车无法在容差内停靠。
  const Point hit{parent.x + .15, parent.y};
  scan.rays = {{scan.base.p, hit, bearing(scan.base.p, hit), distance(scan.base.p, hit), Echo::Hit}};
  auto advance = [&](double dt) {
    scan.stamp += dt;
    robot->ingest(scan);
  };
  for (int i = 0; i < 10; ++i)
    advance(.1);
  ASSERT_FALSE(robot->grid()->clearFootprint(parent));
  for (int i = 0; i < cfg.max_path_retry; ++i) {
    advance(cfg.retry_delay + .1);
    robot->tick(scan.stamp);
  }
  ASSERT_TRUE(robot->reobserving());
  const Point view = robot->reobservationView().value();
  EXPECT_GT(distance(view, parent), cfg.goal_position_tolerance);
  auto brake = [&]() {
    BrakingEvent event;
    event.time = scan.stamp;
    event.pose = scan.base;
    event.reason = "测试视点路线中断";
    robot->requestSafetyReplan(event);
    EXPECT_EQ(robot->state(), State::Planning);
    advance(cfg.retry_delay + .1);
    robot->tick(scan.stamp);
  };
  for (int i = 0; i < cfg.max_path_retry; ++i) {
    brake();
    ASSERT_TRUE(robot->reobserving());
    ASSERT_FALSE(robot->route().empty());
    EXPECT_LT(distance(robot->route().back(), view), 1e-8);
  }
  brake();
  EXPECT_FALSE(robot->reobserving());
  EXPECT_EQ(robot->reobservationAttempts(), 1);
  for (int i = 1; i < cfg.max_path_retry; ++i) {
    advance(cfg.retry_delay + .1);
    robot->tick(scan.stamp);
  }
  EXPECT_EQ(robot->state(), State::Error);
  EXPECT_LT(distance(robot->target(), parent), 1e-8);
  ASSERT_EQ(robot->topology().stack.size(), 2u);
  EXPECT_EQ(robot->topology().stack.back().node, 16);
}
}  // namespace
