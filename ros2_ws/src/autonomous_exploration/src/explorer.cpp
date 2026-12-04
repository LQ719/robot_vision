#include "autonomous_exploration/explorer.hpp"
namespace ae {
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
  }
  return "UNKNOWN";
}

void Explorer::ingest(const Scan& scan) {
  if (!scan.reliable || clock_invalid_ || terminal(state_) || scan.stamp <= 0 ||
      (grid_ && scan.stamp <= scan_.stamp))
    return;
  scan_ = scan;
  if (!grid_)
    grid_ = std::make_unique<Grid>(cfg_, body_, scan.base.p);
  grid_->integrate(scan);
  if (state_ == State::Initializing)
    state_ = State::Idle;
  if (state_ == State::Idle || state_ == State::Paused || state_ == State::EmergencyStop)
    return;
  if (trajectory_.empty() || distance(trajectory_.back(), scan.base.p) >= cfg_.trajectory_spacing) {
    if (!trajectory_.empty()) {
      const double d = distance(trajectory_.back(), scan.base.p);
      stats_.distance += d;
      if (returning())
        stats_.backtrack_distance += d;
    }
    trajectory_.push_back(scan.base.p);
  }
  if (active_path_ >= 0 && (motion_ == Motion::Branch || motion_ == Motion::Frontier))
    graph_.record(active_path_, scan.base.p, cfg_.trajectory_spacing);
}

bool Explorer::start(double now, std::string& reason) {
  if (state_ != State::Idle || !grid_ || clock_invalid_) {
    reason = "等待同一时段的有效地图与定位";
    return false;
  }
  if (!grid_->clearFootprint(scan_.base.p)) {
    reason = "起点缺少覆盖完整碰撞外形的安全自由格";
    return false;
  }
  wall_start_ = std::chrono::steady_clock::now();
  cpu_start_ = std::clock();
  state_ = State::FindingNode;
  last_tick_ = last_map_progress_ = stats_.start_time = now;
  max_known_ = grid_->known();
  trajectory_.push_back(scan_.base.p);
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
  state_ = State::Paused;
  paused_at_ = last_tick_;
  guidance_ = {};
  why.clear();
  return true;
}

bool Explorer::resume(std::string& why) {
  if (clock_invalid_) {
    why = "仿真时钟已回退，需要停止旧任务并重新启动";
    return false;
  }
  if (state_ != State::Paused && state_ != State::EmergencyStop) {
    why = "没有待恢复的任务";
    return false;
  }
  last_map_progress_ += std::max(0., scan_.stamp - paused_at_);
  state_ = saved_state_;
  last_progress_ = last_tick_ = scan_.stamp;
  reason_.clear();
  why.clear();
  // 暂停期间地图或障碍物可能已变化。保留目标、边和栈，重新验证整条路径。
  if (motion_ != Motion::None && state_ != State::NodeMatching && state_ != State::DetectingPaths)
    dispatch(target_, motion_, last_tick_);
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
    last_failure_ = FailureContext{scan_.stamp, scan_.base,   target_,        motionName(motion_),
                                   why,         active_path_, plan_attempts_, graph_.stack.size()};
  }
  final_cpu_percent_ = cpuPercent();
  state_ = state;
  reason_ = why;
  guidance_ = {};
  motion_ = Motion::None;
  route_.clear();
}
void Explorer::stop() { finish(State::Incomplete, "用户停止任务"); }

void Explorer::emergency(const std::string& why, bool obstacle) {
  if (state_ == State::Idle || state_ == State::Initializing || terminal(state_) ||
      state_ == State::Paused || state_ == State::EmergencyStop)
    return;
  saved_state_ = state_;
  paused_at_ = last_tick_;
  state_ = State::EmergencyStop;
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
    state_ = State::EmergencyStop;
    reason_ = "仿真时钟回退，需要新任务";
    guidance_ = {};
  }
}

void Explorer::requestSafetyReplan(double now) {
  if (motion_ == Motion::None || state_ == State::Planning || state_ == State::Paused ||
      state_ == State::EmergencyStop || terminal(state_))
    return;
  guidance_ = {};
  route_.clear();
  if (plan_attempts_ >= cfg_.max_path_retry) {
    failed(now, "制动扫掠区域不满足完整安全足迹");
    return;
  }
  state_ = State::Planning;
  retry_at_ = now + cfg_.retry_delay;
}

void Explorer::dispatch(Point goal, Motion purpose, double now) {
  target_ = goal;
  motion_ = purpose;
  plan_attempts_ = 0;
  retry_at_ = now;
  guidance_ = {};
  route_.clear();
  last_branch_check_ = scan_.base.p;
  state_ = State::Planning;
}

void Explorer::planTick(double now) {
  if (now < retry_at_)
    return;
  ++stats_.plans;
  ++plan_attempts_;
  PlanReport report;
  if ((returning() || motion_ == Motion::Home) &&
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
  if (!report.direct_failure.empty() || route_.empty()) {
    if (planning_events_.size() >= 128)
      planning_events_.erase(planning_events_.begin());
    planning_events_.push_back({now, scan_.base, target_, route_.empty() ? target_ : route_.back(),
                                motionName(motion_), report, plan_attempts_, !route_.empty()});
  }
  if (route_.empty()) {
    if (plan_attempts_ >= cfg_.max_path_retry) {
      failed(now, "已知安全空间内规划失败：" + report.final_failure);
      return;
    }
    retry_at_ = now + cfg_.retry_delay;
    return;
  }
  next_ = route_.size() > 1 ? 1 : 0;
  best_remaining_ = infinity;
  last_progress_ = now;
  switch (motion_) {
    case Motion::Initial:
      state_ = State::FindingNode;
      break;
    case Motion::Branch:
      state_ = State::Exploring;
      break;
    case Motion::Frontier:
      state_ = State::ExploringFrontier;
      break;
    case Motion::Home:
      state_ = State::ReturningHome;
      break;
    case Motion::Backtrack:
    case Motion::LoopReturn:
    case Motion::FailedReturn:
      state_ = State::Backtracking;
      break;
    default:
      finish(State::Error, "规划任务缺少目标类型");
      break;
  }
}

void Explorer::backtrack(double now, Motion purpose) {
  const auto& stack = graph_.stack;
  // 栈顶代表逻辑上的分支所有者。环路和失败的探查都必须先回到该所有者。
  int parent = current();
  if (purpose == Motion::Backtrack) {
    if (stack.size() < 2) {
      finish(State::Error, "回溯缺少父帧");
      return;
    }
    parent = stack[stack.size() - 2].node;
  }
  dispatch(graph_.nodes[parent].pose.p, purpose, now);
}

void Explorer::motionTick(double now) {
  const std::optional<double> yaw =
      motion_ == Motion::Home ? std::optional<double>(graph_.nodes.front().pose.yaw) : std::nullopt;
  const bool at_position = distance(scan_.base.p, target_) <= cfg_.goal_position_tolerance;
  const double yaw_error = yaw ? std::abs(wrap(*yaw - scan_.base.yaw)) : 0;
  if ((returning() || motion_ == Motion::Home) && at_position && grid_->clearFootprint(scan_.base.p)) {
    if (!yaw || yaw_error <= cfg_.goal_yaw_tolerance) {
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
        state_ = State::Planning;
        retry_at_ = now + cfg_.retry_delay;
      }
    }
    return;
  }
  Config tracking = cfg_;
  tracking.goal_position_tolerance -= distance(route_.back(), target_);
  guidance_ = followRoute(*grid_, route_, next_, scan_.base, tracking, yaw);
  guidance_.tolerance = tracking.goal_position_tolerance;
  if (guidance_.active && at_position && yaw_error <= cfg_.goal_yaw_tolerance) {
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
    guidance_ = {};
    route_.clear();
    if (plan_attempts_ >= cfg_.max_path_retry) {
      failed(now, why);
      return;
    }
    state_ = State::Planning;
    retry_at_ = now + cfg_.retry_delay;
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

void Explorer::reached(double now) {
  if ((returning() || motion_ == Motion::Home) &&
      (distance(scan_.base.p, target_) > cfg_.goal_position_tolerance ||
       !grid_->clearFootprint(scan_.base.p) ||
       (motion_ == Motion::Home &&
        std::abs(wrap(graph_.nodes.front().pose.yaw - scan_.base.yaw)) > cfg_.goal_yaw_tolerance))) {
    finish(State::Error, "回溯或返航到达条件未满足，保留 DFS 栈");
    return;
  }
  guidance_ = {};
  route_.clear();
  arrival_stamp_ = scan_.stamp;
  if (motion_ == Motion::Branch || motion_ == Motion::Frontier) {
    state_ = State::NodeMatching;
    return;
  }
  if (motion_ == Motion::Home) {
    stats_.home_error = distance(scan_.base.p, graph_.nodes.front().pose.p);
    finish(partial_reason_.empty() ? State::Completed : State::Incomplete,
           partial_reason_.empty() ? "所有可达分支和有效前沿已处理，已返回 N0" : partial_reason_);
    return;
  }
  if (returning()) {
    if (motion_ == Motion::Backtrack) {
      const int edge = graph_.stack.back().entered;
      graph_.paths.at(edge).state = PathState::Explored;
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
  }
  motion_ = Motion::None;
  state_ = State::Scanning;
}

void Explorer::failed(double now, const std::string& why) {
  last_failure_ = FailureContext{scan_.stamp, scan_.base,   target_,        motionName(motion_),
                                 why,         active_path_, plan_attempts_, graph_.stack.size()};
  ++stats_.failed_goals;
  guidance_ = {};
  route_.clear();
  if (motion_ == Motion::Branch || motion_ == Motion::Frontier) {
    if (active_path_ >= 0) {
      auto& path = graph_.paths.at(active_path_);
      path.state = path.attempts >= cfg_.max_path_retry ? PathState::Unreachable : PathState::Blocked;
      path.failure = why;
      path.retry_after = now + cfg_.retry_delay;
    }
    retry_at_ = now + cfg_.retry_delay;
    backtrack(now, Motion::FailedReturn);
  } else
    finish(State::Error, why + "，未确认到达，保留 DFS 栈");
}

void Explorer::discover(double now) {
  const int node = inspecting_ >= 0 ? inspecting_ : current();
  for (const auto& e : detectEntrances(scan_, *grid_, cfg_)) {
    if (visibleGain(*grid_, e.goal, cfg_) < cfg_.min_gain_area)
      continue;
    graph_.addPath(node, e, cfg_);
  }
  if (refresh_feature_)
    graph_.nodes[node].feature = signature(scan_, *grid_, cfg_);
  refresh_feature_ = true;
  graph_.nodes[node].visited = true;
  inspecting_ = -1;
  if (loop_return_) {
    loop_return_ = false;
    backtrack(now, Motion::LoopReturn);
    return;
  }
  motion_ = Motion::None;
  state_ = State::SelectingPath;
}

void Explorer::selectPath(double now) {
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
    return graph_.paths.at(id).state == PathState::Unreachable;
  });
  if (graph_.stack.size() > 1)
    backtrack(now, Motion::Backtrack);
  else
    state_ = State::CheckingFrontier;
}

int Explorer::matchObservation(const Signature& feature) {
  MatchReport report;
  const int id = graph_.match(scan_.base, feature, cfg_, &report);
  ++stats_.match_attempts;
  stats_.match_pose_candidates += report.pose_candidates;
  stats_.match_feature_rejections += report.feature_rejections;
  if (id >= 0)
    ++graph_.matches;
  return id;
}
void Explorer::matchNode(double now) {
  if (scan_.stamp <= arrival_stamp_)
    return;  // 等到停靠后的扫描，再比较特征。
  const Signature f = signature(scan_, *grid_, cfg_);
  const int parent = current();
  int id = matchObservation(f);
  if (id < 0) {
    int near = -1;
    double best = cfg_.node_min_distance;
    for (const auto& n : graph_.nodes) {
      double d = distance(n.pose.p, scan_.base.p);
      if (d < best) {
        near = n.id;
        best = d;
      }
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
  if (active_path_ < 0) {
    // 全局补查可沿已知走廊绕行。直到确认新端点才生成连接，临时近距离观察不产生自环。
    const Point a = graph_.nodes[parent].pose.p, b = scan_.base.p;
    Entrance e{b, b, bearing(a, b), body_.width + 2 * cfg_.safety_margin};
    active_path_ = graph_.newPath(parent, e);
    auto& p = graph_.paths.at(active_path_);
    p.attempts = 1;
    p.state = PathState::Exploring;
    for (std::size_t i = frontier_trace_begin_; i < trajectory_.size(); ++i)
      graph_.record(active_path_, trajectory_[i], cfg_.trajectory_spacing);
  }
  graph_.record(active_path_, scan_.base.p, 0);
  inspecting_ = id;
  loop_return_ = !graph_.arriveVia(active_path_, id, cfg_);
  motion_ = Motion::None;
  state_ = State::DetectingPaths;
}

void Explorer::checkFrontiers(double now) {
  auto costs = travelCosts(*grid_, scan_.base.p);
  std::vector<Point> tried;
  for (const auto& visit : frontier_visits_)
    tried.push_back(visit.view);
  fronts_ = frontiers(*grid_, scan_.base.p, cfg_, costs, tried);
  std::size_t unresolved = 0;
  for (auto& f : fronts_) {
    if (!f.reachable) {
      ++unresolved;
      continue;
    }
    auto visit = std::find_if(frontier_visits_.begin(), frontier_visits_.end(), [&](const Visit& v) {
      return distance(v.view, f.view) < cfg_.node_match_distance &&
             distance(v.boundary, f.boundary) < cfg_.node_min_distance;
    });
    int local_attempts = 0;
    for (const auto& previous : frontier_visits_)
      if (distance(previous.boundary, f.boundary) < cfg_.frontier_view_range)
        local_attempts += previous.attempts;
    if (local_attempts >= cfg_.max_path_retry ||
        distance(scan_.base.p, f.view) <= cfg_.goal_position_tolerance ||
        (visit != frontier_visits_.end() && visit->attempts >= cfg_.max_path_retry)) {
      f.reason = "同一前沿观察后仍有未知，已用尽有效观察机会";
      ++unresolved;
      continue;
    }
    if (visit == frontier_visits_.end())
      frontier_visits_.push_back({f.boundary, f.view, 1});
    else
      ++visit->attempts;
    active_path_ = -1;
    relocated_ = false;
    align_node_ = -1;
    ++stats_.frontier_visits;
    frontier_trace_begin_ = trajectory_.empty() ? 0 : trajectory_.size() - 1;
    dispatch(f.view, Motion::Frontier, now);
    return;
  }
  const bool pending = std::any_of(graph_.paths.begin(), graph_.paths.end(), [](const auto& item) {
    return item.second.state != PathState::Explored && item.second.state != PathState::Observed;
  });
  if (pending || graph_.stack.size() != 1)
    partial_reason_ += " 存在未确认完成的拓扑分支。";
  if (unresolved)
    partial_reason_ += " 尚有 " + std::to_string(unresolved) + " 处不可接近或无进展前沿。";
  if (grid_->clipped())
    partial_reason_ += " 观测超出配置地图边界。";
  dispatch(graph_.nodes.front().pose.p, Motion::Home, now);
}

void Explorer::tick(double now) {
  if (!grid_ || terminal(state_) || state_ == State::Idle || state_ == State::Initializing)
    return;
  if (now < last_tick_) {
    clockReset();
    return;
  }
  last_tick_ = now;
  if (state_ == State::Paused || state_ == State::EmergencyStop)
    return;
  stats_.elapsed = now - stats_.start_time;
  if (grid_->known() > max_known_ + cfg_.min_gain_area / (grid_->resolution() * grid_->resolution())) {
    max_known_ = grid_->known();
    last_map_progress_ = now;
  }
  if (now - last_map_progress_ > cfg_.mission_stall_timeout && !returning() &&
      motion_ != Motion::Home) {
    partial_reason_ = "地图和拓扑长期无进展，仍有未解决的任务。";
    if (graph_.nodes.empty())
      finish(State::Incomplete, partial_reason_);
    else
      dispatch(graph_.nodes.front().pose.p, Motion::Home, now);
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
          state_ = State::Scanning;
        }
      } else
        finish(State::Error, "在限定搜索范围内没有安全初始观察点");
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
      state_ = State::DetectingPaths;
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
    default:
      break;
  }
}
}  // namespace ae
