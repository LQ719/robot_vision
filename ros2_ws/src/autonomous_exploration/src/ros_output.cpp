#include "autonomous_exploration/ros_node.hpp"
#include <yaml-cpp/yaml.h>
#include <sstream>
namespace ae {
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
  map.info.width = grid->size();
  map.info.height = grid->size();
  map.info.origin.position.x = grid->origin().x;
  map.info.origin.position.y = grid->origin().y;
  map.info.origin.orientation.w = 1;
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
  if (explorer.guidance().active) {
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
    m.color.b = current ? 0.f : 1.f;
    markers.markers.push_back(m);
    auto label = marker("labels", node.id, visualization_msgs::msg::Marker::TEXT_VIEW_FACING);
    label.pose.position = m.pose.position;
    label.pose.position.z = .38;
    label.scale.z = .18;
    label.color.r = label.color.g = label.color.b = 1;
    label.text = "N" + std::to_string(node.id) + (node.id == 0 ? " (Home)" : "");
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
    } else if (edge.state == PathState::Blocked || edge.state == PathState::Unreachable)
      m.color.r = 1;
    else {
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
    const Point anchor =
        edge.trajectory.empty() ? graph.nodes[edge.from].pose.p : edge.trajectory.back();
    push(anchor);
    push(edge.to >= 0 ? graph.nodes[edge.to].pose.p : edge.entrance.goal);
    markers.markers.push_back(m);
  }
  int i = 0;
  for (const auto& f : explorer.frontierList()) {
    auto m = marker("frontiers", i++, visualization_msgs::msg::Marker::SPHERE);
    m.pose.position.x = f.boundary.x;
    m.pose.position.y = f.boundary.y;
    m.pose.position.z = .15;
    m.scale.x = m.scale.y = m.scale.z = .11;
    m.color.r = .7f;
    m.color.b = 1;
    m.color.a = f.reachable ? 1.f : .35f;
    front_markers.markers.push_back(m);
  }
  topology_pub_->publish(markers);
  frontier_pub_->publish(front_markers);
  std::string input_reason;
  const bool ready = inputReady(input_reason);
  YAML::Emitter out;
  out << YAML::BeginMap << YAML::Key << "state" << YAML::Value << stateName(explorer.state())
      << YAML::Key << "reason" << YAML::Value << explorer.reason() << YAML::Key << "input_ready"
      << YAML::Value << ready << YAML::Key << "input_reason" << YAML::Value << input_reason << YAML::Key
      << "known_cells" << YAML::Value << grid->known() << YAML::Key << "map_clipped" << YAML::Value
      << grid->clipped() << YAML::Key << "last_scan_clipped" << YAML::Value << grid->lastScanClipped()
      << YAML::Key << "map_cells" << YAML::Value << grid->size() << YAML::Key << "nodes" << YAML::Value
      << graph.nodes.size() << YAML::Key
      << "paths" << YAML::Value << graph.paths.size() << YAML::Key << "node_matches" << YAML::Value
      << graph.matches << YAML::Key << "backtracks" << YAML::Value << explorer.statistics().backtracks
      << YAML::Key << "match_attempts" << YAML::Value << explorer.statistics().match_attempts
      << YAML::Key << "match_pose_candidates" << YAML::Value
      << explorer.statistics().match_pose_candidates << YAML::Key << "match_feature_rejections"
      << YAML::Value << explorer.statistics().match_feature_rejections << YAML::Key
      << "confirmed_revisits" << YAML::Value << explorer.statistics().confirmed_revisits << YAML::Key
      << "plans" << YAML::Value << explorer.statistics().plans << YAML::Key << "distance_m"
      << YAML::Value << explorer.statistics().distance << YAML::Key << "backtrack_distance_m"
      << YAML::Value << explorer.statistics().backtrack_distance << YAML::Key << "failed_goals"
      << YAML::Value << explorer.statistics().failed_goals << YAML::EndMap;
  std::ostringstream auxiliary;
  {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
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
