#include "autonomous_exploration/explorer.hpp"
#include <fstream>
#include <yaml-cpp/yaml.h>

namespace ae {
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
  for (double v :
       {context.time, context.robot.p.x, context.robot.p.y, context.robot.yaw, context.goal.x,
        context.goal.y, current.stamp, current.base.p.x, current.base.p.y, current.base.yaw, now})
    if (!std::isfinite(v))
      throw std::invalid_argument("快照或当前位姿不是有限数");
  if (!current.reliable || current.near_return || current.stamp <= context.time || now < current.stamp)
    throw std::invalid_argument("恢复需要时间连续且有效的当前扫描");
  if (distance(context.robot.p, current.base.p) > cfg.goal_position_tolerance ||
      std::abs(wrap(context.robot.yaw - current.base.yaw)) > cfg.goal_yaw_tolerance)
    throw std::invalid_argument("机器人已离开故障位姿，无法直接恢复旧 DFS 栈");

  auto explorer = std::make_unique<Explorer>(cfg, body);
  explorer->grid_ = Grid::loadSnapshot(cfg, body, dir, saved["map_clipped"].as<bool>());
  explorer->graph_ = Topology::load(dir / "topology.yaml");
  if (explorer->graph_.stack.empty() || explorer->graph_.stack.size() != context.stack_depth)
    throw std::invalid_argument("快照 DFS 栈与故障记录不一致");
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
  if (distance(explorer->graph_.nodes.at(expected).pose.p, context.goal) > 1e-6)
    throw std::invalid_argument("快照目标与 DFS 栈中的回溯节点不一致");
  if (context.active_path >= 0 && !explorer->graph_.paths.count(context.active_path))
    throw std::invalid_argument("快照活动路径不存在");
  if (explorer->motion_ == Motion::LoopReturn && context.active_path < 0)
    throw std::invalid_argument("环路回退缺少活动路径");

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

  auto& stats = explorer->stats_;
  stats.elapsed = saved["elapsed_sim_s"].as<double>();
  stats.start_time = now - stats.elapsed;
  stats.distance = saved["distance_m"].as<double>();
  stats.backtrack_distance = saved["backtrack_distance_m"].as<double>();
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
      event.report.used_tolerance = item["used_tolerance"].as<bool>();
      explorer->planning_events_.push_back(std::move(event));
    }
  }
  if (const auto visits = saved["frontier_visits_history"]) {
    for (const auto& item : visits) {
      Visit visit{{item["boundary_x"].as<double>(), item["boundary_y"].as<double>()},
                  {item["view_x"].as<double>(), item["view_y"].as<double>()},
                  item["attempts"].as<int>()};
      explorer->frontier_visits_.push_back(visit);
    }
  }
  explorer->scan_ = current;
  explorer->target_ = context.goal;
  explorer->active_path_ = context.active_path;
  explorer->state_ = State::Planning;
  explorer->last_tick_ = explorer->last_map_progress_ = explorer->retry_at_ = now;
  explorer->max_known_ = explorer->grid_->known();
  explorer->last_failure_ = context;
  explorer->wall_start_ = std::chrono::steady_clock::now();
  explorer->cpu_start_ = std::clock();
  return explorer;
}
}  // namespace ae
