#include "autonomous_exploration/explorer.hpp"
#include <gtest/gtest.h>
#include <fstream>
#include <unistd.h>
using namespace ae;
namespace {
constexpr Footprint body{.30, .23};
using Cells = std::vector<std::int8_t>;
std::unique_ptr<Grid> makeMap(Cells cells, int w=100, int h=64,
                              Pose origin={{-2.5,-1.6},0}, unsigned rev=1, double r=.05) {
  return Grid::fromOccupancy(Config{}, body, w, h, r, origin, cells, rev, 1.+rev);
}
TEST(SlamMap, RectangleRotationInflationAndExport) {
  Cells cells(35*61,0);
  cells[60*35+2] = -1;
  cells[20*35+16] = 100;
  cells[20*35+17] = 50;
  const auto g = makeMap(cells,35,61,{{-2,-4},.51},5,.1);
  EXPECT_EQ(g->count(), 35*61);
  EXPECT_EQ(g->revision(),5u);
  EXPECT_EQ(g->known(),g->count()-2);
  EXPECT_EQ(g->at({17,20}),Space::Unknown);
  EXPECT_EQ(g->at({16,20}),Space::Occupied);
  EXPECT_EQ(g->at({35,30}),Space::Unknown);
  for(int i=0;i<g->count();++i) {
    auto c = g->cell(i);
    EXPECT_EQ(g->index(g->cell(g->point(c))),i);
    EXPECT_EQ(g->safe(c), g->clearFootprint(g->point(c)));
  }
  EXPECT_FALSE(g->clearSegment(g->point({5,18}),g->point({28,18})));
  EXPECT_TRUE(g->line(g->point({5,12}),g->point({28,12})));
  EXPECT_THROW(g->integrate({}),std::logic_error);
  const auto dir=std::filesystem::temp_directory_path()/("slam-grid-"+std::to_string(getpid()));
  std::filesystem::create_directory(dir);
  g->save(dir);
  EXPECT_FALSE(std::filesystem::exists(dir/"map_odds.bin"));
  std::ifstream pgm(dir/"map.pgm",std::ios::binary);
  std::string header;
  std::getline(pgm,header);
  std::getline(pgm,header);
  EXPECT_EQ(header,"35 61");
  std::getline(pgm,header);
  pgm.ignore(2);
  EXPECT_EQ(pgm.get(),205);
  std::filesystem::remove_all(dir);
}
TEST(SlamMap, RejectsMalformedInput) {
  EXPECT_THROW(makeMap({},4096,4096),std::invalid_argument);
  EXPECT_THROW(makeMap(Cells(6401)),std::invalid_argument);
  EXPECT_THROW(makeMap(Cells(6400,-1)),std::invalid_argument);
  EXPECT_THROW(makeMap(Cells(6400,101)),std::invalid_argument);
  EXPECT_THROW(makeMap(Cells(6400),100,64,{{NAN,0},0}),std::invalid_argument);
}
TEST(SlamMap, ExpansionAndObstacleChangeAStarAndDijkstra) {
  Cells cells(6400,0);
  const auto g = makeMap(cells);
  Point a{-1.4,.025}, b{1.4,.025};
  ASSERT_EQ(plan(*g,a,b).size(),2u);
  cells[32*100+50] = 100;
  const auto wall = makeMap(cells,100,64,{{-2.5,-1.6},0},2);
  EXPECT_FALSE(wall->line(a,b));
  auto route = plan(*wall,a,b);
  ASSERT_GT(route.size(),2u);
  for(size_t j=1;j<route.size();++j) EXPECT_TRUE(wall->clearSegment(route[j-1],route[j]));
  EXPECT_GT(travelCosts(*wall,a)[wall->index(wall->cell(b))],distance(a,b));
  Cells extended(133*79,-1);
  for(int y=0;y<64;++y)
    std::copy_n(cells.begin()+100*y,100,extended.begin()+133*(y+10)+20);
  const auto larger = makeMap(extended,133,79,{{-3.5,-2.1},0},3);
  auto p = wall->point({50,32});
  EXPECT_EQ(larger->at(larger->cell(p)),Space::Occupied);
  EXPECT_LT(distance(larger->point({70,42}),p),1e-9);
  auto costs = travelCosts(*larger,a);
  auto f = frontiers(*larger,a,Config{},costs);
  ASSERT_FALSE(f.empty());
  EXPECT_TRUE(f.front().touches_map_border);
}
}  // namespace

namespace {
Scan observation(double stamp, Point global, double odom, double travel) {
  Scan s;
  s.base.p = global;
  s.stamp = stamp;
  s.local = LocalMotion{{{odom,0},0},travel};
  s.reliable = true;
  for (int i=0;i<360;++i) {
    double a=i*pi/180;
    s.rays.push_back({global,along(global,a,1.),a,1.,Echo::Hit});
  }
  return s;
}

TEST(SlamMission, NoIntegrationNoFakeTravelAndIndependentAnchors) {
  Config cfg;
  cfg.use_slam = true;
  Explorer e(cfg,body);
  std::string why;
  e.ingest(observation(2.,{0,0},0,0));
  EXPECT_FALSE(e.grid());
  EXPECT_FALSE(e.start(2.,why));
  e.setSlamMap(makeMap(Cells(6400)),{{0,{0,0}},{1,{1,0}}});
  e.ingest(observation(2.1,{0,0},0,0));
  ASSERT_TRUE(e.start(2.1,why)) << why;
  e.ingest(observation(2.3,{1,0},1,1));
  EXPECT_EQ(e.grid()->at(e.grid()->cell({1.,0})),Space::Free);
  e.ingest(observation(2.5,{1.45,0},1,1));
  e.tick(2.5);
  EXPECT_TRUE(e.awaitingCorrection());
  EXPECT_FALSE(e.guidance().active);
  EXPECT_NEAR(e.statistics().distance,1.,1e-9);
  e.setSlamMap(makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},2),{{0,{.01,0}},{1,{1.45,0}}});
  e.ingest(observation(3.1,{1.45,0},1,1));
  EXPECT_FALSE(e.awaitingCorrection());
  EXPECT_NEAR(e.returnPose().p.x,.01,1e-9);
  EXPECT_NEAR(e.trajectory().back().x,1.45,1e-9);
  EXPECT_NEAR(e.statistics().distance,1.,1e-9);
  EXPECT_THROW(e.setSlamMap(makeMap(Cells(6400)),{{0,{0,0}}}),std::invalid_argument);
}

TEST(SlamMission, RevisitsAtTheSamePositionUseDifferentVertexIntervals) {
  Config cfg;
  cfg.use_slam = true;
  Explorer e(cfg,body);
  std::string why;
  Anchors path{{0,{0,0}}};
  e.setSlamMap(makeMap(Cells(6400)),path);
  e.ingest(observation(2.1,{0,0},0,0));
  ASSERT_TRUE(e.start(2.1,why));
  for (int id=1; id<=3; ++id) path[id] = {id/3.,0};
  e.setSlamMap(makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},2),path);
  e.ingest(observation(3.1,{1,0},1,1));
  for (int id=4; id<=6; ++id) path[id] = {(6-id)/3.,0};
  e.setSlamMap(makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},3),path);
  e.ingest(observation(4.1,{0,0},0,2));
  for (int id=4; id<=6; ++id) path[id].y = .12;
  e.setSlamMap(makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},4),path);
  EXPECT_NEAR(e.trajectory().front().y,0.,1e-9);
  EXPECT_NEAR(e.returnPose().p.y,0.,1e-9);
  EXPECT_NEAR(e.trajectory().back().y,.12,1e-9);
  EXPECT_NEAR(e.statistics().distance,2.,1e-9);
}

TEST(SlamMission, RechecksYawWhenTheFinalMapChangesAfterDocking) {
  Config cfg;
  cfg.use_slam = true;
  cfg.observation_range = .04;
  Explorer e(cfg,body);
  Anchors graph{{0,{0,0}}};
  e.setSlamMap(makeMap(Cells(6400)),graph);
  e.ingest(observation(2.1,{0,0},0,0));
  std::string why;
  ASSERT_TRUE(e.start(2.1,why));
  bool disturbed = false, aligned = false;
  double yaw = 0;
  for (unsigned k=2; k<75 && !terminal(e.state()); ++k) {
    if (!disturbed && e.previousState() == State::ReturningHome &&
        e.state() == State::CheckingFrontier) {
      yaw = cfg.goal_yaw_tolerance + .00032;
      disturbed = true;
    }
    const double t = 1.1+k;
    e.setSlamMap(makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},k),graph);
    auto s = observation(t,{0,0},0,0);
    s.base.yaw = s.local->pose.yaw = yaw;
    e.ingest(s);
    e.tick(t);
    if (disturbed && e.guidance().active && e.guidance().final_yaw) {
      ASSERT_EQ(e.state(),State::ReturningHome);
      yaw = 0;
      aligned = true;
    }
  }
  EXPECT_TRUE(disturbed);
  EXPECT_TRUE(aligned);
  EXPECT_EQ(e.state(),State::Completed) << e.reason();
}

TEST(SlamMission, YawFeedbackCanSettleInsideHomeTolerance) {
  Config cfg;
  cfg.use_slam = true;
  const Guidance align{true,{0,0},0.,0.,cfg.goal_position_tolerance};
  Scan scan = observation(2.1,{0,0},0,0);
  EXPECT_LT(control(align,{{0,0},.099},scan,body,cfg,{},.05).velocity.angular,0);
  EXPECT_EQ(control(align,{{0,0},.049},scan,body,cfg,{},.05).velocity.angular,0);
  cfg.use_slam = false;
  EXPECT_EQ(control(align,{{0,0},.099},scan,body,cfg,{},.05).velocity.angular,0);
}

TEST(SlamMission, LocalEmergencyIndependentOfMap) {
  auto scan=observation(3.,{6,-4},0,0);
  const Guidance drive{true,{7,-4},1.,{},.1};
  EXPECT_GT(control(drive,scan.base,scan,body,Config{},{},.05).velocity.linear,0);
  scan.rays[0].end={6.24,-4};
  auto cmd=control(drive,scan.base,scan,body,Config{},{.14,0},.05,.14);
  EXPECT_TRUE(cmd.emergency);
  EXPECT_EQ(cmd.velocity.linear,0);
  EXPECT_EQ(cmd.velocity.angular,0);
}
}  // namespace
