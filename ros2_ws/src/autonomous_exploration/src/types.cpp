#include "autonomous_exploration/types.hpp"
namespace ae {
void Footprint::validate() const {
  if (!std::isfinite(width) || !std::isfinite(radius) || width <= 0 || radius < width * 0.5)
    throw std::invalid_argument("碰撞外形宽度或转动半径无效");
}
// 参数组合也要满足物理关系，例如制动余量、回溯容差和节点间距必须彼此相容。
void Config::validate() const {
#define AE_PARAM(type, name, value)              \
  if (!std::isfinite(static_cast<double>(name))) \
    throw std::invalid_argument(#name);
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  if (visual_station_radius < 0.5 || visual_station_limit < 1 || visual_table_range < 1.0)
    throw std::invalid_argument("无效的视觉覆盖半径或站点上限");
  for (double v : {slam_map_timeout, slam_pose_timeout, tf_timeout, correction_distance,
                   correction_angle, map_resolution,        safety_margin,
                   lidar_max_range,       beam_fill_angle,
                   opening_jump,          node_min_distance,
                   node_match_distance,   branch_depth,
                   branch_range,          branch_angle,
                   max_blind_angle,       observation_range,
                   observation_timeout,   frontier_view_range,
                   min_gain_area,         goal_position_tolerance,
                   goal_yaw_tolerance,    lookahead,
                   max_linear_velocity,   max_angular_velocity,
                   linear_acceleration,   brake_deceleration,
                   angular_acceleration,  reaction_time,
                   control_frequency,     scan_timeout,
                   odom_timeout,          retry_delay,
                   progress_timeout,      mission_stall_timeout,
                   shortcut_length,       tracking_turn_angle,
                   tracking_heading_gain, trajectory_spacing})
    if (v <= 0)
      throw std::invalid_argument("距离、采样周期及运动参数必须为正");
  for (double weight :
       {clearance_weight, visibility_weight, range_weight, entrance_weight, gain_weight,
        distance_weight, frontier_incidence_weight, frontier_failure_weight, frontier_turn_weight})
    if (weight < 0)
      throw std::invalid_argument("权重必须非负");
  if (map_cells < 32 || map_cells > 2048 || map_max_cells < map_cells || map_max_cells > 2048 ||
      map_resolution < 0.01 || map_resolution > 0.5 || lidar_min_range < 0 || emergency_clearance < 0 ||
      odom_jump_angle <= 0 || odom_jump_angle >= pi || tracking_turn_angle > pi ||
      feature_tolerance < 0 || observation_samples < 1 || max_path_retry < 1 ||
      frontier_confirmations < 2 || frontier_confirmations > 100 || frontier_cooldown <= 0 ||
      frontier_change_area <= 0 || frontier_cluster_angle <= 0 || frontier_cluster_angle > pi ||
      entrance_width_ratio <= 0 || entrance_width_ratio > 1 || frontier_min_cells < 1 ||
      free_evidence < 1 || hit_evidence < 1 || beam_fill_angle > max_blind_angle ||
      branch_angle >= pi || frontier_view_range > map_resolution * map_cells ||
      map_resolution * map_cells < 4 * branch_depth || lidar_min_range >= lidar_max_range ||
      node_match_distance > node_min_distance || branch_range < branch_depth ||
      goal_position_tolerance >= node_min_distance || emergency_clearance >= safety_margin ||
      max_blind_angle >= pi / 2 || feature_tolerance > 1 || control_frequency < 2 ||
      observation_samples > 2048 || control_frequency > 200 || max_path_retry > 100 ||
      evidence_limit > 120 || std::max(hit_evidence, free_evidence) > evidence_limit)
    throw std::invalid_argument("地图、感知、控制或安全参数组合无效");
}
}  // namespace ae
