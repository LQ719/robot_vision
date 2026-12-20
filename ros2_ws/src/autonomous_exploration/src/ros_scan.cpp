#include "autonomous_exploration/ros_node.hpp"
#include <tf2_geometry_msgs/tf2_geometry_msgs.hpp>
#include <tf2/utils.h>
namespace ae {
// 把带时间戳的 ROS LaserScan 变成固定坐标系的光束集合，供控制器和建图线程分别消费。
void ExplorationNode::processScan() {
  if (processing_scan_.exchange(true))
    return;
  struct Reset {
    std::atomic<bool>& flag;
    ~Reset() { flag = false; }
  } reset{processing_scan_};
  sensor_msgs::msg::LaserScan::SharedPtr msg;
  std::uint64_t epoch;
  {
    std::lock_guard<std::mutex> lock(sensor_mutex_);
    if (scans_.empty())
      return;
    msg = scans_.front();
    epoch = epoch_;
  }
  auto pop = [&]() {
    if (!scans_.empty() && scans_.front() == msg)
      scans_.pop_front();
  };
  if (!msg)
    return;
  const std::size_t n = msg->ranges.size();
  const double step = msg->angle_increment, span = std::abs(step) * n;
  auto reject = [&](const std::string& why) {
    {
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      pop();
      live_scan_.reset();
      pending_core_scan_.reset();
    }
    if (claimed_)
      signalFault(why);
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 3000, "%s", why.c_str());
  };
  // 先验证整圈覆盖、角分辨率和量程。字段彼此矛盾时无法可靠解释某一束的方向。
  if (msg->header.stamp.sec < 0 || msg->header.stamp.nanosec >= 1000000000u ||
      n < 32 || n > 20000 || !std::isfinite(step) || std::abs(step) < 1e-6 ||
      !std::isfinite(msg->angle_min) || !std::isfinite(msg->angle_max) ||
      std::abs(msg->angle_min + (n - 1) * step - msg->angle_max) > std::abs(step) * 1.1 ||
      std::abs(span - 2 * pi) > cfg_.max_blind_angle || !std::isfinite(msg->range_min) ||
      !std::isfinite(msg->range_max) || msg->range_min < 0 ||
      std::min<double>(msg->range_max, cfg_.lidar_max_range) <=
          std::max<double>(msg->range_min, cfg_.lidar_min_range) ||
      !std::isfinite(msg->time_increment) || msg->time_increment < 0 ||
      msg->time_increment * n > cfg_.scan_timeout || msg->header.frame_id.empty()) {
    reject("雷达扫描元数据无效或扫描角度不足 360 度");
    return;
  }
  bool reading_map_tf = false;
  try {
    rclcpp::Time t0(msg->header.stamp, get_clock()->get_clock_type());
    if (t0.nanoseconds() <= 0) {
      reject("雷达时间戳无效");
      return;
    }
    auto t1 = t0 + rclcpp::Duration::from_seconds(msg->time_increment * (n - 1));
    const double now = get_clock()->now().seconds();
    if (now <= 0 || now - t0.seconds() > cfg_.scan_timeout || t0.seconds() - now > cfg_.scan_timeout) {
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      pop();
      return;
    }
    // 首束和末束各需要一个能由历史插值得到的位姿，缺少后端样本时等下一次回调。
    std::optional<Pose> first, last;
    std::optional<LocalMotion> local;
    {
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      if (live_scan_ && t0.seconds() <= live_scan_->stamp) {
        pop();
        return;
      }
      first = poseAt(odometry_, t0.seconds(), cfg_.odom_timeout);
      last = poseAt(odometry_, t1.seconds(), cfg_.odom_timeout);
      if (!first || !last) {
        waiting_map_tf_ = false;
        alignment_wait_ = "等待首末束里程计插值";
        return;
      }
      if (cfg_.use_slam) {
        const double tm = (t0.seconds() + t1.seconds()) / 2;
        const auto travel = travelAt(odometry_, tm, cfg_.odom_timeout);
        if (!travel) return;
        local = LocalMotion{interpolate(*first,*last,.5), *travel};
      }
    }
    if (cfg_.use_slam) {
      // 必须在光束实际采集时间获得完整 TF 链，拒绝把零时间当成替代值。
      auto at = [&](const rclcpp::Time& t, Pose odom) {
        auto read = [&](const std::string& frame) {
          auto tf = tf_->lookupTransform(frame, base_frame_, t).transform;
          return Pose{{tf.translation.x,tf.translation.y},tf2::getYaw(tf.rotation)};
        };
        const auto wheel = read(odom_frame_);
        if (distance(wheel.p,odom.p) > .05 || std::abs(wrap(wheel.yaw-odom.yaw)) > .08)
          throw tf2::TransformException("odom TF 与里程计不一致");
        // 区分回环期间迟到的全局变换与本地里程计、雷达变换缺失。
        reading_map_tf = true;
        const auto global = read(fixed_frame_);
        reading_map_tf = false;
        return global;
      };
      first = at(t0,*first);
      last = t1 == t0 ? *first : at(t1,*last);
    }
    // 当前定位源提供位姿，TF2 取传感器安装变换。每帧两端分别取样，
    // 在其间插值，既支持固定雷达，也能保留安装姿态的三维投影。
    auto laserPose = [&](Pose base, const rclcpp::Time& t) {
      tf2::Quaternion q;
      q.setRPY(0, 0, base.yaw);
      tf2::Transform extrinsic;
      const auto tf = tf_->lookupTransform(base_frame_, msg->header.frame_id, t);
      tf2::fromMsg(tf.transform, extrinsic);
      return tf2::Transform(q, tf2::Vector3(base.p.x, base.p.y, 0)) * extrinsic;
    };
    const auto laser0 = laserPose(*first, t0);
    const auto laser1 = t1 == t0 ? laser0 : laserPose(*last, t1);
    auto interp = [](const tf2::Transform& a, const tf2::Transform& b, double t) {
      tf2::Transform result;
      result.setOrigin(a.getOrigin().lerp(b.getOrigin(), t));
      result.setRotation(a.getRotation().slerp(b.getRotation(), t));
      return result;
    };
    Scan scan;
    scan.local = local;
    scan.base = interpolate(*first, *last, .5);
    // base 是首末位姿的中点，因此其时间戳也必须对应扫描中点。
    scan.stamp = (t0.seconds() + t1.seconds()) / 2;
    scan.rays.reserve(n);
    // 扫描首尾在空间上相邻，因此要把两端的连续无效束合并计算最大盲区。
    int invalid = 0, longest = 0, prefix = 0, suffix = 0;
    bool in_prefix = true;
    for (std::size_t i = 0; i < n; ++i) {
      const auto reading = decodeRange(msg->ranges[i], msg->range_min, msg->range_max, cfg_);
      const double range = reading.range;
      const Echo type = reading.echo;
      scan.near_return = scan.near_return || reading.near;
      if (type == Echo::Invalid) {
        ++invalid;
        ++suffix;
        if (in_prefix)
          ++prefix;
        longest = std::max(longest, suffix);
        scan.rays.push_back({{}, {}, 0, 0, Echo::Invalid});
        continue;
      }
      in_prefix = false;
      suffix = 0;
      const auto transform =
          t1 == t0 ? laser0 : interp(laser0, laser1, static_cast<double>(i) / (n - 1));
      const auto origin = transform.getOrigin();
      const double a = msg->angle_min + i * step;
      const auto end = transform * tf2::Vector3(range * std::cos(a), range * std::sin(a), 0);
      if (!std::isfinite(origin.x()) || !std::isfinite(origin.y()) || !std::isfinite(end.x()) ||
          !std::isfinite(end.y())) {
        reject("雷达坐标变换产生非有限值");
        return;
      }
      scan.rays.push_back({{origin.x(), origin.y()},
                           {end.x(), end.y()},
                           std::atan2(end.y() - origin.y(), end.x() - origin.x()),
                           range,
                           type});
    }
    longest = std::max(longest, prefix + suffix);
    scan.reliable = invalid < static_cast<int>(n) && longest * std::abs(step) <= cfg_.max_blind_angle;
    if (!scan.reliable) {
      reject("雷达存在过大的连续盲区");
      return;
    }
    auto features = decision_tap_ ? decisionScan(scan, t0.nanoseconds()) : nullptr;
    {
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      if (epoch != epoch_)
        return;
      pop();
      // 积压中的过期帧即使刚补齐 TF，也不能替换控制观测或刷新对时看门狗。
      if (cfg_.use_slam && get_clock()->now().seconds() - scan.stamp >
              std::min(cfg_.tf_timeout, cfg_.scan_timeout))
        return;
      if (cfg_.use_slam && live_scan_ && corrected(*live_scan_, scan, cfg_)) {
        jump_stamp_ = scan.stamp;
        correction_pending_ = true;
      }
      live_scan_ = scan;
      if (features) decision_scan_ = std::move(features);
      pending_core_scan_ = std::move(scan);
      alignment_wait_.clear();
      waiting_map_tf_ = false;
      scan_tf_wall_ = Steady::now();
    }
    wake_.notify_one();
  } catch (const tf2::ExtrapolationException& e) {
    {
      std::lock_guard<std::mutex> lock(sensor_mutex_);
      if (epoch == epoch_ && !scans_.empty() && scans_.front() == msg) {
        alignment_wait_ = e.what();
        waiting_map_tf_ = reading_map_tf;
      }
    }
    RCLCPP_DEBUG_THROTTLE(get_logger(), *get_clock(), 2000, "等待历史 TF: %s", e.what());
  } catch (const tf2::TransformException& e) {
    reject(std::string("采样时刻的定位或雷达 TF 不可用: ") + e.what());
    RCLCPP_DEBUG_THROTTLE(get_logger(), *get_clock(), 2000, "等待扫描时间的 TF: %s", e.what());
  }
}
}  // namespace ae
