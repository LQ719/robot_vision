#include "autonomous_exploration/explorer.hpp"
#include <fstream>
#include <limits>
#include <sstream>
#include <yaml-cpp/yaml.h>

namespace ae {
static FailureContext loadFailure(const YAML::Node& failure) {
  FailureContext context;
  context.time = failure["scan_stamp"].as<double>();
  context.robot = {{failure["robot_x"].as<double>(), failure["robot_y"].as<double>()},
                   failure["robot_yaw"].as<double>()};
  context.goal = {failure["goal_x"].as<double>(), failure["goal_y"].as<double>()};
  context.motion = failure["motion"].as<std::string>();
  context.reason = failure["reason"].as<std::string>();
  context.active_path = failure["active_path_id"].as<int>();
  context.plan_attempts = failure["plan_attempts"].as<int>();
  context.stack_depth = failure["stack_depth"].as<std::size_t>();
  context.time_detected = failure["time"].as<double>(context.time);
  context.state = failure["state"].as<std::string>("");
  context.previous_state = failure["previous_state"].as<std::string>("");
  context.planning_reason = failure["planning_failure"].as<std::string>("");
  context.node = failure["current_node"].as<int>(-1);
  context.parent = failure["parent_node"].as<int>(-1);
  for (const auto& id : failure["stack"]) context.stack.push_back({id.as<int>(), -1});
  return context;
}
// 用当前姿态、扫描和外形逐项核对旧快照，只有受支持的回溯或返航现场才能重建。
std::unique_ptr<Explorer> Explorer::recover(Config cfg, Footprint body,
                                            const std::filesystem::path& dir, const Scan& current,
                                            double now, std::shared_ptr<Grid> live,
                                            const Anchors& anchors) {
  const auto saved = YAML::LoadFile((dir / "summary.yaml").string());
  const auto state = saved["state"].as<std::string>();
  // 只接受停靠后最后一次全图检查留下的未决前沿。用户停止、未走完的分支、
  // 地图裁剪或任何其他失败不能经此入口重新判定。复核本身不允许移动。
  const bool review = cfg.use_slam && state == "INCOMPLETE" &&
      saved["previous_state"].as<std::string>("") == "CHECKING_FRONTIER" &&
      saved["returned_home"].as<bool>(false);
  // 只接受有效匹配的心跳超时。急停进程不能直接解除保护，另一个进程须
  // 核对故障记录、制动后的扫描和当前现场，然后保持停车等待显式启动。
  const bool lost_heartbeat = cfg.use_slam && state == "EMERGENCY_STOP" &&
      saved["reason"].as<std::string>("").find(
          "SLAM 尚未匹配、匹配心跳超时或定位协方差异常 (valid=1, ") == 0;
  const bool stopped_survey = lost_heartbeat &&
      saved["current_motion"].as<std::string>("") == "VISUAL" &&
      saved["resume_state"].as<std::string>("") == "VISUAL_SURVEY";
  const bool stopped_home = lost_heartbeat &&
      saved["current_motion"].as<std::string>("") == "HOME" &&
      saved["resume_state"].as<std::string>("") == "RETURNING_HOME";
  const bool stopped = stopped_survey || stopped_home;
  if (saved["snapshot_version"].as<int>(0) != (cfg.use_slam ? 2 : 1) ||
      (state != "ERROR" && !(cfg.use_slam && state == "PAUSED") && !stopped && !review))
    throw std::invalid_argument("快照版本不符或没有可验证的故障或暂停上下文");
  auto equal = [&](const char* key, double value) {
    return saved[key] && std::abs(saved[key].as<double>() - value) <= 1e-9;
  };
  if (!equal("footprint_width_m", body.width) || !equal("rotation_radius_m", body.radius) ||
      !equal("safety_margin_m", cfg.safety_margin) ||
      !equal("goal_position_tolerance_m", cfg.goal_position_tolerance) ||
      !equal("goal_yaw_tolerance_rad", cfg.goal_yaw_tolerance) ||
      !equal("free_evidence", cfg.free_evidence) || !equal("hit_evidence", cfg.hit_evidence) ||
      !equal("evidence_limit", cfg.evidence_limit))
    throw std::invalid_argument("快照与当前机器人外形、容差或地图证据参数不一致");

  FailureContext context;
  if (state == "PAUSED" || stopped || review) {
    const auto p = saved["robot_pose"], goal = saved["target"];
    context.time = saved["last_scan_stamp"].as<double>();
    context.robot = {{p["x"].as<double>(),p["y"].as<double>()},p["yaw"].as<double>()};
    context.motion = saved["current_motion"].as<std::string>();
    context.goal = {goal["x"].as<double>(),goal["y"].as<double>()};
    context.active_path = saved["active_path"].as<int>();
    context.stack_depth = saved["dfs_stack"].size();
    if (review) {
      const auto remaining = saved["frontiers"];
      std::size_t count = 0;
      if (!remaining.IsSequence()) throw std::invalid_argument("缺少返航前沿记录");
      for (const auto& item : remaining) {
        if (item["reachable"].as<bool>())
          throw std::invalid_argument("仍有可达前沿，需要继续探索");
        if (!item["occluded_pocket"].as<bool>()) ++count;
      }
      const auto reason = " 尚有 " + std::to_string(count) + " 处不可接近或无进展前沿。";
      if (!count || saved["reason"].as<std::string>() != reason ||
          saved["partial_reason"].as<std::string>() != reason ||
          saved["map_clipped"].as<bool>() || saved["last_scan_clipped"].as<bool>() ||
          saved["reachable_frontiers_at_last_check"].as<int>() != 0 ||
          saved["frontier_check_stamp"].as<double>() != context.time ||
          context.motion != "NONE" || context.active_path != -1 || context.stack_depth != 1 ||
          saved["frontier_after_return"] || saved["reobserving"].as<bool>() ||
          saved["reobservation_view"] || !saved["visual_pending_xy_m"].IsSequence() ||
          saved["visual_pending_xy_m"].size() || saved["visual_stations_skipped"].as<int>() != 0 ||
          saved["visual_sweep_xy_m"].size() != saved["visual_stations_completed"].as<std::size_t>())
        throw std::invalid_argument("仅支持已返航且只剩不可达前沿的原地复核");
    } else if (stopped) {
      const auto incident = loadFailure(saved["last_failure"]);
      if (incident.motion != context.motion || incident.state != saved["resume_state"].as<std::string>() ||
          incident.reason != saved["reason"].as<std::string>() || incident.active_path != -1 ||
          context.active_path != -1 ||
          incident.stack_depth != 1 || incident.stack.size() != 1 || context.stack_depth != 1 ||
          incident.stack.front().node != saved["dfs_stack"][0]["node_id"].as<int>() ||
          incident.node != incident.stack.front().node || !saved["visual_pending_xy_m"] ||
          !(context.time > incident.time) ||
          !(distance(incident.goal, context.goal) <= cfg.goal_position_tolerance) ||
          !(distance(incident.robot.p, context.robot.p) <= cfg.goal_position_tolerance) ||
          (stopped_survey && !(distance(context.robot.p, context.goal) <= cfg.goal_position_tolerance)) ||
          !(std::abs(wrap(incident.robot.yaw-context.robot.yaw)) <= cfg.goal_yaw_tolerance))
        throw std::invalid_argument("急停历史、驻车位姿或栈帧不一致");
      context.reason = incident.reason;
    } else {
      context.reason = "暂停快照";
    }
  } else {
    if (!saved["last_failure"]) throw std::invalid_argument("快照缺少失败时的运动上下文");
    context = loadFailure(saved["last_failure"]);
  }
  for (double v :
       {context.time, context.robot.p.x, context.robot.p.y, context.robot.yaw, context.goal.x,
        context.goal.y, current.stamp, current.base.p.x, current.base.p.y, current.base.yaw, now})
    if (!std::isfinite(v))
      throw std::invalid_argument("快照或当前位姿不是有限数");
  if (!current.reliable || current.near_return || current.stamp <= context.time ||
      now < current.stamp || now - current.stamp > cfg.scan_timeout)
    throw std::invalid_argument("恢复需要时间连续且有效的当前扫描");
  if (distance(context.robot.p, current.base.p) > cfg.goal_position_tolerance ||
      std::abs(wrap(context.robot.yaw - current.base.yaw)) > cfg.goal_yaw_tolerance)
    throw std::invalid_argument("机器人已离开故障位姿，无法直接恢复旧 DFS 栈");

  auto explorer = std::make_unique<Explorer>(cfg, body);
  if (cfg.use_slam) {
    if (!live || !live->external() || !current.local || anchors.empty() ||
        saved["map_source"].as<std::string>() != "slam_toolbox" ||
        saved["map_revision"].as<uint64_t>() == 0 || saved["correction_pending"].as<bool>() ||
        saved["fixed_frame"].as<std::string>() != "map" || saved["odom_frame"].as<std::string>() != "odom" ||
        saved["base_frame"].as<std::string>() != "base_link" ||
        now - live->stamp() > cfg.slam_map_timeout || live->stamp() < saved["map_stamp"].as<double>() ||
        !equal("map_resolution",live->resolution()))
      throw std::invalid_argument("SLAM 快照、实时地图或时序不兼容");
    std::ifstream vertices(dir / "anchors.csv");
    std::string line;
    std::getline(vertices,line);
    std::size_t count = 0;
    while (std::getline(vertices,line)) {
      std::istringstream row(line);
      int id;
      char a,b;
      Point p;
      if (!(row >> id >> a >> p.x >> b >> p.y) || a != ',' || b != ',' || !anchors.count(id) ||
          !(distance(p,anchors.at(id)) < cfg.correction_distance))
        throw std::invalid_argument("SLAM 历史顶点与加载的位姿图不符");
      ++count;
    }
    if (!count || count != saved["graph_vertices"].as<std::size_t>())
      throw std::invalid_argument("SLAM 位姿图锚点不完整");
    std::ifstream epochs(dir / "anchor_epochs.csv");
    if (!std::getline(epochs,line) || line != "map_stamp_s,last_id")
      throw std::invalid_argument("SLAM 顶点时序缺失");
    while (std::getline(epochs,line)) {
      std::istringstream row(line);
      int last;
      char comma;
      double stamp;
      const auto& history = explorer->anchor_epochs_;
      if (!(row >> stamp >> comma >> last) || comma != ',' || !anchors.count(last) ||
          !std::isfinite(stamp) || stamp <= 0 || stamp > saved["map_stamp"].as<double>() ||
          (!history.empty() && (history.rbegin()->first >= stamp || history.rbegin()->second >= last)))
        throw std::invalid_argument("SLAM 顶点时序与存档不一致");
      explorer->anchor_epochs_[stamp] = last;
    }
    if (explorer->anchor_epochs_.empty()) throw std::invalid_argument("SLAM 顶点时序为空");
    explorer->setSlamMap(std::move(live),anchors);
    explorer->traveled_at_sample_ = current.local->distance;
    explorer->corrections_ = saved["slam_corrections"].as<uint64_t>();
    const auto home = saved["home_signature"];
    if (home["ranges"].size() != 16) throw std::invalid_argument("缺少启动地点的激光特征");
    Signature sig;
    for (std::size_t i=0;i<16;++i) sig.ranges[i]=home["ranges"][i].as<double>();
    sig.openings = home["openings"].as<unsigned>();
    sig.free_mask = home["free_mask"].as<unsigned>();
    sig.known_mask = home["known_mask"].as<unsigned>();
    explorer->home_signature_ = sig;
  } else {
    explorer->grid_ = Grid::loadSnapshot(cfg, body, dir, saved["map_clipped"].as<bool>());
  }
  explorer->graph_ = Topology::load(dir / "topology.yaml");
  if (explorer->graph_.stack.empty() || explorer->graph_.stack.size() != context.stack_depth)
    throw std::invalid_argument("快照 DFS 栈与故障记录不一致");
  if (cfg.use_slam) {
    if (!saved["home_pose"].IsMap() || saved["dfs_stack"].size() != context.stack_depth)
      throw std::invalid_argument("SLAM 快照缺少启动位姿或完整 DFS 栈");
    for (std::size_t i=0; i<context.stack_depth; ++i) {
      const auto& f = explorer->graph_.stack[i];
      const auto item = saved["dfs_stack"][i];
      if (item["node_id"].as<int>() != f.node || item["entered_path_id"].as<int>() != f.entered ||
          !explorer->grid_->clearFootprint(explorer->graph_.nodes.at(f.node).pose.p))
        throw std::invalid_argument("实时地图与 DFS 栈节点或来边不符");
    }
  }
  if (auto home = saved["home_pose"]; home && home.IsMap()) {
    explorer->home_pose_ =
        Pose{{home["x"].as<double>(), home["y"].as<double>()}, home["yaw"].as<double>()};
    if (!std::isfinite(explorer->home_pose_->p.x) || !std::isfinite(explorer->home_pose_->p.y) ||
        !std::isfinite(explorer->home_pose_->yaw))
      throw std::invalid_argument("快照原始启动位姿无效");
    if (saved["return_to_initial_node"].as<bool>() != cfg.return_to_initial_node ||
        saved["require_home_yaw"].as<bool>() != cfg.require_home_yaw)
      throw std::invalid_argument("快照返航策略不一致");
  }
  // 旧版只保存 N0，无法恢复启动航向，故继续执行原会话的 N0 返航语义。
  int expected = -1;
  const bool paused_slam = cfg.use_slam && state == "PAUSED";
  const auto resume_state = saved["resume_state"].as<std::string>("");
  const bool frontier = paused_slam && context.motion == "FRONTIER" &&
      (resume_state == "PLANNING" || resume_state == "EXPLORING_FRONTIER");
  const bool visual = (paused_slam || stopped_survey) && context.motion == "VISUAL" &&
      (resume_state == "PLANNING" || resume_state == "VISUAL_SURVEY");
  const Point old_view = context.goal;
  const bool checking = review || frontier ||
      (paused_slam && context.motion == "NONE" && resume_state == "CHECKING_FRONTIER");
  if (review) {
    const auto home = explorer->returnPose();
    const auto& graph = explorer->graph_;
    auto docked = [&](Pose p) {
      return distance(p.p, home.p) <= cfg.goal_position_tolerance &&
          (!cfg.require_home_yaw || std::abs(wrap(p.yaw - home.yaw)) <= cfg.goal_yaw_tolerance);
    };
    if (!docked(context.robot) || !docked(current.base) ||
        !(distance(context.goal, home.p) <= cfg.goal_position_tolerance) ||
        !(std::abs(saved["home_error_m"].as<double>() - distance(context.robot.p,home.p)) < 1e-6) ||
        graph.hasPending(explorer->current()) || graph.nodes.size() != saved["nodes"].as<std::size_t>() ||
        graph.paths.size() != saved["paths"].as<std::size_t>() ||
        std::any_of(graph.paths.begin(), graph.paths.end(), [](const auto& entry) {
          return entry.second.state != PathState::Explored && entry.second.state != PathState::Observed;
        }))
      throw std::invalid_argument("原地复核要求完整拓扑及原始和当前停靠位姿均有效");
    const auto& grid = *explorer->grid_;
    if (grid.clipped() || grid.stamp() <= saved["map_stamp"].as<double>() ||
        grid.width() < saved["map_width"].as<int>() || grid.height() < saved["map_height"].as<int>() ||
        !current.local || !std::isfinite(current.local->distance))
      throw std::invalid_argument("复核需要新的完整 SLAM 地图和有效的本地里程");
    for (const auto& item : saved["frontiers"]) {
      const Point p{item["boundary_x"].as<double>(),item["boundary_y"].as<double>()};
      if (!std::isfinite(p.x) || !std::isfinite(p.y) || !grid.contains(grid.cell(p)) ||
          grid.at(grid.cell(p)) == Space::Unknown)
        throw std::invalid_argument("复核地图未覆盖原始前沿");
    }
    explorer->review_source_ = dir.lexically_normal().filename().string();
    if (explorer->review_source_.empty()) throw std::invalid_argument("复核目录名称无效");
    explorer->review_origin_ = current.local;
    explorer->review_map_stamp_ = grid.stamp();
    explorer->checked_revision_ = grid.revision();
    explorer->frontier_check_stamp_ = current.stamp;
    explorer->final_home_check_ = true;
    context.goal = home.p;
  } else if (visual) {
    if (!cfg.visual_survey || !saved["visual_survey_started"].as<bool>(false) ||
        context.stack_depth != 1 || context.active_path != -1 ||
        explorer->graph_.hasPending(explorer->current()) ||
        saved["reobserving"].as<bool>(false) || saved["reobservation_view"] ||
        saved["frontier_after_return"] || !saved["partial_reason"].as<std::string>("").empty() ||
        !explorer->grid_->clearFootprint(context.goal) ||
        planWithinTolerance(*explorer->grid_,current.base.p,explorer->returnPose().p,
                            cfg.goal_position_tolerance).empty())
      throw std::invalid_argument("视觉补拍的站位、返航路径或 DFS 上下文不符合恢复条件");
    explorer->motion_ = Motion::Visual;
  } else if (checking) {
    if (context.stack_depth != 1 || context.active_path != -1 ||
        explorer->graph_.hasPending(explorer->current()))
      throw std::invalid_argument("全局补查仍存在未完成的 DFS 栈帧");
    expected = explorer->current();
    context.goal = explorer->graph_.nodes.at(expected).pose.p;
    // 前沿途中停下不等于到达根节点。下方核对回根路径、现场扫描和旧观测记录，
    // 保留原 DFS 栈，恢复后在当前位置重新搜索前沿，绝不沿用旧目标或记作到达。
    if (!frontier && distance(current.base.p,context.goal) > cfg.goal_position_tolerance)
      throw std::invalid_argument("补查恢复需要机器人位于已验证的 DFS 根节点");
  } else if (context.motion == "BACKTRACK") {
    if (explorer->graph_.stack.size() < 2)
      throw std::invalid_argument("回溯快照缺少父节点");
    expected = explorer->graph_.stack[explorer->graph_.stack.size() - 2].node;
    explorer->motion_ = Motion::Backtrack;
  } else if (context.motion == "LOOP_RETURN" || context.motion == "FAILED_RETURN") {
    expected = explorer->graph_.stack.back().node;
    explorer->motion_ = context.motion == "LOOP_RETURN" ? Motion::LoopReturn : Motion::FailedReturn;
  } else if (cfg.use_slam && state == "PAUSED" && context.motion == "BRANCH") {
    const auto& edge = explorer->graph_.paths.at(context.active_path);
    if (edge.from != explorer->current() || edge.state != PathState::Exploring ||
        distance(edge.entrance.goal,context.goal) > 1e-6)
      throw std::invalid_argument("暂停分支和 DFS 当前帧不符");
    explorer->motion_ = Motion::Branch;
  } else if (context.motion == "HOME") {
    if (stopped_home && (explorer->graph_.hasPending(explorer->current()) ||
        !saved["visual_pending_xy_m"].IsSequence() || saved["visual_pending_xy_m"].size() ||
        saved["returned_home"].as<bool>(true) || saved["reobserving"].as<bool>(false) ||
        saved["frontier_after_return"] || saved["reobservation_view"] ||
        !saved["partial_reason"].as<std::string>("").empty()))
      throw std::invalid_argument("返航急停快照仍有待处理目标或任务已经结束");
    expected = explorer->graph_.nodes.front().id;
    explorer->motion_ = Motion::Home;
  } else {
    throw std::invalid_argument("该错误类型没有可验证的回溯或返航上下文");
  }
  const auto expected_goal =
      (visual || review) ? context.goal :
      context.motion == "BRANCH" ? explorer->graph_.paths.at(context.active_path).entrance.goal :
      context.motion == "HOME" ? explorer->returnPose().p : explorer->graph_.nodes.at(expected).pose.p;
  if (distance(expected_goal, context.goal) > 1e-6)
    throw std::invalid_argument("快照目标与 DFS 栈中的回溯节点不一致");
  if (context.active_path >= 0 && !explorer->graph_.paths.count(context.active_path))
    throw std::invalid_argument("快照活动路径不存在");
  if (explorer->motion_ == Motion::Backtrack)
    context.active_path = explorer->graph_.stack.back().entered;

  // 比较历史与现场的方向特征，防止在相似坐标的不同房间继续使用旧图。
  const auto stored_feature = saved["last_scan_signature"];
  if (!stored_feature || !stored_feature["ranges"] || stored_feature["ranges"].size() != 16)
    throw std::invalid_argument("快照缺少用于复核现场的激光特征");
  Signature previous;
  for (std::size_t i = 0; i < previous.ranges.size(); ++i)
    previous.ranges[i] = stored_feature["ranges"][i].as<double>();
  previous.openings = stored_feature["openings"].as<unsigned>();
  previous.free_mask = stored_feature["free_mask"].as<unsigned>();
  previous.known_mask = stored_feature["known_mask"].as<unsigned>();
  const auto current_feature = signature(current, *explorer->grid_, cfg);
  if (signatureDifference(previous, current_feature) > cfg.feature_tolerance)
    throw std::invalid_argument("当前扫描与故障现场不一致，不能直接恢复旧地图");
  if (!cfg.use_slam) explorer->grid_->integrate(current);
  if (cfg.use_slam && (!explorer->grid_->clearFootprint(explorer->returnPose().p) ||
      planWithinTolerance(*explorer->grid_,current.base.p,expected_goal,cfg.goal_position_tolerance).empty()))
    throw std::invalid_argument("SLAM 实时地图的返航位置或目标路径不可用");
  if (!explorer->grid_->clearFootprint(current.base.p))
    throw std::invalid_argument("恢复位置不满足完整足迹与安全余量");

  std::ifstream trajectory(dir / "trajectory.csv");
  std::string line;
  if (!std::getline(trajectory, line) || line != "x_m,y_m")
    throw std::invalid_argument("快照轨迹文件无效");
  while (std::getline(trajectory, line)) {
    const auto comma = line.find(',');
    if (comma == std::string::npos)
      throw std::invalid_argument("快照轨迹行无效");
    Point p{std::stod(line.substr(0, comma)), std::stod(line.substr(comma + 1))};
    if (!std::isfinite(p.x) || !std::isfinite(p.y))
      throw std::invalid_argument("快照轨迹包含非有限坐标");
    explorer->trajectory_.push_back(p);
  }
  if (!trajectory.eof())
    throw std::invalid_argument("读取快照轨迹失败");

  // Optional display metadata never determines whether navigation can recover.
  explorer->trajectory_stamps_.assign(explorer->trajectory_.size(),
                                      std::numeric_limits<double>::quiet_NaN());
  std::ifstream stamps(dir / "trajectory_time.csv");
  if (std::getline(stamps, line) && line == "index,scan_stamp_s") {
    for (std::size_t i = 0; i < explorer->trajectory_stamps_.size() && std::getline(stamps, line);
         ++i) {
      std::istringstream row(line);
      std::size_t index;
      char comma;
      double stamp;
      if (row >> index >> comma >> stamp && index == i && comma == ',' && std::isfinite(stamp))
        explorer->trajectory_stamps_[i] = stamp;
    }
  }

  const bool has_modes = std::filesystem::exists(dir / "trajectory_modes.csv");
  std::ifstream modes(dir / "trajectory_modes.csv");
  if (has_modes && (!std::getline(modes, line) || line != "x_m,y_m,phase"))
    throw std::invalid_argument("快照轨迹模式表头无效");
  for (auto p : explorer->trajectory_) {
    TravelPhase phase = TravelPhase::Unknown;
    if (has_modes) {
      if (!std::getline(modes, line))
        throw std::invalid_argument("轨迹模式条数不一致");
      const auto first = line.find(','), last = line.rfind(',');
      if (first == std::string::npos || first == last)
        throw std::invalid_argument("轨迹模式行无效");
      Point q{std::stod(line.substr(0, first)), std::stod(line.substr(first + 1, last - first - 1))};
      if (!std::isfinite(q.x) || !std::isfinite(q.y) || distance(q, p) > 1e-8)
        throw std::invalid_argument("轨迹模式坐标与轨迹不符");
      const auto label = line.substr(last + 1);
      for (auto value :
           {TravelPhase::Dfs, TravelPhase::Backtrack, TravelPhase::Frontier, TravelPhase::Home, TravelPhase::Visual})
        if (label == phaseName(value))
          phase = value;
      if (label != phaseName(phase))
        throw std::invalid_argument("轨迹模式标识无效");
    }
    explorer->phases_.push_back(phase);
    explorer->noteVisited(p, 0);
  }
  if (has_modes && std::getline(modes, line))
    throw std::invalid_argument("快照轨迹模式有多余行");
  explorer->goal_serial_ = 1;
  explorer->phase_ = explorer->returning() ? TravelPhase::Backtrack :
                     visual ? TravelPhase::Visual :
                     (context.motion == "BRANCH" ? TravelPhase::Dfs : TravelPhase::Home);
  auto& stats = explorer->stats_;
  stats.elapsed = saved["elapsed_sim_s"].as<double>();
  stats.start_time = now - stats.elapsed;
  stats.distance = saved["distance_m"].as<double>();
  stats.backtrack_distance = saved["backtrack_distance_m"].as<double>();
  stats.dfs_distance = saved["dfs_distance_m"].as<double>(0);
  stats.home_distance = saved["home_distance_m"].as<double>(0);
  stats.frontier_distance = saved["frontier_distance_m"].as<double>(0);
  stats.visual_distance = saved["visual_distance_m"].as<double>(0);
  stats.visual_stations = saved["visual_stations_completed"].as<int>(0);
  stats.visual_skipped = saved["visual_stations_skipped"].as<int>(0);
  explorer->visual_started_ = saved["visual_survey_started"].as<bool>(false);
  auto restore_sites = [&](const char* key, std::vector<Point>& sites) {
    for (const auto& xy : saved[key]) {
      const Point p{xy[0].as<double>(), xy[1].as<double>()};
      if (!std::isfinite(p.x) || !std::isfinite(p.y))
        throw std::invalid_argument("快照中的视觉观察坐标无效");
      sites.push_back(p);
    }
  };
  restore_sites("visual_sweep_xy_m", explorer->visual_sweeps_);
  restore_sites("visual_table_centres_m", explorer->surveyed_surfaces_);
  if (visual) {
    const auto pending = saved["visual_pending_xy_m"];
    if (stats.visual_stations < 0 || stats.visual_skipped < 0 ||
        explorer->visual_sweeps_.size() != static_cast<std::size_t>(stats.visual_stations) ||
        stats.visual_stations >= cfg.visual_station_limit ||
        stats.visual_skipped >= cfg.visual_station_limit - stats.visual_stations)
      throw std::invalid_argument("视觉补拍计数与已完成的站位不一致");
    if (pending) {
      const int remaining = cfg.visual_station_limit - stats.visual_stations - stats.visual_skipped;
      if (!pending.IsSequence() || pending.size() >= static_cast<std::size_t>(remaining))
        throw std::invalid_argument("待补拍列表无效或超出任务站点上限");
      restore_sites("visual_pending_xy_m", explorer->visual_pending_);
    } else if (stats.visual_stations || stats.visual_skipped ||
               distance(current.base.p, context.goal) > cfg.goal_position_tolerance) {
      throw std::invalid_argument("旧版视觉快照缺少剩余站位，只能在首站原地重新选站");
    }
  }
  stats.unclassified_distance =
      saved["unclassified_distance_m"].as<double>(stats.distance - stats.backtrack_distance);
  stats.complete_history = has_modes && saved["phase_history_complete"].as<bool>(false);
  stats.repeated_failure_distance = saved["repeated_failed_travel_m"].as<double>(0);
  stats.planning_failures = saved["planning_failures"].as<int>(0);
  stats.backtracks = saved["backtracks"].as<int>();
  stats.plans = saved["plans"].as<int>();
  stats.failed_goals = saved["failed_goals"].as<int>();
  stats.emergencies = saved["emergency_stops"].as<int>();
  stats.obstacle_stops = saved["obstacle_stops"].as<int>();
  stats.frontier_visits = saved["frontier_visits"].as<int>();
  stats.match_attempts = saved["match_attempts"].as<int>(0);
  stats.match_pose_candidates = saved["match_pose_candidates"].as<int>(0);
  stats.match_feature_rejections = saved["match_feature_rejections"].as<int>(0);
  stats.confirmed_revisits = saved["confirmed_revisits"].as<int>(0);
  // 复核路径重新逐帧计算未决数，先前原因仍完整保存在原始归档中。
  if (!review) explorer->partial_reason_ = saved["partial_reason"].as<std::string>("");
  if (const auto history = saved["planning_events"]) {
    if (!history.IsSequence() || history.size() > 128)
      throw std::invalid_argument("快照规划事件数量无效");
    for (const auto& item : history) {
      PlanningEvent event;
      event.time = item["time"].as<double>();
      event.robot = {{item["robot_x"].as<double>(), item["robot_y"].as<double>()},
                     item["robot_yaw"].as<double>()};
      event.goal = {item["goal_x"].as<double>(), item["goal_y"].as<double>()};
      event.selected = {item["selected_x"].as<double>(), item["selected_y"].as<double>()};
      event.motion = item["motion"].as<std::string>();
      event.attempt = item["attempt"].as<int>();
      event.planned = item["planned"].as<bool>();
      event.report.direct_failure = item["direct_failure"].as<std::string>();
      event.report.final_failure = item["final_failure"].as<std::string>();
      event.report.safe_candidates = item["safe_candidates"].as<int>();
      event.report.tested_candidates = item["tested_candidates"].as<int>();
      event.report.continuous_candidates = item["continuous_candidates"].as<int>(0);
      event.report.used_tolerance = item["used_tolerance"].as<bool>();
      event.report.used_continuous = item["used_continuous"].as<bool>(false);
      explorer->planning_events_.push_back(std::move(event));
    }
  }
  if (const auto visits = saved["frontier_visits_history"]) {
    for (const auto& item : visits) {
      Visit visit{{item["boundary_x"].as<double>(), item["boundary_y"].as<double>()},
                  {item["view_x"].as<double>(), item["view_y"].as<double>()},
                  item["attempts"].as<int>()};
      visit.failures = item["failures"].as<int>(0);
      visit.last_time = item["last_time"].as<double>(now);
      visit.unknown_cells = item["unknown_cells"].as<int>(-1);
      if (item["normal_rad"])
        visit.normal = item["normal_rad"].as<double>();
      visit.reason = item["reason"].as<std::string>("");
      explorer->frontier_visits_.push_back(visit);
    }
  }
  if (frontier) {
    auto& visits = explorer->frontier_visits_;
    auto active = std::find_if(visits.rbegin(), visits.rend(), [&](const Visit& v) {
      return v.attempts > 0 && distance(v.view, old_view) <= 1e-6;
    });
    if (active == visits.rend() || saved["reobservation_view"] || saved["reobserving"].as<bool>(false) ||
        saved["frontier_after_return"] || saved["reobservation_attempts"].as<int>(0))
      throw std::invalid_argument("前沿快照缺少匹配的观测记录或仍在重新观察");
    --active->attempts;
    explorer->frontier_check_stamp_ = current.stamp;
  }
  if (const auto pending = saved["frontier_after_return"]) {
    const int visit = pending["visit"].as<int>();
    const Point p{pending["x"].as<double>(), pending["y"].as<double>()};
    if (context.motion != "FAILED_RETURN" || visit < 0 ||
        static_cast<std::size_t>(visit) >= explorer->frontier_visits_.size() ||
        !std::isfinite(p.x) || !std::isfinite(p.y))
      throw std::invalid_argument("快照中的返航补查目标无效");
    explorer->active_visit_ = visit;
    explorer->frontier_after_return_ = p;
  }
  for (auto item : saved["navigation_failures"]) explorer->failures_.push_back(loadFailure(item));
  for (auto item : saved["braking_rejections"]) {
    explorer->braking_events_.push_back(
        {item["time"].as<double>(),
         item["map_age_s"].as<double>(),
         item["measured_linear"].as<double>(),
         {{item["x"].as<double>(), item["y"].as<double>()}, item["yaw"].as<double>()},
         {item["previous_linear"].as<double>(), item["previous_angular"].as<double>()},
         {item["requested_linear"].as<double>(), item["requested_angular"].as<double>()},
         item["reason"].as<std::string>()});
  }
  explorer->scan_ = current;
  explorer->target_ = context.goal;
  explorer->reobservation_attempts_ = saved["reobservation_attempts"].as<int>(0);
  if (explorer->reobservation_attempts_ < 0 || explorer->reobservation_attempts_ > 1)
    throw std::invalid_argument("快照重新观察次数无效");
  if (auto view = saved["reobservation_view"]; view && view.IsMap()) {
    explorer->reobservation_view_ = Point{view["x"].as<double>(), view["y"].as<double>()};
    if (!std::isfinite(explorer->reobservation_view_->x) ||
        !std::isfinite(explorer->reobservation_view_->y))
      throw std::invalid_argument("快照重新观察位置无效");
  }
  explorer->active_path_ = context.active_path;
  explorer->previous_state_ = review ? State::Incomplete : State::Error;
  // 校验完成后从规划阶段重新求路，旧引导不能直接恢复为速度输出。
  explorer->state_ = checking ? State::CheckingFrontier : State::Planning;
  explorer->last_tick_ = explorer->last_map_progress_ = explorer->retry_at_ = now;
  explorer->max_known_ = explorer->grid_->known();
  if (visual && !saved["visual_pending_xy_m"]) {
    // 旧版首站尚无完成记录。根据实时地图从头选站，不能把中断的半圈计为完成。
    explorer->visual_started_ = false;
    explorer->visual_surfaces_.swap(explorer->surveyed_surfaces_);
    explorer->surveyOrHome(now);
  }
  if (state == "ERROR") explorer->last_failure_ = context;
  if (stopped) explorer->last_failure_ = loadFailure(saved["last_failure"]);
  explorer->wall_start_ = std::chrono::steady_clock::now();
  explorer->cpu_start_ = std::clock();
  return explorer;
}
}  // namespace ae
