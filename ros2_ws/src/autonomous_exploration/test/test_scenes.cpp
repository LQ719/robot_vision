// 独立二维传感器闭环。墙、真值位姿和碰撞检测只存在于测试程序。
// 被测 Explorer 只收到按 360 束射线合成的扫描与带可控漂移的里程计。
#include <gtest/gtest.h>
#include "autonomous_exploration/explorer.hpp"
#include <cstdlib>
#include <fstream>
#include <unistd.h>
#include <iomanip>
#include <iostream>
#include <queue>
#include <sys/resource.h>
#include <yaml-cpp/yaml.h>

namespace {
using namespace ae;
struct Box {
  double x0, y0, x1, y1;
};
struct Scene {
  std::string name;
  Box bounds;
  Pose start;
  std::vector<Box> objects;
  double range, drift;
};
constexpr Footprint body{.32, .20};

double separation(Point p, Box b) {
  return std::hypot(std::max({b.x0 - p.x, 0., p.x - b.x1}), std::max({b.y0 - p.y, 0., p.y - b.y1}));
}
double clearance(const Scene& s, Point p) {
  double d = std::min({p.x - s.bounds.x0, s.bounds.x1 - p.x, p.y - s.bounds.y0, s.bounds.y1 - p.y});
  for (auto b : s.objects)
    d = std::min(d, separation(p, b));
  return d;
}

// slab 求射线与轴对齐长方体的首次相交距离，单位为米。
double raycast(const Scene& s, Point p, double angle) {
  const double x = std::cos(angle), y = std::sin(angle);
  const auto interval = [](double v, double d, double lo, double hi) {
    if (std::abs(d) < 1e-12)
      return (lo <= v && v <= hi) ? std::pair{-infinity, infinity} : std::pair{infinity, -infinity};
    double a = (lo - v) / d, b = (hi - v) / d;
    return std::pair{std::min(a, b), std::max(a, b)};
  };
  auto intersect = [&](Box b) {
    auto a = interval(p.x, x, b.x0, b.x1), c = interval(p.y, y, b.y0, b.y1);
    return std::pair{std::max(a.first, c.first), std::min(a.second, c.second)};
  };
  double best = intersect(s.bounds).second;
  for (Box b : s.objects) {
    const auto hit = intersect(b);
    if (hit.first >= 0 && hit.first <= hit.second)
      best = std::min(best, hit.first);
  }
  return best;
}

// 从二维参考场景生成激光端点，车辆真值和送入算法的里程计可以分别设置。
Scan scanAt(const Scene& scene, Pose truth, Pose odom, double stamp) {
  Scan scan;
  scan.reliable = true;
  scan.base = odom;
  scan.stamp = stamp;
  const Point sensor = transform(truth, {.06, 0}), sensor_odom = transform(odom, {.06, 0});
  for (int i = 0; i < 360; ++i) {
    const double local = -pi + 2 * pi * i / 360, angle = odom.yaw + local;
    const double hit = raycast(scene, sensor, truth.yaw + local);
    const double d = std::min(hit, scene.range);
    scan.rays.push_back({sensor_odom, along(sensor_odom, angle, d), angle, d,
                         hit <= scene.range ? Echo::Hit : Echo::Clear});
  }
  return scan;
}

struct Coverage {
  int visible{}, mapped{}, hidden{}, inaccessible{};
};
// 用独立场景几何统计哪些位置真正可达，避免探索器用自己的地图给自己打分。
Coverage evaluate(const Scene& s, const Grid& grid) {
  // 评价栅格覆盖整个真值场景，即使被测地图尺寸不足，分母也不能缩小。
  const double r = grid.resolution();
  const Cell lo = grid.cell({s.bounds.x0, s.bounds.y0});
  const int nx = static_cast<int>(std::ceil((s.bounds.x1 - grid.point(lo).x) / r)) + 1;
  const int ny = static_cast<int>(std::ceil((s.bounds.y1 - grid.point(lo).y) / r)) + 1;
  auto cell = [&](int i) { return Cell{lo.x + i % nx, lo.y + i / nx}; };
  std::vector<char> reached(nx * ny);
  const Cell spawn = grid.cell(s.start.p);
  std::vector<int> queue{(spawn.y - lo.y) * nx + spawn.x - lo.x};
  reached[queue[0]] = 1;
  for (std::size_t k = 0; k < queue.size(); ++k) {
    int x = queue[k] % nx, y = queue[k] / nx;
    for (Cell o : std::array<Cell, 4>{{{1, 0}, {-1, 0}, {0, -1}, {0, 1}}}) {
      int xx = x + o.x, yy = y + o.y;
      if (xx < 0 || yy < 0 || xx >= nx || yy >= ny)
        continue;
      int n = yy * nx + xx;
      if (reached[n] || clearance(s, grid.point(cell(n))) <= body.radius)
        continue;
      reached[n] = 1;
      queue.push_back(n);
    }
  }
  Coverage result;
  for (int i = 0; i < nx * ny; ++i) {
    Point p = grid.point(cell(i));
    if (clearance(s, p) <= 0)
      continue;
    bool visible = reached[i];
    if (!visible) {
      ++result.inaccessible;
      for (int id : queue) {
        Point v = grid.point(cell(id));
        double d = distance(p, v);
        if (d <= s.range && raycast(s, v, bearing(v, p)) >= d) {
          visible = true;
          break;
        }
      }
    }
    if (visible) {
      ++result.visible;
      result.mapped += grid.at(cell(i)) == Space::Free;
    } else
      ++result.hidden;
  }
  return result;
}

const std::vector<Scene> scenes{
    {"room", {-2, -1.6, 2, 1.6}, {{0, 0}, 0}, {}, 8, 0},
    {"survey", {-2, -1.6, 2, 1.6}, {{0, 0}, 0}, {}, 8, 0},
    {"table_views", {-3.8, -2.9, 3.8, 2.9}, {{-.7, .5}, 0}, {}, 8, 0},
    {"external_rooms", {-3, -2, 3, 2}, {{-1.8, -.9}, 0},
     {{-.08, -2, .08, -.5}, {-.08, .5, .08, 2}}, 3, 0},
    {"external_survey", {-3, -2, 3, 2}, {{-1.8, -.9}, 0},
     {{-.08, -2, .08, -.5}, {-.08, .5, .08, 2}}, 3, 0},
    {"rooms", {-3, -2, 3, 2}, {{-1.8, -.9}, 0}, {{-.08, -2, .08, -.5}, {-.08, .5, .08, 2}}, 3, 0},
    {"junction",
     {-3, -2, 3, 2},
     {{-2.35, 0}, 0},
     {{-3, .60, -.55, 2}, {.55, .60, 3, 2}, {-3, -2, -.55, -.60}, {.55, -2, 3, -.60}},
     2.5,
     0},
    {"ring", {-2.8, -2.1, 2.8, 2.1}, {{-1.95, -1.4}, 0}, {{-1.4, -.7, 1.4, .7}}, 2.7, 0},
    {"furniture",
     {-2.7, -2, 2.7, 2},
     {{-1.9, -1.35}, .2},
     {{-.65, -.5, .55, .35}, {.8, .7, 1.5, 1.45}, {-1.6, .3, -1.25, .65}, {1.35, -1.5, 1.7, -1.1}},
     3.5,
     0},
    {"narrow",
     {-2.5, -1.25, 2.5, 1.25},
     {{-1.75, 0}, 0},
     {{-.1, -1.25, .1, -.38}, {-.1, .38, .1, 1.25}},
     2.4,
     0},
    {"sealed",
     {-2.5, -1.25, 2.5, 1.25},
     {{-1.75, 0}, 0},
     {{-.1, -1.25, .1, -.11}, {-.1, .11, .1, 1.25}},
     2.4,
     0},
    {"drift", {-3, -2, 3, 2}, {{-1.8, -.9}, 0}, {{-.08, -2, .08, -.5}, {-.08, .5, .08, 2}}, 3, .003},
    {"open", {-2.2, -1.65, 2.2, 1.65}, {{0, 0}, 0}, {}, 1.6, 0},
    {"bounded", {-5, -5, 5, 5}, {{0, 0}, 0}, {}, 8, 0}};

class SceneTest : public testing::TestWithParam<Scene> {};
// 离线闭环把算法给出的速度积分成新姿态，再由场景产生下一帧扫描。
TEST_P(SceneTest, SensorOnlyClosedLoop) {
  const Scene scene = GetParam();
  Config cfg;
  cfg.use_slam = scene.name == "external_rooms" || scene.name == "external_survey";
  cfg.map_cells = scene.name == "bounded" ? 96 : 256;
  cfg.visual_survey = scene.name == "survey" || scene.name == "table_views" ||
                      scene.name == "external_survey";
  if (scene.name == "table_views" || scene.name == "external_survey")
    cfg.visual_station_radius = 2.15;
  if (scene.name == "bounded")
    cfg.map_max_cells = cfg.map_cells;  // 显式模拟达到地图上限的故障场景。
  cfg.lidar_max_range = scene.range;
  cfg.branch_range = std::min(cfg.branch_range, scene.range);
  Explorer robot(cfg, body);
  Pose truth = scene.start, odom = truth;
  std::string why;
  Velocity speed;
  int collisions = 0;
  // 测试夹具只把传感器生成的三值数据交给外部地图接口，不向规划器提供场景几何。
  std::unique_ptr<Grid> fixture;
  std::shared_ptr<Grid> packet;
  Anchors vertices{{0, odom.p}};
  bool recovered = false;
  auto ingest = [&](Scan scan, int step, double length) {
    if (cfg.use_slam) {
      if (!fixture) fixture = std::make_unique<Grid>(cfg, body, odom.p);
      fixture->integrate(scan);
      if (step % 10 == 0) {
        vertices[step/10] = odom.p;
        packet = Grid::fromOccupancy(cfg,body,fixture->width(),fixture->height(),
            fixture->resolution(),{fixture->origin(),0},fixture->data(),step+1,scan.stamp);
        robot.setSlamMap(packet,vertices);
      }
      scan.local = LocalMotion{odom,length};
    }
    robot.ingest(scan);
  };
  ingest(scanAt(scene, truth, odom, 1),0,0);
  ASSERT_TRUE(robot.start(1, why)) << why;
  const Point semantic_table{.25, .15};
  if (scene.name == "table_views")
    robot.observeTableCentres({semantic_table});
  int completed_sweeps = 0;
  std::vector<Point> distant_sweeps;
  const auto wall = std::chrono::steady_clock::now();
  const auto cpu = std::clock();
  State prev = robot.state();
  int depth = 0;
  double traveled = 0;
  const Point true_home = truth.p;
  for (int i = 1; i <= 24000 && !terminal(robot.state()); ++i) {
    const double t = 1 + i * .05;
    auto scan = scanAt(scene, truth, odom, t);
    if (i % 2 == 0) {
      ingest(scan,i,traveled);
      if (cfg.use_slam && !recovered && robot.state() == State::Backtracking &&
          robot.topology().stack.size() >= 2 && distance(robot.target(),odom.p) > .5) {
        const auto dir = std::filesystem::temp_directory_path()/("slam-stack-"+std::to_string(getpid()));
        ASSERT_TRUE(robot.pause(why));
        robot.save(dir);
        auto meta = YAML::LoadFile((dir/"summary.yaml").string());
        meta["fixed_frame"] = "map";
        meta["base_frame"] = "base_link";
        meta["odom_frame"] = "odom";
        std::ofstream(dir/"summary.yaml") << meta;
        scan.local = LocalMotion{odom,traveled};
        scan.stamp += .01;
        EXPECT_THROW(Explorer::recover(cfg,body,dir,scan,scan.stamp,packet,{{0,{99,0}}}),
                     std::invalid_argument);
        auto restored = Explorer::recover(cfg,body,dir,scan,scan.stamp,packet,vertices);
        auto depth = restored->topology().stack.size();
        auto jump = scan;
        jump.base.p = robot.target();
        jump.stamp += .1;
        restored->ingest(jump);
        restored->tick(jump.stamp);
        EXPECT_TRUE(restored->awaitingCorrection());
        EXPECT_EQ(restored->topology().stack.size(),depth);
        EXPECT_FALSE(restored->guidance().active);
        auto next = Grid::fromOccupancy(cfg,body,packet->width(),packet->height(),packet->resolution(),
            {packet->origin(),0},packet->data(),packet->revision()+1,jump.stamp);
        restored->setSlamMap(std::move(next),vertices);
        for(int k=0;k<6;++k) {
          jump.stamp += .2;
          restored->ingest(jump);
          restored->tick(jump.stamp);
        }
        EXPECT_EQ(restored->state(),State::EmergencyStop);
        EXPECT_EQ(restored->topology().stack.size(),depth);
        EXPECT_NEAR(restored->statistics().distance,robot.statistics().distance,1e-6);
        std::filesystem::remove_all(dir);
        ASSERT_TRUE(robot.resume(why));
        recovered = true;
      }
    }
    if (i % 3 == 0)
      robot.tick(t);
    if (robot.statistics().visual_stations > completed_sweeps) {
      completed_sweeps = robot.statistics().visual_stations;
      const auto range = distance(odom.p, semantic_table);
      if (range > 2.1 && range < 3.5)
        distant_sweeps.push_back(odom.p);
    }
    depth = std::max(depth, static_cast<int>(robot.topology().stack.size()));
    if (std::getenv("AE_TRACE") && prev != robot.state()) {
      std::cerr << t << " " << stateName(robot.state()) << " xy " << odom.p.x << " " << odom.p.y
                << " target " << robot.target().x << " " << robot.target().y << " " << robot.reason()
                << "\n";
    }
    prev = robot.state();
    auto u = control(robot.guidance(), odom, scan, body, cfg, speed, .05, speed.linear);
    if (u.emergency) {
      robot.emergency("测试中的激光紧停", true);
      break;
    }
    // 与 ROS 控制回调使用同一制动判据、实测速度和最近投图时间。
    std::string rejection;
    const Velocity requested = u.velocity;
    if (robot.guidance().active &&
        !limitBrakingSpeed(*robot.grid(), odom, cfg, speed, u.velocity, speed.linear,
                           t - robot.lastScanStamp(), .05, rejection)) {
      robot.requestSafetyReplan(
          {t, t - robot.lastScanStamp(), speed.linear, odom, speed, requested, rejection});
      u.velocity = {};
    }
    speed = u.velocity;
    const double d = speed.linear * .05, turn = speed.angular * .05;
    truth.p = along(truth.p, truth.yaw + turn / 2, d);
    truth.yaw = wrap(truth.yaw + turn);
    odom.p = along(odom.p, odom.yaw + turn / 2, d * (1 + scene.drift));
    odom.yaw = wrap(odom.yaw + turn);
    traveled += d;
    if (clearance(scene, truth.p) < body.radius) {
      ++collisions;
      break;
    }
  }
  auto end = std::chrono::steady_clock::now();
  double wall_s = std::chrono::duration<double>(end - wall).count();
  double cpu_pct = (std::clock() - cpu) * 100. / CLOCKS_PER_SEC / wall_s;
  struct rusage usage {};
  getrusage(RUSAGE_SELF, &usage);
  if (const char* dir = std::getenv("AE_ARTIFACT_DIR"))
    robot.save(std::filesystem::path(dir) / scene.name);
  const auto cov = evaluate(scene, *robot.grid());
  auto& stats = robot.statistics();
  const auto& g = robot.topology();
  const double fraction = static_cast<double>(cov.mapped) / cov.visible;
  const double error = distance(truth.p, true_home);
  std::cout << "METRIC " << std::setprecision(5) << scene.name << ',' << stateName(robot.state()) << ','
            << stats.elapsed << ',' << traveled << ',' << stats.backtrack_distance << ','
            << g.nodes.size() << ',' << g.paths.size() << ',' << g.matches << ',' << stats.backtracks
            << ',' << stats.plans << ',' << stats.obstacle_stops << ',' << collisions << ','
            << cov.mapped << ',' << cov.visible << ',' << cov.hidden << ',' << cov.inaccessible << ','
            << error << ',' << cpu_pct << ',' << usage.ru_maxrss << ',' << stats.frontier_visits << ','
            << depth << ',' << robot.reason() << "\n";
  EXPECT_EQ(collisions, 0);
  if (scene.name == "bounded" || scene.name == "sealed")
    EXPECT_EQ(robot.state(), State::Incomplete) << robot.reason();
  else {
    EXPECT_EQ(robot.state(), State::Completed) << robot.reason();
    EXPECT_GT(fraction, .90);
    for (const auto& node : g.nodes)
      EXPECT_TRUE(node.complete) << "正常结束后仍有未完成的观察节点 N" << node.id;
  }
  EXPECT_TRUE(stats.home_error.has_value());
  EXPECT_LE(error, cfg.goal_position_tolerance + .04);
  if (cfg.visual_survey) {
    EXPECT_GE(stats.visual_stations, 2);
    EXPECT_GT(stats.visual_distance, .5);
    EXPECT_LE(completed_sweeps + stats.visual_skipped, cfg.visual_station_limit);
    if (scene.name == "table_views") {
      // 近邻补拍需保留足够的三角测量基线，同时避免旧版的逐扇区绕行。
      EXPECT_LT(stats.visual_stations, 14);
      EXPECT_LT(stats.visual_distance, 27.);
      ASSERT_GE(distant_sweeps.size(), 3u);
      EXPECT_TRUE(std::any_of(distant_sweeps.begin(), distant_sweeps.end(), [&](Point p) {
        return distance(p, distant_sweeps.front()) > 2.0;
      }));
    }
  } else {
    EXPECT_EQ(stats.visual_stations, 0);
    EXPECT_DOUBLE_EQ(stats.visual_distance, 0.);
  }
  if (scene.name == "open") {
    EXPECT_GT(stats.frontier_visits, 0);
  }
  if (scene.name == "ring") {
    ASSERT_EQ(g.stack.size(), 1u);
    EXPECT_EQ(g.stack.front().entered, -1);
    EXPECT_TRUE(g.nodes.at(g.stack.front().node).complete);
  }
  if (scene.name == "bounded") {
    EXPECT_LT(fraction, .40);
  }
  if (cfg.use_slam) { EXPECT_TRUE(recovered); }
  if (cfg.use_slam || scene.name == "rooms" || scene.name == "ring" || scene.name == "junction") {
    EXPECT_GE(depth, 2);
    EXPECT_GT(stats.backtracks, 0);
  }
}
// 起点和首观察节点刻意设为不同位置，检验返航按配置回到正确目标。
TEST(Home, KeepsStartAndObservationPosesIndependent) {
  Scene scene = scenes.front();
  scene.start = {{-1.45, -.90}, .75};
  for (bool use_node : {false, true}) {
    Config cfg;
    cfg.map_cells = 128;
    cfg.clearance_weight = 4;
    cfg.distance_weight = 0;
    cfg.return_to_initial_node = use_node;
    Explorer robot(cfg, body);
    Pose pose = scene.start;
    Velocity speed;
    std::string why;
    robot.ingest(scanAt(scene, pose, pose, 1));
    ASSERT_TRUE(robot.start(1, why)) << why;
    int final_checks = 0;
    for (int i = 1; i < 6000 && !terminal(robot.state()); ++i) {
      const double t = 1 + i * .05;
      auto scan = scanAt(scene, pose, pose, t);
      robot.ingest(scan);
      robot.tick(t);
      if (robot.state() == State::CheckingFrontier) {
        const State before = robot.state();
        robot.tick(t);
        if (robot.state() == before) {
          const auto count = robot.statistics().plans;
          for (int j = 0; j < cfg.frontier_confirmations; ++j) robot.tick(t);
          EXPECT_EQ(robot.statistics().plans, count);
          EXPECT_EQ(robot.state(), before);
        }
        ++final_checks;
      }
      auto cmd = control(robot.guidance(), pose, scan, body, cfg, speed, .05, speed.linear);
      ASSERT_FALSE(cmd.emergency);
      ASSERT_TRUE(
          limitBrakingSpeed(*robot.grid(), pose, cfg, speed, cmd.velocity, speed.linear, 0, .05, why));
      speed = cmd.velocity;
      pose.p = along(pose.p, pose.yaw + speed.angular * .025, speed.linear * .05);
      pose.yaw = wrap(pose.yaw + speed.angular * .05);
    }
    ASSERT_EQ(robot.state(), State::Completed) << robot.reason();
    ASSERT_TRUE(robot.homePose());
    EXPECT_NEAR(distance(scene.start.p, robot.homePose()->p), 0, 1e-9);
    const auto n0 = robot.topology().nodes.at(0).pose;
    ASSERT_GT(distance(n0.p, scene.start.p), 2 * cfg.goal_position_tolerance);
    EXPECT_LE(distance(pose.p, use_node ? n0.p : scene.start.p), cfg.goal_position_tolerance);
    EXPECT_LE(std::abs(wrap(pose.yaw - (use_node ? n0.yaw : scene.start.yaw))), cfg.goal_yaw_tolerance);
    EXPECT_GE(final_checks, cfg.frontier_confirmations);
    const auto& m = robot.statistics();
    EXPECT_NEAR(m.distance,
                m.dfs_distance + m.backtrack_distance + m.frontier_distance + m.home_distance, 1e-7);
  }
}
INSTANTIATE_TEST_SUITE_P(Indoor, SceneTest, testing::ValuesIn(scenes),
                         [](const testing::TestParamInfo<Scene>& info) { return info.param.name; });
}  // namespace

// 让规划有路但机器人卡住，确认 DFS 不会因为已经发过引导就弹栈。
TEST(Backtrack, AStuckRobotDoesNotPopAnUnconfirmedParent) {
  const auto room = std::find_if(scenes.begin(), scenes.end(),
                                 [](const Scene& scene) { return scene.name == "rooms"; });
  ASSERT_NE(room, scenes.end());
  const Scene& scene = *room;
  Config cfg;
  cfg.map_cells = 256;
  cfg.lidar_max_range = scene.range;
  Explorer robot(cfg, body);
  Pose pose = scene.start;
  Velocity previous;
  auto scan = scanAt(scene, pose, pose, 1);
  robot.ingest(scan);
  std::string reason;
  ASSERT_TRUE(robot.start(1, reason)) << reason;
  int depth = 0, edge = -1, plans_before = 0;
  for (int i = 1; i < 8000 && !terminal(robot.state()); ++i) {
    double t = 1 + i * .1;
    scan = scanAt(scene, pose, pose, t);
    robot.ingest(scan);
    robot.tick(t);
    if (!depth && robot.state() == State::Backtracking && robot.topology().stack.size() > 1) {
      depth = static_cast<int>(robot.topology().stack.size());
      edge = robot.topology().stack.back().entered;
      plans_before = robot.statistics().plans;
    }
    if (depth)
      continue;  // 轮子在回溯途中卡住，里程计和扫描保持新鲜。
    previous = control(robot.guidance(), pose, scan, body, cfg, previous, .1).velocity;
    pose.p = along(pose.p, pose.yaw + previous.angular * .05, previous.linear * .1);
    pose.yaw = wrap(pose.yaw + previous.angular * .1);
  }
  ASSERT_GT(depth, 1);
  EXPECT_EQ(robot.state(), State::Error);
  EXPECT_EQ(static_cast<int>(robot.topology().stack.size()), depth);
  EXPECT_EQ(robot.topology().paths.at(edge).state, PathState::Exploring);
  EXPECT_EQ(robot.statistics().plans - plans_before, cfg.max_path_retry - 1);
  EXPECT_FALSE(robot.guidance().active);
  const auto dir = std::filesystem::temp_directory_path() /
                   ("exploration-stuck-" +
                    std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
  robot.save(dir);
  auto summary = YAML::LoadFile((dir / "summary.yaml").string());
  EXPECT_EQ(summary["last_failure"]["motion"].as<std::string>(), "BACKTRACK");
  EXPECT_EQ(summary["last_failure"]["stack_depth"].as<int>(), depth);
  EXPECT_EQ(summary["dfs_stack"].size(), static_cast<std::size_t>(depth));
  EXPECT_TRUE(summary["last_failure"]["goal_x"]);
  EXPECT_TRUE(summary["last_failure"]["robot_y"]);
  EXPECT_TRUE(std::filesystem::exists(dir / "map.pgm"));
  EXPECT_TRUE(std::filesystem::exists(dir / "map_odds.bin"));
  EXPECT_TRUE(std::filesystem::exists(dir / "topology.yaml"));
  EXPECT_TRUE(std::filesystem::exists(dir / "scan.csv"));
  const auto parameters = YAML::LoadFile((dir / "algorithm_parameters.yaml").string());
  EXPECT_DOUBLE_EQ(parameters["safety_margin"].as<double>(), cfg.safety_margin);
  YAML::Node event;
  event["time"] = scan.stamp;
  event["robot_x"] = pose.p.x;
  event["robot_y"] = pose.p.y;
  event["robot_yaw"] = pose.yaw;
  event["goal_x"] = robot.target().x;
  event["goal_y"] = robot.target().y;
  event["selected_x"] = robot.target().x;
  event["selected_y"] = robot.target().y;
  event["motion"] = "BACKTRACK";
  event["attempt"] = 1;
  event["planned"] = false;
  event["direct_failure"] = "历史事件";
  event["final_failure"] = "历史原因";
  event["safe_candidates"] = 0;
  event["tested_candidates"] = 0;
  event["continuous_candidates"] = 43;
  event["used_tolerance"] = false;
  event["used_continuous"] = true;
  const auto previous_events = summary["planning_events"].size();
  summary["planning_events"].push_back(event);
  {
    std::ofstream out(dir / "summary.yaml");
    out << summary;
  }
  Scan fresh = scan;
  fresh.stamp += .1;
  auto restored = Explorer::recover(cfg, body, dir, fresh, fresh.stamp + .01);
  EXPECT_EQ(restored->state(), State::Planning);
  EXPECT_EQ(static_cast<int>(restored->topology().stack.size()), depth);
  EXPECT_EQ(restored->topology().paths.at(edge).state, PathState::Exploring);
  EXPECT_NEAR(distance(restored->target(), robot.target()), 0, 1e-9);
  const auto resaved = dir / "restored";
  restored->save(resaved);
  const auto resaved_summary = YAML::LoadFile((resaved / "summary.yaml").string());
  ASSERT_EQ(resaved_summary["planning_events"].size(), previous_events + 1);
  EXPECT_EQ(resaved_summary["planning_events"][previous_events]["final_failure"].as<std::string>(),
            "历史原因");
  EXPECT_EQ(resaved_summary["planning_events"][previous_events]["continuous_candidates"].as<int>(), 43);
  EXPECT_TRUE(resaved_summary["planning_events"][previous_events]["used_continuous"].as<bool>());
  Scan moved = fresh;
  moved.base.p.x += cfg.goal_position_tolerance + .01;
  EXPECT_THROW(Explorer::recover(cfg, body, dir, moved, moved.stamp + .01), std::invalid_argument);
  EXPECT_THROW(Explorer::recover(cfg, body, dir, scan, scan.stamp + .01), std::invalid_argument);
  {
    std::ofstream corrupt(dir / "map_odds.bin", std::ios::binary | std::ios::app);
    corrupt.put('x');
  }
  EXPECT_THROW(Explorer::recover(cfg, body, dir, fresh, fresh.stamp + .01), std::invalid_argument);
  std::filesystem::remove_all(dir);
}
