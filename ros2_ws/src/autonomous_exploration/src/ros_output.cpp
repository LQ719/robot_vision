#include "autonomous_exploration/ros_node.hpp"
#include <yaml-cpp/yaml.h>
#include <sstream>
namespace ae {
// 把同一个探索状态输出为地图、计划路线、实测轨迹、拓扑标记和状态，RViz 只负责呈现。
void ExplorationNode::publishOutputs(const Explorer& explorer) {
  if (!explorer.grid()) {
    std_msgs::msg::String waiting;
    waiting.data = "state: INITIALIZING\nreason: 等待带时间戳的有效扫描与里程计";
    status_pub_->publish(waiting);
    return;
  }
  const auto* grid = explorer.grid();
  const auto& graph = explorer.topology();
  const auto stamp = get_clock()->now();
  std_msgs::msg::Header header;
  header.frame_id = fixed_frame_;
  header.stamp = stamp;
  nav_msgs::msg::OccupancyGrid map;
  map.header = header;
  map.info.map_load_time = stamp;
  map.info.resolution = grid->resolution();
  map.info.width = grid->width();
  map.info.height = grid->height();
  map.info.origin.position.x = grid->origin().x;
  map.info.origin.position.y = grid->origin().y;
  map.info.origin.orientation.z = std::sin(grid->yaw()/2);
  map.info.origin.orientation.w = std::cos(grid->yaw()/2);
  if (grid->external()) {
    map.header.stamp = rclcpp::Time(static_cast<int64_t>(grid->stamp() * 1e9));
    map.info.map_load_time = map.header.stamp;
  }
  map.data = grid->data();
  map_pub_->publish(map);
  auto path = [&](const std::vector<Point>& points) {
    nav_msgs::msg::Path message;
    message.header = header;
    message.poses.reserve(points.size());
    for (auto p : points) {
      geometry_msgs::msg::PoseStamped pose;
      pose.header = header;
      pose.pose.position.x = p.x;
      pose.pose.position.y = p.y;
      pose.pose.orientation.w = 1;
      message.poses.push_back(pose);
    }
    return message;
  };
  path_pub_->publish(path(explorer.route()));
  trajectory_pub_->publish(path(explorer.trajectory()));
  // 目标只在存在引导或正在规划时发布，便于和实际轨迹分开显示。
  if (explorer.guidance().active || explorer.state() == State::Planning) {
    geometry_msgs::msg::PoseStamped target;
    target.header = header;
    target.pose.position.x = explorer.target().x;
    target.pose.position.y = explorer.target().y;
    target.pose.orientation.w = 1;
    target_pub_->publish(target);
  }
  visualization_msgs::msg::MarkerArray markers, front_markers;
  visualization_msgs::msg::Marker clear;
  clear.header = header;
  clear.action = visualization_msgs::msg::Marker::DELETEALL;
  markers.markers.push_back(clear);
  front_markers.markers.push_back(clear);
  auto marker = [&](std::string name, int id, int type) {
    visualization_msgs::msg::Marker m;
    m.header = header;
    m.ns = std::move(name);
    m.id = id;
    m.type = type;
    m.action = visualization_msgs::msg::Marker::ADD;
    m.pose.orientation.w = 1;
    m.color.a = 1;
    return m;
  };
  for (const auto& node : graph.nodes) {
    auto m = marker("nodes", node.id, visualization_msgs::msg::Marker::SPHERE);
    m.pose.position.x = node.pose.p.x;
    m.pose.position.y = node.pose.p.y;
    m.pose.position.z = .12;
    m.scale.x = m.scale.y = m.scale.z = .16;
    const bool current = !graph.stack.empty() && graph.stack.back().node == node.id;
    m.color.r = current ? 1.f : .1f;
    m.color.g = current ? .45f : (node.id == 0 ? 1.f : .4f);
    m.color.b = current ? 0.f : (node.complete ? .15f : 1.f);
    if (!current && node.complete)
      m.color.g = .9f;
    markers.markers.push_back(m);
    auto label = marker("labels", node.id, visualization_msgs::msg::Marker::TEXT_VIEW_FACING);
    label.pose.position = m.pose.position;
    label.pose.position.z = .38;
    label.scale.z = .18;
    label.color.r = label.color.g = label.color.b = 1;
    label.text = "N" + std::to_string(node.id) + (node.id == 0 ? " (initial)" : "") +
                 (node.complete ? " done" : "");
    markers.markers.push_back(label);
  }
  for (const auto& [id, edge] : graph.paths) {
    auto m = marker("paths", edge.id, visualization_msgs::msg::Marker::LINE_STRIP);
    m.scale.x = .035;
    if (edge.state == PathState::Explored) {
      m.color.g = 1;
      m.color.r = .1f;
    } else if (edge.state == PathState::Observed) {
      m.color.g = .8f;
      m.color.b = .65f;
    } else if (edge.state == PathState::Blocked || edge.state == PathState::Unreachable) {
      m.color.r = 1;
      m.color.g = edge.state == PathState::Blocked ? .45f : 0.f;
    } else {
      m.color.r = 1;
      m.color.g = .8f;
    }
    auto push = [&](Point p) {
      geometry_msgs::msg::Point x;
      x.x = p.x;
      x.y = p.y;
      x.z = .08;
      m.points.push_back(x);
    };
    m.type = visualization_msgs::msg::Marker::LINE_LIST;
    for (std::size_t i = 1; i < edge.trajectory.size(); ++i) {
      if (std::binary_search(edge.attempt_starts.begin(), edge.attempt_starts.end(), i))
        continue;
      push(edge.trajectory[i - 1]);
      push(edge.trajectory[i]);
    }
    // 只连同一尝试中实走的相邻采样点。未走的门后目标用独立标记表示。
    if (!m.points.empty())
      markers.markers.push_back(m);
    if (edge.entrance_id >= 0) {
      auto entrance = marker("entrances", id, visualization_msgs::msg::Marker::TEXT_VIEW_FACING);
      entrance.pose.position.x = edge.entrance.center.x;
      entrance.pose.position.y = edge.entrance.center.y;
      entrance.pose.position.z = .22;
      entrance.scale.z = .14;
      entrance.color = m.color;
      entrance.text = "E" + std::to_string(edge.entrance_id) + " P" + std::to_string(id) + " " +
                      pathStateName(edge.state);
      markers.markers.push_back(entrance);
    }
  }
  auto location = [&](const std::string& name, Point p, float red, float green, float blue) {
    auto m = marker(name, 0, visualization_msgs::msg::Marker::TEXT_VIEW_FACING);
    m.pose.position.x = p.x;
    m.pose.position.y = p.y;
    m.pose.position.z = .55;
    m.scale.z = .17;
    m.color.r = red;
    m.color.g = green;
    m.color.b = blue;
    m.text = name;
    markers.markers.push_back(m);
  };
  if (explorer.homePose())
    location("Start", explorer.homePose()->p, .3, 1, .6);
  location("Robot", explorer.robotPose().p, 1, .65, 0);
  if (explorer.state() == State::Planning || explorer.guidance().active)
    location("Goal", explorer.target(), 1, 1, .2);
  if (explorer.reobserving() && explorer.reobservationView())
    location("Observation (temporary)", *explorer.reobservationView(), .3, 1, 1);
  if (explorer.lastFailure())
    location("Last failure", explorer.lastFailure()->robot.p, 1, .1, .1);
  const auto& track = explorer.trajectory();
  const auto& phases = explorer.trajectoryPhases();
  const Point legend = explorer.homePose() ? explorer.homePose()->p : explorer.robotPose().p;
  for (const auto phase : {TravelPhase::Dfs, TravelPhase::Backtrack, TravelPhase::Frontier,
                           TravelPhase::Home, TravelPhase::Visual, TravelPhase::Unknown}) {
    auto line = marker("travel", static_cast<int>(phase), visualization_msgs::msg::Marker::LINE_LIST);
    line.scale.x = .035;
    switch (phase) {
      case TravelPhase::Dfs:
        line.color.b = 1;
        line.color.g = .55;
        break;
      case TravelPhase::Backtrack:
        line.color.r = 1;
        line.color.g = .55;
        break;
      case TravelPhase::Frontier:
        line.color.r = .8;
        line.color.b = 1;
        break;
      case TravelPhase::Home:
        line.color.g = 1;
        line.color.b = .55;
        break;
      case TravelPhase::Visual:
        line.color.r = .76;
        line.color.g = .51;
        line.color.b = .13;
        break;
      default:
        line.color.r = line.color.g = line.color.b = .6;
    }
    for (std::size_t i = 1; i < track.size(); ++i) {
      if (phases.at(i) != phase)
        continue;
      for (Point p : {track[i - 1], track[i]}) {
        geometry_msgs::msg::Point pt;
        pt.x = p.x;
        pt.y = p.y;
        pt.z = .10;
        line.points.push_back(pt);
      }
    }
    if (!line.points.empty())
      markers.markers.push_back(line);
    if (phase != TravelPhase::Unknown) {
      auto key =
          marker("legend", static_cast<int>(phase), visualization_msgs::msg::Marker::TEXT_VIEW_FACING);
      key.scale.z = .15;
      key.pose.position.x = legend.x;
      key.pose.position.y = legend.y;
      key.pose.position.z = .6 + .19 * static_cast<int>(phase);
      key.color = line.color;
      key.text = phaseName(phase);
      markers.markers.push_back(key);
    }
  }
  auto failures = marker("failures", 0, visualization_msgs::msg::Marker::SPHERE_LIST);
  failures.color.r = 1;
  failures.scale.x = failures.scale.y = failures.scale.z = .10;
  for (const auto& event : explorer.failures()) {
    geometry_msgs::msg::Point pt;
    pt.x = event.robot.p.x;
    pt.y = event.robot.p.y;
    pt.z = .15;
    failures.points.push_back(pt);
  }
  if (!failures.points.empty())
    markers.markers.push_back(failures);
  auto boundary = marker("frontier cells", 0, visualization_msgs::msg::Marker::CUBE_LIST);
  boundary.scale.x = boundary.scale.y = grid->resolution();
  boundary.scale.z = .02;
  boundary.color.r = .75f;
  boundary.color.b = 1.f;
  for (const auto& f : explorer.frontierList())
    for (Point p : f.boundary_points) {
      geometry_msgs::msg::Point pt;
      pt.x = p.x;
      pt.y = p.y;
      pt.z = .04;
      boundary.points.push_back(pt);
    }
  if (!boundary.points.empty())
    front_markers.markers.push_back(boundary);
  topology_pub_->publish(markers);
  frontier_pub_->publish(front_markers);
  std::string input_reason;
  bool ready = inputReady(input_reason);
  const bool writing = exporting();
  const bool finished = terminal(explorer.state());
  const bool save_failed = finished && (export_launch_failed_ ||
      (final_export_.valid() && !writing && final_export_.get().empty()));
  if (writing) {
    ready = false;
    input_reason = "任务结果正在保存";
  }
  if (ready && (slamBlocked() || (cfg_.use_slam && !grid->clearFootprint(explorer.robotPose().p)))) {
    ready = false;
    input_reason = "等待 SLAM 地图、位姿校正或安全足迹";
  }
  YAML::Emitter out;
  std::vector<int> stack;
  for (const auto& frame : graph.stack) stack.push_back(frame.node);
  out << YAML::BeginMap << YAML::Key << "dfs_stack" << YAML::Value << YAML::Flow << stack << YAML::Key
      << "current_node" << YAML::Value << (stack.empty() ? -1 : stack.back()) << YAML::Key
      << "parent_node" << YAML::Value << (stack.size() < 2 ? -1 : stack[stack.size() - 2]) << YAML::Key
      << "active_path_id" << YAML::Value << explorer.activePath() << YAML::Key << "plan_attempts"
      << YAML::Value << explorer.attempts() << YAML::Key << "previous_state" << YAML::Value
      << stateName(explorer.previousState()) << YAML::Key << "reobserving" << YAML::Value
      << explorer.reobserving() << YAML::Key << "reobservation_attempts" << YAML::Value
      << explorer.reobservationAttempts() << YAML::Key << "last_scan_pose_x" << YAML::Value
      << explorer.robotPose().p.x << YAML::Key << "last_scan_pose_y" << YAML::Value
      << explorer.robotPose().p.y << YAML::Key << "last_scan_stamp" << YAML::Value
      << explorer.lastScanStamp() << YAML::Key << "completed_paths" << YAML::Value
      << std::count_if(graph.paths.begin(), graph.paths.end(),
                       [](const auto& entry) { return entry.second.state == PathState::Explored; })
      << YAML::Key << "last_error" << YAML::Value
      << (explorer.lastFailure() ? explorer.lastFailure()->reason : "") << YAML::Key
      << "reachable_frontiers_at_last_check" << YAML::Value
      << std::count_if(explorer.frontierList().begin(), explorer.frontierList().end(),
                       [](const Frontier& f) { return f.reachable; })
      << YAML::Key << "frontier_check_stamp" << YAML::Value << explorer.frontierCheckStamp()
      << YAML::Key << "state" << YAML::Value
      << (writing && explorer.state() == State::Completed ? "SAVING" : stateName(explorer.state()))
      << YAML::Key << "archive_state" << YAML::Value
      << (writing ? "SAVING" : save_failed ? "FAILED" :
          finished && final_export_.valid() ? "SAVED" : "NONE")
      << YAML::Key << "reason"
      << YAML::Value << explorer.reason() << YAML::Key << "input_ready" << YAML::Value << ready
      << YAML::Key << "input_reason" << YAML::Value << input_reason << YAML::Key << "known_cells"
      << YAML::Value << grid->known() << YAML::Key << "map_clipped" << YAML::Value << grid->clipped()
      << YAML::Key << "last_scan_clipped" << YAML::Value << grid->lastScanClipped() << YAML::Key
      << "map_cells" << YAML::Value << grid->width()
      << YAML::Key << "map_width" << YAML::Value << grid->width()
      << YAML::Key << "map_height" << YAML::Value << grid->height()
      << YAML::Key << "map_revision" << YAML::Value << grid->revision()
      << YAML::Key << "map_stamp" << YAML::Value << grid->stamp()
      << YAML::Key << "nodes" << YAML::Value
      << graph.nodes.size() << YAML::Key << "paths" << YAML::Value << graph.paths.size() << YAML::Key
      << "node_matches" << YAML::Value << graph.matches << YAML::Key << "backtracks" << YAML::Value
      << explorer.statistics().backtracks << YAML::Key << "match_attempts" << YAML::Value
      << explorer.statistics().match_attempts << YAML::Key << "match_pose_candidates" << YAML::Value
      << explorer.statistics().match_pose_candidates << YAML::Key << "match_feature_rejections"
      << YAML::Value << explorer.statistics().match_feature_rejections << YAML::Key
      << "confirmed_revisits" << YAML::Value << explorer.statistics().confirmed_revisits << YAML::Key
      << "plans" << YAML::Value << explorer.statistics().plans << YAML::Key << "distance_m"
      << YAML::Value << explorer.statistics().distance << YAML::Key << "backtrack_distance_m"
      << YAML::Value << explorer.statistics().backtrack_distance << YAML::Key << "visual_stations_completed"
      << YAML::Value << explorer.statistics().visual_stations << YAML::Key << "visual_stations_skipped"
      << YAML::Value << explorer.statistics().visual_skipped << YAML::Key << "visual_distance_m"
      << YAML::Value << explorer.statistics().visual_distance << YAML::Key << "failed_goals"
      << YAML::Value << explorer.statistics().failed_goals
      << YAML::Key << "transition_epoch" << YAML::Value << explorer.stateEpoch()
      << YAML::Key << "transitions" << YAML::Value << YAML::BeginSeq;
  for (const auto& change : explorer.stateChanges())
    out << YAML::Flow << YAML::BeginSeq << change.sequence << change.monotonic_ns
        << stateName(change.from) << stateName(change.to) << YAML::EndSeq;
  out << YAML::EndSeq << YAML::EndMap;
  std::ostringstream auxiliary;
  const auto& stats = explorer.statistics();
  if (decision_tap_)
    auxiliary << "\ndecision_episode: nav-" << decision_tap_->episode()
              << "\ndecision_queue_dropped: " << decision_tap_->dropped()
              << "\ndecision_first_drop_mono_ns: " << decision_tap_->firstDrop()
              << "\ndecision_last_drop_mono_ns: " << decision_tap_->lastDrop();
  auxiliary << "\nfixed_frame: " << fixed_frame_
            << "\nlast_scan_pose_yaw: " << explorer.robotPose().yaw
            << "\ncurrent_motion: " << explorer.currentMotion()
            << "\nvisual_stations_queued: " << explorer.visualQueued()
            << "\nvisual_turning: " << (explorer.visualTurning() ? "true" : "false")
            << "\nvisual_turn_percent: " << static_cast<int>(100 * explorer.visualTurnFraction())
            << "\nmap_source: " << (cfg_.use_slam ? "slam_toolbox" : "ray_integration")
            << "\nslam_corrections: " << explorer.corrections()
            << "\nplanning_failures: " << stats.planning_failures
            << "\nplanning_successes: " << stats.plans - stats.planning_failures;
  if (stats.last_plan_ms)
    auxiliary << "\nlast_plan_ms: " << *stats.last_plan_ms;
  if (stats.home_error)
    auxiliary << "\nhome_error_m: " << *stats.home_error;
  const auto zero_ms = zero_since_ms_.load(std::memory_order_relaxed);
  auxiliary << "\ncommands_published: " << observed_commands_.load(std::memory_order_relaxed)
            << "\nstop_requested: " << (zero_ms ? "true" : "false");
  {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    if (zero_ms) {
      using Ms = std::chrono::milliseconds;
      const auto now = std::chrono::duration_cast<Ms>(Steady::now().time_since_epoch()).count();
      const auto feedback = std::chrono::duration_cast<Ms>(odom_wall_.time_since_epoch()).count();
      const bool fresh = odom_valid_ && feedback > zero_ms && now - feedback < 350;
      const bool stationary = fresh && std::abs(odom_speed_) < .025 && std::abs(observed_yaw_rate_) < .045;
      auxiliary << "\nstop_feedback: " << (stationary ? "odometry_stationary" : fresh ? "odometry_moving" : "awaiting_odometry")
                << "\nstopped_verified: " << (stationary ? "true" : now - zero_ms > 1200 ? "false" : "null");
    }
    if (imu_)
      auxiliary << "\nimu_frame: " << imu_->header.frame_id
                << "\nimu_yaw_rate: " << imu_->angular_velocity.z;
    if (joints_)
      auxiliary << "\njoint_count: " << joints_->name.size();
  }
  auxiliary << "\nelapsed_sim_s: " << explorer.statistics().elapsed
            << "\nfrontier_visits: " << explorer.statistics().frontier_visits
            << "\nobstacle_stops: " << explorer.statistics().obstacle_stops;
  std_msgs::msg::String status;
  status.data = out.c_str() + auxiliary.str();
  status_pub_->publish(status);
}
}  // namespace ae
