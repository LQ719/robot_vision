#include "autonomous_exploration/ros_node.hpp"
#include "autonomous_exploration/footprint.hpp"
#include <tf2/utils.h>
#include <tf2_geometry_msgs/tf2_geometry_msgs.hpp>
#include <algorithm>
#include <functional>
#include <yaml-cpp/yaml.h>
namespace ae {
// 在一个 ROS 节点中组装订阅、控制定时器和任务服务，地图与状态机由独立工作线程推进。
ExplorationNode::ExplorationNode(const rclcpp::NodeOptions& options)
    : Node("autonomous_exploration", options) {
#define AE_PARAM(type, name, value) cfg_.name = declare_parameter<type>(#name, value);
#include "autonomous_exploration/config.def"
#undef AE_PARAM
  cfg_.validate();
  fixed_frame_ = declare_parameter<std::string>("fixed_frame", "odom");
  base_frame_ = declare_parameter<std::string>("base_frame", "base_link");
  const auto timing_file=declare_parameter<std::string>("control_timing_file","");
  if (!timing_file.empty()) control_timing_=std::make_unique<ControlTiming>(timing_file);
  if (declare_parameter<bool>("record_decisions", false))
    decision_tap_ = std::make_unique<DecisionTap>(*this, fixed_frame_, base_frame_);
  scan_topic_ = declare_parameter<std::string>("scan_topic", "/scan");
  odom_topic_ = declare_parameter<std::string>("odom_topic", "/odom");
  rcl_interfaces::msg::ParameterDescriptor startup_only;
  startup_only.read_only = true;
  const bool use_imu_odometry = declare_parameter<bool>("use_imu_odometry", false, startup_only);
  odom_frame_ = cfg_.use_slam ? "odom" : fixed_frame_;
  loaded_snapshot_ = declare_parameter<std::string>("loaded_snapshot", "", startup_only);
  if (cfg_.use_slam && (use_imu_odometry || fixed_frame_ != "map" || base_frame_ != "base_link"))
    throw std::invalid_argument("SLAM 必须使用 map → odom → base_link 且停用 IMU 独立定位");
  if (!cfg_.use_slam && !use_imu_odometry && fixed_frame_ == "map")
    throw std::invalid_argument("禁止将原始里程计指定为 map");
  const auto imu_topic = declare_parameter<std::string>("imu_topic", "/imu");
  const auto joints_topic = declare_parameter<std::string>("joints_topic", "/joint_states");
  const auto description_topic =
      declare_parameter<std::string>("description_topic", "/robot_description");
  command_topic_ = declare_parameter<std::string>("command_topic", "/cmd_vel");
  guarded_topic_ = declare_parameter<std::string>("guarded_topic", "/sim/cmd_vel_safe");
  guard_node_ = declare_parameter<std::string>("guard_node", "/control_guard");
  bridge_node_ = declare_parameter<std::string>("bridge_node", "/sim_bridge");
  save_dir_ = declare_parameter<std::string>("save_directory", "exploration_runs");
  declare_parameter<std::string>("recovery_directory", "");
  if (fixed_frame_.empty() || base_frame_.empty() || command_topic_ == guarded_topic_)
    throw std::invalid_argument("坐标系或速度话题配置无效");
  if (!get_parameter("use_sim_time").as_bool())
    throw std::invalid_argument("该版本只允许运行在 use_sim_time=true 的仿真中");
  control_group_ = create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
  io_group_ = create_callback_group(rclcpp::CallbackGroupType::Reentrant);
  // 按接收顺序处理传感器。可重入回调在取出消息后可能逆序获取 sensor_mutex_，
  // 令正常的里程计消息触发时间倒退保护。对时、语义、文件和服务仍独立运行。
  sensor_group_ = create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
  admin_group_ = create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
  save_group_ = create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
  tf_ = std::make_shared<tf2_ros::Buffer>(get_clock());
  if (cfg_.use_slam) {
    // Fast DDS 跨机重传一帧旧 /tf 时可能同时延迟后续变换。只对高频动态
    // TF 使用 best effort。静态外参仍可靠持久，查历史时刻和停车期限不变。
    auto dynamic_qos = tf2_ros::DynamicListenerQoS();
    dynamic_qos.best_effort();
    listener_ = std::make_shared<tf2_ros::TransformListener>(*tf_, this, true, dynamic_qos);
  } else {
    listener_ = std::make_shared<tf2_ros::TransformListener>(*tf_);
  }
  command_pub_ = create_publisher<geometry_msgs::msg::Twist>(command_topic_, rclcpp::QoS(1).reliable());
  map_pub_ = create_publisher<nav_msgs::msg::OccupancyGrid>(
      "/exploration/map", rclcpp::QoS(1).reliable().transient_local());
  path_pub_ = create_publisher<nav_msgs::msg::Path>("/exploration/global_path", 1);
  trajectory_pub_ = create_publisher<nav_msgs::msg::Path>("/exploration/trajectory", 1);
  topology_pub_ = create_publisher<visualization_msgs::msg::MarkerArray>("/exploration/topology", 1);
  frontier_pub_ = create_publisher<visualization_msgs::msg::MarkerArray>("/exploration/frontiers", 1);
  target_pub_ = create_publisher<geometry_msgs::msg::PoseStamped>("/exploration/target", 1);
  status_pub_ = create_publisher<std_msgs::msg::String>("/exploration/status",
                                                        rclcpp::QoS(1).reliable().transient_local());
  if (declare_parameter<bool>("room_semantics", false, startup_only))
    semantic_pub_ = create_publisher<std_msgs::msg::String>(
        "/exploration/semantic_mission", rclcpp::QoS(1).reliable().transient_local());
  rclcpp::SubscriptionOptions io;
  io.callback_group = io_group_;
  if (semantic_pub_ && cfg_.visual_survey)
    semantic_objects_sub_ = create_subscription<std_msgs::msg::String>(
        "/exploration/semantic_objects", rclcpp::QoS(1).reliable().transient_local(),
        std::bind(&ExplorationNode::onSemanticObjects, this, std::placeholders::_1), io);
  if (cfg_.use_slam) subscribeSlam();
  rclcpp::SubscriptionOptions sensor;
  sensor.callback_group = sensor_group_;
  scan_sub_ = create_subscription<sensor_msgs::msg::LaserScan>(
      scan_topic_, rclcpp::SensorDataQoS(),
      [this](sensor_msgs::msg::LaserScan::SharedPtr msg) {
        std::lock_guard<std::mutex> lock(sensor_mutex_);
        if (scans_.size() >= 8)
          scans_.pop_front();
        scans_.push_back(std::move(msg));
        scan_arrival_ = Steady::now();
      },
      sensor);
  odom_sub_ = create_subscription<nav_msgs::msg::Odometry>(
      use_imu_odometry ? "/exploration/imu_odom" : odom_topic_, rclcpp::SensorDataQoS(),
      std::bind(&ExplorationNode::onOdom, this, std::placeholders::_1), sensor);
  imu_sub_ = create_subscription<sensor_msgs::msg::Imu>(
      imu_topic, rclcpp::SensorDataQoS(),
      [this](sensor_msgs::msg::Imu::SharedPtr msg) {
        std::lock_guard<std::mutex> lock(sensor_mutex_);
        imu_ = std::move(msg);
      },
      sensor);
  joint_sub_ = create_subscription<sensor_msgs::msg::JointState>(
      joints_topic, rclcpp::SensorDataQoS(),
      [this](sensor_msgs::msg::JointState::SharedPtr msg) {
        std::lock_guard<std::mutex> lock(sensor_mutex_);
        joints_ = std::move(msg);
      },
      sensor);
  description_sub_ = create_subscription<std_msgs::msg::String>(
      description_topic, rclcpp::QoS(1).reliable().transient_local(),
      std::bind(&ExplorationNode::onDescription, this, std::placeholders::_1), io);
  // 每个 Trigger 服务交给相应生命周期方法，调用方通过 success 和 message 获得判定理由。
  auto service = [this](const char* name, auto method) {
    services_.push_back(create_service<Trigger>(
        name, std::bind(method, this, std::placeholders::_1, std::placeholders::_2),
        rmw_qos_profile_services_default, admin_group_));
  };
  service("/exploration/start", &ExplorationNode::start);
  service("/exploration/pause", &ExplorationNode::pause);
  service("/exploration/resume", &ExplorationNode::resume);
  service("/exploration/recover", &ExplorationNode::recover);
  service("/exploration/stop", &ExplorationNode::stop);
  // 手动导出可能耗时数秒，图连接检查和停止服务需要能在此期间继续处理。
  services_.push_back(create_service<Trigger>(
      "/exploration/save", std::bind(&ExplorationNode::save, this, std::placeholders::_1,
                                     std::placeholders::_2), rmw_qos_profile_services_default, save_group_));
  guard_client_ = std::make_shared<rclcpp::AsyncParametersClient>(this, guard_node_);
  scan_timer_ = create_wall_timer(std::chrono::milliseconds(20),
                                  std::bind(&ExplorationNode::processScan, this), io_group_);
  control_timer_ = create_wall_timer(std::chrono::duration<double>(1.0 / cfg_.control_frequency),
                                     std::bind(&ExplorationNode::controlTick, this), control_group_);
  // 恢复服务会在 admin_group_ 中核验大位姿图的文件摘要。让连接检查和
  // 保护节点参数回调共用默认互斥组，核验期间仍须持续确认唯一速度源。
  graph_timer_ = create_wall_timer(std::chrono::seconds(1),
                                   std::bind(&ExplorationNode::checkGraph, this));
  worker_ = std::thread(&ExplorationNode::work, this);
  RCLCPP_INFO(get_logger(), "等待机器人描述、激光、里程计和受保护的仿真控制链");
}
ExplorationNode::~ExplorationNode() {
  quiesce();
  if (worker_.joinable())
    worker_.join();
  // 执行器和工作线程均已停止。若仍持有任务控制权，说明任务尚未保存终态快照。
  if (claimed_.exchange(false) && manager_)
    startFinalExport();
  if (final_export_.valid())
    final_export_.wait();
}
// 关停时先禁止新的非零输出并唤醒工作线程，使退出不依赖下一帧扫描到来。
void ExplorationNode::quiesce() noexcept {
  inhibited_ = true;
  if (!running_.exchange(false))
    return;
  wake_.notify_all();
  if (claimed_) {
    try {
      publishZero();
    } catch (const std::exception& e) {
      RCLCPP_ERROR(get_logger(), "退出时停车失败: %s", e.what());
    }
  }
}
// 只接受属于当前任务的已定位桌面坐标，作为选择视觉补拍位置的输入。
void ExplorationNode::onSemanticObjects(std_msgs::msg::String::ConstSharedPtr msg) {
  try {
    const auto data = YAML::Load(msg->data);
    if (data["frame"].as<std::string>() != fixed_frame_ || !data["objects"].IsSequence())
      return;
    std::vector<Point> centres;
    for (const auto& obj : data["objects"]) {
      const auto label = obj["class"].as<std::string>();
      if ((label != "table" && label != "dining table") || obj["geometric_views"].as<int>() < 3)
        continue;
      const auto xy = obj["map_xy_m"];
      if (!xy.IsSequence() || xy.size() != 2)
        continue;
      const Point p{xy[0].as<double>(), xy[1].as<double>()};
      if (std::isfinite(p.x) && std::isfinite(p.y))
        centres.push_back(p);
    }
    const auto mission = data["mission_id"].as<std::string>();
    std::lock_guard<std::mutex> lock(manager_mutex_);
    if (claimed_ && manager_ && !semantic_end_ns_ && mission == semantic_id_)
      manager_->observeTableCentres(std::move(centres));
  } catch (const YAML::Exception& e) {
    RCLCPP_WARN(get_logger(), "忽略缺少标定物体坐标的语义观测 %s", e.what());
  }
}

// 机器人描述可能在运行后才收到，解析的碰撞外形决定是否可以接管运动。
void ExplorationNode::onDescription(const std_msgs::msg::String::SharedPtr msg) {
  std::lock_guard<std::mutex> lock(manager_mutex_);
  if (description_ == msg->data && model_valid_)
    return;
  if (claimed_) {
    model_valid_ = false;
    description_ = msg->data;
    signalFault("运行中碰撞模型改变，需要停止任务并装载新模型");
    return;
  }
  try {
    Footprint measured = footprintFromUrdf(msg->data, base_frame_);
    body_ = measured;
    live_map_.reset();
    live_anchors_.reset();
    staged_recovery_ = false;
    manager_ = std::make_unique<Explorer>(cfg_, body_);
    description_ = msg->data;
    model_valid_ = true;
    RCLCPP_INFO(get_logger(), "碰撞模型宽 %.3f m，转动外接半径上界 %.3f m", body_.width, body_.radius);
  } catch (const std::exception& e) {
    model_valid_ = false;
    description_ = msg->data;
    RCLCPP_ERROR(get_logger(), "无法解析机器人碰撞模型: %s", e.what());
  }
}
// 位姿须属于当前固定系和 base_frame，并符合时间与位移连续性后才能进入插值历史。
void ExplorationNode::onOdom(const nav_msgs::msg::Odometry::SharedPtr msg) {
  const auto& p = msg->pose.pose.position;
  const auto& q = msg->pose.pose.orientation;
  const double qnorm = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w;
  const bool valid = msg->header.frame_id == odom_frame_ && msg->child_frame_id == base_frame_ &&
                     std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(qnorm) && qnorm > 0.9 &&
                     qnorm < 1.1 && std::isfinite(msg->twist.twist.linear.x) &&
                     std::isfinite(msg->twist.twist.angular.z) &&
                     std::abs(msg->twist.twist.linear.x) <= std::max(.6, 2*cfg_.max_linear_velocity) &&
                     std::abs(msg->twist.twist.angular.z) <= std::max(2., 2*cfg_.max_angular_velocity);
  const auto& time = msg->header.stamp;
  const double stamp = time.sec >= 0 && time.nanosec < 1000000000u
                           ? rclcpp::Time(time, get_clock()->get_clock_type()).seconds() : 0.;
  std::unique_lock<std::mutex> lock(sensor_mutex_);
  auto reject = [&](const std::string& why) {
    odom_valid_ = false;
    lock.unlock();
    if (claimed_) signalFault(why);
  };
  if (!valid || stamp <= 0)
    return reject("里程计坐标系、位姿、时间或速度无效");
  if (!odometry_.empty() && stamp < odometry_.back().stamp)
    return reject("里程计时间倒退");
  if (!odometry_.empty() && stamp == odometry_.back().stamp) return;
  const double yaw = tf2::getYaw(q);
  if (!odometry_.empty()) {
    const double dt = stamp - odom_stamp_;
    // 单帧轮速连续性独立于全局节点匹配半径，避免短时跳变误计入行程。
    const double drift = cfg_.use_slam ? .025 : cfg_.node_match_distance;
    const double turn = cfg_.use_slam ? std::min(.05,cfg_.odom_jump_angle) : cfg_.odom_jump_angle;
    const double max_travel =
        drift + 2 * std::max(cfg_.max_linear_velocity, std::abs(odom_speed_)) * dt;
    const double max_turn = turn + 2 * cfg_.max_angular_velocity * dt;
    if (distance({p.x, p.y}, odom_pose_.p) > max_travel ||
        std::abs(wrap(yaw - odom_pose_.yaw)) > max_turn) {
      return reject("里程计位姿不连续");
    }
  }
  if (!odometry_.empty()) odom_travel_ += distance(odom_pose_.p, {p.x, p.y});
  odom_pose_ = {{p.x, p.y}, yaw};
  odom_stamp_ = stamp;
  odom_valid_ = true;
  odom_speed_ = msg->twist.twist.linear.x;
  observed_yaw_rate_ = msg->twist.twist.angular.z;
  odom_wall_ = Steady::now();
  odometry_.push_back({stamp, odom_pose_, odom_travel_});
  while (odometry_.size() > 2 &&
         (stamp - odometry_[1].stamp > 2 * cfg_.scan_timeout || odometry_.size() > 512))
    odometry_.pop_front();
}
// 核对请求速度、保护速度的实际收发端以及 guard 参数，发现竞争速度源时拒绝接管。
void ExplorationNode::checkGraph() {
  auto belongs = [](const auto& endpoint, const std::string& full) {
    std::string ns = endpoint.node_namespace();
    if (ns == "/")
      ns.clear();
    return ns + "/" + endpoint.node_name() == full;
  };
  const auto commands = get_publishers_info_by_topic(command_topic_);
  bool other = false;
  const auto gid = command_pub_->get_gid();
  for (const auto& p : commands)
    if (!std::equal(p.endpoint_gid().begin(), p.endpoint_gid().end(), std::begin(gid.data)))
      other = true;
  auto has = [&](const auto& endpoints, const std::string& name) {
    return std::any_of(endpoints.begin(), endpoints.end(),
                       [&](const auto& p) { return belongs(p, name); });
  };
  const auto safe_sources = get_publishers_info_by_topic(guarded_topic_);
  bool graph = !other && has(get_subscriptions_info_by_topic(command_topic_), guard_node_) &&
               safe_sources.size() == 1 && has(safe_sources, guard_node_) &&
               has(get_subscriptions_info_by_topic(guarded_topic_), bridge_node_) &&
               has(get_publishers_info_by_topic(scan_topic_), bridge_node_) &&
               has(get_publishers_info_by_topic(odom_topic_), bridge_node_);
  if (cfg_.use_slam) {
    for (const auto topic : {"/map", "/pose", "/slam_toolbox/graph_visualization"}) {
      const auto publishers = get_publishers_info_by_topic(topic);
      graph = graph && publishers.size() == 1 && has(publishers, "/slam_toolbox");
    }
    graph = graph && get_publishers_info_by_topic(odom_topic_).size() == 1 &&
            get_publishers_info_by_topic(scan_topic_).size() == 1;
  }
  if (get_parameter("use_imu_odometry").as_bool()) {
    const auto poses = get_publishers_info_by_topic("/exploration/imu_odom");
    graph = graph && poses.size() == 1 && has(poses, "/exploration_imu_odometry") &&
            has(get_publishers_info_by_topic(get_parameter("imu_topic").as_string()), bridge_node_);
  }
  {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    graph_ok_ = graph;
    graph_wall_ = Steady::now();
    graph_reason_ = graph ? "DDS 保护链连接检查超时" :
                    other ? "检测到其他速度指令发布者" :
                            "仿真桥、SLAM 数据源或控制保护节点的连接不完整或重复";
  }
  if (!guard_client_->service_is_ready()) {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    guard_ok_ = false;
    return;
  }
  guard_client_->get_parameters({"timeout_ms", "clock_stall_ms", "use_sim_time"},
                                [this](std::shared_future<std::vector<rclcpp::Parameter>> future) {
                                  bool verified = false;
                                  try {
                                    auto values = future.get();
                                    verified = values.size() == 3 && values[0].as_int() > 0 &&
                                               values[0].as_int() <= 1000 && values[1].as_int() > 0 &&
                                               values[1].as_int() <= 1000 && values[2].as_bool();
                                  } catch (const std::exception&) {
                                  }
                                  std::lock_guard<std::mutex> lock(sensor_mutex_);
                                  guard_ok_ = verified;
                                  guard_wall_ = Steady::now();
                                });
}
}  // namespace ae
