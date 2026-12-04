#include "autonomous_exploration/explorer.hpp"
#include <gtest/gtest.h>
#include <yaml-cpp/yaml.h>
#include <fstream>
#include <sstream>

// 读取真实故障版本的原始证据、三值地图和故障时已变换的扫描。
// 用晚一个周期的同一扫描验证恢复兼容性；整个测试都没有 ROS 速度发布者。
TEST(Recovery, ArchivedBacktrackRetainsOwnerUntilPhysicalArrival) {
  using namespace ae;
  const std::filesystem::path dir(SAVED_SNAPSHOT);
  const auto summary = YAML::LoadFile((dir / "summary.yaml").string());
  const auto parameters = YAML::LoadFile((dir / "algorithm_parameters.yaml").string());
  Config cfg;
#define AE_PARAM(type, name, value) cfg.name = parameters[#name].as<type>(cfg.name);
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  const Footprint body{summary["footprint_width_m"].as<double>(),
                       summary["rotation_radius_m"].as<double>()};
  const auto pose = summary["robot_pose"];
  Scan scan;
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
  auto robot = Explorer::recover(cfg, body, dir, scan, scan.stamp);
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
