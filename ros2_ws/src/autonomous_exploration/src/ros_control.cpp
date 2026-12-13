#include "profile.hpp"
#include "autonomous_exploration/ros_node.hpp"
#include "autonomous_exploration/footprint.hpp"
#include <ament_index_cpp/get_package_prefix.hpp>
#include <cerrno>
#include <fstream>
#include <spawn.h>
#include <sstream>
#include <system_error>
#include <sys/wait.h>
#include <unistd.h>
#include <yaml-cpp/yaml.h>
namespace ae {
namespace {
double age(std::chrono::steady_clock::time_point point) {
  if (point.time_since_epoch().count() == 0)
    return infinity;
  return std::chrono::duration<double>(std::chrono::steady_clock::now() - point).count();
}

void renderTrajectory(const std::filesystem::path& dir) {
  auto script = ament_index_cpp::get_package_prefix("autonomous_exploration") +
                "/lib/autonomous_exploration/render_trajectory.py";
  auto snapshot = dir.string();
  char latest[] = "--latest";
  char* args[] = {script.data(), snapshot.data(), latest, nullptr};
  // 将 PNG 导出子进程放进独立进程组，终端发送 Ctrl+C 时仍能完成正在写入的图片。
  posix_spawnattr_t attr;
  int error = posix_spawnattr_init(&attr);
  if (error)
    throw std::system_error(error, std::generic_category(), "初始化轨迹图导出");
  pid_t child;
  error = posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETPGROUP);
  if (!error)
    error = posix_spawn(&child, script.c_str(), nullptr, &attr, args, environ);
  posix_spawnattr_destroy(&attr);
  if (error)
    throw std::system_error(error, std::generic_category(), script);
  int status;
  while (waitpid(child, &status, 0) < 0) {
    if (errno != EINTR)
      throw std::system_error(errno, std::generic_category(), "等待轨迹图导出");
  }
  if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
    throw std::runtime_error("轨迹图导出失败，可在已保存的目录重新运行 render_trajectory.py");
}
}  // namespace
// 用任务 ID、起始时间与工作目录把异步相机和统计节点关联到同一次探索。
void ExplorationNode::beginSemanticSession(bool recovered) {
  if (decision_tap_) decision_tap_->begin();
  if (!semantic_pub_)
    return;
  semantic_start_ns_ = get_clock()->now().nanoseconds();
  semantic_end_ns_ = 0;
  const auto wall_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::system_clock::now().time_since_epoch()).count();
  semantic_id_ = std::to_string(wall_ns) + "-" + std::to_string(getpid());
  semantic_recovered_ = recovered;
  publishSemanticSession(true);
}

void ExplorationNode::publishSemanticSession(bool active) {
  if (!semantic_pub_ || semantic_id_.empty() || !rclcpp::ok(get_node_base_interface()->get_context()))
    return;
  try {
    YAML::Node event;
    event["id"] = semantic_id_;
    event["directory"] = std::filesystem::absolute(
        std::filesystem::path(save_dir_) / ".semantic-sessions" / semantic_id_).string();
    event["frame"] = fixed_frame_;
    event["start_ns"] = semantic_start_ns_;
    if (!active)
      event["end_ns"] = semantic_end_ns_;
    event["active"] = active;
    std_msgs::msg::String message;
    message.data = YAML::Dump(event);
    semantic_pub_->publish(message);
  } catch (const std::exception& e) {
    RCLCPP_WARN(get_logger(), "语义任务通知失败: %s", e.what());
  }
}

// 在已有命令锁内记下已发布的指令。状态话题异步读取，控制器不依赖观测结果。
void ExplorationNode::observeCommand(bool zero) {
  observed_commands_.fetch_add(1, std::memory_order_relaxed);
  if (!zero)
    zero_since_ms_.store(0, std::memory_order_relaxed);
  else if (!zero_since_ms_.load(std::memory_order_relaxed))
    zero_since_ms_.store(std::chrono::duration_cast<std::chrono::milliseconds>(
        Steady::now().time_since_epoch()).count(), std::memory_order_relaxed);
}
// 零速与普通速度共用命令锁，避免关停和控制回调各自写一条相互冲突的命令。
void ExplorationNode::publishZero() {
  std::lock_guard<std::mutex> lock(command_mutex_);
  previous_ = {};
  command_pub_->publish(geometry_msgs::msg::Twist{});
  observeCommand(true);
}
void ExplorationNode::signalFault(const std::string& why) {
  inhibited_ = true;
  {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    fault_ = why;
    fault_pending_ = true;
    guidance_ = {};
  }
  wake_.notify_one();
}
// 同时核对传感器时间戳和本机收包间隔。仿真时钟暂停时，仅看消息戳会漏掉断流。
bool ExplorationNode::inputReady(std::string& why) {
  std::lock_guard<std::mutex> lock(sensor_mutex_);
  const double sim = get_clock()->now().seconds();
  if (!clock_started_ || sim <= 0 || age(clock_wall_) > cfg_.scan_timeout)
    why = "仿真时钟未运行";
  else if (!graph_ok_ || age(graph_wall_) > 2.5)
    why = graph_reason_.empty() ? "等待 DDS 保护链发现" : graph_reason_;
  else if (!guard_ok_ || age(guard_wall_) > 2.5)
    why = "无法确认控制保护节点的超时和仿真时间参数";
  else if (!odom_valid_ || age(odom_wall_) > cfg_.odom_timeout ||
           sim - odom_stamp_ > cfg_.odom_timeout || odom_stamp_ - sim > cfg_.odom_timeout) {
    std::ostringstream details;
    details << "里程计缺失、超时或坐标系不符 (valid=" << odom_valid_ << ", wall_age_s="
            << age(odom_wall_) << ", sensor_age_s=" << sim - odom_stamp_ << ")";
    why = details.str();
  } else if (!live_scan_ || age(scan_arrival_) > cfg_.scan_timeout ||
           age(scan_tf_wall_) > cfg_.scan_timeout || sim - live_scan_->stamp > cfg_.scan_timeout ||
           live_scan_->stamp - sim > cfg_.scan_timeout)
    why = "激光或扫描时刻的 TF 缺失或超时";
  else if (!live_scan_->reliable || live_scan_->near_return)
    why = "雷达数据异常或机器人过于接近障碍物";
  else {
    why.clear();
    return true;
  }
  return false;
}
// 控制定时器独立于耗时的规划工作，优先检查时钟、输入与制动条件。
void ExplorationNode::controlTick() {
  const auto wall = Steady::now();
  ControlProbe timing{control_timing_.get(),wall};
  profile::Scope cycle("execution", "control",
      std::chrono::duration_cast<std::chrono::nanoseconds>(wall.time_since_epoch()).count());
  cycle.period = static_cast<int64_t>(1e9 / cfg_.control_frequency);
  cycle.add("claimed", claimed_.load());
  cycle.add("inhibited", inhibited_.load());
  const auto source_time = get_clock()->now();
  const double sim = source_time.seconds();
  bool reset = false;
  {
    const auto lock_begin = profile::now();
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    cycle.interval("lock_wait",lock_begin,profile::now());
    if (scan_arrival_.time_since_epoch().count()) {
      const double seconds=age(scan_arrival_);
      cycle.add("sensor_age_ms",seconds*1000);
      cycle.add("sensor_stale",seconds>cfg_.scan_timeout);
    }
    if (sim > clock_time_ + 1e-9) {
      clock_time_ = sim;
      clock_wall_ = wall;
      clock_started_ = true;
    } else if (sim + 1e-9 < clock_time_) {
      clock_time_ = sim;
      clock_wall_ = wall;
      clock_started_ = false;
      reset = true;
      ++epoch_;
      epoch_changed_ = true;
      odom_valid_ = false;
      odometry_.clear();
      scans_.clear();
      pending_core_scan_.reset();
      live_scan_.reset();
      guidance_ = {};
    }
  }
  if (reset) {
    wake_.notify_one();
    if (claimed_)
      signalFault("仿真时钟回退，需要停止并重新开始任务");
  }
  if (!claimed_)
    return;
  if (inhibited_) {
    publishZero();
    return;
  }
  std::string why;
  if (!inputReady(why)) {
    signalFault(why);
    publishZero();
    return;
  }
  Scan scan;
  Pose pose;
  double speed;
  Decision sample;
  Guidance guide;
  Steady::time_point guide_wall;
  {
    const auto lock_begin = profile::now();
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    cycle.interval("lock_wait",lock_begin,profile::now());
    if (!live_scan_) {
      publishZero();
      return;
    }
    scan = *live_scan_;
    pose = odom_pose_;
    speed = odom_speed_;
    if (decision_tap_) {
      sample.scan = decision_scan_;
      sample.measured = {speed, observed_yaw_rate_};
      sample.odom_stamp = odom_stamp_;
    }
    guide = guidance_;
    guide_wall = guidance_wall_;
  }
  if (age(guide_wall) > std::max(1.5, 3 * cfg_.scan_timeout)) {
    publishZero();
    return;
  }
  // 工作线程持有地图的唯一写锁；不能等待它而延误控制保护链的停车消息。
  // 控制周期不等待规划锁，拿不到一致的地图时先发零速。
  std::unique_lock<std::mutex> manager_lock(manager_mutex_, std::try_to_lock);
  cycle.add("lock_busy",!manager_lock);
  if (!manager_lock || !manager_ || !manager_->grid()) {
    publishZero();
    return;
  }
  // 在同一管理器锁内读取当前引导和地图；上一周期的目标可能已完成或被判受阻。
  guide = manager_->guidance();
  const double map_age = sim - manager_->lastScanStamp();
  if (manager_->lastScanStamp() <= 0 || map_age < -cfg_.scan_timeout || map_age > cfg_.scan_timeout) {
    publishZero();
    return;
  }
  double dt = 1 / cfg_.control_frequency;
  if (control_wall_.time_since_epoch().count())
    dt = std::chrono::duration<double>(wall - control_wall_).count();
  control_wall_ = wall;
  bool emergency = false, safety_replan = false;
  BrakingEvent braking{sim, std::max(0., map_age), speed, pose, {}, {}, {}};
  {
    const auto lock_begin = profile::now();
    std::lock_guard<std::mutex> lock(command_mutex_);
    cycle.interval("lock_wait",lock_begin,profile::now());
    if (!running_ || inhibited_ || !claimed_)
      return;
    auto result = control(guide, pose, scan, body_, cfg_, previous_, dt, speed);
    emergency = result.emergency;
    braking.previous = previous_;
    braking.requested = result.velocity;
    safety_replan = guide.active && !emergency &&
                    !limitBrakingSpeed(*manager_->grid(), pose, cfg_, previous_, result.velocity, speed,
                                       braking.age, dt, braking.reason);
    const auto decided=profile::now();
    previous_ = safety_replan ? Velocity{} : result.velocity;
    geometry_msgs::msg::Twist command;
    command.linear.x = previous_.linear;
    command.angular.z = previous_.angular;
    command_pub_->publish(command);
    if ((emergency || safety_replan) && command.linear.x==0 && command.angular.z==0)
      cycle.interval("brake_decision_to_command",decided,profile::now(),"actuation");
    observeCommand(command.linear.x == 0.0 && command.angular.z == 0.0);
    if (decision_tap_) sample.requested = {command.linear.x, command.angular.z};
  }
  if (decision_tap_) {
    sample.episode = decision_tap_->episode();
    sample.source_ns = source_time.nanoseconds();
    sample.mono_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(wall.time_since_epoch()).count();
    sample.pose = pose;
    sample.goal = manager_->target();
    sample.carrot = guide.carrot;
    sample.active = guide.active;
    sample.braking = safety_replan;
    sample.emergency = emergency;
    sample.prelimit = braking.requested;
    sample.dt = dt;
    sample.elapsed_ms = std::chrono::duration<double, std::milli>(Steady::now() - wall).count();
    decision_tap_->offer(std::move(sample));
  }
  if (safety_replan) {
    manager_->requestSafetyReplan(braking);
    {
      const auto lock_begin = profile::now();
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      cycle.interval("lock_wait",lock_begin,profile::now());
      guidance_ = {};
      guidance_wall_ = Steady::now();
    }
    wake_.notify_one();
  }
  manager_lock.unlock();
  if (emergency)
    signalFault("激光障碍进入紧急制动范围");
}
// 从受锁保护的传感器缓存取一帧，再由工作线程推进地图、状态机和引导。
void ExplorationNode::work() {
  auto last_tick = Steady::now(), last_output = Steady::time_point{};
  while (running_) {
    std::optional<Scan> scan;
    std::string fault;
    bool reset = false;
    {
      std::unique_lock<std::mutex> lock(sensor_mutex_);
      wake_.wait_for(lock, std::chrono::milliseconds(100), [this] {
        return !running_ || pending_core_scan_ || fault_pending_ || epoch_changed_;
      });
      if (!running_)
        break;
      reset = epoch_changed_;
      epoch_changed_ = false;
      scan = std::move(pending_core_scan_);
      pending_core_scan_.reset();
      if (fault_pending_.exchange(false))
        fault = fault_;
    }
    try {
      auto lock_start=profile::now();
      std::lock_guard<std::mutex> lock(manager_mutex_);
      profile::Scope work("worker","planning",lock_start);
      work.interval("lock_wait",lock_start,profile::now());
      if (!manager_) {
        if (age(last_output) >= 1) {
          std_msgs::msg::String waiting;
          waiting.data = "state: INITIALIZING\nreason: 等待可解析的 robot_description 碰撞模型";
          status_pub_->publish(waiting);
          last_output = Steady::now();
        }
        continue;
      }
      if (reset) {
        if (claimed_)
          manager_->clockReset();
        else if (!ae::terminal(manager_->state()))
          manager_ = std::make_unique<Explorer>(cfg_, body_);
      }
      if (!fault.empty())
        manager_->emergency(fault, fault.find("障碍") != std::string::npos);
      if (scan)
        manager_->ingest(*scan);
      const auto wall = Steady::now();
      if (std::chrono::duration<double>(wall - last_tick).count() >= .15) {
        std::string why;
        if (claimed_ && !inhibited_ && !inputReady(why)) {
          inhibited_ = true;
          publishZero();
          manager_->emergency(why);
        }
        manager_->tick(get_clock()->now().seconds());
        last_tick = wall;
        {
          std::lock_guard<std::mutex> sensor_lock(sensor_mutex_);
          guidance_ = manager_->guidance();
          guidance_wall_ = Steady::now();
        }
      }
      const auto state = manager_->state();
      const bool just_finished = ae::terminal(state) && claimed_;
      if (just_finished) {
        inhibited_ = true;
        publishZero();
        claimed_ = false;
        saveFinalSnapshot();
      }
      if (just_finished || age(last_output) >= 1) {
        publishOutputs(*manager_);
        last_output = Steady::now();
      }
    } catch (const std::exception& e) {
      if (running_) {
        signalFault(std::string("探索线程异常: ") + e.what());
        if (claimed_)
          publishZero();
      }
      RCLCPP_ERROR(get_logger(), "探索线程异常: %s", e.what());
    }
  }
}
// 服务在碰撞模型和扫描就绪后建立任务。接管标志与语义会话均在启动成功后更新。
void ExplorationNode::start(const std::shared_ptr<Trigger::Request>,
                            std::shared_ptr<Trigger::Response> response) {
  std::string why;
  if (!inputReady(why)) {
    response->message = why;
    return;
  }
  std::lock_guard<std::mutex> lock(manager_mutex_);
  std::optional<Scan> scan;
  {
    std::lock_guard<std::mutex> guard(sensor_mutex_);
    scan = live_scan_;
  }
  if (!claimed_ && !model_valid_ && !description_.empty()) {
    try {
      auto replacement = footprintFromUrdf(description_, base_frame_);
      manager_ = std::make_unique<Explorer>(cfg_, replacement);
      body_ = replacement;
      model_valid_ = true;
      if (scan)
        manager_->ingest(*scan);
    } catch (const std::exception& e) {
      response->message = e.what();
      return;
    }
  }
  if (!scan || !model_valid_) {
    response->message = "等待有效扫描和碰撞模型";
    return;
  }
  if (!manager_) {
    response->message = "尚未收到有效机器人碰撞模型";
    return;
  }
  if (claimed_) {
    response->message = "已有运行中的探索任务";
    return;
  }
  if (manager_->state() == State::Completed || manager_->state() == State::Incomplete ||
      manager_->state() == State::Error) {
    manager_ = std::make_unique<Explorer>(cfg_, body_);
    manager_->ingest(*scan);
  }
  manager_->ingest(*scan);
  if (!manager_->start(get_clock()->now().seconds(), why)) {
    response->message = why;
    return;
  }
  {
    std::lock_guard<std::mutex> guard(sensor_mutex_);
    guidance_ = {};
    fault_pending_ = false;
  }
  claimed_ = true;
  inhibited_ = false;
  response->success = true;
  response->message = "探索启动";
  beginSemanticSession(false);
}
void ExplorationNode::pause(const std::shared_ptr<Trigger::Request>,
                            std::shared_ptr<Trigger::Response> response) {
  inhibited_ = true;
  if (claimed_)
    publishZero();
  std::lock_guard<std::mutex> lock(manager_mutex_);
  if (!manager_) {
    response->message = "探索节点未初始化";
    return;
  }
  response->success = manager_->pause(response->message);
  // 重复暂停或急停中的暂停请求仍保持制动。
}
// 暂停恢复前重新检查保护链和定位，保留原任务和拓扑栈。
void ExplorationNode::resume(const std::shared_ptr<Trigger::Request>,
                             std::shared_ptr<Trigger::Response> response) {
  if (!inputReady(response->message))
    return;
  std::lock_guard<std::mutex> lock(manager_mutex_);
  if (!manager_) {
    response->message = "探索节点未初始化";
    return;
  }
  if (!model_valid_) {
    response->message = "当前碰撞模型无效";
    return;
  }
  std::lock_guard<std::mutex> guard(sensor_mutex_);
  if (!live_scan_ || fault_pending_ || epoch_changed_) {
    response->message = "安全状态更新中";
    return;
  }
  if (control({}, odom_pose_, *live_scan_, body_, cfg_, {}, 0, odom_speed_).emergency) {
    response->message = "机器人仍处于激光紧停范围";
    return;
  }
  response->success = manager_->resume(response->message);
  if (response->success) {
    guidance_ = {};
    claimed_ = true;
    inhibited_ = false;
  }
}
// 从快照重建的是导航状态。重新接管前还须让存档与此刻机器人观测对上。
void ExplorationNode::recover(const std::shared_ptr<Trigger::Request>,
                              std::shared_ptr<Trigger::Response> response) {
  if (!inputReady(response->message))
    return;
  std::lock_guard<std::mutex> lock(manager_mutex_);
  if (claimed_ || !model_valid_ || !manager_) {
    response->message = "已有活动任务或机器人碰撞模型无效";
    return;
  }
  const auto state = manager_->state();
  if (state != State::Idle && state != State::Error && state != State::Incomplete) {
    response->message = "当前状态不允许替换探索任务";
    return;
  }
  const auto path = get_parameter("recovery_directory").as_string();
  if (path.empty()) {
    response->message = "请设置 recovery_directory 指向完整故障快照";
    return;
  }
  try {
    const auto meta = YAML::LoadFile((std::filesystem::path(path) / "summary.yaml").string());
    if (meta["fixed_frame"].as<std::string>() != fixed_frame_ ||
        meta["base_frame"].as<std::string>() != base_frame_)
      throw std::invalid_argument("快照坐标系与当前配置不一致");
    std::optional<Scan> scan;
    double speed;
    {
      std::lock_guard<std::mutex> guard(sensor_mutex_);
      scan = live_scan_;
      speed = odom_speed_;
    }
    if (!scan || control({}, scan->base, *scan, body_, cfg_, {}, 0, speed).emergency)
      throw std::invalid_argument("当前激光或紧急停止检查未通过");
    auto restored = Explorer::recover(cfg_, body_, path, *scan, get_clock()->now().seconds());
    if (!inputReady(response->message))
      return;
    {
      std::lock_guard<std::mutex> guard(sensor_mutex_);
      if (!live_scan_ || fault_pending_ || epoch_changed_ ||
          distance(live_scan_->base.p, scan->base.p) > cfg_.goal_position_tolerance ||
          std::abs(wrap(live_scan_->base.yaw - scan->base.yaw)) > cfg_.goal_yaw_tolerance)
        throw std::invalid_argument("恢复期间机器人位姿或安全状态发生变化");
      guidance_ = {};
    }
    manager_ = std::move(restored);
    claimed_ = true;
    inhibited_ = false;
    response->success = true;
    response->message = "已恢复故障地图和 DFS 栈，开始安全重规划";
    beginSemanticSession(true);
  } catch (const std::exception& e) {
    response->message = e.what();
  }
}
// 停止先抑制速度，再写出现场状态。主动结束会保留未走完的分支。
void ExplorationNode::stop(const std::shared_ptr<Trigger::Request>,
                           std::shared_ptr<Trigger::Response> response) {
  inhibited_ = true;
  if (claimed_)
    publishZero();
  std::lock_guard<std::mutex> lock(manager_mutex_);
  if (!manager_) {
    response->message = "探索节点未初始化";
    return;
  }
  if (!claimed_ || terminal(manager_->state())) {
    response->success = true;
    response->message = "当前任务已停车";
    return;
  }
  claimed_ = false;
  const auto image = saveFinalSnapshot();
  wake_.notify_one();
  response->success = true;
  response->message = image.empty() ? "任务已停止，轨迹图保存失败，请查看节点日志"
                                    : "任务已停止，轨迹图已保存到 " + image.string();
}

std::filesystem::path ExplorationNode::saveFinalSnapshot() {
  try {
    if (!terminal(manager_->state()))
      manager_->stop();
    if (!semantic_id_.empty())
      semantic_end_ns_ = get_clock()->now().nanoseconds();
    publishSemanticSession(false);
    const auto dir = saveSnapshot(*manager_,
                                  manager_->state() == State::Completed ? "completed" : "failure");
    RCLCPP_INFO(get_logger(), "已保存任务结果: %s", dir.c_str());
    renderTrajectory(dir);
    return dir / "trajectory-map.png";
  } catch (const std::exception& e) {
    RCLCPP_ERROR(get_logger(), "保存任务结果失败: %s", e.what());
    return {};
  }
}

// 将一整套快照先写到临时目录，再提交为最终目录，读者只应消费提交后的结果。
std::filesystem::path ExplorationNode::saveSnapshot(const Explorer& explorer,
                                                    const std::string& prefix) {
  const auto stamp = std::chrono::duration_cast<std::chrono::nanoseconds>(
                         std::chrono::system_clock::now().time_since_epoch())
                         .count();
  const auto dir = std::filesystem::path(save_dir_) /
                   (prefix + "-" + std::to_string(stamp) + "-" + std::to_string(getpid()));
  std::filesystem::create_directories(save_dir_);
  auto staging = dir;
  staging += ".partial";
  if (!std::filesystem::create_directory(staging))
    throw std::runtime_error("保存目录重名");
  try {
    explorer.save(staging);
    // 把 ROS 坐标系和算法快照一同原子提交，恢复时可验证使用的是同一坐标体系。
    const auto summary_path = staging / "summary.yaml";
    auto summary = YAML::LoadFile(summary_path.string());
    summary["fixed_frame"] = fixed_frame_;
    summary["base_frame"] = base_frame_;
    if (!semantic_id_.empty()) {
      summary["semantic_session_id"] = semantic_id_;
      summary["semantic_start_ns"] = semantic_start_ns_;
      summary["semantic_recovered_segment"] = semantic_recovered_;
      summary["semantic_cutoff_ns"] = semantic_end_ns_ ? semantic_end_ns_ : get_clock()->now().nanoseconds();
    }
    // 附加诊断传感器各自的时间戳；它们是保存时最新值，未声称与故障扫描同步。
    YAML::Node sensors;
    sensors["note"] = "保存时最新传感器值；各时间戳可能不同，不能当作同一时刻位姿";
    {
      std::lock_guard<std::mutex> guard(sensor_mutex_);
      sensors["odometry"]["stamp"] = odom_stamp_;
      sensors["odometry"]["valid"] = odom_valid_;
      sensors["odometry"]["x"] = odom_pose_.p.x;
      sensors["odometry"]["y"] = odom_pose_.p.y;
      sensors["odometry"]["yaw"] = odom_pose_.yaw;
      sensors["odometry"]["linear_velocity"] = odom_speed_;
      if (imu_) {
        const auto& q = imu_->orientation;
        sensors["imu"]["stamp"] = rclcpp::Time(imu_->header.stamp).seconds();
        sensors["imu"]["frame_id"] = imu_->header.frame_id;
        sensors["imu"]["orientation"]["x"] = q.x;
        sensors["imu"]["orientation"]["y"] = q.y;
        sensors["imu"]["orientation"]["z"] = q.z;
        sensors["imu"]["orientation"]["w"] = q.w;
        sensors["imu"]["orientation_covariance_0"] = imu_->orientation_covariance[0];
        sensors["imu"]["angular_velocity_z"] = imu_->angular_velocity.z;
      }
    }
    std::ofstream sensor_file(staging / "sensor_diagnostics.yaml");
    sensor_file.exceptions(std::ios::failbit | std::ios::badbit);
    sensor_file << sensors << '\n';
    sensor_file.close();
    std::ofstream output(summary_path);
    output.exceptions(std::ios::failbit | std::ios::badbit);
    output << summary << '\n';
    output.close();
    std::filesystem::rename(staging, dir);
  } catch (...) {
    std::filesystem::remove_all(staging);
    throw;
  }
  return std::filesystem::absolute(dir);
}
void ExplorationNode::save(const std::shared_ptr<Trigger::Request>,
                           std::shared_ptr<Trigger::Response> response) {
  std::filesystem::path dir;
  try {
    {
      std::lock_guard<std::mutex> lock(manager_mutex_);
      if (!manager_ || !manager_->grid()) {
        response->message = "尚无地图";
        return;
      }
      dir = saveSnapshot(*manager_, "manual");
    }
    renderTrajectory(dir);
    response->message = dir.string();
    response->success = true;
  } catch (const std::exception& e) {
    response->message = dir.empty() ? e.what() : "快照已保存到 " + dir.string() + "，" + e.what();
  }
}
}  // namespace ae
