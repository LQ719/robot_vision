#include "autonomous_exploration/explorer.hpp"
#include <fstream>
#include <iomanip>
#include <set>
#include <sys/resource.h>
#include <yaml-cpp/yaml.h>

namespace ae {
// 保存的是同一决策时刻的地图、拓扑、实际轨迹和未解决的前沿。
// 真值覆盖率与碰撞次数只能由持有参考场景的独立评价器填写。
static YAML::Node failureRecord(const FailureContext& failure) {
  YAML::Node item;
  item["scan_stamp"] = failure.time;
  item["time"] = failure.time_detected;
  item["robot_x"] = failure.robot.p.x;
  item["robot_y"] = failure.robot.p.y;
  item["robot_yaw"] = failure.robot.yaw;
  item["goal_x"] = failure.goal.x;
  item["goal_y"] = failure.goal.y;
  item["motion"] = failure.motion;
  item["state"] = failure.state;
  item["previous_state"] = failure.previous_state;
  item["reason"] = failure.reason;
  item["planning_failure"] = failure.planning_reason;
  item["current_node"] = failure.node;
  item["parent_node"] = failure.parent;
  item["active_path_id"] = failure.active_path;
  item["plan_attempts"] = failure.plan_attempts;
  item["stack_depth"] = failure.stack_depth;
  item["stack"] = YAML::Node(YAML::NodeType::Sequence);
  for (const auto& frame : failure.stack) item["stack"].push_back(frame.node);
  return item;
}
// 保存足够的中间证据，让离线程序能重放规划并区分原目标、实际位姿与替代落点。
void Explorer::save(const std::filesystem::path& dir) const {
  if (!grid_)
    throw std::runtime_error("地图尚无数据");
  std::filesystem::create_directories(dir);
  grid_->save(dir);
  graph_.save(dir / "topology.yaml");
  // 连同投图时实际使用的逐束结果一起保存：坐标与 scan_.base 同属于规划系。
  // 这不是未经变换的 LaserScan；每束原点也被保留，以支持检查运动补偿。
  std::ofstream rays(dir / "scan.csv");
  rays.exceptions(std::ios::failbit | std::ios::badbit);
  rays << "index,origin_x_m,origin_y_m,end_x_m,end_y_m,angle_rad,range_m,echo\n"
       << std::setprecision(17);
  for (std::size_t i = 0; i < scan_.rays.size(); ++i) {
    const auto& r = scan_.rays[i];
    const char* echo = r.echo == Echo::Hit ? "HIT" : (r.echo == Echo::Clear ? "CLEAR" : "INVALID");
    rays << i << ',' << r.origin.x << ',' << r.origin.y << ',' << r.end.x << ',' << r.end.y << ','
         << r.angle << ',' << r.range << ',' << echo << '\n';
  }
  rays.close();
  YAML::Node parameters;
#define AE_PARAM(type, name, value) parameters[#name] = cfg_.name;
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  std::ofstream config(dir / "algorithm_parameters.yaml");
  config.exceptions(std::ios::failbit | std::ios::badbit);
  config << parameters << '\n';
  config.close();
  YAML::Node report;
  report["snapshot_version"] = cfg_.use_slam ? 2 : 1;
  if (cfg_.use_slam) {
    report["correction_pending"] = awaitingCorrection() || arrival_min_travel_ > 0;
    report["slam_corrections"] = corrections_;
    report["graph_vertices"] = anchors_.size();
    report["active_path"] = active_path_;
    report["resume_state"] = stateName(saved_state_);
    if (stationaryReview()) {
      report["stationary_review_of"] = review_source_;
      report["stationary_review_confirmations"] = frontier_confirmed_;
    }
    std::ofstream points(dir / "anchors.csv");
    points.exceptions(std::ios::badbit | std::ios::failbit);
    points << "id,x_m,y_m\n" << std::setprecision(17);
    for (const auto& [id,p] : anchors_) points << id << ',' << p.x << ',' << p.y << '\n';
    points.close();
    std::ofstream epochs(dir / "anchor_epochs.csv");
    epochs.exceptions(std::ios::badbit | std::ios::failbit);
    epochs << "map_stamp_s,last_id\n" << std::setprecision(17);
    for (const auto& [stamp,id] : anchor_epochs_) epochs << stamp << ',' << id << '\n';
    epochs.close();
    if (home_signature_) {
      for (auto range : home_signature_->ranges) report["home_signature"]["ranges"].push_back(range);
      report["home_signature"]["openings"] = home_signature_->openings;
      report["home_signature"]["free_mask"] = home_signature_->free_mask;
      report["home_signature"]["known_mask"] = home_signature_->known_mask;
    }
  }
  report["state"] = stateName(state_);
  report["reason"] = reason_;
  report["previous_state"] = stateName(previous_state_);
  report["home_pose"] = YAML::Null;
  if (home_pose_) {
    report["home_pose"]["x"] = home_pose_->p.x;
    report["home_pose"]["y"] = home_pose_->p.y;
    report["home_pose"]["yaw"] = home_pose_->yaw;
  }
  report["return_to_initial_node"] = cfg_.return_to_initial_node || !home_pose_;
  report["require_home_yaw"] = cfg_.require_home_yaw;
  report["returned_home"] = stats_.home_error.has_value();
  report["elapsed_sim_s"] = stats_.elapsed;
  report["distance_m"] = stats_.distance;
  report["backtrack_distance_m"] = stats_.backtrack_distance;
  report["dfs_distance_m"] = stats_.dfs_distance;
  report["frontier_distance_m"] = stats_.frontier_distance;
  report["visual_distance_m"] = stats_.visual_distance;
  report["visual_stations_completed"] = stats_.visual_stations;
  report["visual_stations_skipped"] = stats_.visual_skipped;
  report["visual_survey_started"] = visual_started_;
  auto sites = [](const std::vector<Point>& points) {
    YAML::Node rows(YAML::NodeType::Sequence);
    for (const Point p : points) {
      YAML::Node xy;
      xy.push_back(p.x);
      xy.push_back(p.y);
      rows.push_back(xy);
    }
    return rows;
  };
  report["planned_path_xy_m"] = sites(route_);
  report["visual_sweep_xy_m"] = sites(visual_sweeps_);
  if (cfg_.use_slam)
    report["visual_pending_xy_m"] = sites(visual_pending_);
  report["visual_table_centres_m"] = sites(surveyed_surfaces_);
  report["home_distance_m"] = stats_.home_distance;
  report["unclassified_distance_m"] = stats_.unclassified_distance;
  report["phase_history_complete"] = stats_.complete_history;
  report["repeated_failed_travel_m"] = stats_.repeated_failure_distance;
  report["planning_failures"] = stats_.planning_failures;
  std::set<int> entrances;
  int completed = 0, observed = 0, unreachable = 0, connected = 0;
  for (const auto& [id, path] : graph_.paths) {
    if (path.entrance_id >= 0)
      entrances.insert(path.entrance_id);
    completed += path.state == PathState::Explored;
    observed += path.state == PathState::Observed;
    unreachable += path.state == PathState::Unreachable;
    connected += path.to >= 0;
  }
  report["entrances"] = entrances.size();
  report["connected_edges"] = connected;
  report["completed_paths"] = completed;
  report["observed_paths"] = observed;
  report["unreachable_paths"] = unreachable;
  report["topological_processing_fraction"] = YAML::Null;
  if (!graph_.paths.empty())
    report["topological_processing_fraction"] = double(completed + observed) / graph_.paths.size();
  report["frontier_check_stamp"] = YAML::Null;
  report["reachable_frontiers_at_last_check"] = YAML::Null;
  if (frontier_check_stamp_ > 0) {
    report["frontier_check_stamp"] = frontier_check_stamp_;
    report["reachable_frontiers_at_last_check"] =
        std::count_if(fronts_.begin(), fronts_.end(), [](const Frontier& f) { return f.reachable; });
  }
  report["failure_reason"] = state_ == State::Completed ? "" : reason_;
  report["reachable_free_coverage"] = YAML::Null;
  report["robot_center_coverage"] = YAML::Null;
  report["backtracks"] = stats_.backtracks;
  report["plans"] = stats_.plans;
  report["failed_goals"] = stats_.failed_goals;
  report["emergency_stops"] = stats_.emergencies;
  report["obstacle_stops"] = stats_.obstacle_stops;
  report["nodes"] = graph_.nodes.size();
  report["paths"] = graph_.paths.size();
  report["node_matches"] = graph_.matches;
  report["match_attempts"] = stats_.match_attempts;
  report["match_pose_candidates"] = stats_.match_pose_candidates;
  report["match_feature_rejections"] = stats_.match_feature_rejections;
  report["confirmed_revisits"] = stats_.confirmed_revisits;
  report["frontier_visits"] = stats_.frontier_visits;
  report["map_clipped"] = grid_->clipped();
  report["last_scan_clipped"] = grid_->lastScanClipped();
  report["map_cells"] = grid_->width();
  report["map_width"] = grid_->width();
  report["map_height"] = grid_->height();
  report["map_resolution"] = grid_->resolution();
  report["map_revision"] = grid_->revision();
  report["map_stamp"] = grid_->stamp();
  report["map_source"] = grid_->external() ? "slam_toolbox" : "ray_integration";
  report["map_origin_x"] = grid_->origin().x;
  report["map_origin_y"] = grid_->origin().y;
  report["unknown_cells_in_map"] = grid_->count() - grid_->known();
  report["footprint_width_m"] = body_.width;
  report["rotation_radius_m"] = body_.radius;
  report["safety_margin_m"] = cfg_.safety_margin;
  report["free_evidence"] = cfg_.free_evidence;
  report["hit_evidence"] = cfg_.hit_evidence;
  report["evidence_limit"] = cfg_.evidence_limit;
  report["goal_position_tolerance_m"] = cfg_.goal_position_tolerance;
  report["goal_yaw_tolerance_rad"] = cfg_.goal_yaw_tolerance;
  report["partial_reason"] = partial_reason_;
  report["home_error_m"] = YAML::Null;
  if (stats_.home_error)
    report["home_error_m"] = *stats_.home_error;
  report["observable_free_coverage"] = YAML::Null;
  report["collisions"] = YAML::Null;
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) == 0)
    report["process_peak_rss_kib"] = usage.ru_maxrss;
  if (auto cpu = cpuPercent())
    report["process_cpu_percent_since_start"] = *cpu;
  report["last_scan_stamp"] = scan_.stamp;
  report["robot_pose"]["x"] = scan_.base.p.x;
  report["robot_pose"]["y"] = scan_.base.p.y;
  report["robot_pose"]["yaw"] = scan_.base.yaw;
  report["target"]["x"] = target_.x;
  report["target"]["y"] = target_.y;
  report["current_motion"] = motionName(motion_);
  report["reobserving"] = reobserving_;
  report["reobservation_attempts"] = reobservation_attempts_;
  if (reobservation_view_) {
    report["reobservation_view"]["x"] = reobservation_view_->x;
    report["reobservation_view"]["y"] = reobservation_view_->y;
  }
  const auto feature = signature(scan_, *grid_, cfg_);
  YAML::Node feature_ranges(YAML::NodeType::Sequence);
  for (double range : feature.ranges)
    feature_ranges.push_back(range);
  report["last_scan_signature"]["ranges"] = feature_ranges;
  report["last_scan_signature"]["openings"] = feature.openings;
  report["last_scan_signature"]["free_mask"] = feature.free_mask;
  report["last_scan_signature"]["known_mask"] = feature.known_mask;
  YAML::Node stack(YAML::NodeType::Sequence);
  // 存栈时同时保存节点和来边，恢复时要由这两项核对父子连接。
  for (const auto& frame : graph_.stack) {
    YAML::Node item;
    item["node_id"] = frame.node;
    item["entered_path_id"] = frame.entered;
    stack.push_back(item);
  }
  report["dfs_stack"] = stack;
  if (last_failure_)
    report["last_failure"] = failureRecord(*last_failure_);
  report["navigation_failures"] = YAML::Node(YAML::NodeType::Sequence);
  for (const auto& f : failures_) report["navigation_failures"].push_back(failureRecord(f));
  // 保留制动拒绝时的速度和地图龄期，便于比较静态可行路线与当时能否安全停车。
  report["braking_rejections"] = YAML::Node(YAML::NodeType::Sequence);
  for (const auto& e : braking_events_) {
    YAML::Node item;
    item["time"] = e.time;
    item["map_age_s"] = e.age;
    item["measured_linear"] = e.measured;
    item["previous_linear"] = e.previous.linear;
    item["requested_linear"] = e.requested.linear;
    item["previous_angular"] = e.previous.angular;
    item["requested_angular"] = e.requested.angular;
    item["x"] = e.pose.p.x;
    item["y"] = e.pose.p.y;
    item["yaw"] = e.pose.yaw;
    item["reason"] = e.reason;
    report["braking_rejections"].push_back(item);
  }
  YAML::Node planning(YAML::NodeType::Sequence);
  for (const auto& event : planning_events_) {
    YAML::Node item;
    item["time"] = event.time;
    item["robot_x"] = event.robot.p.x;
    item["robot_y"] = event.robot.p.y;
    item["robot_yaw"] = event.robot.yaw;
    item["goal_x"] = event.goal.x;
    item["goal_y"] = event.goal.y;
    item["selected_x"] = event.selected.x;
    item["selected_y"] = event.selected.y;
    item["motion"] = event.motion;
    item["attempt"] = event.attempt;
    item["planned"] = event.planned;
    item["direct_failure"] = event.report.direct_failure;
    item["final_failure"] = event.report.final_failure;
    item["safe_candidates"] = event.report.safe_candidates;
    item["tested_candidates"] = event.report.tested_candidates;
    item["continuous_candidates"] = event.report.continuous_candidates;
    item["used_tolerance"] = event.report.used_tolerance;
    item["used_continuous"] = event.report.used_continuous;
    planning.push_back(item);
  }
  report["planning_events"] = planning;
  YAML::Node visits(YAML::NodeType::Sequence);
  for (const auto& visit : frontier_visits_) {
    YAML::Node item;
    item["boundary_x"] = visit.boundary.x;
    item["boundary_y"] = visit.boundary.y;
    item["view_x"] = visit.view.x;
    item["view_y"] = visit.view.y;
    item["attempts"] = visit.attempts;
    item["failures"] = visit.failures;
    item["last_time"] = visit.last_time;
    if (visit.normal)
      item["normal_rad"] = *visit.normal;
    item["unknown_cells"] = visit.unknown_cells;
    item["reason"] = visit.reason;
    visits.push_back(item);
  }
  report["frontier_visits_history"] = visits;
  if (frontier_after_return_) {
    report["frontier_after_return"]["visit"] = active_visit_;
    report["frontier_after_return"]["x"] = frontier_after_return_->x;
    report["frontier_after_return"]["y"] = frontier_after_return_->y;
  }
  YAML::Node remaining(YAML::NodeType::Sequence);
  for (const auto& f : fronts_) {
    YAML::Node item;
    item["boundary_x"] = f.boundary.x;
    item["boundary_y"] = f.boundary.y;
    item["view_x"] = f.view.x;
    item["view_y"] = f.view.y;
    item["reachable"] = f.reachable;
    item["occluded_pocket"] = f.occluded_pocket;
    item["gain_m2"] = f.gain;
    item["reason"] = f.reason;
    item["cells"] = f.cells;
    item["path_cost_m"] = f.cost;
    item["unknown_region"] = f.touches_map_border ? "extends_to_map_border" : "enclosed_in_current_map";
    remaining.push_back(item);
  }
  report["frontiers"] = remaining;
  std::ofstream out(dir / "summary.yaml");
  out.exceptions(std::ios::failbit | std::ios::badbit);
  out << report << '\n';
  out.close();
  std::ofstream track(dir / "trajectory.csv");
  track.exceptions(std::ios::failbit | std::ios::badbit);
  track << "x_m,y_m\n" << std::setprecision(17);
  for (Point p : trajectory_)
    track << p.x << ',' << p.y << '\n';
  track.close();
  std::ofstream modes(dir / "trajectory_modes.csv");
  modes.exceptions(std::ios::failbit | std::ios::badbit);
  modes << "x_m,y_m,phase\n" << std::setprecision(17);
  for (std::size_t i = 0; i < trajectory_.size(); ++i)
    modes << trajectory_[i].x << ',' << trajectory_[i].y << ',' << phaseName(phases_.at(i)) << '\n';
  modes.close();
  // Keep the legacy CSV contracts. A separate column file carries the measured source clock.
  std::ofstream stamps(dir / "trajectory_time.csv");
  stamps << "index,scan_stamp_s\n" << std::setprecision(17);
  for (std::size_t i = 0; i < trajectory_stamps_.size(); ++i) {
    stamps << i << ',';
    if (std::isfinite(trajectory_stamps_[i])) stamps << trajectory_stamps_[i];
    stamps << '\n';
  }

  // 标量以 CSV 导出。真值缺失留空；字符串按 CSV 规则处理引号、逗号和换行。
  std::ofstream metrics(dir / "metrics.csv");
  metrics.exceptions(std::ios::failbit | std::ios::badbit);
  bool first = true;
  std::vector<std::string> fields;
  for (const auto& field : report) {
    if (!field.second.IsScalar() && !field.second.IsNull())
      continue;
    if (!first)
      metrics << ',';
    first = false;
    metrics << field.first.Scalar();
    fields.push_back(field.second.IsNull() ? "" : field.second.Scalar());
  }
  metrics << '\n';
  for (std::size_t i = 0; i < fields.size(); ++i) {
    if (i)
      metrics << ',';
    metrics << '"';
    for (char c : fields[i]) {
      if (c == '"')
        metrics << '"';
      metrics << c;
    }
    metrics << '"';
  }
  metrics << '\n';
  metrics.close();
}
}  // namespace ae
