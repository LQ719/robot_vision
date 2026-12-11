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
                                            double now) {
  const auto saved = YAML::LoadFile((dir / "summary.yaml").string());
  if (saved["snapshot_version"].as<int>(0) != 1 || saved["state"].as<std::string>() != "ERROR")
    throw std::invalid_argument("快照不是可恢复的探索错误状态");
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

  const auto failure = saved["last_failure"];
  if (!failure)
    throw std::invalid_argument("快照缺少失败时的运动上下文");
  auto context = loadFailure(failure);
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
  explorer->grid_ = Grid::loadSnapshot(cfg, body, dir, saved["map_clipped"].as<bool>());
  explorer->graph_ = Topology::load(dir / "topology.yaml");
  if (explorer->graph_.stack.empty() || explorer->graph_.stack.size() != context.stack_depth)
    throw std::invalid_argument("快照 DFS 栈与故障记录不一致");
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
  if (context.motion == "BACKTRACK") {
    if (explorer->graph_.stack.size() < 2)
      throw std::invalid_argument("回溯快照缺少父节点");
    expected = explorer->graph_.stack[explorer->graph_.stack.size() - 2].node;
    explorer->motion_ = Motion::Backtrack;
  } else if (context.motion == "LOOP_RETURN" || context.motion == "FAILED_RETURN") {
    expected = explorer->graph_.stack.back().node;
    explorer->motion_ = context.motion == "LOOP_RETURN" ? Motion::LoopReturn : Motion::FailedReturn;
  } else if (context.motion == "HOME") {
    expected = explorer->graph_.nodes.front().id;
    explorer->motion_ = Motion::Home;
  } else {
    throw std::invalid_argument("该错误类型没有可验证的回溯或返航上下文");
  }
  const auto expected_goal =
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
  explorer->grid_->integrate(current);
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
  explorer->phase_ = explorer->returning() ? TravelPhase::Backtrack : TravelPhase::Home;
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
  explorer->partial_reason_ = saved["partial_reason"].as<std::string>("");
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
  explorer->previous_state_ = State::Error;
  // 校验完成后从规划阶段重新求路，旧引导不能直接恢复为速度输出。
  explorer->state_ = State::Planning;
  explorer->last_tick_ = explorer->last_map_progress_ = explorer->retry_at_ = now;
  explorer->max_known_ = explorer->grid_->known();
  explorer->last_failure_ = context;
  explorer->wall_start_ = std::chrono::steady_clock::now();
  explorer->cpu_start_ = std::clock();
  return explorer;
}
}  // namespace ae
