#include <gtest/gtest.h>
#include "autonomous_exploration/explorer.hpp"
#include <filesystem>
using namespace ae;
namespace {
// 统一给小型夹具设置栅格与车体尺寸，使测试只改变想验证的几何或时序条件。
Config config() {
  Config c;
  c.map_resolution = .1;
  c.map_cells = 64;
  c.branch_depth = .5;
  c.branch_range = 1.0;
  c.safety_margin = .02;
  c.emergency_clearance = .005;
  c.observation_range = .4;
  c.frontier_min_cells = 3;
  c.min_gain_area = .03;
  c.frontier_view_range = .5;
  c.validate();
  return c;
}
Footprint body() { return {.02, .02}; }
void clearRect(Grid& g, int x0, int y0, int x1, int y1) {
  Scan s;
  s.reliable = true;
  for (int y = y0; y <= y1; ++y)
    for (int x = x0; x <= x1; ++x) {
      auto p = g.point({x, y});
      s.rays.push_back({p, p, 0, 0, Echo::Clear});
    }
  g.integrate(s);
}
void obstacle(Grid& g, Cell c) {
  Scan s;
  s.reliable = true;
  auto p = g.point(c);
  s.rays.push_back({p, p, 0, 0, Echo::Hit});
  g.integrate(s);
}
}  // namespace
TEST(Grid, FlatFaceNearCellBoundarySurvivesExteriorGrazingRays) {
  const auto c = config();
  const Footprint footprint{0.30, 0.23};
  const Point origin{0.0, 0.025}, surface{0.99, 0.025}, interior{1.04, 0.025};
  Scan hits;
  hits.reliable = true;
  for (double y : {0.005, 0.025, 0.045}) {
    const Point end{surface.x, y};
    hits.rays.push_back({origin, end, bearing(origin, end), distance(origin, end), Echo::Hit});
  }
  Grid grid(c, footprint, origin);
  grid.integrate(hits);
  Scan passing;
  passing.reliable = true;
  passing.rays = {{{0.97, -0.25}, {0.97, 0.25}, pi / 2, 0.50, Echo::Clear}};
  for (int i = 0; i < 16; ++i)
    grid.integrate(passing);
  EXPECT_EQ(grid.at(grid.cell(surface)), Space::Free);
  EXPECT_EQ(grid.at(grid.cell(interior)), Space::Occupied);
  EXPECT_EQ(grid.at(grid.cell(Point{1.16, 0.025})), Space::Unknown);

  Grid edge(c, footprint, origin);
  hits.rays.front().echo = Echo::Invalid;
  edge.integrate(hits);
  EXPECT_EQ(edge.at(edge.cell(surface)), Space::Occupied);
  EXPECT_EQ(edge.at(edge.cell(interior)), Space::Unknown);
}
TEST(Grid, RayHitAndNoReturn) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  Scan s;
  s.reliable = true;
  Point p = g.point({20, 20}), end = g.point({25, 20});
  s.rays = {{p, end, 0, .5, Echo::Hit}, {p, g.point({20, 25}), pi / 2, .5, Echo::Clear}};
  g.integrate(s);
  EXPECT_EQ(g.at({22, 20}), Space::Free);
  EXPECT_EQ(g.at({25, 20}), Space::Occupied);
  EXPECT_EQ(g.at({20, 25}), Space::Free);
  EXPECT_EQ(g.at({26, 20}), Space::Unknown);
}
// 同一扫描内一束命中、另一束穿过同格时，墙的证据应保留。
TEST(Grid, HitDominatesCrossingFreeRayWithinOneScan) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  Scan s;
  s.reliable = true;
  s.rays = {{g.point({10, 10}), g.point({15, 10}), 0, .5, Echo::Hit},
            {g.point({15, 5}), g.point({15, 15}), pi / 2, 1, Echo::Clear}};
  g.integrate(s);
  EXPECT_EQ(g.at({15, 10}), Space::Occupied);
}
TEST(Navigation, RejectUnknownAndCornerCut) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 20, 20, 23, 23);
  obstacle(g, {21, 20});
  obstacle(g, {20, 21});
  EXPECT_FALSE(g.step({20, 20}, {21, 21}));
  EXPECT_FALSE(g.line(g.point({20, 20}), g.point({21, 21})));
  EXPECT_TRUE(plan(g, g.point({20, 20}), g.point({23, 23})).empty());
  EXPECT_TRUE(plan(g, g.point({22, 22}), g.point({30, 30})).empty());
}
TEST(Navigation, FindsDetourAroundWall) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 20, 20, 40, 40);
  for (int y = 20; y < 36; ++y)
    obstacle(g, {30, y});
  auto route = plan(g, g.point({25, 25}), g.point({35, 25}));
  ASSERT_GT(route.size(), 2u);
  for (std::size_t i = 1; i < route.size(); ++i)
    EXPECT_TRUE(g.line(route[i - 1], route[i]));
}
TEST(Navigation, ReobservationUsesSafeDifferentViewWithoutClaimingGoal) {
  auto c = config();
  c.safety_margin = .1;
  c.frontier_view_range = 1.0;
  c.validate();
  Grid g(c, {.2, .15}, {0, 0});
  clearRect(g, 5, 5, 58, 58);
  const Point start = g.point({22, 30}), goal = g.point({30, 30});
  obstacle(g, {30, 28});
  ASSERT_TRUE(planWithinTolerance(g, start, goal, c.goal_position_tolerance).empty());
  const auto route = planReobservation(g, start, goal, c);
  ASSERT_GT(route.size(), 1u);
  EXPECT_GT(distance(route.back(), goal), c.goal_position_tolerance);
  EXPECT_LE(distance(route.back(), goal), c.frontier_view_range);
  EXPECT_GE(std::abs(wrap(bearing(goal, route.back()) - bearing(goal, start))), pi / 4);
  EXPECT_TRUE(g.line(route.back(), goal, false));
  for (std::size_t i = 1; i < route.size(); ++i)
    EXPECT_TRUE(g.clearSegment(route[i - 1], route[i]));
}
TEST(Navigation, ReobservationRejectsUnobservedOrOccupiedGoal) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 10, 10, 25, 25);
  const Point start = g.point({20, 20});
  EXPECT_TRUE(planReobservation(g, start, g.point({40, 40}), c).empty());
  const Point occupied = g.point({24, 24});
  obstacle(g, {24, 24});
  EXPECT_TRUE(planReobservation(g, start, occupied, c).empty());
}
// 让机器人偏离格心，专门检查离散安全与实际连续足迹给出不同判定的情形。
TEST(Navigation, RejectsUnsafeContinuousPoseEvenWhenCellCenterIsSafe) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 10, 10, 50, 50);
  obstacle(g, {21, 20});
  Point pose = g.point({20, 20});
  pose.x += .03;
  ASSERT_TRUE(g.safe(g.cell(pose)));
  ASSERT_FALSE(g.clearFootprint(pose));
  const Point goal = g.point({18, 20});
  std::vector<Point> route{pose, goal};
  std::size_t next = 1;
  EXPECT_FALSE(g.line(pose, goal));
  EXPECT_FALSE(followRoute(g, route, next, {pose, 0}, c).active);
  PlanReport report;
  EXPECT_TRUE(planWithinTolerance(g, pose, goal, c.goal_position_tolerance, &report).empty());
  EXPECT_EQ(report.tested_candidates, 0);
  EXPECT_EQ(report.final_failure, "起点的实际足迹包含障碍物或未知区域");
}
TEST(Navigation, RejectsUnsafeSweptFootprintBetweenSafeEndpoints) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 10, 10, 50, 50);
  obstacle(g, {21, 21});
  Point a = g.point({19, 20}), b = g.point({22, 20});
  a.y += .045;
  b.y += .045;
  ASSERT_TRUE(g.clearFootprint(a));
  ASSERT_TRUE(g.clearFootprint(b));
  for (int x = 19; x <= 22; ++x)
    ASSERT_TRUE(g.safe({x, 20}));
  EXPECT_FALSE(g.clearSegment(a, b));
  EXPECT_FALSE(g.line(a, b));
}
// 分别改变地图龄期与剩余净空，验证速度候选能否安全制动。
TEST(Control, RequiresSafeBrakingSweepAndFreshMap) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 10, 10, 50, 50);
  obstacle(g, {30, 30});
  Point p = g.point({28, 30});
  p.x += .045;
  ASSERT_TRUE(g.clearFootprint(p));
  const Pose pose{p, 0};
  EXPECT_TRUE(safelyStoppable(g, pose, c, {}, {.01, 0}, 0, 0));
  EXPECT_FALSE(safelyStoppable(g, pose, c, {.15, 0}, {.15, 0}, .15, 0));
  EXPECT_FALSE(safelyStoppable(g, pose, c, {}, {}, 0, c.scan_timeout + .01));
  EXPECT_FALSE(safelyStoppable(g, pose, c, {}, {}, -.02, 0));
}
TEST(Frontier, ClustersAndRequiresReachableKnownView) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  clearRect(g, 20, 20, 40, 40);
  auto costs = travelCosts(g, g.point({30, 30}));
  auto f = frontiers(g, g.point({30, 30}), c, costs);
  ASSERT_FALSE(f.empty());
  ASSERT_TRUE(f.front().reachable);
  EXPECT_TRUE(g.safe(g.cell(f.front().view)));
  EXPECT_TRUE(std::isfinite(costs[g.index(g.cell(f.front().view))]));
}
// 一个口袋须同时缺少容纳车体的空间和可达观察视线，才可以判作封闭前沿。
TEST(Frontier, EnclosedPocketRequiresBothFootprintExclusionAndNoSensorView) {
  const auto c = config();
  struct Scenario { bool window, small_robot; };
  for (const auto [window, small_robot] : {Scenario{false, false}, {true, false}, {false, true}}) {
    // 用一圈占据格围住未知区域，在围栏内侧留一排已测自由格，
    // 形成表面上仍有新空间可探索的边界。
    SCOPED_TRACE(::testing::Message() << "window=" << window << " small_robot=" << small_robot);
    Grid grid(c, small_robot ? body() : Footprint{.35, .23}, {0, 0});
    clearRect(grid, 10, 10, 29, 45);
    clearRect(grid, 36, 10, 45, 45);
    clearRect(grid, 30, 10, 35, 27);
    clearRect(grid, 30, 33, 35, 45);
    for (int x = 30; x <= 35; ++x) {
      obstacle(grid, {x, 28});
      obstacle(grid, {x, 32});
    }
    for (int y = 29; y <= 31; ++y) {
      if (window && y == 30)
        clearRect(grid, 30, y, 30, y);
      else
        obstacle(grid, {30, y});
      obstacle(grid, {35, y});
    }
    clearRect(grid, 31, 29, 34, 29);
    const auto start = grid.point({20, 30});
    const auto found = frontiers(grid, start, c, travelCosts(grid, start));
    const auto pocket = std::find_if(found.begin(), found.end(),
                                     [](const Frontier& f) { return !f.touches_map_border; });
    ASSERT_NE(pocket, found.end());
    EXPECT_EQ(pocket->reachable, window);
    EXPECT_EQ(pocket->occluded_pocket, !window && !small_robot);
    EXPECT_EQ(grid.at({32, 30}), Space::Unknown);
  }
}
TEST(Topology, MatchingPersistenceAndCycles) {
  auto c = config();
  Topology t;
  Signature s;
  s.ranges.fill(2);
  int a = t.createNode({{0, 0}, 0}, -1, 1, s), b = t.createNode({{1, 0}, 0}, a, 2, s);
  EXPECT_EQ(t.match({{.1, 0}, 1}, s, c), a);
  Signature dissimilar = s;
  dissimilar.ranges.fill(.2);
  dissimilar.openings = 65535;
  EXPECT_EQ(t.match({{.1, 0}, 0}, dissimilar, c), -1);
  int e = t.addPath(a, {{.5, 0}, {1, 0}, 0, 1}, c);
  EXPECT_EQ(e, t.addPath(a, {{.6, .01}, {1, .01}, .01, 1}, c));
  t.connect(e, b);
  t.stack = {{a, -1}, {b, e}};
  t.record(e, {0, 0}, .01);
  t.record(e, {1, 0}, .01);
  EXPECT_TRUE(t.onStack(a));
  EXPECT_EQ(t.other(e, b), a);
  auto file = std::filesystem::temp_directory_path() / "exploration-test-topology.yaml";
  t.save(file);
  auto restored = Topology::load(file);
  std::filesystem::remove(file);
  ASSERT_EQ(restored.nodes.size(), 2u);
  ASSERT_EQ(restored.paths.size(), 1u);
  EXPECT_EQ(restored.other(e, b), a);
  EXPECT_TRUE(restored.onStack(b));
  EXPECT_DOUBLE_EQ(restored.paths[e].length, 1);
}
TEST(Control, StopsForObstacleAndInvalidScan) {
  Config c = config();
  Scan s;
  s.reliable = true;
  Guidance guide{true, {1, 0}, 1, {}};
  auto result = control(guide, {{0, 0}, 0}, s, body(), c, {}, .05);
  EXPECT_GT(result.velocity.linear, 0);
  s.rays.push_back({{0, 0}, {.02, 0}, 0, .02, Echo::Hit});
  result = control(guide, {{0, 0}, 0}, s, body(), c, {}, .05);
  EXPECT_TRUE(result.emergency);
  EXPECT_EQ(result.velocity.linear, 0);
  s.reliable = false;
  EXPECT_TRUE(control(guide, {{0, 0}, 0}, s, body(), c, {}, .05).emergency);
}
TEST(Explorer, StartPauseResumeAndStop) {
  auto c = config();
  Explorer explorer(c, body());
  Scan s;
  s.reliable = true;
  s.base = {{0, 0}, 0};
  s.stamp = 1;
  Grid g(c, body(), {0, 0});
  for (int y = 25; y < 40; ++y)
    for (int x = 25; x < 40; ++x) {
      auto p = g.point({x, y});
      s.rays.push_back({p, p, 0, 0, Echo::Clear});
    }
  explorer.ingest(s);
  std::string why;
  ASSERT_TRUE(explorer.start(1, why));
  EXPECT_EQ(explorer.state(), State::FindingNode);
  ASSERT_TRUE(explorer.pause(why));
  EXPECT_EQ(explorer.state(), State::Paused);
  ASSERT_TRUE(explorer.resume(why));
  EXPECT_EQ(explorer.state(), State::FindingNode);
  explorer.stop();
  EXPECT_EQ(explorer.state(), State::Incomplete);
}

#include "autonomous_exploration/sensors.hpp"

TEST(Sensors, DistinguishesClearHitInvalidAndBelowMinimum) {
  auto c = config();
  EXPECT_EQ(decodeRange(infinity, .12, 8, c).echo, Echo::Clear);
  EXPECT_EQ(decodeRange(-infinity, .12, 8, c).echo, Echo::Invalid);
  EXPECT_EQ(decodeRange(NAN, .12, 8, c).echo, Echo::Invalid);
  EXPECT_EQ(decodeRange(8.1, .12, 8, c).echo, Echo::Invalid);
  EXPECT_TRUE(decodeRange(.1, .12, 8, c).near);
  EXPECT_EQ(decodeRange(8, .12, 8, c).echo, Echo::Clear);
  c.max_range_is_clear = false;
  EXPECT_EQ(decodeRange(8, .12, 8, c).echo, Echo::Hit);
  c.lidar_max_range = 3;
  EXPECT_DOUBLE_EQ(decodeRange(5, .12, 8, c).range, 3);
  EXPECT_EQ(decodeRange(5, .12, 8, c).echo, Echo::Clear);
}
// 让航向跨过正负 π 的接缝，核对插值选取短弧。
TEST(Sensors, TimestampInterpolationAcrossHeadingSeam) {
  std::deque<TimedPose> poses{{2, {{1, 2}, pi - .1}}, {2.1, {{3, 2}, -pi + .1}}};
  auto mid = poseAt(poses, 2.05, .3);
  ASSERT_TRUE(mid);
  EXPECT_NEAR(mid->p.x, 2, 1e-8);
  EXPECT_NEAR(std::abs(mid->yaw), pi, 1e-8);
  EXPECT_FALSE(poseAt(poses, 1.9, .3));
  EXPECT_FALSE(poseAt(poses, 2.2, .3));
  EXPECT_FALSE(poseAt(poses, 2.05, .05));
}
TEST(Entrance, FindsPhysicalOpeningAcrossAngleSeamWithoutFrontiers) {
  Config c = config();
  c.branch_depth = .8;
  c.branch_range = 1.8;
  c.opening_jump = .3;
  Footprint b{.34, .2};
  Grid grid(c, b, {0, 0});
  clearRect(grid, 7, 7, 56, 56);
  Scan scan;
  scan.reliable = true;
  scan.base = {{0, 0}, 0};
  auto doorway = [&](double half) {
    scan.rays.clear();
    for (int i = 0; i < 360; ++i) {
      double a = -pi + i * 2 * pi / 360, d = pi - std::abs(a) < half ? 2.2 : .75;
      scan.rays.push_back({{0, 0}, along({0, 0}, a, d), a, d, Echo::Hit});
    }
    return detectEntrances(scan, grid, c);
  };
  auto wide = doorway(.45);
  ASSERT_EQ(wide.size(), 1u);
  EXPECT_NEAR(std::abs(wide[0].angle), pi, .025);
  EXPECT_GE(wide[0].width, b.width + 2 * c.safety_margin);
  EXPECT_TRUE(grid.line(scan.base.p, wide[0].goal));
  EXPECT_TRUE(doorway(.10).empty());
}
TEST(Topology, MergesConfirmedReverseOpeningAndPreservesOtherIDs) {
  Config c = config();
  Topology graph;
  Signature f;
  f.ranges.fill(2);
  int a = graph.createNode({{0, 0}, 0}, -1, 1, f);
  int b = graph.createNode({{1, 0}, pi}, a, 2, f);
  int outbound = graph.addPath(a, {{.5, 0}, {1, 0}, 0, .6}, c);
  int reverse = graph.addPath(b, {{.5, 0}, {0, 0}, pi, .6}, c);
  int side = graph.addPath(b, {{1, .5}, {1, 1}, pi / 2, .6}, c);
  graph.connect(outbound, b, &c);
  // 疑似反向开口仍未处理时，必须保留待探索路径。
  EXPECT_EQ(graph.paths.size(), 3u);
  EXPECT_EQ(graph.paths.at(reverse).state, PathState::Unexplored);
  graph.paths.at(reverse).state = PathState::Observed;
  graph.connect(outbound, b, &c);
  EXPECT_EQ(graph.paths.size(), 2u);
  EXPECT_EQ(graph.neighbors(a), std::vector<int>{b});
  EXPECT_EQ(graph.neighbors(b), std::vector<int>{a});
  EXPECT_EQ(graph.paths.at(side).from, b);
}
TEST(Grid, GrazingHitDoesNotClearWallBehindItsEndpoint) {
  auto c = config();
  Grid g(c, body(), {0, 0});
  const auto start = g.point({11, 30});
  Point edge = g.point({48, 30});
  edge.y += .05;
  Scan scan;
  scan.reliable = true;
  scan.rays = {{start, edge, bearing(start, edge), distance(start, edge), Echo::Hit}};
  g.integrate(scan);
  EXPECT_EQ(g.at({48, 31}), Space::Occupied);
  EXPECT_EQ(g.at({45, 31}), Space::Unknown);
  EXPECT_EQ(g.at({45, 30}), Space::Free);
}
TEST(Topology, ClosingLoopKeepsAncestorFrameAndNewPendingBranch) {
  auto cfg = config();
  Topology g;
  Signature s;
  s.ranges.fill(2);
  int a = g.createNode({{0, 0}, 0}, -1, 1, s), b = g.createNode({{1, 0}, 0}, a, 2, s);
  int c = g.createNode({{1, 1}, 0}, b, 3, s);
  g.stack.push_back({a, -1});
  int ab = g.newPath(a, {{.5, 0}, {1, 0}, 0, .6}), bc = g.newPath(b, {{1, .5}, {1, 1}, pi / 2, .6});
  EXPECT_TRUE(g.arriveVia(ab, b, cfg));
  EXPECT_TRUE(g.arriveVia(bc, c, cfg));
  int ca = g.newPath(c, {{.5, .5}, {0, 0}, -3 * pi / 4, .6});
  int observed = g.match({{.06, .02}, pi}, s, cfg);
  ASSERT_EQ(observed, a);
  EXPECT_FALSE(g.arriveVia(ca, observed, cfg));
  EXPECT_EQ(g.stack.size(), 3u);
  EXPECT_EQ(g.stack.back().node, c);
  EXPECT_EQ(g.other(ca, a), c);
  int side = g.addPath(a, {{-.5, 0}, {-1, 0}, pi, .6}, cfg);
  EXPECT_TRUE(g.hasPending(a));
  EXPECT_EQ(g.paths.at(side).state, PathState::Unexplored);
}
TEST(Navigation, KnownSubcellExitWithoutRelaxingMargin) {
  auto c = config();
  c.map_resolution = .05;
  c.safety_margin = .10;
  Grid g(c, {.355, .228}, {0, 0});
  clearRect(g, 6, 6, 57, 57);
  const Point center = g.point({30, 30});
  const Point actual{center.x + .02, center.y - .02};
  obstacle(g, {27, 36});
  ASSERT_FALSE(g.safe(g.cell(actual)));
  ASSERT_TRUE(g.clearFootprint(actual));
  auto route = plan(g, actual, g.point({42, 30}));
  ASSERT_GE(route.size(), 2u);
  EXPECT_TRUE(g.safeDeparture(actual, route[1]));
  EXPECT_TRUE(std::isfinite(travelCosts(g, actual)[g.index({42, 30})]));
  EXPECT_TRUE(plan(g, center, g.point({42, 30})).empty());
}
TEST(Topology, RetryDoesNotAddAnUntraveledDistance) {
  Topology graph;
  Signature f;
  graph.createNode({{0, 0}, 0}, -1, 1, f);
  int id = graph.newPath(0, {{1, 0}, {2, 0}, 0, 1});
  graph.beginAttempt(id, {0, 0});
  graph.record(id, {1, 0}, .01);
  graph.beginAttempt(id, {0, 0});
  graph.record(id, {.5, 0}, .01);
  EXPECT_DOUBLE_EQ(graph.paths.at(id).length, 1.5);
  EXPECT_EQ(graph.paths.at(id).attempt_starts, (std::vector<std::size_t>{0, 2}));
}
// 在历史目标容差边缘布置可达落点，防止规划器悄悄缩小允许范围。
TEST(Navigation, UsesEntireConfiguredToleranceForSafeReachableGoal) {
  Config c;
  c.map_cells = 128;
  Grid grid(c, {.355, .2275}, {0, 0});
  clearRect(grid, 4, 4, 123, 123);
  obstacle(grid, {75, 68});
  obstacle(grid, {76, 68});
  const Point middle = grid.point({70, 70});
  const Point target{middle.x - .00647636263782, middle.y - .01707345583439};
  const Point start = grid.point({70, 100});
  ASSERT_FALSE(grid.safe(grid.cell(target)));
  ASSERT_TRUE(plan(grid, start, target).empty());
  PlanReport report;
  const auto route = planWithinTolerance(grid, start, target, c.goal_position_tolerance, &report);
  ASSERT_FALSE(route.empty()) << report.final_failure;
  EXPECT_TRUE(report.used_tolerance);
  EXPECT_LT(distance(route.back(), target), c.goal_position_tolerance);
  EXPECT_GT(distance(route.back(), target), c.goal_position_tolerance - c.map_resolution / 4);
  EXPECT_TRUE(grid.clearFootprint(route.back()));
  for (std::size_t i = 1; i < route.size(); ++i)
    EXPECT_TRUE(grid.line(route[i - 1], route[i]));
}
// 构造安全点完全位于格心之间的例子，考查连续候选搜索。
TEST(Navigation, ReachesSafeContinuousGoalWhenNoGridCenterFitsTolerance) {
  Config c;
  c.map_cells = 128;
  Grid grid(c, {.355, .2275}, {0, 0});
  clearRect(grid, 4, 4, 123, 123);
  for (int x = 60; x <= 80; ++x)
    obstacle(grid, {x, 75});
  const Point wall = grid.point({70, 75});
  const Point target{wall.x - .003732318438952, wall.y - .259277122314374};
  const Point start = grid.point({70, 50});
  PlanReport report;
  const auto route = planWithinTolerance(grid, start, target, c.goal_position_tolerance, &report);
  ASSERT_FALSE(route.empty()) << report.final_failure;
  EXPECT_EQ(report.safe_candidates, 0);
  EXPECT_GT(report.continuous_candidates, 0);
  EXPECT_TRUE(report.used_continuous);
  EXPECT_LT(distance(route.back(), target), c.goal_position_tolerance);
  EXPECT_TRUE(grid.clearFootprint(route.back()));
  EXPECT_FALSE(grid.safe(grid.cell(route.back())));
  for (std::size_t i = 1; i < route.size(); ++i)
    EXPECT_TRUE(grid.clearSegment(route[i - 1], route[i]));
  ASSERT_GE(route.size(), 2u);
  const Point anchor = route[route.size() - 2];
  const Point near_goal{anchor.x * .1 + route.back().x * .9,
                        anchor.y * .1 + route.back().y * .9};
  ASSERT_TRUE(grid.clearFootprint(near_goal));
  std::size_t next = route.size() - 1;
  EXPECT_TRUE(followRoute(grid, route, next, {near_goal, 0}, c).active);
}
TEST(Navigation, ContinuousGoalDoesNotBypassDisconnectedSafetyMap) {
  Config c;
  c.map_cells = 128;
  Grid grid(c, {.355, .2275}, {0, 0});
  clearRect(grid, 4, 4, 123, 123);
  for (int x = 60; x <= 80; ++x)
    obstacle(grid, {x, 75});
  for (int x = 4; x <= 123; ++x)
    obstacle(grid, {x, 35});
  const Point wall = grid.point({70, 75});
  const Point target{wall.x - .003732318438952, wall.y - .259277122314374};
  PlanReport report;
  EXPECT_TRUE(planWithinTolerance(grid, grid.point({70, 20}), target,
                                  c.goal_position_tolerance, &report).empty());
  EXPECT_GT(report.continuous_candidates, 0);
  EXPECT_FALSE(report.used_continuous);
}
TEST(Navigation, UnsafeToleranceAreaNeverGeneratesARoute) {
  Config c;
  c.map_cells = 128;
  Grid grid(c, {.355, .2275}, {0, 0});
  clearRect(grid, 4, 4, 123, 123);
  obstacle(grid, {70, 70});
  PlanReport report;
  const auto route = planWithinTolerance(grid, grid.point({70, 100}), grid.point({70, 70}),
                                         c.goal_position_tolerance, &report);
  EXPECT_TRUE(route.empty());
  EXPECT_EQ(report.safe_candidates, 0);
  EXPECT_FALSE(report.final_failure.empty());
}
TEST(Grid, ExpandsBeforeIntegratingAndPreservesSafeWorldCells) {
  Config c = config();
  c.map_max_cells = 256;
  Grid grid(c, body(), {0, 0});
  clearRect(grid, 25, 25, 38, 38);
  const Point old_point = grid.point({30, 30});
  ASSERT_TRUE(grid.safe(grid.cell(old_point)));
  Scan scan;
  scan.reliable = true;
  scan.rays = {{{0, 0}, {4.5, 0}, 0, 4.5, Echo::Hit}};
  grid.integrate(scan);
  EXPECT_GT(grid.width(), c.map_cells);
  EXPECT_FALSE(grid.clipped());
  EXPECT_FALSE(grid.lastScanClipped());
  EXPECT_EQ(grid.at(grid.cell(old_point)), Space::Free);
  EXPECT_TRUE(grid.safe(grid.cell(old_point)));
  EXPECT_EQ(grid.at(grid.cell(Point{4.5, 0})), Space::Occupied);
}
TEST(Grid, ReportsClippingAtConfiguredExpansionLimit) {
  Config c = config();
  c.map_max_cells = c.map_cells;
  Grid grid(c, body(), {0, 0});
  Scan scan;
  scan.reliable = true;
  scan.rays = {{{0, 0}, {4.5, 0}, 0, 4.5, Echo::Clear}};
  grid.integrate(scan);
  EXPECT_EQ(grid.width(), c.map_cells);
  EXPECT_TRUE(grid.clipped());
  EXPECT_TRUE(grid.lastScanClipped());
}

// 车仍有前速时降低请求速度，核对制动条件是否继续使用实测值。
TEST(Control, SlowsACommandOnlyWhenMeasuredBrakingIsSafe) {
  auto cfg = config();
  Grid grid(cfg, body(), {0, 0});
  clearRect(grid, 10, 10, 50, 50);
  obstacle(grid, {30, 30});
  Point p = grid.point({28, 30});
  p.x += .045;
  const Pose pose{p, 0};
  Velocity requested{.15, .03};
  std::string why;
  ASSERT_FALSE(safelyStoppable(grid, pose, cfg, {}, requested, 0, .13));
  ASSERT_TRUE(limitBrakingSpeed(grid, pose, cfg, {}, requested, 0, .13, .05, why));
  EXPECT_GT(requested.linear, 0);
  EXPECT_LT(requested.linear, .15);
  EXPECT_TRUE(safelyStoppable(grid, pose, cfg, {}, requested, 0, .13));
  EXPECT_FALSE(limitBrakingSpeed(grid, pose, cfg, {.15, 0}, requested, .15, .13, .05, why));
  EXPECT_FALSE(why.empty());
}

TEST(Topology, WallSeparatesNearbyNodesWithTheSameSignature) {
  Config c = config();
  Grid grid(c, body(), {});
  clearRect(grid, 10, 10, 50, 50);
  obstacle(grid, {30, 30});
  Signature feature;
  feature.ranges.fill(2);
  Topology graph;
  const Pose west{grid.point({29, 30}), 0}, east{grid.point({31, 30}), pi};
  graph.createNode(west, -1, 1, feature);
  EXPECT_EQ(graph.match(east, feature, c, nullptr, &grid), -1);
  EXPECT_EQ(graph.match(west, feature, c, nullptr, &grid), 0);
}
TEST(Topology, SharesPendingPortalBetweenVisibleObservers) {
  Config c = config();
  Grid grid(c, body(), {});
  clearRect(grid, 10, 10, 50, 50);
  Signature feature;
  Topology graph;
  auto a = graph.createNode({{0, 0}, 0}, -1, 1, feature);
  auto b = graph.createNode({{.2, .05}, 0}, a, 2, feature);
  graph.stack = {{a, -1}};
  auto id = graph.addPath(a, {{.7, 0}, {1, 0}, 0, .6}, c, &grid);
  EXPECT_EQ(graph.addPath(b, {{.72, .02}, {1, .04}, .03, .62}, c, &grid), id);
  EXPECT_EQ(graph.paths.size(), 1u);
}
