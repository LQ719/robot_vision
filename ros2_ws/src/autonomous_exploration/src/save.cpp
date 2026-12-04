#include "autonomous_exploration/explorer.hpp"
#include <fstream>
#include <iomanip>
#include <sys/resource.h>
#include <yaml-cpp/yaml.h>

namespace ae {
// 保存的是同一决策时刻的地图、拓扑、实际轨迹和未解决的前沿。
// 真值覆盖率与碰撞次数只能由持有参考场景的独立评价器填写。
void Explorer::save(const std::filesystem::path& dir) const {
  if (!grid_)
    throw std::runtime_error("地图尚无数据");
  std::filesystem::create_directories(dir);
  grid_->save(dir);
  graph_.save(dir / "topology.yaml");
  // 连同投图时实际使用的逐束结果一起保存：坐标与 scan_.base 同属于里程计系。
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
  report["snapshot_version"] = 1;
  report["state"] = stateName(state_);
  report["reason"] = reason_;
  report["elapsed_sim_s"] = stats_.elapsed;
  report["distance_m"] = stats_.distance;
  report["backtrack_distance_m"] = stats_.backtrack_distance;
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
  report["map_cells"] = grid_->size();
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
  const auto feature = signature(scan_, *grid_, cfg_);
  YAML::Node feature_ranges(YAML::NodeType::Sequence);
  for (double range : feature.ranges)
    feature_ranges.push_back(range);
  report["last_scan_signature"]["ranges"] = feature_ranges;
  report["last_scan_signature"]["openings"] = feature.openings;
  report["last_scan_signature"]["free_mask"] = feature.free_mask;
  report["last_scan_signature"]["known_mask"] = feature.known_mask;
  YAML::Node stack(YAML::NodeType::Sequence);
  for (const auto& frame : graph_.stack) {
    YAML::Node item;
    item["node_id"] = frame.node;
    item["entered_path_id"] = frame.entered;
    stack.push_back(item);
  }
  report["dfs_stack"] = stack;
  if (last_failure_) {
    const auto& failure = *last_failure_;
    YAML::Node item;
    item["scan_stamp"] = failure.time;
    item["robot_x"] = failure.robot.p.x;
    item["robot_y"] = failure.robot.p.y;
    item["robot_yaw"] = failure.robot.yaw;
    item["goal_x"] = failure.goal.x;
    item["goal_y"] = failure.goal.y;
    item["motion"] = failure.motion;
    item["reason"] = failure.reason;
    item["active_path_id"] = failure.active_path;
    item["plan_attempts"] = failure.plan_attempts;
    item["stack_depth"] = failure.stack_depth;
    report["last_failure"] = item;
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
    item["used_tolerance"] = event.report.used_tolerance;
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
    visits.push_back(item);
  }
  report["frontier_visits_history"] = visits;
  YAML::Node remaining(YAML::NodeType::Sequence);
  for (const auto& f : fronts_) {
    YAML::Node item;
    item["boundary_x"] = f.boundary.x;
    item["boundary_y"] = f.boundary.y;
    item["view_x"] = f.view.x;
    item["view_y"] = f.view.y;
    item["reachable"] = f.reachable;
    item["gain_m2"] = f.gain;
    item["reason"] = f.reason;
    item["cells"] = f.cells;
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
}
}  // namespace ae
