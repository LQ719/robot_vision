#include "profile.hpp"
#include "autonomous_exploration/explorer.hpp"
#include <chrono>
namespace ae {
// 状态名写入 /exploration/status 和任务快照，故障时可用同一个名称查两处记录。
const char* stateName(State s) {
  switch (s) {
    case State::Initializing:
      return "INITIALIZING";
    case State::Idle:
      return "IDLE";
    case State::FindingNode:
      return "FINDING_NODE";
    case State::Scanning:
      return "SCANNING";
    case State::DetectingPaths:
      return "DETECTING_PATHS";
    case State::SelectingPath:
      return "SELECTING_PATH";
    case State::Planning:
      return "PLANNING";
    case State::Exploring:
      return "EXPLORING";
    case State::NodeMatching:
      return "NODE_MATCHING";
    case State::Backtracking:
      return "BACKTRACKING";
    case State::CheckingFrontier:
      return "CHECKING_FRONTIER";
    case State::ExploringFrontier:
      return "EXPLORING_FRONTIER";
    case State::VisualSurvey:
      return "VISUAL_SURVEY";
    case State::ReturningHome:
      return "RETURNING_HOME";
    case State::Paused:
      return "PAUSED";
    case State::Completed:
      return "COMPLETED";
    case State::Incomplete:
      return "INCOMPLETE";
    case State::Error:
      return "ERROR";
    case State::EmergencyStop:
      return "EMERGENCY_STOP";
  }
  return "ERROR";
}
bool terminal(State s) { return s == State::Error || s == State::Incomplete || s == State::Completed; }

Explorer::Explorer(Config cfg, Footprint body) : cfg_(cfg), body_(body) {
  cfg_.validate();
  body_.validate();
}

bool Explorer::returning() const {
  return motion_ == Motion::Backtrack || motion_ == Motion::LoopReturn ||
         motion_ == Motion::FailedReturn;
}
const char* Explorer::motionName(Motion motion) {
  switch (motion) {
    case Motion::None:
      return "NONE";
    case Motion::Initial:
      return "INITIAL";
    case Motion::Branch:
      return "BRANCH";
    case Motion::Frontier:
      return "FRONTIER";
    case Motion::Backtrack:
      return "BACKTRACK";
    case Motion::LoopReturn:
      return "LOOP_RETURN";
    case Motion::FailedReturn:
      return "FAILED_RETURN";
    case Motion::Home:
      return "HOME";
    case Motion::Visual:
      return "VISUAL";
  }
  return "UNKNOWN";
}

void Explorer::transition(State next) {
  if (next != state_) {
    const uint64_t sequence = state_changes_.empty() ? 1 : state_changes_.back().sequence + 1;
    if (state_changes_.size() == 32)
      state_changes_.pop_front();
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
    state_changes_.push_back({sequence, ns, state_, next});
    previous_state_ = state_;
    state_ = next;
  }
}
// 配置决定返航目标取启动位姿还是首个观察节点 N0，两者可能相距一段路。
Pose Explorer::returnPose() const {
  if (home_pose_ && (!cfg_.return_to_initial_node || graph_.nodes.empty()))
    return *home_pose_;
  return graph_.nodes.at(0).pose;
}
// 同时留存当前位姿、原目标、活动边和栈，离线才能重建失败发生在哪一步。
void Explorer::recordFailure(double now, const std::string& why) {
  FailureContext f{};
  f.time = scan_.stamp;
  f.time_detected = now;
  f.robot = scan_.base;
  f.goal = target_;
  f.motion = motionName(motion_);
  f.reason = why;
  f.active_path = active_path_;
  f.plan_attempts = plan_attempts_;
  f.stack = graph_.stack;
  f.stack_depth = f.stack.size();
  if (!f.stack.empty())
    f.node = f.stack.back().node;
  if (f.stack.size() >= 2)
    f.parent = f.stack[f.stack.size() - 2].node;
  f.state = stateName(state_);
  f.previous_state = stateName(previous_state_);
  if (!planning_events_.empty() && planning_events_.back().motion == f.motion &&
      distance(planning_events_.back().goal, target_) < 1e-9 &&
      planning_events_.back().attempt == plan_attempts_)
    f.planning_reason = planning_events_.back().report.final_failure;
  last_failure_ = f;
  if (failures_.size() >= 128)
    failures_.erase(failures_.begin());
  failures_.push_back(std::move(f));
}
const char* phaseName(TravelPhase phase) {
  switch (phase) {
    case TravelPhase::Dfs:
      return "DFS";
    case TravelPhase::Backtrack:
      return "BACKTRACK";
    case TravelPhase::Frontier:
      return "FRONTIER";
    case TravelPhase::Home:
      return "HOME";
    case TravelPhase::Visual:
      return "VISUAL";
    default:
      return "UNKNOWN";
  }
}
// 同一位置在不同目标阶段被再次经过时，计入重访统计。
void Explorer::noteVisited(Point p, double length) {
  // 世界格坐标不随地图扩展移动；只把当前目标发出之前已经走过的路段计入重合部分。
  const auto x =
      static_cast<std::int32_t>(std::floor((p.x - trajectory_.front().x) / grid_->resolution()));
  const auto y =
      static_cast<std::int32_t>(std::floor((p.y - trajectory_.front().y) / grid_->resolution()));
  const auto key =
      (static_cast<std::uint64_t>(static_cast<std::uint32_t>(x)) << 32) | static_cast<std::uint32_t>(y);
  const auto [it, inserted] = first_visit_.emplace(key, goal_serial_);
  if (!inserted && it->second < goal_serial_)
    repeated_goal_distance_ += length;
}
// 用相邻实测位姿累加各阶段里程。规划折线长度和实际走过的距离分别统计。
void Explorer::recordTravel(bool force) {
  if (trajectory_.empty())
    return;
  const Point previous = trajectory_.back(), p = scan_.base.p;
  const double d = scan_.local ? scan_.local->distance - traveled_at_sample_ : distance(previous, p);
  if (d <= 1e-9 || (!force && d < cfg_.trajectory_spacing))
    return;
  const int pieces = std::max(1, static_cast<int>(std::ceil(2 * d / grid_->resolution())));
  for (int i = 0; i < pieces; ++i) {
    const double t = (i + .5) / pieces;
    noteVisited({previous.x + t * (p.x - previous.x), previous.y + t * (p.y - previous.y)}, d / pieces);
  }
  if (scan_.local) {
    traveled_at_sample_ = scan_.local->distance;
    if (active_path_ >= 0 && motion_ == Motion::Branch) {
      auto& path = graph_.paths.at(active_path_);
      path.length += d;
      path.trajectory.push_back(p);
    }
  }
  stats_.distance += d;
  switch (phase_) {
    case TravelPhase::Dfs:
      stats_.dfs_distance += d;
      break;
    case TravelPhase::Backtrack:
      stats_.backtrack_distance += d;
      break;
    case TravelPhase::Frontier:
      stats_.frontier_distance += d;
      break;
    case TravelPhase::Home:
      stats_.home_distance += d;
      break;
    case TravelPhase::Visual:
      stats_.visual_distance += d;
      break;
    default:
      stats_.unclassified_distance += d;
      break;
  }
  trajectory_.push_back(p);
  trajectory_stamps_.push_back(scan_.stamp);
  phases_.push_back(phase_);
}
// 一帧可靠扫描同时为栅格、位姿和行程统计提供同一时间的观测。
void Explorer::ingest(const Scan& scan) {
  if (!scan.reliable || clock_invalid_ || terminal(state_) || scan.stamp <= 0 ||
      (grid_ && scan.stamp <= scan_.stamp))
    return;
  if (cfg_.use_slam) {
    if (stationaryReview() && (!scan.local || scan.near_return ||
        !(std::abs(scan.local->distance - review_origin_->distance) <= .01) ||
        !(distance(scan.local->pose.p, review_origin_->pose.p) <= .01) ||
        !(std::abs(wrap(scan.local->pose.yaw - review_origin_->pose.yaw)) <= .02))) {
      finish(State::Error, "原地复核期间检测到移动或近距离障碍，保持停车");
      return;
    }
    if (!grid_ || !grid_->external() || !scan.local || !std::isfinite(scan.local->distance) ||
        (scan_.local && scan.local->distance < scan_.local->distance))
      return;
    if (scan_.local && (corrected(scan_, scan, cfg_) ||
        (reference_scan_ && corrected(*reference_scan_, scan, cfg_)))) {
      correction_stamp_ = scan.stamp;
      invalidateRoute(true);
      reference_scan_.reset();
    }
    if (!reference_scan_) {
      reference_scan_ = Scan{};
      reference_scan_->stamp = scan.stamp;
      reference_scan_->local = scan.local;
      reference_scan_->base = scan.base;
    }
  } else {
    if (!grid_) grid_ = std::make_shared<Grid>(cfg_, body_, scan.base.p);
    grid_->integrate(scan);
  }
  scan_ = scan;
  if (correction_stamp_ > 0 && grid_->stamp() >= correction_stamp_ &&
      scan.stamp > std::max(correction_stamp_, grid_->stamp()) && grid_->clearFootprint(scan.base.p))
    correction_stamp_ = 0;
  if (state_ == State::Initializing)
    transition(State::Idle);
  if (state_ == State::Idle || state_ == State::Paused || state_ == State::EmergencyStop)
    return;
  if (awaitingCorrection()) return;
  if (scan_.local && scan_.local->distance >= arrival_min_travel_) arrival_min_travel_ = 0;
  recordTravel();
  max_known_on_goal_ = std::max(max_known_on_goal_, grid_->known());
  if (!cfg_.use_slam && active_path_ >= 0 && (motion_ == Motion::Branch || motion_ == Motion::Frontier))
    graph_.record(active_path_, scan.base.p, cfg_.trajectory_spacing);
}

// 接管前验证扫描与起点足迹，并保存当下位姿供返航核对。
bool Explorer::start(double now, std::string& reason) {
  if (state_ != State::Idle || !grid_ || clock_invalid_ || awaitingCorrection()) {
    reason = "等待同一时段的有效地图与定位";
    return false;
  }
  if (!std::isfinite(now) || now < scan_.stamp || now - scan_.stamp > cfg_.scan_timeout) {
    reason = "启动时扫描超时或时钟不一致";
    return false;
  }
  if (!grid_->clearFootprint(scan_.base.p)) {
    reason = "起点缺少覆盖完整碰撞外形的安全自由格";
    return false;
  }
  home_pose_ = scan_.base;
  if (scan_.local) {
    traveled_at_sample_ = scan_.local->distance;
    home_signature_ = signature(scan_, *grid_, cfg_);
  }
  wall_start_ = std::chrono::steady_clock::now();
  cpu_start_ = std::clock();
  transition(State::FindingNode);
  last_tick_ = last_map_progress_ = stats_.start_time = now;
  max_known_ = grid_->known();
  trajectory_.push_back(scan_.base.p);
  trajectory_stamps_.push_back(scan_.stamp);
  phases_.push_back(TravelPhase::Dfs);
  noteVisited(scan_.base.p, 0);
  reason.clear();
  return true;
}

bool Explorer::pause(std::string& why) {
  if (state_ == State::Idle || state_ == State::Initializing || state_ == State::Paused ||
      state_ == State::EmergencyStop || terminal(state_)) {
    why = "当前状态不能暂停";
    return false;
  }
  saved_state_ = state_;
  transition(State::Paused);
  paused_at_ = last_tick_;
  guidance_ = {};
  why.clear();
  return true;
}

// 恢复时要补偿暂停占用的计时，再按中断前的运动目的恢复引导或规划。
bool Explorer::resume(std::string& why) {
  if (awaitingCorrection() || (cfg_.use_slam && (!grid_ || !grid_->clearFootprint(scan_.base.p)))) {
    why = "SLAM 校正尚未通过地图和足迹复核";
    return false;
  }
  if (clock_invalid_) {
    why = "仿真时钟已回退，需要停止旧任务并重新启动";
    return false;
  }
  if (state_ != State::Paused && state_ != State::EmergencyStop) {
    why = "没有待恢复的任务";
    return false;
  }
  last_map_progress_ += std::max(0., scan_.stamp - paused_at_);
  transition(saved_state_);
  last_progress_ = last_tick_ = scan_.stamp;
  reason_.clear();
  why.clear();
  if (visual_turning_ && motion_ == Motion::Visual) {
    visual_yaw_ = scan_.local ? scan_.local->pose.yaw : scan_.base.yaw;
    visual_stamp_ = scan_.stamp;
    visual_progress_ = last_tick_;
    return true;
  }
  // 暂停期间地图或障碍物可能已变化。保留目标、边和栈，重新验证整条路径。
  if (motion_ != Motion::None && state_ != State::NodeMatching && state_ != State::DetectingPaths) {
    if (reobserving_ || view_arrival_stamp_ >= 0) {
      guidance_ = {};
      route_.clear();
      retry_at_ = last_tick_;
      transition(State::Planning);
    } else {
      dispatch(target_, motion_, last_tick_);
    }
  }
  return true;
}

std::optional<double> Explorer::cpuPercent() const {
  if (final_cpu_percent_)
    return final_cpu_percent_;
  const double wall =
      std::chrono::duration<double>(std::chrono::steady_clock::now() - wall_start_).count();
  if (cpu_start_ < 0 || wall <= 0)
    return {};
  return 100. * (std::clock() - cpu_start_) / CLOCKS_PER_SEC / wall;
}
void Explorer::finish(State state, const std::string& why) {
  if (state == State::Error && (!last_failure_ || why.find(last_failure_->reason) != 0)) {
    recordFailure(last_tick_, why);
  }
  recordTravel(true);
  final_cpu_percent_ = cpuPercent();
  transition(state);
  reason_ = why;
  guidance_ = {};
  reobserving_ = false;
  motion_ = Motion::None;
  route_.clear();
}
void Explorer::stop() { finish(State::Incomplete, "用户停止任务"); }

// 急停会抑制引导，同时保留故障前状态，供恢复时判断下一步。
void Explorer::emergency(const std::string& why, bool obstacle) {
  if (state_ == State::Idle || state_ == State::Initializing || terminal(state_) ||
      state_ == State::Paused || state_ == State::EmergencyStop)
    return;
  recordFailure(last_tick_, why);
  saved_state_ = state_;
  paused_at_ = last_tick_;
  transition(State::EmergencyStop);
  reason_ = why;
  guidance_ = {};
  ++stats_.emergencies;
  if (obstacle)
    ++stats_.obstacle_stops;
}
void Explorer::clockReset() {
  clock_invalid_ = true;
  emergency("仿真时钟回退，需要新任务");
  if (state_ == State::Paused || state_ == State::EmergencyStop) {
    transition(State::EmergencyStop);
    reason_ = "仿真时钟回退，需要新任务";
    guidance_ = {};
  }
}

// 制动层拒绝某条速度后把实测速度、地图龄期等证据交回规划层。
void Explorer::requestSafetyReplan(const BrakingEvent& event) {
  if (motion_ == Motion::None || state_ == State::Planning || state_ == State::Paused ||
      state_ == State::EmergencyStop || terminal(state_))
    return;
  if (braking_events_.size() >= 128)
    braking_events_.erase(braking_events_.begin());
  braking_events_.push_back(event);
  if (motion_ == Motion::Visual && visual_turning_) {
    failed(event.time, event.reason);
    return;
  }
  retryRoute(event.time, "制动扫掠区域不满足完整安全足迹，" + event.reason);
}

void Explorer::retryRoute(double now, const std::string& why) {
  guidance_ = {};
  route_.clear();
  if (plan_attempts_ >= cfg_.max_path_retry && !reobserving_) {
    failed(now, why);
    return;
  }
  recordFailure(now, why);
  if (reobserving_ && plan_attempts_ >= cfg_.max_path_retry) {
    // 视点路径也有重试上限。保留原任务，让最终判定仍以真实目标为准。
    reobserving_ = false;
    plan_attempts_ = 0;
  }
  transition(State::Planning);
  retry_at_ = now + cfg_.retry_delay;
  replan_ns_ = profile::now();
}

// 为新目标建立独立的重试和进展记录，同一套规划器服务分支、前沿、回溯和返航。
void Explorer::dispatch(Point goal, Motion purpose, double now) {
  replan_ns_ = 0;
  recordTravel(true);  // 在任务用途变化处截断轨迹，避免把回程计入探索距离。
  if (motion_ != purpose || distance(target_, goal) > 1e-9 || !goal_serial_) {
    ++goal_serial_;
    arrival_min_travel_ = 0;
    repeated_goal_distance_ = 0;
    known_at_departure_ = max_known_on_goal_ = grid_->known();
    reobservation_attempts_ = 0;
    reobservation_view_.reset();
  }
  reobserving_ = false;
  view_arrival_stamp_ = -1;
  target_ = goal;
  motion_ = purpose;
  phase_ = returning() ? TravelPhase::Backtrack : TravelPhase::Dfs;
  if (purpose == Motion::Home)
    phase_ = TravelPhase::Home;
  if (purpose == Motion::Frontier)
    phase_ = TravelPhase::Frontier;
  if (purpose == Motion::Visual)
    phase_ = TravelPhase::Visual;
  plan_attempts_ = 0;
  retry_at_ = now;
  guidance_ = {};
  route_.clear();
  last_branch_check_ = scan_.base.p;
  transition(State::Planning);
}

// 规划只产出路线。抵达替代观察点后要等下一帧扫描，再尝试原目标。
void Explorer::planTick(double now) {
  if (now < retry_at_ || (view_arrival_stamp_ >= 0 && scan_.stamp <= view_arrival_stamp_))
    return;
  view_arrival_stamp_ = -1;
  ++stats_.plans;
  ++plan_attempts_;
  PlanReport report;
  const Point plan_goal = reobserving_ ? reobservation_view_.value() : target_;
  const auto plan_start = std::chrono::steady_clock::now();
  profile::Scope planning("execution","planning",std::chrono::duration_cast<std::chrono::nanoseconds>(plan_start.time_since_epoch()).count());
  if (replan_ns_) planning.interval("replan_wait",replan_ns_,planning.start);
  replan_ns_ = 0;
  if (reobserving_) {
    route_ = plan(*grid_, scan_.base.p, plan_goal, &report.direct_failure);
    report.final_failure = report.direct_failure;
  } else if ((returning() || motion_ == Motion::Home) &&
      distance(scan_.base.p, target_) <= cfg_.goal_position_tolerance &&
      grid_->clearFootprint(scan_.base.p)) {
    // 已经处在原目标容差内，保留实际位姿，接下来仍检查返航航向。
    route_ = {scan_.base.p};
  } else if (returning() || motion_ == Motion::Home) {
    route_ = planWithinTolerance(*grid_, scan_.base.p, target_, cfg_.goal_position_tolerance, &report);
  } else {
    route_ = plan(*grid_, scan_.base.p, target_, &report.direct_failure);
    report.final_failure = report.direct_failure;
  }
  const auto plan_end=std::chrono::steady_clock::now();
  stats_.last_plan_ms = std::chrono::duration<double, std::milli>(plan_end - plan_start).count();
  if (planning.id) {
    planning.add("success",!route_.empty());
    planning.add("width",grid_->width()); planning.add("height",grid_->height());
    planning.add("retries",plan_attempts_-1);
    double length=0;
    for (size_t i=1;i<route_.size();++i) length+=distance(route_[i-1],route_[i]);
    if (!route_.empty()) planning.add("path_length",length);
    planning.finish(std::chrono::duration_cast<std::chrono::nanoseconds>(plan_end.time_since_epoch()).count());
  }
  {
    if (planning_events_.size() >= 128)
      planning_events_.erase(planning_events_.begin());
    planning_events_.push_back({now, scan_.base, plan_goal, route_.empty() ? plan_goal : route_.back(),
                                reobserving_ ? "REOBSERVATION" : motionName(motion_), report,
                                plan_attempts_, !route_.empty()});
  }
  if (route_.empty()) {
    ++stats_.planning_failures;
    if (reobserving_) {
      retryRoute(now, report.final_failure);
      return;
    }
    if (plan_attempts_ >= cfg_.max_path_retry) {
      if ((returning() || motion_ == Motion::Home) && reobservation_attempts_ == 0) {
        // 最多一次移动至不同视角。保留原目标、运动类型和 DFS 栈；
        // 只有真实新扫描改变地图后，才可能重新规划至原目标。
        ++reobservation_attempts_;
        route_ = planReobservation(*grid_, scan_.base.p, target_, cfg_);
        if (!route_.empty()) {
          reobserving_ = true;
          reobservation_view_ = route_.back();
          plan_attempts_ = 0;
          next_ = route_.size() > 1 ? 1 : 0;
          best_remaining_ = infinity;
          last_progress_ = now;
          transition(motion_ == Motion::Home ? State::ReturningHome : State::Backtracking);
          return;
        }
      }
      failed(now, "已知安全空间内规划失败：" + report.final_failure);
      return;
    }
    recordFailure(now, report.final_failure);
    retry_at_ = now + cfg_.retry_delay;
  replan_ns_ = profile::now();
    return;
  }
  next_ = route_.size() > 1 ? 1 : 0;
  best_remaining_ = infinity;
  last_progress_ = now;
  switch (motion_) {
    case Motion::Initial:
      transition(State::FindingNode);
      break;
    case Motion::Branch:
      transition(State::Exploring);
      break;
    case Motion::Frontier:
      transition(State::ExploringFrontier);
      break;
    case Motion::Visual:
      transition(State::VisualSurvey);
      break;
    case Motion::Home:
      transition(State::ReturningHome);
      break;
    case Motion::Backtrack:
    case Motion::LoopReturn:
    case Motion::FailedReturn:
      transition(State::Backtracking);
      break;
    default:
      finish(State::Error, "规划任务缺少目标类型");
      break;
  }
}

// 从 DFS 栈取真实来边和父节点，将父节点的历史坐标交给规划器，此处仍保留栈顶。
void Explorer::backtrack(double now, Motion purpose) {
  const auto& stack = graph_.stack;
  // 栈顶代表逻辑上的分支所有者。环路和失败的探查都必须先回到该所有者。
  if (stack.empty()) {
    finish(State::Error, "回溯缺少当前帧");
    return;
  }
  int parent = current();
  if (purpose == Motion::Backtrack) {
    if (stack.size() < 2) {
      finish(State::Error, "回溯缺少父帧");
      return;
    }
    parent = stack[stack.size() - 2].node;
    active_path_ = stack.back().entered;
    if (active_path_ < 0 || !graph_.paths.count(active_path_) ||
        !((graph_.paths.at(active_path_).from == current() &&
           graph_.paths.at(active_path_).to == parent) ||
          (graph_.paths.at(active_path_).to == current() &&
           graph_.paths.at(active_path_).from == parent))) {
      finish(State::Error, "回溯来边与父帧不一致");
      return;
    }
  }
  dispatch(graph_.nodes[parent].pose.p, purpose, now);
}

// 跟踪路线期间用当前扫描位姿重新计算位置与角度误差，地图变动可能使上一帧路线失效。
void Explorer::motionTick(double now) {
  const std::optional<double> yaw = motion_ == Motion::Home && cfg_.require_home_yaw
                                        ? std::optional<double>(returnPose().yaw)
                                        : std::nullopt;
  const bool at_position = distance(scan_.base.p, target_) <= cfg_.goal_position_tolerance;
  const double yaw_error = yaw ? std::abs(wrap(*yaw - scan_.base.yaw)) : 0;
  // 先在校正后仍有余量的位置停靠，最终复核保持原始安全容差。
  const double settle_yaw = cfg_.goal_yaw_tolerance * (cfg_.use_slam ? .75 : 1.);
  if ((returning() || motion_ == Motion::Home) && at_position && grid_->clearFootprint(scan_.base.p)) {
    if (!yaw || yaw_error <= settle_yaw) {
      reached(now);
      return;
    }
    // 位置达标后原地对准初始航向，控制层继续检查全周障碍及制动距离。
    guidance_ = {true, scan_.base.p, 0, yaw, cfg_.goal_position_tolerance};
    const double remaining = body_.radius * yaw_error;
    if (remaining + 0.005 < best_remaining_) {
      best_remaining_ = remaining;
      last_progress_ = now;
    } else if (now - last_progress_ > cfg_.progress_timeout) {
      if (plan_attempts_ >= cfg_.max_path_retry)
        failed(now, "返航航向调整无进展");
      else {
        guidance_ = {};
        transition(State::Planning);
        retry_at_ = now + cfg_.retry_delay;
  replan_ns_ = profile::now();
      }
    }
    return;
  }
  if (reobserving_ && reobservation_view_ && distance(scan_.base.p, *reobservation_view_) <=
                          std::min(.05, cfg_.goal_position_tolerance / 2) &&
      grid_->clearFootprint(scan_.base.p)) {
    // 到达的是临时视点，不是历史节点：停车接收新扫描，再重试原目标。
    reobserving_ = false;
    view_arrival_stamp_ = scan_.stamp;
    guidance_ = {};
    route_.clear();
    plan_attempts_ = 0;
    retry_at_ = now + std::max(2., cfg_.retry_delay);
    transition(State::Planning);
    return;
  }
  Config tracking = cfg_;
  if (reobserving_)
    tracking.goal_position_tolerance = std::min(.05, cfg_.goal_position_tolerance / 2);
  else
    tracking.goal_position_tolerance -= distance(route_.back(), target_);
  guidance_ = followRoute(*grid_, route_, next_, scan_.base, tracking,
                          reobserving_ ? std::nullopt : yaw);
  guidance_.tolerance = tracking.goal_position_tolerance;
  if (guidance_.active && at_position && grid_->clearFootprint(scan_.base.p) &&
      yaw_error <= settle_yaw) {
    reached(now);
    return;
  }
  const double remaining = guidance_.remaining + (at_position ? body_.radius * yaw_error : 0);
  if (remaining + cfg_.trajectory_spacing / 2 < best_remaining_) {
    best_remaining_ = remaining;
    last_progress_ = now;
  }
  if (!guidance_.active || now - last_progress_ > cfg_.progress_timeout) {
    const auto why = guidance_.active ? "运动无进展" : "路径已受阻";
    retryRoute(now, why);
    return;
  }
  // 仅在沿局部分支前进足够距离、看到新的侧向开口时提前停靠。
  // 远程前沿和回程不会因途经旧节点而反复中断。
  if (motion_ == Motion::Branch && !relocated_ &&
      distance(scan_.base.p, last_branch_check_) >= 2 * cfg_.node_min_distance) {
    last_branch_check_ = scan_.base.p;
    const bool separated = std::none_of(
        graph_.nodes.begin(), graph_.nodes.end(),
        [&](const TopoNode& n) { return distance(n.pose.p, scan_.base.p) < cfg_.node_min_distance; });
    if (separated)
      for (const auto& e : detectEntrances(scan_, *grid_, cfg_)) {
        const double turn = std::abs(wrap(e.angle - bearing(scan_.base.p, target_)));
        const auto& parent = graph_.nodes[current()];
        const bool seen = std::any_of(parent.paths.begin(), parent.paths.end(), [&](int id) {
          return distance(e.center, graph_.paths.at(id).entrance.center) <
                 std::max(cfg_.node_min_distance, e.width / 2);
        });
        if (!seen && turn > pi / 3 && turn < 2 * pi / 3 &&
            visibleGain(*grid_, e.goal, cfg_) >= cfg_.min_gain_area) {
          reached(now);
          break;
        }
      }
  }
}

// 以配置指定的返航位姿复核位置、航向和足迹，随后才写任务终态。
void Explorer::finishHome() {
  const Pose home = returnPose();
  if (distance(scan_.base.p, home.p) > cfg_.goal_position_tolerance ||
      (cfg_.require_home_yaw && std::abs(wrap(scan_.base.yaw - home.yaw)) > cfg_.goal_yaw_tolerance) ||
      !grid_->clearFootprint(scan_.base.p)) {
    if (cfg_.use_slam && final_home_check_ && !stationaryReview() && grid_->clearFootprint(scan_.base.p) &&
        grid_->clearFootprint(home.p) && plan_attempts_ < cfg_.max_path_retry) {
      motion_ = Motion::Home;
      target_ = home.p;
      retryRoute(last_tick_, "停靠后 SLAM 位姿超出返航容差，重新规划并复核");
      return;
    }
    finish(State::Error, "返航停靠复核时位姿或安全足迹失效");
    return;
  }
  stats_.home_error = distance(scan_.base.p, home.p);
  finish(partial_reason_.empty() ? State::Completed : State::Incomplete,
         partial_reason_.empty() ? "所有可达分支和有效前沿已处理，已到达返航位姿" : partial_reason_);
}
// 运动目的决定到达后的动作。只有已确认的父节点回溯才消耗对应栈帧。
void Explorer::reached(double now) {
  if (cfg_.use_slam && !checkArrival()) return;
  if ((returning() || motion_ == Motion::Home) &&
      (distance(scan_.base.p, target_) > cfg_.goal_position_tolerance ||
       !grid_->clearFootprint(scan_.base.p) ||
       (motion_ == Motion::Home && cfg_.require_home_yaw &&
        std::abs(wrap(returnPose().yaw - scan_.base.yaw)) > cfg_.goal_yaw_tolerance))) {
    finish(State::Error, "回溯或返航到达条件未满足，保留 DFS 栈");
    return;
  }
  guidance_ = {};
  route_.clear();
  arrival_stamp_ = scan_.stamp;
  if (motion_ == Motion::Visual) {
    // 已在目标容差内通过到达复核。环视期间以实际停车点为锚，避免到站时
    // 剩余的规划误差占满后续漂移容差。此点也会随位姿图一起重投影。
    if (cfg_.use_slam) target_ = scan_.base.p;
    visual_turning_ = true;
    visual_swept_ = 0;
    visual_start_distance_ = scan_.local ? scan_.local->distance : 0.;
    visual_yaw_ = scan_.local ? scan_.local->pose.yaw : scan_.base.yaw;
    visual_stamp_ = scan_.stamp;
    visual_progress_ = now;
    transition(State::VisualSurvey);
    return;
  }
  if (motion_ == Motion::Branch || motion_ == Motion::Frontier) {
    transition(State::NodeMatching);
    return;
  }
  if (motion_ == Motion::Home) {
    if (!partial_reason_.empty()) {
      finishHome();
    } else {
      // 返航路上仍在投图。停靠后用独立的新扫描复核，防止沿途新暴露的前沿被遗漏。
      final_home_check_ = true;
      frontier_confirmed_ = 0;
      frontier_check_stamp_ = scan_.stamp;
      motion_ = Motion::None;
      transition(State::CheckingFrontier);
    }
    return;
  }
  if (returning()) {
    if (motion_ == Motion::Backtrack) {
      const int edge = graph_.stack.back().entered;
      graph_.paths.at(edge).state = PathState::Explored;
      graph_.paths.at(edge).passable = true;
      graph_.stack.pop_back();
    } else if (motion_ == Motion::LoopReturn && active_path_ >= 0) {
      auto& path = graph_.paths.at(active_path_);
      if (path.to >= 0)
        path.state = PathState::Explored;
    }
    if (motion_ == Motion::Backtrack || (motion_ == Motion::LoopReturn && active_path_ >= 0))
      last_map_progress_ = now;
    active_path_ = -1;
    ++stats_.backtracks;
    revisit_pending_ = true;
    if (motion_ == Motion::FailedReturn && frontier_after_return_) {
      const Point view = *frontier_after_return_;
      frontier_after_return_.reset();
      if (grid_->unknownNear(frontier_visits_.at(active_visit_).boundary, cfg_.frontier_view_range) > 0) {
        revisit_pending_ = false;
        visitFrontier(view, now);
        return;
      }
    }
  }
  motion_ = Motion::None;
  transition(State::Scanning);
}

// 分支失败记在该边上。返航或回溯失败时保留逻辑位置，便于从现场快照重试。
void Explorer::failed(double now, const std::string& why) {
  recordTravel(true);
  recordFailure(now, why);
  if (motion_ == Motion::Visual) {
    ++stats_.visual_skipped;
    nextVisualStation(now);
    return;
  }
  if ((motion_ == Motion::Branch || motion_ == Motion::Frontier) &&
      (max_known_on_goal_ - known_at_departure_) * std::pow(grid_->resolution(), 2) <
          cfg_.min_gain_area)
    stats_.repeated_failure_distance += repeated_goal_distance_;
  ++stats_.failed_goals;
  if (active_path_ >= 0)
    graph_.paths.at(active_path_).passable = false;
  guidance_ = {};
  route_.clear();
  if (motion_ == Motion::Branch || motion_ == Motion::Frontier) {
    if (motion_ == Motion::Frontier && active_visit_ >= 0) {
      auto& visit = frontier_visits_.at(active_visit_);
      ++visit.failures;
      visit.reason = why;
    }
    if (active_path_ >= 0) {
      auto& path = graph_.paths.at(active_path_);
      path.state = path.attempts >= cfg_.max_path_retry ? PathState::Unreachable : PathState::Blocked;
      path.failure = why;
      path.retry_after = now + cfg_.retry_delay;
    }
    retry_at_ = now + cfg_.retry_delay;
  replan_ns_ = profile::now();
    backtrack(now, Motion::FailedReturn);
  } else if (motion_ == Motion::Initial && grid_->clearFootprint(scan_.base.p)) {
    // 初始候选单目标失败时，当前位置若可安全转向，就地重新扫描后建立 N0。
    motion_ = Motion::None;
    arrival_stamp_ = scan_.stamp;
    transition(State::Scanning);
  } else {
    finish(State::Error, why + "，未确认到达，保留 DFS 栈");
  }
}

// 用当前扫描查入口并登记到拓扑图。多次看到同一开口应复用已有边。
void Explorer::discover(double now) {
  const int node = inspecting_ >= 0 ? inspecting_ : current();
  for (const auto& e : detectEntrances(scan_, *grid_, cfg_)) {
    if (visibleGain(*grid_, e.goal, cfg_) < cfg_.min_gain_area)
      continue;
    graph_.addPath(node, e, cfg_, grid_.get());
  }
  if (refresh_feature_)
    graph_.nodes[node].feature = signature(scan_, *grid_, cfg_);
  refresh_feature_ = true;
  graph_.nodes[node].visited = true;
  inspecting_ = -1;
  if (loop_return_) {
    loop_return_ = false;
    if (graph_.onStack(node) || !graph_.hasPending(node)) {
      backtrack(now, Motion::LoopReturn);
      return;
    }
    // 已完成旧节点只在复访现场确实发现新分支时重开其 DFS 帧。
    graph_.arriveVia(active_path_, node, cfg_);
  }
  motion_ = Motion::None;
  transition(State::SelectingPath);
}

// 在当前节点的候选边中比较包角顺序，受阻边还要等到允许重试的时刻。
void Explorer::selectPath(double now) {
  profile::Scope choose("goal_selection");
  auto& node = graph_.nodes[current()];
  int selected = -1;
  double clockwise = -infinity;
  for (int id : node.paths) {
    auto& p = graph_.paths.at(id);
    if (p.state != PathState::Unexplored && (p.state != PathState::Blocked || now < p.retry_after))
      continue;
    // 其他分支的扫描可能已经完整看到这个目标。只对已验证自由且无剩余
    // 观测收益的目标结束感知工作，保留与实际走过的边不同的状态。
    if (grid_->safe(grid_->cell(p.entrance.goal)) &&
        visibleGain(*grid_, p.entrance.goal, cfg_) < cfg_.min_gain_area) {
      p.state = PathState::Observed;
      p.failure.clear();
      continue;
    }
    const double angle = wrap(p.entrance.angle);
    if (angle > clockwise) {
      clockwise = angle;
      selected = id;
    }
  }
  if (selected >= 0) {
    auto& p = graph_.paths.at(selected);
    ++p.attempts;
    p.state = PathState::Exploring;
    active_path_ = selected;
    relocated_ = false;
    align_node_ = -1;
    graph_.beginAttempt(selected, scan_.base.p);
    dispatch(p.entrance.goal, Motion::Branch, now);
    return;
  }
  if (graph_.hasPending(current()))
    return;
  node.complete = std::none_of(node.paths.begin(), node.paths.end(), [&](int id) {
    const auto& path = graph_.paths.at(id);
    if (path.state == PathState::Unreachable) return true;
    // 到达并回过这条边不代表子树已完成。只向创建树的父节点传播未决分支；
    // 环边和全局转场不构成相互等待的父子关系。
    return path.entrance_id >= 0 && path.from == node.id && path.to >= 0 &&
           graph_.nodes.at(path.to).parent == node.id && !graph_.nodes.at(path.to).complete;
  });
  if (graph_.stack.size() > 1)
    backtrack(now, Motion::Backtrack);
  else
    transition(State::CheckingFrontier);
}

int Explorer::matchObservation(const Signature& feature) {
  MatchReport report;
  const int id = graph_.match(scan_.base, feature, cfg_, &report, grid_.get());
  ++stats_.match_attempts;
  stats_.match_pose_candidates += report.pose_candidates;
  stats_.match_feature_rejections += report.feature_rejections;
  if (id >= 0)
    ++graph_.matches;
  return id;
}
// 用位置、扫描特征和可通行性识别重访，区分新节点、回到祖先和前沿补查转场。
void Explorer::matchNode(double now) {
  if (scan_.stamp <= arrival_stamp_)
    return;  // 等到停靠后的扫描，再比较特征。
  if (cfg_.use_slam) recordTravel(true);
  const Signature f = signature(scan_, *grid_, cfg_);
  const int parent = current();
  const bool frontier_transfer = motion_ == Motion::Frontier && active_path_ < 0;
  if (frontier_transfer && (graph_.stack.size() != 1 || graph_.hasPending(parent))) {
    finish(State::Error, "全局转场时仍有待回溯的 DFS 帧");
    return;
  }
  int id = matchObservation(f);
  if (id < 0) {
    int near = -1;
    double best = cfg_.node_min_distance;
    for (const auto& n : graph_.nodes) {
      double d = distance(n.pose.p, scan_.base.p);
      if (d < best && grid_->clearSegment(scan_.base.p, n.pose.p)) {
        near = n.id;
        best = d;
      }
    }
    // 相隔墙体的近邻不能合并。新侧向分支同时具有安全通道和信息收益，
    // 即使处于最小间距内，也可作为独立观察节点。
    if (near >= 0 && best > cfg_.node_match_distance) {
      const auto openings = detectEntrances(scan_, *grid_, cfg_);
      const auto& ids = graph_.nodes[near].paths;
      const bool novel = std::any_of(openings.begin(), openings.end(), [&](const Entrance& e) {
        return visibleGain(*grid_, e.goal, cfg_) >= cfg_.min_gain_area &&
               std::none_of(ids.begin(), ids.end(), [&](int id) {
                 return std::abs(wrap(graph_.paths.at(id).entrance.angle - e.angle)) <
                        cfg_.branch_angle;
               });
      });
      if (novel)
        near = -1;
    }
    if (near >= 0) {
      if (!relocated_ && near != parent) {
        // 匹配门限与最小间距之间的空带不能凭距离合并，先到历史位姿重新观测。
        relocated_ = true;
        align_node_ = near;
        dispatch(graph_.nodes[near].pose.p, motion_, now);
        return;
      }
      if (motion_ == Motion::Frontier && active_path_ < 0) {
        backtrack(now, Motion::LoopReturn);
        return;
      }
      failed(now, "近邻位置的扫描特征不匹配");
      return;
    }
    if (relocated_ && align_node_ >= 0) {
      failed(now, "重访时定位与历史节点不一致");
      return;
    }
    id = graph_.createNode(scan_.base, parent, scan_.stamp, f);
    last_map_progress_ = now;
  } else {
    if (id == parent) {
      if (motion_ == Motion::Frontier && active_path_ < 0) {
        backtrack(now, Motion::LoopReturn);
        return;
      }
      failed(now, "目标与分支起点重合");
      return;
    }
  }
  if (frontier_transfer) {
    // 全局补查可沿已知走廊绕行。直到确认新端点才生成连接，临时近距离观察不产生自环。
    const Point a = graph_.nodes[parent].pose.p, b = scan_.base.p;
    Entrance e{b, b, bearing(a, b), body_.width + 2 * cfg_.safety_margin};
    // 记录已物理完成的转场。源节点的局部分支完成标志只随实际分支改变。
    active_path_ = graph_.newPath(parent, e, /*opens_branch=*/false);
    auto& p = graph_.paths.at(active_path_);
    p.attempts = 1;
    p.state = PathState::Exploring;
    for (std::size_t i = frontier_trace_begin_; i < trajectory_.size(); ++i)
      graph_.record(active_path_, trajectory_[i], cfg_.trajectory_spacing);
  }
  if (!cfg_.use_slam) {
    graph_.record(active_path_, scan_.base.p, 0);
  } else if (frontier_transfer) {
    graph_.paths.at(active_path_).length = stats_.frontier_distance - frontier_distance_begin_;
  }
  inspecting_ = id;
  if (frontier_transfer) {
    // 发起全局补查时上一棵 DFS 树已经回到其根。到达视点后终结已遍历的单帧，
    // 将此处作为下一棵局部 DFS 的根。原图、N0 和任务 HomePose 始终保留。
    graph_.connect(active_path_, id);
    graph_.paths.at(active_path_).state = PathState::Explored;
    graph_.stack.front() = {id, -1};
    active_path_ = -1;
    loop_return_ = false;
  } else if (graph_.nodes[id].complete && !graph_.onStack(id)) {
    graph_.connect(active_path_, id, &cfg_);
    loop_return_ = true;
  } else {
    loop_return_ = !graph_.arriveVia(active_path_, id, cfg_);
  }
  motion_ = Motion::None;
  transition(State::DetectingPaths);
}

void Explorer::visitFrontier(Point view, double now) {
  ++stats_.frontier_visits;
  frontier_distance_begin_ = stats_.frontier_distance;
  frontier_trace_begin_ = trajectory_.empty() ? 0 : trajectory_.size() - 1;
  dispatch(view, Motion::Frontier, now);
}

// 局部 DFS 耗尽后，再检查可达已知区旁的未知边界。多帧确认必须来自新的扫描。
void Explorer::checkFrontiers(double now) {
  if (scan_.stamp <= frontier_check_stamp_)
    return;
  if (cfg_.use_slam && checked_revision_ == grid_->revision()) return;
  if (stationaryReview()) {
    if (grid_->stamp() <= review_map_stamp_ || scan_.stamp < grid_->stamp()) return;
    review_map_stamp_ = grid_->stamp();
    const auto home = returnPose();
    const auto& expected = cfg_.return_to_initial_node ? graph_.nodes.front().feature : *home_signature_;
    if (!scan_.local || scan_.near_return || !scan_.reliable ||
        !(distance(scan_.base.p, home.p) <= cfg_.goal_position_tolerance) ||
        (cfg_.require_home_yaw && !(std::abs(wrap(scan_.base.yaw - home.yaw)) <= cfg_.goal_yaw_tolerance)) ||
        !(signatureDifference(expected, signature(scan_, *grid_, cfg_)) <= cfg_.feature_tolerance) ||
        !grid_->clearFootprint(scan_.base.p) || !grid_->clearFootprint(home.p) ||
        grid_->clipped() || !grid_->external() || now - grid_->stamp() > cfg_.slam_map_timeout ||
        std::any_of(graph_.nodes.begin(), graph_.nodes.end(), [&](const auto& node) {
          return !grid_->contains(grid_->cell(node.pose.p));
        })) {
      finish(State::Error, "原地复核期间停靠位置、激光特征或地图失效，保持停车");
      return;
    }
  }
  checked_revision_ = grid_->revision();
  frontier_check_stamp_ = scan_.stamp;
  auto costs = travelCosts(*grid_, scan_.base.p);
  std::vector<Point> tried;
  for (auto& visit : frontier_visits_) {
    const int unknown = grid_->unknownNear(visit.boundary, cfg_.frontier_view_range);
    const double changed_area = (visit.unknown_cells - unknown) * std::pow(grid_->resolution(), 2);
    if (visit.unknown_cells >= 0 && now - visit.last_time >= cfg_.frontier_cooldown &&
        changed_area >= cfg_.frontier_change_area) {
      visit.attempts = visit.failures = 0;
      visit.unknown_cells = unknown;
    }
    if (visit.attempts)
      tried.push_back(visit.view);
  }
  fronts_ = frontiers(*grid_, scan_.base.p, cfg_, costs, tried);
  if (stationaryReview()) {
    // 这里绝不派发补查或返航运动。每个独立地图版本均须通过完整的前沿检查。
    if (std::none_of(costs.begin(), costs.end(), [](double cost) { return std::isfinite(cost); })) {
      finish(State::Error, "原地复核未找到连通的安全区域，保持停车");
    } else if (std::any_of(fronts_.begin(), fronts_.end(), [](const Frontier& f) {
          return f.reachable || !f.occluded_pocket;
        })) {
      finish(State::Incomplete, "原地复核仍有未决前沿，保持停车");
    } else if (++frontier_confirmed_ >= cfg_.frontier_confirmations) {
      finishHome();
    }
    return;
  }
  for (auto& f : fronts_) {
    int failures = 0;
    for (const auto& v : frontier_visits_)
      if (distance(v.boundary, f.boundary) < cfg_.frontier_view_range)
        failures += v.failures;
    f.score = cfg_.gain_weight * std::log1p(f.gain) - cfg_.distance_weight * f.cost -
              cfg_.frontier_turn_weight *
                  std::abs(wrap(bearing(scan_.base.p, f.view) - scan_.base.yaw)) / pi -
              cfg_.frontier_failure_weight * failures +
              (grid_->comfortable(grid_->cell(f.view)) ? grid_->resolution() : 0.);
  }
  std::stable_sort(fronts_.begin(), fronts_.end(),
                   [](const Frontier& a, const Frontier& b) { return a.score > b.score; });
  std::size_t unresolved = 0;
  for (auto& f : fronts_) {
    if (!f.reachable) {
      if (!f.occluded_pocket)
        ++unresolved;
      continue;
    }
    auto same_boundary = [&](const Visit& v) {
      return distance(v.boundary, f.boundary) < cfg_.node_min_distance &&
             (!v.normal || !f.normal ||
              std::abs(wrap(*v.normal - *f.normal)) <= cfg_.frontier_cluster_angle);
    };
    auto visit = std::find_if(frontier_visits_.begin(), frontier_visits_.end(), [&](const Visit& v) {
      return same_boundary(v) && distance(v.view, f.view) < cfg_.node_match_distance;
    });
    int local_attempts = 0;
    for (const auto& previous : frontier_visits_)
      if (same_boundary(previous))
        local_attempts += previous.attempts;
    if (local_attempts >= cfg_.max_path_retry ||
        distance(scan_.base.p, f.view) <= cfg_.goal_position_tolerance ||
        (visit != frontier_visits_.end() && visit->attempts >= cfg_.max_path_retry)) {
      f.reason = "同一前沿观察后仍有未知，已用尽有效观察机会";
      ++unresolved;
      continue;
    }
    const bool return_to_root = final_home_check_ &&
        distance(scan_.base.p, graph_.nodes[current()].pose.p) > cfg_.goal_position_tolerance;
    final_home_check_ = false;
    if (visit == frontier_visits_.end()) {
      frontier_visits_.push_back({f.boundary, f.view});
      visit = std::prev(frontier_visits_.end());
    }
    visit->normal = f.normal;
    ++visit->attempts;
    visit->last_time = now;
    visit->unknown_cells = grid_->unknownNear(visit->boundary, cfg_.frontier_view_range);
    active_visit_ = static_cast<int>(visit - frontier_visits_.begin());
    frontier_confirmed_ = 0;
    active_path_ = -1;
    relocated_ = false;
    align_node_ = -1;
    if (return_to_root) {
      // 先保留在返航点确认的前沿，再回到负责该分支的 DFS 节点。
      // 真正出发去前沿前，规划器会依据届时的地图重新验证整条路。
      frontier_after_return_ = f.view;
      backtrack(now, Motion::FailedReturn);
    } else {
      visitFrontier(f.view, now);
    }
    return;
  }
  const bool pending = std::any_of(graph_.paths.begin(), graph_.paths.end(), [](const auto& item) {
    return item.second.state != PathState::Explored && item.second.state != PathState::Observed;
  });
  // 同一帧重复 tick 不增加确认数；待处理分支、不可达或仍有收益的黑名单前沿
  // 均会进入不完整报告。全局转场后当前 DFS 根可以是任一已实际到达的视点。
  if (++frontier_confirmed_ < cfg_.frontier_confirmations)
    return;
  if (!final_home_check_ && cfg_.visual_survey && !visual_started_) {
    // 视觉补查可能暴露新的开口。回家后用新扫描再检查未决前沿，
    // 避免把补查之前的分类直接写进最终报告。
    active_path_ = -1;
    surveyOrHome(now);
    return;
  }
  if (pending || graph_.stack.size() != 1)
    partial_reason_ += " 存在未确认完成的拓扑分支。";
  if (unresolved)
    partial_reason_ += " 尚有 " + std::to_string(unresolved) + " 处不可接近或无进展前沿。";
  if (grid_->clipped())
    partial_reason_ += " 观测超出配置地图边界。";
  active_path_ = -1;
  if (final_home_check_)
    finishHome();
  else
    dispatch(returnPose().p, Motion::Home, now);
}

// 每次调用只推进当前阶段。先处理时间与任务进展异常，再进入各状态对应的处理函数。
void Explorer::tick(double now) {
  if (!grid_ || terminal(state_) || state_ == State::Idle || state_ == State::Initializing)
    return;
  if (awaitingCorrection() || (cfg_.use_slam && scan_.stamp <= verify_after_)) return;
  if (now < last_tick_) {
    clockReset();
    return;
  }
  last_tick_ = now;
  if (state_ == State::Paused || state_ == State::EmergencyStop)
    return;
  if (!std::isfinite(now) || now - scan_.stamp > cfg_.scan_timeout) {
    emergency("决策线程缺少新鲜的定位扫描");
    return;
  }
  stats_.elapsed = now - stats_.start_time;
  if (grid_->known() > max_known_ + cfg_.min_gain_area / (grid_->resolution() * grid_->resolution())) {
    max_known_ = grid_->known();
    last_map_progress_ = now;
  }
  if (now - last_map_progress_ > cfg_.mission_stall_timeout && !returning() && !final_home_check_ &&
      motion_ != Motion::Home && motion_ != Motion::Visual) {
    partial_reason_ = "地图和拓扑长期无进展，仍有未解决的任务。";
    if (graph_.nodes.empty())
      finish(State::Incomplete, partial_reason_);
    else
      dispatch(returnPose().p, Motion::Home, now);
    return;
  }
  switch (state_) {
    case State::FindingNode:
      if (motion_ == Motion::Initial) {
        motionTick(now);
        break;
      }
      if (auto p = findObservation(*grid_, scan_, cfg_, travelCosts(*grid_, scan_.base.p))) {
        if (distance(*p, scan_.base.p) > cfg_.goal_position_tolerance)
          dispatch(*p, Motion::Initial, now);
        else {
          arrival_stamp_ = scan_.stamp;
          transition(State::Scanning);
        }
      } else if (grid_->clearFootprint(scan_.base.p)) {
        arrival_stamp_ = scan_.stamp;
        transition(State::Scanning);
      } else {
        finish(State::Error, "在限定搜索范围内没有安全初始观察点");
      }
      break;
    case State::Scanning:
      if (scan_.stamp <= arrival_stamp_)
        break;
      if (graph_.stack.empty()) {
        int root = graph_.createNode(scan_.base, -1, scan_.stamp, signature(scan_, *grid_, cfg_));
        graph_.stack.push_back({root, -1});
      } else if (revisit_pending_) {
        // 回溯路径已由里程计确认到达。额外比较扫描特征并单独统计验证结果，
        // 特征不一致时保留历史签名，避免用可能漂移的观测覆盖已有节点。
        const int match = matchObservation(signature(scan_, *grid_, cfg_));
        refresh_feature_ = match == current();
        if (refresh_feature_)
          ++stats_.confirmed_revisits;
        revisit_pending_ = false;
      }
      transition(State::DetectingPaths);
      break;
    case State::DetectingPaths:
      discover(now);
      break;
    case State::SelectingPath:
      selectPath(now);
      break;
    case State::Planning:
      planTick(now);
      break;
    case State::Exploring:
    case State::ExploringFrontier:
    case State::Backtracking:
    case State::ReturningHome:
      motionTick(now);
      break;
    case State::NodeMatching:
      matchNode(now);
      break;
    case State::CheckingFrontier:
      checkFrontiers(now);
      break;
    case State::VisualSurvey:
      visualTick(now);
      break;
    default:
      break;
  }
}
}  // namespace ae
