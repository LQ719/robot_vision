#include "autonomous_exploration/explorer.hpp"
#include <gtest/gtest.h>
#include <fstream>
#include <unistd.h>
#include <yaml-cpp/yaml.h>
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
TEST(SlamMap, ExteriorStripRequiresIsolationFootprintExclusionAndNoView) {
  Config cfg;
  cfg.use_slam = true;
  Cells cells(100*64, 0);
  // 图边未知，外墙的另一侧留下两组自由格，二者通过未知格相连。
  std::fill_n(cells.begin(), 100, -1);
  std::fill_n(cells.begin()+100, 200, 100);
  for (int x : {30,60}) std::fill_n(cells.begin()+100+x, 5, 0);
  const auto inspect = [&](const Cells& data, Footprint footprint, bool connected = true) {
    auto grid = Grid::fromOccupancy(cfg, footprint, 100, 64, .05, {}, data, 1, 1.);
    const Point start = grid->point({32,10});
    auto costs = travelCosts(*grid,start);
    if (!connected) std::fill(costs.begin(), costs.end(), infinity);
    auto found = frontiers(*grid,start,cfg,costs);
    EXPECT_EQ(grid->at({32,0}), Space::Unknown);
    EXPECT_EQ(grid->at({32,2}), data[232] ? Space::Occupied : Space::Free);
    return found;
  };
  const auto strips = inspect(cells,body);
  ASSERT_EQ(strips.size(), 2u);
  for (const auto& f : strips) {
    EXPECT_EQ(f.cells,5);
    EXPECT_TRUE(f.touches_map_border);
    EXPECT_FALSE(f.reachable);
    EXPECT_TRUE(f.occluded_pocket);
    EXPECT_EQ(f.reason,"occluded_footprint_blocked_border");
  }
  const auto no_view = inspect(cells,body,false);
  ASSERT_EQ(no_view.size(),2u);
  EXPECT_FALSE(no_view.front().occluded_pocket);
  auto window = cells;
  window[232] = 0;
  const auto visible = inspect(window,body);
  ASSERT_FALSE(visible.empty());
  EXPECT_TRUE(visible.front().reachable);
  EXPECT_FALSE(visible.front().occluded_pocket);
  // 仅对角相连的远端缺口也会使隔离证明失效。不可依据局部墙片忽略整个未知域。
  auto corner = cells;
  corner[105] = corner[206] = -1;
  auto roomy = cells;
  for (int y=1; y<=7; ++y)
    for (int x=76; x<=91; ++x)
      roomy[100*y+x] = (x==76 || x==91 || y==7) ? 100 : -1;
  for (const auto& found : {inspect(corner,body),inspect(roomy,body),inspect(cells,{.08,.06})}) {
    ASSERT_GE(found.size(),2u);
    for (const auto& f : found) EXPECT_FALSE(f.occluded_pocket);
  }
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

TEST(SlamMission, PausedFrontierRechecksTheMapWithoutAssumingArrival) {
  Config cfg;
  cfg.use_slam = true;
  cfg.observation_range = .04;
  Explorer e(cfg,body);
  Cells cells(6400,0);
  for (int y=0;y<64;++y)
    for (int x=85;x<100;++x) cells[100*y+x]=-1;
  Anchors graph{{0,{0,0}}};
  std::shared_ptr<Grid> grid;
  Scan scan;
  std::string why;
  for (unsigned k=1;k<30 && std::string(e.currentMotion())!="FRONTIER";++k) {
    grid=makeMap(cells,100,64,{{-2.5,-1.6},0},k);
    e.setSlamMap(grid,graph);
    scan=observation(k+1.1,{0,0},0,0);
    e.ingest(scan);
    if (k==1) {
      ASSERT_TRUE(e.start(scan.stamp,why)) << why;
    }
    e.tick(scan.stamp);
  }
  ASSERT_STREQ(e.currentMotion(),"FRONTIER");
  const double d=cfg.goal_position_tolerance+.05;
  scan=observation(scan.stamp+.2,{d,0},d,d);
  e.ingest(scan);
  ASSERT_TRUE(e.pause(why)) << why;
  const auto dir=std::filesystem::temp_directory_path()/("frontier-slam-"+std::to_string(getpid()));
  e.save(dir);
  auto meta=YAML::LoadFile((dir/"summary.yaml").string());
  meta["fixed_frame"]="map";
  meta["base_frame"]="base_link";
  meta["odom_frame"]="odom";
  std::ofstream(dir/"summary.yaml") << meta;
  scan.stamp+=.1;
  auto restored=Explorer::recover(cfg,body,dir,scan,scan.stamp,grid,graph);
  EXPECT_EQ(restored->state(),State::CheckingFrontier);
  EXPECT_FALSE(restored->guidance().active);
  ASSERT_EQ(restored->topology().stack.size(),1u);
  EXPECT_EQ(restored->topology().stack.back().node,e.topology().stack.back().node);
  meta["target"]["x"]=17.;
  std::ofstream(dir/"summary.yaml") << meta;
  EXPECT_THROW(Explorer::recover(cfg,body,dir,scan,scan.stamp,grid,graph),std::invalid_argument);
  std::filesystem::remove_all(dir);
}

TEST(SlamMission, VisualSweepCountsOnlyLocalTurnsAcrossCorrections) {
  Config cfg;
  cfg.use_slam = cfg.visual_survey = true;
  cfg.observation_range = .04;
  cfg.visual_station_limit = 2;
  Explorer e(cfg,body);
  Anchors graph{{0,{0,0}}};
  std::shared_ptr<Grid> grid;
  Point p{};
  Scan scan;
  double yaw=0, offset=0;
  unsigned rev=0;
  std::string why;
  auto step = [&]() {
    grid=makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},++rev);
    e.setSlamMap(grid,graph);
    scan=observation(1.1+rev,p,p.x,std::hypot(p.x,p.y));
    scan.local->pose.p=p;
    scan.local->pose.yaw=wrap(yaw);
    scan.base.yaw=wrap(yaw+offset);
    e.ingest(scan);
    if (rev==1) {
      ASSERT_TRUE(e.start(scan.stamp,why)) << why;
    }
    e.tick(scan.stamp);
  };
  for (int i=0;i<40 && !e.guidance().final_yaw;++i) {
    if (std::string(e.currentMotion())=="VISUAL" && !e.route().empty() &&
        distance(p,e.target()) > cfg.goal_position_tolerance) {
      p=e.target();
      p.x+=.07;
    }
    step();
  }
  ASSERT_EQ(e.state(),State::VisualSurvey);
  ASSERT_TRUE(e.guidance().final_yaw);
  EXPECT_LT(distance(e.target(),p),1e-8);
  ASSERT_TRUE(e.visualTurning());
  EXPECT_DOUBLE_EQ(e.visualTurnFraction(),0.);
  EXPECT_EQ(e.visualQueued(),1u);
  // 同站原地环视，缓慢角度偏差只能在新图与更新扫描均已复核后重新计量。
  // 旧图、实际平移及位置或航向突变仍须撤销引导。
  auto pivot = [&](bool refresh, bool translating, bool displaced) {
    auto copy=e.snapshot();
    auto next=scan;
    const auto start=copy.corrections();
    for (unsigned i=1;i<=4;++i) {
      if (refresh)
        copy.setSlamMap(makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},rev+i),graph);
      next.stamp=scan.stamp+(refresh ? i : .1*i);
      next.local->pose.yaw=wrap(yaw+.15*i);
      next.base.yaw=wrap(yaw+.18*i);
      if (translating) next.local->distance+=.005;
      copy.ingest(next);
      copy.tick(next.stamp);
    }
    if (!refresh || translating) {
      EXPECT_GT(copy.corrections(),start);
      return;
    }
    ASSERT_EQ(copy.corrections(),start);
    EXPECT_TRUE(copy.guidance().active);
    EXPECT_NEAR(copy.visualTurnFraction(),.60/(2*pi-.08),1e-6);
    next.stamp+=.1;
    if (displaced) next.base.p.x+=.11;
    else next.base.yaw=wrap(next.base.yaw+.20);
    copy.ingest(next);
    copy.tick(next.stamp);
    EXPECT_TRUE(copy.awaitingCorrection());
    EXPECT_FALSE(copy.guidance().active);
    EXPECT_EQ(copy.statistics().visual_stations,0);
  };
  pivot(true,false,false);
  pivot(true,false,true);
  pivot(false,false,false);
  pivot(true,true,false);
  {
    auto parked=e.snapshot();
    parked.emergency("SLAM 尚未匹配、匹配心跳超时或定位协方差异常 (valid=1, wall_age_s=1.2, sensor_age_s=1.61)");
    auto later=scan;
    later.stamp+=.1;
    parked.ingest(later);
    const auto dir=std::filesystem::temp_directory_path()/("stopped-slam-"+std::to_string(getpid()));
    parked.save(dir);
    auto meta=YAML::LoadFile((dir/"summary.yaml").string());
    meta["fixed_frame"]="map";
    meta["base_frame"]="base_link";
    meta["odom_frame"]="odom";
    std::ofstream(dir/"summary.yaml") << meta;
    later.stamp+=.1;
    auto restored=Explorer::recover(cfg,body,dir,later,later.stamp,grid,graph);
    EXPECT_EQ(restored->state(),State::Planning);
    EXPECT_FALSE(restored->guidance().active);
    EXPECT_EQ(restored->statistics().visual_stations,0);
    meta["last_failure"]["robot_x"]=p.x+1.;
    std::ofstream(dir/"summary.yaml") << meta;
    EXPECT_THROW(Explorer::recover(cfg,body,dir,later,later.stamp,grid,graph),std::invalid_argument);
    meta["last_failure"]["robot_x"]=p.x;
    meta["reason"]=meta["last_failure"]["reason"]="雷达数据异常或机器人过于接近障碍物";
    std::ofstream(dir/"summary.yaml") << meta;
    EXPECT_THROW(Explorer::recover(cfg,body,dir,later,later.stamp,grid,graph),std::invalid_argument);
    std::filesystem::remove_all(dir);
  }
  const double travel=e.statistics().distance;
  for (int i=0;i<7;++i) {
    offset+=1.;
    step();
    ASSERT_FALSE(e.guidance().active);
    ASSERT_EQ(e.statistics().visual_stations,0);
  }
  for (int i=1;i<=21;++i) {
    yaw+=.30;
    if (i%4==0) offset+=.12;
    step();
    if (i<21) {
      ASSERT_EQ(e.statistics().visual_stations,0);
    }
  }
  ASSERT_EQ(e.statistics().visual_stations,1);
  EXPECT_FALSE(e.visualTurning());
  EXPECT_DOUBLE_EQ(e.visualTurnFraction(),0.);
  EXPECT_DOUBLE_EQ(e.statistics().distance,travel);
  ASSERT_STREQ(e.currentMotion(),"VISUAL");
  ASSERT_TRUE(e.pause(why)) << why;
  const auto dir=std::filesystem::temp_directory_path()/("survey-slam-"+std::to_string(getpid()));
  e.save(dir);
  auto meta=YAML::LoadFile((dir/"summary.yaml").string());
  meta["fixed_frame"]="map";
  meta["base_frame"]="base_link";
  meta["odom_frame"]="odom";
  std::ofstream(dir/"summary.yaml") << meta;
  scan.stamp+=.1;
  auto restored=Explorer::recover(cfg,body,dir,scan,scan.stamp,grid,graph);
  ASSERT_STREQ(restored->currentMotion(),"VISUAL");
  EXPECT_EQ(restored->statistics().visual_stations,1);
  EXPECT_FALSE(restored->guidance().active);
  meta.remove("visual_pending_xy_m");
  std::ofstream(dir/"summary.yaml") << meta;
  EXPECT_THROW(Explorer::recover(cfg,body,dir,scan,scan.stamp,grid,graph),std::invalid_argument);
  std::filesystem::remove_all(dir);
}

TEST(SlamMission, StoppedReturnRequiresTheOriginalHomeAndVerifiedScene) {
  Config cfg;
  cfg.use_slam = true;
  cfg.observation_range = .04;
  Explorer e(cfg,body);
  Anchors graph{{0,{0,0}}};
  std::shared_ptr<Grid> grid;
  std::string why;
  double t=0;
  for (unsigned k=1; k<70 && e.state()!=State::ReturningHome; ++k) {
    t=1.1+k;
    grid=makeMap(Cells(6400),100,64,{{-2.5,-1.6},0},k);
    e.setSlamMap(grid,graph);
    e.ingest(observation(t,{0,0},0,0));
    if (k==1) { ASSERT_TRUE(e.start(t,why)) << why; }
    e.tick(t);
  }
  ASSERT_EQ(e.state(),State::ReturningHome);
  e.ingest(observation(t+.6,{.21,0},.21,.21));
  e.emergency("SLAM 尚未匹配、匹配心跳超时或定位协方差异常 (valid=1, wall_age_s=1.2, sensor_age_s=1.61)");
  e.ingest(observation(t+.8,{.19,0},.19,.23));
  const auto dir=std::filesystem::temp_directory_path()/("stopped-home-"+std::to_string(getpid()));
  e.save(dir);
  const auto file=dir/"summary.yaml";
  auto meta=YAML::LoadFile(file.string());
  meta["fixed_frame"]="map";
  meta["base_frame"]="base_link";
  meta["odom_frame"]="odom";
  std::ofstream(file) << meta;
  const auto current=observation(t+1.,{.19,0},.19,.23);
  auto load=[&] { return Explorer::recover(cfg,body,dir,current,current.stamp,grid,graph); };
  auto restored=load();
  EXPECT_EQ(restored->state(),State::Planning);
  EXPECT_STREQ(restored->currentMotion(),"HOME");
  EXPECT_DOUBLE_EQ(restored->returnPose().p.x,0.);
  EXPECT_FALSE(restored->guidance().active);
  EXPECT_FALSE(restored->statistics().home_error.has_value());
  EXPECT_NEAR(restored->statistics().distance,e.statistics().distance,1e-8);
  auto moved=observation(t+1.,{.45,0},.45,.49);
  EXPECT_THROW(Explorer::recover(cfg,body,dir,moved,moved.stamp,grid,graph),std::invalid_argument);
  for (const auto* field : {"returned_home","partial_reason","target","visual_pending_xy_m","reason"}) {
    auto bad=YAML::Clone(meta);
    std::string key(field);
    if (key=="returned_home") bad[key]=true;
    if (key=="partial_reason") bad[key]="尚有未处理前沿";
    if (key=="target") bad[key]["x"]=.2;
    if (key=="visual_pending_xy_m") bad[key].push_back(YAML::Load("[1,1]"));
    if (key=="reason") bad[key]=bad["last_failure"]["reason"]="雷达数据异常或机器人过于接近障碍物";
    std::ofstream(file) << bad;
    EXPECT_THROW(load(),std::invalid_argument) << key;
  }
  std::filesystem::remove_all(dir);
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

TEST(SlamMission, DockedReviewNeedsFreshCompleteMapsAndNeverMoves) {
  Config cfg;
  cfg.use_slam = true;
  cfg.observation_range = .04;
  cfg.frontier_confirmations = 3;
  Cells wall(6400,0);
  std::fill_n(wall.begin(),100,-1);
  std::fill_n(wall.begin()+100,200,100);
  std::fill_n(wall.begin()+130,5,0);
  auto roomy = wall;
  for (int y=1; y<=7; ++y)
    for (int x=76; x<=91; ++x)
      roomy[100*y+x]=(x==76 || x==91 || y==7) ? 100 : -1;
  auto map = [](const Cells& data, unsigned rev) {
    return makeMap(data,100,64,{{-2.5,-1.6},0},rev);
  };
  Explorer e(cfg,body);
  Anchors graph{{0,{0,0}}};
  std::string why;
  bool docked = false;
  for (unsigned k=1; k<75 && !terminal(e.state()); ++k) {
    if (e.previousState()==State::ReturningHome && e.state()==State::CheckingFrontier)
      docked = true;
    const double t = k+1.1;
    e.setSlamMap(map(docked ? roomy : Cells(6400),k),graph);
    e.ingest(observation(t,{0,0},0,0));
    if (k==1) { ASSERT_TRUE(e.start(t,why)) << why; }
    e.tick(t);
  }
  ASSERT_TRUE(docked);
  ASSERT_EQ(e.state(),State::Incomplete) << e.reason();
  const auto dir=std::filesystem::temp_directory_path()/("review-home-"+std::to_string(getpid()));
  e.save(dir);
  const auto file=dir/"summary.yaml";
  auto meta=YAML::LoadFile(file.string());
  meta["fixed_frame"]="map";
  meta["base_frame"]="base_link";
  meta["odom_frame"]="odom";
  std::ofstream(file) << meta;
  auto load=[&] {
    auto current=observation(101.1,{0,0},0,0);
    auto mission=Explorer::recover(cfg,body,dir,current,current.stamp,map(roomy,100),graph);
    EXPECT_TRUE(mission->stationaryReview());
    EXPECT_TRUE(mission->pause(why));
    EXPECT_TRUE(mission->resume(why));
    return mission;
  };
  auto check=[&](Explorer& mission,const Cells& data,unsigned rev) {
    mission.setSlamMap(map(data,rev),graph);
    mission.ingest(observation(rev+1.1,{0,0},0,0));
    mission.tick(rev+1.1);
    EXPECT_FALSE(mission.guidance().active);
    EXPECT_STREQ(mission.currentMotion(),"NONE");
  };
  auto verified=load();
  check(*verified,wall,101);
  for (int i=0; i<5; ++i) verified->tick(102.1);
  check(*verified,wall,102);
  ASSERT_EQ(verified->state(),State::CheckingFrontier);
  check(*verified,wall,103);
  EXPECT_EQ(verified->state(),State::Completed) << verified->reason();
  EXPECT_EQ(verified->statistics().plans,e.statistics().plans);
  auto unresolved=load();
  check(*unresolved,roomy,101);
  EXPECT_EQ(unresolved->state(),State::Incomplete);
  auto window=wall;
  window[232]=0;
  auto visible=load();
  check(*visible,window,101);
  EXPECT_EQ(visible->state(),State::Incomplete);
  auto cropped=load();
  auto lost=wall;
  lost[132]=-1;
  check(*cropped,lost,101);
  EXPECT_EQ(cropped->state(),State::Incomplete);
  auto moved=load();
  moved->ingest(observation(101.2,{.03,0},.03,.03));
  EXPECT_EQ(moved->state(),State::Error);
  EXPECT_FALSE(moved->guidance().active);
  EXPECT_EQ(YAML::LoadFile(file.string())["state"].as<std::string>(),"INCOMPLETE");
  meta["reason"]="用户停止";
  std::ofstream(file) << meta;
  EXPECT_THROW(load(),std::invalid_argument);
  std::filesystem::remove_all(dir);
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
