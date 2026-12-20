#include "profile.hpp"
#include "autonomous_exploration/ros_node.hpp"
#include "autonomous_exploration/footprint.hpp"
#include <algorithm>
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

// 仅关联这次恢复实际加载的同目录快照。不能用“最新”链接推断前一段。
std::string semanticParent(const std::string& loaded, const std::string& root) {
  if (loaded.empty()) return {};
  std::error_code ec;
  const auto parent = std::filesystem::canonical(loaded, ec);
  if (ec || !std::filesystem::equivalent(parent.parent_path(), root, ec)) return {};
  return parent.filename().string();
}

void runExporter(const std::filesystem::path& dir, std::string action = "--latest") {
  const bool render = action == "--latest";
  auto script = ament_index_cpp::get_package_prefix("autonomous_exploration") +
                "/lib/autonomous_exploration/" + (render ? "render_trajectory.py" : "slam_snapshot.py");
  auto snapshot = std::filesystem::absolute(dir).string();
  char* args[] = {script.data(), snapshot.data(), action.data(), nullptr};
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
    throw std::runtime_error(render ? "轨迹图导出失败，可重新运行 render_trajectory.py" :
                             "SLAM 位姿图操作失败 " + action);
}
}  // namespace
// 用任务 ID、起始时间与工作目录把异步相机和统计节点关联到同一次探索。
void ExplorationNode::beginSemanticSession(bool recovered) {
  final_export_ = {};
  export_launch_failed_ = false;
  if (decision_tap_) decision_tap_->begin();
  if (manager_->stationaryReview()) {
    // 原地复核沿用任务采集记录，不为几秒的停车检查创建空相机会话。
    semantic_id_.clear();
    semantic_start_ns_ = semantic_end_ns_ = 0;
    return;
  }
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
    if (cfg_.use_slam && semantic_recovered_) {
      const auto parent = semanticParent(loaded_snapshot_, save_dir_);
      if (!parent.empty()) event["parent_snapshot"] = parent;
    }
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
bool ExplorationNode::inputReady(std::string& why, bool* waiting_for_input) {
  if (waiting_for_input) *waiting_for_input = false;
  std::lock_guard<std::mutex> lock(sensor_mutex_);
  const double sim = get_clock()->now().seconds();
  const double odom_age = age(odom_wall_);
  const double odom_sim_age = sim - odom_stamp_;
  // 只允许 SLAM 在制动状态下等一小段墙钟时间。重复戳不会更新 odom_wall_。
  const bool odom_late = odom_age > cfg_.odom_timeout;
  const bool odom_wait = cfg_.use_slam && odom_late &&
      odom_age < std::min(cfg_.scan_timeout, 2 * cfg_.odom_timeout);
  auto odom_reason = [&](const char* message) {
    std::ostringstream details;
    details << message << " (valid=" << odom_valid_ << ", wall_age_s=" << odom_age
            << ", sensor_age_s=" << odom_sim_age << ")";
    return details.str();
  };
  const double raw_age = age(scan_arrival_);
  const double aligned_age = age(scan_tf_wall_);
  const double stamp_age = live_scan_ ? sim - live_scan_->stamp : infinity;
  const double deadline = std::min(cfg_.tf_timeout, cfg_.scan_timeout);
  // 慢仿真下 10 Hz 的雷达可能相隔半秒才到。仅在上一帧已正确对时且
  // 仿真戳仍有效时允许零速等待。收包、对时各自计时，重复帧不续期。
  const double gap_limit = std::max(cfg_.scan_timeout, 2 * deadline);
  const bool gap = cfg_.use_slam && stamp_age <= deadline && aligned_age < gap_limit &&
      raw_age < gap_limit && alignment_wait_.empty() &&
      (scan_arrival_ <= scan_tf_wall_ ||
       (scans_.size() == 1 && raw_age < 1. / cfg_.control_frequency));
  auto queuedAge = [sim](const auto& msg) {
    if (!msg) return infinity;
    const auto& t = msg->header.stamp;
    if (t.sec < 0 || t.nanosec >= 1000000000u) return infinity;
    return sim - (t.sec + t.nanosec * 1e-9);
  };
  const double pending_age = scans_.empty() ? infinity : queuedAge(scans_.front());
  const double newest_age = scans_.empty() ? infinity : queuedAge(scans_.back());
  auto scan_reason = [&](const char* message) {
    std::ostringstream details;
    details << message << " (rx_s=" << raw_age << ", aligned_s=" << aligned_age
            << ", sim_s=" << stamp_age << ", queue=" << scans_.size();
    if (!scans_.empty()) details << ", pending_s=" << pending_age << ", newest_s=" << newest_age;
    details << ")";
    if (!alignment_wait_.empty()) details << " " << alignment_wait_;
    return details.str();
  };
  if (!clock_started_ || sim <= 0 || age(clock_wall_) > cfg_.scan_timeout)
    why = "仿真时钟未运行";
  else if (!graph_ok_ || age(graph_wall_) > 2.5)
    why = graph_reason_.empty() ? "等待 DDS 保护链发现" : graph_reason_;
  else if (!guard_ok_ || age(guard_wall_) > 2.5)
    why = "无法确认控制保护节点的超时和仿真时间参数";
  else if (!odom_valid_ || std::abs(odom_sim_age) > cfg_.odom_timeout || (odom_late && !odom_wait))
    why = odom_reason("里程计缺失、超时或坐标系不符");
  else if (raw_age > cfg_.scan_timeout && !gap)
    why = scan_reason("激光雷达断流");
  else if (!live_scan_ || stamp_age < -cfg_.tf_timeout ||
           (!cfg_.use_slam && aligned_age > cfg_.scan_timeout))
    why = scan_reason("采集时刻的定位或 TF 缺失或超时");
  else if (stamp_age < -cfg_.scan_timeout ||
           (!cfg_.use_slam && stamp_age > cfg_.scan_timeout))
    why = scan_reason("激光数据超时");
  else if (cfg_.use_slam && slam_reset_)
    why = "仿真时钟回退，请重启 SLAM 与探索节点";
  else if (cfg_.use_slam && (!valid_pose_ || age(pose_wall_) > cfg_.slam_pose_timeout + deadline ||
                            std::abs(sim - pose_stamp_) > cfg_.slam_pose_timeout)) {
    std::ostringstream details;
    details << "SLAM 尚未匹配、匹配心跳超时或定位协方差异常 (valid=" << valid_pose_
            << ", wall_age_s=" << age(pose_wall_) << ", sensor_age_s=" << sim - pose_stamp_ << ")";
    why = details.str();
  } else if (cfg_.use_slam && (!map_error_.empty() || !applied_map_ ||
           age(map_wall_) > cfg_.slam_map_timeout || std::abs(sim-map_stamp_) > cfg_.slam_map_timeout ||
           age(anchors_wall_) > cfg_.slam_map_timeout || std::abs(sim-graph_stamp_) > cfg_.slam_map_timeout))
    why = map_error_.empty() ? "SLAM 地图或位姿图尚未就绪或已超时" : map_error_;
  else if (!live_scan_->reliable || live_scan_->near_return)
    why = "雷达数据异常或机器人过于接近障碍物";
  else if (stamp_age > deadline || aligned_age > cfg_.tf_timeout || raw_age > cfg_.scan_timeout) {
    // 过期立即制动，不能在等待历史 TF 时继续规划或运动。
    // /clock 可能比队尾激光晚到。只统计已进入仿真时间轴的帧。
    // 连续回环求解可能延后 map → odom。只有本地变换已核对，且发零后
    // 收到新鲜的静止反馈，才允许停着等全局变换。有效帧时间不随入队更新。
    const auto zero_ms = zero_since_ms_.load(std::memory_order_relaxed);
    const auto feedback_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        odom_wall_.time_since_epoch()).count();
    const bool parked = waiting_map_tf_ && zero_ms && feedback_ms > zero_ms && !odom_late &&
        std::abs(odom_speed_) < .025 && std::abs(observed_yaw_rate_) < .045;
    const double tf_limit = parked ? std::min(cfg_.slam_pose_timeout, 4 * deadline) : 2 * deadline;
    const bool pending = cfg_.use_slam && stamp_age < tf_limit && aligned_age < tf_limit &&
        raw_age < deadline && std::any_of(scans_.begin(), scans_.end(), [&](const auto& msg) {
          const double elapsed = queuedAge(msg);
          return elapsed >= 0 && elapsed < deadline;
        });
    if (waiting_for_input) *waiting_for_input = pending || gap;
    why = scan_reason(pending ? "等待激光历史对时，已制动" :
        gap ? "等待下一帧激光，已制动" : "采集时刻的定位或 TF 缺失或超时");
  } else if (odom_wait) {
    // 先检查其余故障。这里仍返回 false，控制发零、决策暂停，服务也不能启动运动。
    if (waiting_for_input) *waiting_for_input = true;
    why = odom_reason("等待新里程计，已制动");
  } else if (cfg_.use_slam && age(pose_wall_) > cfg_.slam_pose_timeout) {
    // 慢仿真可能只超墙钟门限。此时同样拒绝运动，最多等一个对时周期。
    // 仿真戳过期、失配或协方差异常已经在上方独立锁存。
    if (waiting_for_input) *waiting_for_input = true;
    why = "等待 SLAM 匹配心跳，已制动";
  } else {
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
      odom_travel_ = 0;
      slam_reset_ = cfg_.use_slam;
      pending_map_.reset();
      pending_anchors_.reset();
      valid_pose_ = false;
      scans_.clear();
      alignment_wait_.clear();
      waiting_map_tf_ = false;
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
  bool waiting = false;
  if (!inputReady(why, &waiting)) {
    if (!waiting) signalFault(why);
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
    // 以已对时的 map 扫描为锚，只用之后的 odom 增量补偿控制延迟。
    pose = scan.local ? advance(scan.base, scan.local->pose, odom_pose_) : odom_pose_;
    speed = odom_speed_;
    if (decision_tap_) {
      sample.scan = decision_scan_;
      sample.measured = {speed, observed_yaw_rate_};
      sample.odom_stamp = odom_stamp_;
    }
    guide = guidance_;
    guide_wall = guidance_wall_;
  }
  if (slamBlocked() || age(guide_wall) > std::max(1.5, 3 * cfg_.scan_timeout)) {
    publishZero();
    return;
  }
  // 工作线程持有地图的唯一写锁；不能等待它而延误控制保护链的停车消息。
  // 控制周期不等待规划锁，拿不到一致的地图时先发零速。
  std::unique_lock<std::mutex> manager_lock(manager_mutex_, std::try_to_lock);
  cycle.add("lock_busy",!manager_lock);
  if (!manager_lock || !manager_ || manager_->stationaryReview() || !manager_->grid()) {
    publishZero();
    return;
  }
  // 在同一管理器锁内读取当前引导和地图；上一周期的目标可能已完成或被判受阻。
  guide = manager_->guidance();
  // 全局地图独立检查发布周期。制动反应取最新局部观测与引导所依据的扫描龄期。
  const double map_age = sim - manager_->lastScanStamp();
  const double scan_deadline = cfg_.use_slam ? std::min(cfg_.scan_timeout, cfg_.tf_timeout) :
                                              cfg_.scan_timeout;
  if (manager_->lastScanStamp() <= 0 || map_age < -scan_deadline || map_age > scan_deadline) {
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
    if (slamBlocked()) {
      previous_ = {};
      command_pub_->publish(geometry_msgs::msg::Twist{});
      observeCommand(true);
      return;
    }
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
    std::shared_ptr<Grid> map;
    std::shared_ptr<const Anchors> anchors;
    Steady::time_point map_wall;
    std::string fault;
    bool reset = false;
    {
      std::unique_lock<std::mutex> lock(sensor_mutex_);
      wake_.wait_for(lock, std::chrono::milliseconds(100), [this] {
        return !running_ || pending_core_scan_ || fault_pending_ || epoch_changed_ || mapPairReady();
      });
      if (!running_)
        break;
      reset = epoch_changed_;
      epoch_changed_ = false;
      if (mapPairReady()) {
        map = std::move(pending_map_);
        anchors = pending_anchors_;
        map_wall = pending_map_wall_;
      }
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
      if (map && map->revision() == received_map_ && model_valid_ &&
          map->footprint().radius == body_.radius && map->footprint().width == body_.width) {
        if (!terminal(manager_->state())) manager_->setSlamMap(map,*anchors);
        live_map_ = map;
        live_anchors_ = anchors;
        std::lock_guard<std::mutex> guard(sensor_mutex_);
        map_wall_ = map_wall;
        map_stamp_ = map->stamp();
        map_error_.clear();
        applied_map_ = map->revision();
      }
      if (scan) manager_->ingest(*scan);
      if (cfg_.use_slam) {
        std::lock_guard<std::mutex> guard(sensor_mutex_);
        correction_pending_ = manager_->awaitingCorrection() || jump_stamp_ > map_stamp_;
      }
      const auto wall = Steady::now();
      if (std::chrono::duration<double>(wall - last_tick).count() >= .15) {
        std::string why;
        bool waiting = false;
        const double decision_time = get_clock()->now().seconds();
        if (claimed_ && !inhibited_ && !inputReady(why, &waiting)) {
          if (!waiting) inhibited_ = true;
          publishZero();
          if (!waiting) manager_->emergency(why);
        }
        if (!waiting && !slamBlocked()) {
          // 地图与图顶点提交期间可能已有新扫描完成对时。inputReady 检查的是
          // live_scan_，状态机只能使用已经 ingest 的观测。两者不能混用。
          if (claimed_ && !inhibited_ && cfg_.use_slam &&
              decision_time - manager_->lastScanStamp() > std::min(cfg_.tf_timeout, cfg_.scan_timeout)) {
            bool queued;
            {
              std::lock_guard<std::mutex> sensor_lock(sensor_mutex_);
              queued = pending_core_scan_ && pending_core_scan_->stamp > manager_->lastScanStamp();
            }
            publishZero();
            // 仅当存在明确的新帧时立即重新取帧。不要更新规划时钟或引导新鲜度。
            if (queued) continue;
            inhibited_ = true;
            manager_->emergency("决策线程缺少新鲜的定位扫描");
          } else {
            manager_->tick(decision_time);
          }
        }
        last_tick = wall;
        {
          std::lock_guard<std::mutex> sensor_lock(sensor_mutex_);
          guidance_ = manager_->stationaryReview() ? Guidance{} : manager_->guidance();
          guidance_wall_ = Steady::now();
        }
      }
      const auto state = manager_->state();
      const bool just_finished = ae::terminal(state) && claimed_;
      if (just_finished) {
        inhibited_ = true;
        publishZero();
        claimed_ = false;
        startFinalExport();
      }
      if (just_finished || age(last_output) >= 1) {
        publishOutputs(*manager_);
        last_output = Steady::now();
      }
    } catch (const std::exception& e) {
      if (map) {
        std::lock_guard<std::mutex> guard(sensor_mutex_);
        map_error_ = e.what();
      }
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
  if (exporting()) {
    response->message = "上一趟结果仍在保存，暂不能启动";
    return;
  }
  std::optional<Scan> scan;
  {
    std::lock_guard<std::mutex> guard(sensor_mutex_);
    scan = live_scan_;
  }
  if (!claimed_ && !model_valid_ && !description_.empty()) {
    try {
      auto replacement = footprintFromUrdf(description_, base_frame_);
      body_ = replacement;
      resetManager();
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
    resetManager();
  }
  if (slamBlocked() || !inputReady(why) ||
      control({},scan->base,*scan,body_,cfg_,{},0).emergency) {
    response->message = why.empty() ? "地图校正或激光紧停，拒绝启动" : why;
    return;
  }
  manager_->ingest(*scan);
  const bool recovered = staged_recovery_;
  if (cfg_.use_slam && !loaded_snapshot_.empty() && !recovered) {
    response->message = "已加载位姿图，请先调用 /exploration/recover 验证任务现场";
    return;
  }
  if (recovered && cfg_.use_slam) {
    try {
      auto verified = Explorer::recover(cfg_, body_, loaded_snapshot_, *scan, get_clock()->now().seconds(),
                                        live_map_, *live_anchors_);
      if (!verified->pause(why)) throw std::invalid_argument(why);
      manager_ = std::move(verified);
    } catch (const std::exception& e) {
      response->message = e.what();
      return;
    }
  }
  // 恢复会重新读取任务文件和搜索路径。期间若发生校正、运动或断流，继续停车。
  if (recovered) {
    if (!inputReady(response->message)) return;
    std::lock_guard<std::mutex> guard(sensor_mutex_);
    if (slamBlocked() || !live_scan_ || fault_pending_ || epoch_changed_ ||
        std::abs(odom_speed_) > .025 || std::abs(observed_yaw_rate_) > .045 ||
        distance(live_scan_->base.p, scan->base.p) > cfg_.goal_position_tolerance ||
        std::abs(wrap(live_scan_->base.yaw - scan->base.yaw)) > cfg_.goal_yaw_tolerance ||
        control({}, live_scan_->base, *live_scan_, body_, cfg_, {}, 0, odom_speed_).emergency) {
      response->message = "恢复复核期间安全状态发生变化，仍保持停车";
      return;
    }
  }
  if (!(recovered ? manager_->resume(why) : manager_->start(get_clock()->now().seconds(), why))) {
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
  response->message = manager_->stationaryReview() ? "已开始原地复核，保持停车" : "探索启动";
  staged_recovery_ = false;
  beginSemanticSession(recovered);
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
  if (!claimed_ || staged_recovery_ || slamBlocked() || !live_scan_ || fault_pending_ || epoch_changed_) {
    response->message = "安全状态更新中";
    return;
  }
  if (control({}, live_scan_->local ? live_scan_->base : odom_pose_, *live_scan_, body_, cfg_, {}, 0, odom_speed_).emergency) {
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
  if (!inputReady(response->message)) return;
  const auto path = get_parameter("recovery_directory").as_string();
  if (cfg_.use_slam) {
    try {
      if (loaded_snapshot_.empty() || !std::filesystem::equivalent(loaded_snapshot_,path))
        throw std::invalid_argument("请用 slam_snapshot 加载同一个任务快照");
      runExporter(path, "verify");
    } catch (const std::exception& e) {
      response->message = e.what();
      return;
    }
  }
  std::lock_guard<std::mutex> lock(manager_mutex_);
  if (exporting()) {
    response->message = "上一趟结果仍在保存，暂不能恢复";
    return;
  }
  if (claimed_ || !model_valid_ || !manager_) {
    response->message = "已有活动任务或机器人碰撞模型无效";
    return;
  }
  const auto state = manager_->state();
  if (state != State::Idle && state != State::Error && state != State::Incomplete) {
    response->message = "当前状态不允许替换探索任务";
    return;
  }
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
    if (slamBlocked()) throw std::invalid_argument("地图或位姿校正更新中，暂不能恢复");
    auto restored = Explorer::recover(cfg_, body_, path, *scan, get_clock()->now().seconds(),
                                      live_map_, live_anchors_ ? *live_anchors_ : Anchors{});
    if (!inputReady(response->message))
      return;
    {
      std::lock_guard<std::mutex> guard(sensor_mutex_);
      if (slamBlocked() || !live_scan_ || fault_pending_ || epoch_changed_ ||
          std::abs(odom_speed_) > .025 || std::abs(observed_yaw_rate_) > .045 ||
          distance(live_scan_->base.p, scan->base.p) > cfg_.goal_position_tolerance ||
          std::abs(wrap(live_scan_->base.yaw - scan->base.yaw)) > cfg_.goal_yaw_tolerance)
        throw std::invalid_argument("恢复期间机器人位姿或安全状态发生变化");
      guidance_ = {};
    }
    if (!restored->pause(response->message)) return;
    manager_ = std::move(restored);
    staged_recovery_ = true;
    inhibited_ = true;
    response->success = true;
    response->message = manager_->stationaryReview()
        ? "已验证返航现场，调用 /exploration/start 后只在原地复核地图"
        : "现场和 DFS 栈复核通过，仍停车，调用 /exploration/start 后重规划";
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
  std::unique_lock<std::mutex> lock(manager_mutex_);
  if (!manager_) {
    response->message = "探索节点未初始化";
    return;
  }
  if (staged_recovery_) {
    staged_recovery_ = false;
    resetManager();
  }
  if (!claimed_ || terminal(manager_->state())) {
    response->success = true;
    response->message = "当前任务已停车";
    return;
  }
  claimed_ = false;
  startFinalExport();
  const auto result = final_export_;
  lock.unlock();
  wake_.notify_one();
  const auto image = result.valid() ? result.get() : std::filesystem::path{};
  response->success = true;
  response->message = image.empty() ? "任务已停止，结果未完整保存，请查看节点日志"
                                    : "任务已停止，轨迹图已保存到 " + image.string();
}

bool ExplorationNode::exporting() const {
  return final_export_.valid() &&
         final_export_.wait_for(std::chrono::seconds(0)) != std::future_status::ready;
}

ExplorationNode::Capture ExplorationNode::captureSession() {
  return {semantic_id_, semantic_start_ns_,
          semantic_end_ns_ ? semantic_end_ns_ : get_clock()->now().nanoseconds(), semantic_recovered_};
}

void ExplorationNode::startFinalExport() {
  try {
    if (!terminal(manager_->state()))
      manager_->stop();
    if (!semantic_id_.empty())
      semantic_end_ns_ = get_clock()->now().nanoseconds();
    publishSemanticSession(false);
    final_export_ = std::async(std::launch::async,
        [this, frozen = manager_->snapshot(), capture = captureSession()]() -> std::filesystem::path {
      try {
        const auto dir = saveSnapshot(frozen,
            frozen.state() == State::Completed ? "completed" : "failure", capture);
        runExporter(dir);
        if (cfg_.use_slam && !std::filesystem::exists(dir / "slam_manifest.json"))
          throw std::runtime_error("没有有效的 SLAM 位姿图清单");
        RCLCPP_INFO(get_logger(), "已保存任务结果: %s", dir.c_str());
        return dir / "trajectory-map.png";
      } catch (const std::exception& e) {
        RCLCPP_ERROR(get_logger(), "保存任务结果失败: %s", e.what());
        return {};
      }
    }).share();
  } catch (const std::exception& e) {
    export_launch_failed_ = true;
    RCLCPP_ERROR(get_logger(), "启动任务结果导出失败: %s", e.what());
  }
}

// 将一整套快照先写到临时目录，再提交为最终目录，读者只应消费提交后的结果。
std::filesystem::path ExplorationNode::saveSnapshot(const Explorer& explorer,
                                                    const std::string& prefix,
                                                    const Capture& capture) {
  const auto& [session, started, cutoff, recovered] = capture;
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
    summary["odom_frame"] = odom_frame_;
    if (explorer.stationaryReview()) {
      // 复制已归档的原始观测，重投影只读副本，不修改相机会话和上次报告。
      const auto source = std::filesystem::path(loaded_snapshot_);
      const auto prior = YAML::LoadFile((source / "summary.yaml").string());
      if (prior["semantic_session_id"]) {
        for (const auto* name : {"semantic_session_id", "semantic_start_ns",
                                "semantic_recovered_segment", "semantic_cutoff_ns"})
          summary[name] = prior[name];
        if (prior["semantic_parent_snapshot"])
          summary["semantic_parent_snapshot"] = prior["semantic_parent_snapshot"];
        auto copy = [&](const auto& file) {
          if (std::filesystem::is_regular_file(std::filesystem::symlink_status(source / file)))
            std::filesystem::copy_file(source / file, staging / file);
        };
        for (const auto* file : {"detections.jsonl", "semantic-capture.json", "first-lidar-scan.json"})
          copy(file);
        if (std::filesystem::is_directory(std::filesystem::symlink_status(source / "objects"))) {
          std::filesystem::create_directory(staging / "objects");
          for (const auto& image : std::filesystem::directory_iterator(source / "objects"))
            if (image.path().extension() == ".jpg")
              copy(std::filesystem::path("objects") / image.path().filename());
        }
        std::ofstream review(staging / "review.json");
        review.exceptions(std::ios::failbit | std::ios::badbit);
        YAML::Emitter marker;
        marker << YAML::Flow << YAML::DoubleQuoted << YAML::BeginMap << YAML::Key << "review_of"
               << YAML::Value << summary["stationary_review_of"].as<std::string>() << YAML::EndMap;
        review << marker.c_str() << '\n';
        review.close();
      }
    } else if (!session.empty()) {
      summary["semantic_session_id"] = session;
      summary["semantic_start_ns"] = started;
      summary["semantic_recovered_segment"] = recovered;
      summary["semantic_cutoff_ns"] = cutoff;
      if (cfg_.use_slam && recovered) {
        const auto parent = semanticParent(loaded_snapshot_, save_dir_);
        if (!parent.empty()) summary["semantic_parent_snapshot"] = parent;
      }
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
    if (cfg_.use_slam) {
      try {
        runExporter(staging, "serialize");
      } catch (const std::exception& e) {
        // 即使 Toolbox 已随 launch 退出，也提交诊断数据。没有 manifest 的目录不能恢复。
        RCLCPP_ERROR(get_logger(), "%s，保留诊断快照，禁止恢复", e.what());
      }
    }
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
      std::unique_lock<std::mutex> lock(manager_mutex_);
      if (exporting()) {
        response->message = "任务正在自动保存，请等待导出结束";
        return;
      }
      if (!manager_ || !manager_->grid()) {
        response->message = "尚无地图";
        return;
      }
      auto frozen = manager_->snapshot();
      auto capture = captureSession();
      lock.unlock();
      dir = saveSnapshot(frozen, "manual", capture);
    }
    runExporter(dir);
    if (cfg_.use_slam && !std::filesystem::exists(dir / "slam_manifest.json"))
      throw std::runtime_error("SLAM 位姿图未保存，不能用于恢复");
    response->message = dir.string();
    response->success = true;
  } catch (const std::exception& e) {
    response->message = dir.empty() ? e.what() : "快照已保存到 " + dir.string() + "，" + e.what();
  }
}
}  // namespace ae
