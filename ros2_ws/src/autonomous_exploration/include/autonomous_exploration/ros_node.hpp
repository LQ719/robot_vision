#pragma once
#include "autonomous_exploration/explorer.hpp"
#include "autonomous_exploration/decision_tap.hpp"
#include "autonomous_exploration/sensors.hpp"
#include "rclcpp/rclcpp.hpp"
#include "sensor_msgs/msg/laser_scan.hpp"
#include "sensor_msgs/msg/imu.hpp"
#include "sensor_msgs/msg/joint_state.hpp"
#include "nav_msgs/msg/odometry.hpp"
#include "nav_msgs/msg/occupancy_grid.hpp"
#include "nav_msgs/msg/path.hpp"
#include "geometry_msgs/msg/twist.hpp"
#include "geometry_msgs/msg/pose_stamped.hpp"
#include "geometry_msgs/msg/pose_with_covariance_stamped.hpp"
#include "visualization_msgs/msg/marker_array.hpp"
#include "std_msgs/msg/string.hpp"
#include "std_srvs/srv/trigger.hpp"
#include "tf2_ros/buffer.h"
#include "tf2_ros/transform_listener.h"
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <future>
#include <mutex>
#include <thread>
namespace ae {
// 这一层把 ROS 订阅、服务和定时器连接到不依赖 ROS 的 Explorer 核心。
class ExplorationNode : public rclcpp::Node {
 public:
  explicit ExplorationNode(const rclcpp::NodeOptions& options = rclcpp::NodeOptions());
  ~ExplorationNode() override;
  void quiesce() noexcept;

 private:
  using Steady = std::chrono::steady_clock;
  using Trigger = std_srvs::srv::Trigger;
  void onDescription(const std_msgs::msg::String::SharedPtr);
  void onSemanticObjects(std_msgs::msg::String::ConstSharedPtr);
  void onOdom(const nav_msgs::msg::Odometry::SharedPtr);
  void processScan();
  void subscribeSlam();
  void onMap(nav_msgs::msg::OccupancyGrid::ConstSharedPtr);
  void onGraph(visualization_msgs::msg::MarkerArray::ConstSharedPtr);
  void onSlamPose(geometry_msgs::msg::PoseWithCovarianceStamped::ConstSharedPtr);
  bool mapPairReady() const;
  void resetManager();
  bool slamBlocked() const;
  void checkGraph();
  void controlTick();
  void work();
  void publishOutputs(const Explorer&);
  void publishZero();
  void observeCommand(bool zero);
  void beginSemanticSession(bool recovered);
  void publishSemanticSession(bool active);
  void signalFault(const std::string&);
  bool inputReady(std::string& why, bool* waiting_for_input = nullptr);
  void start(const std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response>);
  void pause(const std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response>);
  void resume(const std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response>);
  void recover(const std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response>);
  void stop(const std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response>);
  void save(const std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response>);
  struct Capture {
    std::string session;
    int64_t started, cutoff;
    bool recovered;
  };
  Capture captureSession();
  std::filesystem::path saveSnapshot(const Explorer&, const std::string& prefix, const Capture&);
  void startFinalExport();
  bool exporting() const;
  // 只在 manager_mutex_ 内访问。后台线程仅使用冻结的探索数据与语义会话。
  std::shared_future<std::filesystem::path> final_export_;
  bool export_launch_failed_{};
  Config cfg_;
  Footprint body_;
  std::string odom_frame_, loaded_snapshot_;
  std::string fixed_frame_, base_frame_, scan_topic_, odom_topic_, command_topic_, guarded_topic_,
      guard_node_, bridge_node_, save_dir_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::shared_ptr<tf2_ros::TransformListener> listener_;
  rclcpp::CallbackGroup::SharedPtr control_group_, io_group_, sensor_group_, admin_group_, save_group_;
  rclcpp::Publisher<geometry_msgs::msg::Twist>::SharedPtr command_pub_;
  rclcpp::Publisher<nav_msgs::msg::OccupancyGrid>::SharedPtr map_pub_;
  rclcpp::Publisher<nav_msgs::msg::Path>::SharedPtr path_pub_, trajectory_pub_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr topology_pub_, frontier_pub_;
  rclcpp::Publisher<geometry_msgs::msg::PoseStamped>::SharedPtr target_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr status_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr semantic_pub_, anchors_pub_;
  std::string semantic_id_;
  int64_t semantic_start_ns_{}, semantic_end_ns_{};
  bool semantic_recovered_{};
  rclcpp::CallbackGroup::SharedPtr mapping_group_;
  rclcpp::Subscription<nav_msgs::msg::OccupancyGrid>::SharedPtr map_sub_;
  rclcpp::Subscription<visualization_msgs::msg::MarkerArray>::SharedPtr graph_sub_;
  rclcpp::Subscription<geometry_msgs::msg::PoseWithCovarianceStamped>::SharedPtr slam_pose_sub_;
  rclcpp::Subscription<sensor_msgs::msg::LaserScan>::SharedPtr scan_sub_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr odom_sub_;
  rclcpp::Subscription<sensor_msgs::msg::Imu>::SharedPtr imu_sub_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr joint_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr description_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr semantic_objects_sub_;
  std::vector<rclcpp::Service<Trigger>::SharedPtr> services_;
  rclcpp::TimerBase::SharedPtr scan_timer_, control_timer_, graph_timer_;
  rclcpp::AsyncParametersClient::SharedPtr guard_client_;
  // 传感器缓存、任务状态和速度发布各有一把锁，慢速地图更新与高频控制在不同线程上运行。
  std::mutex sensor_mutex_, manager_mutex_, command_mutex_;
  std::condition_variable wake_;
  std::deque<sensor_msgs::msg::LaserScan::SharedPtr> scans_;
  std::deque<TimedPose> odometry_;
  sensor_msgs::msg::Imu::ConstSharedPtr imu_;
  sensor_msgs::msg::JointState::ConstSharedPtr joints_;
  bool epoch_changed_{}, model_valid_{};
  std::uint64_t epoch_{};
  std::optional<Scan> pending_core_scan_, live_scan_;
  std::unique_ptr<DecisionTap> decision_tap_;
  std::unique_ptr<ControlTiming> control_timing_;
  std::shared_ptr<const DecisionScan> decision_scan_;
  std::unique_ptr<Explorer> manager_;
  std::string description_, fault_, graph_reason_;
  Pose odom_pose_;
  double odom_travel_{}, map_stamp_{}, graph_stamp_{}, pose_stamp_{};
  Steady::time_point map_wall_{}, pending_map_wall_{}, pose_wall_{}, anchors_wall_{};
  // 回调只交换完成的版本。live_map_ 与 live_anchors_ 由 manager_mutex_ 保护。
  std::shared_ptr<Grid> pending_map_, live_map_;
  std::shared_ptr<const Anchors> pending_anchors_, live_anchors_;
  std::atomic<uint64_t> received_map_{0}, applied_map_{0};
  std::atomic<bool> correction_pending_{false};
  bool valid_pose_{}, slam_reset_{}, staged_recovery_{}, waiting_map_tf_{};
  std::string map_error_, alignment_wait_;
  double jump_stamp_{};
  double odom_stamp_{}, odom_speed_{}, clock_time_{};
  Steady::time_point scan_arrival_{}, scan_tf_wall_{}, odom_wall_{}, clock_wall_{}, graph_wall_{},
      guard_wall_{}, guidance_wall_{}, control_wall_{};
  Guidance guidance_;
  Velocity previous_;
  std::atomic<uint64_t> observed_commands_{0};
  std::atomic<int64_t> zero_since_ms_{0};
  double observed_yaw_rate_{};
  bool graph_ok_{}, guard_ok_{}, clock_started_{}, odom_valid_{};
  std::atomic<bool> running_{true}, claimed_{false}, inhibited_{true}, fault_pending_{false},
      processing_scan_{false};
  std::thread worker_;
};
}  // namespace ae
