#include "autonomous_exploration/ros_node.hpp"
#include <tf2_geometry_msgs/tf2_geometry_msgs.hpp>
#include <tf2/utils.h>
#include <iomanip>
#include <sstream>

namespace ae {
namespace {
bool planar(const geometry_msgs::msg::Pose& pose) {
  const auto& q = pose.orientation;
  return std::isfinite(pose.position.x) && std::isfinite(pose.position.y) &&
         std::isfinite(pose.position.z) && std::abs(q.x) + std::abs(q.y) < 1e-4 &&
         std::abs(q.z*q.z + q.w*q.w - 1) < .001;
}
}  // namespace

void ExplorationNode::subscribeSlam() {
  if (semantic_pub_)
    anchors_pub_ = create_publisher<std_msgs::msg::String>("/exploration/slam_anchors", 1);
  mapping_group_ = create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
  rclcpp::SubscriptionOptions options;
  options.callback_group = mapping_group_;
  map_sub_ = create_subscription<nav_msgs::msg::OccupancyGrid>(
      "/map", rclcpp::QoS(1).transient_local().reliable(),
      std::bind(&ExplorationNode::onMap,this,std::placeholders::_1), options);
  graph_sub_ = create_subscription<visualization_msgs::msg::MarkerArray>(
      "/slam_toolbox/graph_visualization", 1,
      std::bind(&ExplorationNode::onGraph,this,std::placeholders::_1), options);
  options.callback_group = sensor_group_;
  slam_pose_sub_ = create_subscription<geometry_msgs::msg::PoseWithCovarianceStamped>(
      "/pose", 5, std::bind(&ExplorationNode::onSlamPose,this,std::placeholders::_1), options);
}

void ExplorationNode::onMap(nav_msgs::msg::OccupancyGrid::ConstSharedPtr msg) {
  const auto received = Steady::now();
  const auto version = ++received_map_;
  Footprint footprint;
  {
    std::lock_guard<std::mutex> lock(manager_mutex_);
    if (!model_valid_) return;
    footprint = body_;
  }
  try {
    const auto& info = msg->info;
    const auto& origin = info.origin;
    const double stamp = rclcpp::Time(msg->header.stamp).seconds();
    if (msg->header.frame_id != fixed_frame_ || !planar(origin) ||
        std::abs(get_clock()->now().seconds()-stamp) > cfg_.slam_map_timeout ||
        info.width > unsigned(cfg_.map_max_cells) || info.height > unsigned(cfg_.map_max_cells))
      throw std::invalid_argument("SLAM 地图坐标系、原点、尺寸或时间异常");
    auto grid = Grid::fromOccupancy(cfg_, footprint, info.width, info.height, info.resolution,
        {{origin.position.x,origin.position.y},tf2::getYaw(origin.orientation)},msg->data,version,stamp);
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    if (stamp < map_stamp_ || (pending_map_ && stamp < pending_map_->stamp()))
      throw std::invalid_argument("SLAM 地图时间倒退");
    pending_map_ = std::move(grid);
    pending_map_wall_ = received;
    wake_.notify_one();
  } catch (const std::exception& e) {
    {
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      pending_map_.reset();
      map_error_ = e.what();
    }
    if (claimed_) signalFault(e.what());
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 3000, "%s", e.what());
  }
}

void ExplorationNode::onGraph(visualization_msgs::msg::MarkerArray::ConstSharedPtr msg) {
  if (msg->markers.empty()) return;
  auto anchors = std::make_shared<Anchors>();
  for (const auto& m : msg->markers) {
    if (m.ns != "slam_toolbox" || m.action != m.ADD) continue;
    const Point p{m.pose.position.x,m.pose.position.y};
    if (m.header.frame_id != fixed_frame_ || m.id < 0 || m.id > 10000000 ||
        !std::isfinite(p.x) || !std::isfinite(p.y) || !anchors->emplace(m.id,p).second)
      return;
  }
  if (anchors->empty()) return;
  const auto& time = msg->markers.front().header.stamp;
  if (time.sec < 0 || time.nanosec >= 1000000000u) return;
  const double stamp = rclcpp::Time(time).seconds();
  {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    if (stamp <= 0 || stamp < graph_stamp_) return;
    pending_anchors_ = anchors;
    graph_stamp_ = stamp;
    anchors_wall_ = Steady::now();
  }
  wake_.notify_one();
  // 两个 Python 节点仅需要顶点。避免各自反序列化不断增长的整张 RViz MarkerArray。
  // 在地图回调组里执行，既不持传感器锁，也不借用控制线程。
  if (anchors_pub_ && anchors_pub_->get_subscription_count()) {
    std::ostringstream data;
    data.imbue(std::locale::classic());
    data << R"({"frame":"map","stamp_ns":)" << rclcpp::Time(time).nanoseconds()
         << R"(,"vertices":[)" << std::setprecision(17);
    bool first = true;
    for (const auto& [id, p] : *anchors) {
      if (!first) data << ',';
      data << '[' << id << ',' << p.x << ',' << p.y << ']';
      first = false;
    }
    data << "]}";
    std_msgs::msg::String summary;
    summary.data = data.str();
    anchors_pub_->publish(summary);
  }
}

void ExplorationNode::onSlamPose(geometry_msgs::msg::PoseWithCovarianceStamped::ConstSharedPtr msg) {
  const auto& time = msg->header.stamp;
  if (time.sec < 0 || time.nanosec >= 1000000000u) {
    if (claimed_) signalFault("SLAM 位姿时间戳无效");
    return;
  }
  const auto stamp = rclcpp::Time(time).seconds();
  const auto& cov = msg->pose.covariance;
  std::unique_lock<std::mutex> lock(sensor_mutex_);
  if (stamp <= pose_stamp_) return;
  valid_pose_ = stamp > 0 && msg->header.frame_id == fixed_frame_ && planar(msg->pose.pose);
  for (int i : {0,7,35})
    valid_pose_ = valid_pose_ && std::isfinite(cov[i]) && cov[i] >= 0 && cov[i] <= 1.;
  pose_stamp_ = stamp;
  pose_wall_ = Steady::now();
  if (!valid_pose_ && claimed_) {
    lock.unlock();
    signalFault("SLAM 匹配位姿或协方差异常");
  }
}

// Humble 在 updateMap 后发布图，首个 DELETEALL 标记带图发布时间。
// 不能将新地图与上一次优化前的顶点提交成同一版。
bool ExplorationNode::mapPairReady() const {
  return pending_map_ && pending_anchors_ && graph_stamp_ >= pending_map_->stamp() &&
         graph_stamp_ - pending_map_->stamp() <= cfg_.slam_map_timeout;
}
bool ExplorationNode::slamBlocked() const {
  return cfg_.use_slam && (correction_pending_ || received_map_ != applied_map_.load());
}

void ExplorationNode::resetManager() {
  manager_ = std::make_unique<Explorer>(cfg_, body_);
  if (cfg_.use_slam && live_map_ && live_anchors_)
    manager_->setSlamMap(live_map_,*live_anchors_);
}
}  // namespace ae
