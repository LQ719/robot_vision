#include "autonomous_exploration/explorer.hpp"

namespace ae {
namespace {
// Humble 的节点标记只含优化后的 x/y，不使用其单位四元数作为航向。
// 从同一段里程附近两个稳定 ID 的基线估计局部转角，退化时只修正平移。
Pose updatePose(Pose pose, const Anchors& before, const Anchors& after,
                const std::map<double,int>& epochs, double stamp = 0) {
  auto begin = before.begin(), end = before.end();
  if (stamp > 0 && !epochs.empty()) {
    // 图仅给出整次发布的时刻。以相邻两版图界定采样时段，给异步匹配留一帧余量。
    auto next = epochs.lower_bound(stamp);
    if (next != epochs.begin()) begin = before.lower_bound(std::prev(next)->second - 1);
    if (next != epochs.end()) end = before.upper_bound(next->second + 1);
  }
  if (begin == end) throw std::invalid_argument("历史观测对应的 SLAM 顶点区间无效");
  auto best = begin;
  double nearest = infinity;
  for (auto it = begin; it != end; ++it) {
    const double d = distance(it->second, pose.p);
    if (d < nearest) {
      best = it;
      nearest = d;
    }
  }
  const Point a = best->second, b = after.at(best->first);
  double yaw = 0;
  for (int k = 1; k <= 20; ++k) {
    auto other = before.find(best->first + ((k%2) ? (k+1)/2 : -k/2));
    if (other == before.end()) continue;
    const double length = distance(a, other->second);
    const auto moved = after.at(other->first);
    if (length < .20 || length > 1.2 || std::abs(distance(b, moved)-length) > .10*length)
      continue;
    yaw = wrap(bearing(b, moved) - bearing(a, other->second));
    break;
  }
  return advance({b,yaw}, {a,0}, pose);
}
}  // namespace

void Explorer::invalidateRoute(bool correction) {
  guidance_ = {};
  route_.clear();
  next_ = 0;
  reobserving_ = false;
  reobservation_view_.reset();
  view_arrival_stamp_ = -1;
  if (correction) {
    ++corrections_;
    if (motion_ != Motion::None && scan_.local && !(motion_ == Motion::Visual && visual_turning_)) {
      // 任何目标都不能仅凭坐标跳变跨过到达容差圆。
      double gap = distance(scan_.base.p,target_) - cfg_.goal_position_tolerance;
      if (gap > 0)
        arrival_min_travel_ = scan_.local->distance + std::min(gap, cfg_.trajectory_spacing);
    }
    verify_after_ = scan_.stamp;
    frontier_confirmed_ = 0;
    frontier_visits_.clear();
    active_visit_ = -1;
    frontier_after_return_.reset();
    first_visit_.clear();
    visual_surfaces_.clear();
    last_branch_check_ = scan_.base.p;
    // 原地环视没有平移路线。先撤销速度引导，等待校正后地图与扫描复核站位。
    // 已实测的局部转角与 map → odom 修正无关，重新进入 reached 会把它清零。
    if (motion_ == Motion::Visual && visual_turning_)
      return;
    if (motion_ == Motion::Frontier && active_path_ < 0) {
      motion_ = Motion::None;
      if (state_ == State::Paused || state_ == State::EmergencyStop)
        saved_state_ = State::CheckingFrontier;
      else
        transition(State::CheckingFrontier);
    }
  }
  if (motion_ == Motion::None || terminal(state_)) return;
  plan_attempts_ = 0;
  retry_at_ = scan_.stamp;
  if (state_ == State::Paused || state_ == State::EmergencyStop)
    saved_state_ = State::Planning;
  else
    transition(State::Planning);
}

void Explorer::setSlamMap(std::shared_ptr<Grid> map, const Anchors& vertices) {
  if (!cfg_.use_slam || !map || !map->external() || vertices.empty() ||
      (grid_ && (map->revision() <= grid_->revision() || map->stamp() < grid_->stamp())))
    throw std::invalid_argument("SLAM 地图来源、顶点或版本无效");
  double shift = 0;
  for (auto& [id, p] : anchors_) {
    if (!vertices.count(id))
      throw std::invalid_argument("SLAM 历史顶点丢失，拒绝跨图使用 DFS 栈");
    shift = std::max(shift, distance(p, vertices.at(id)));
  }
  // 地图缩小或旧自由空间变成未知时，前沿的消失并不代表其已经被验证。
  if (stationaryReview() && !terminal(state_)) {
    for (int i = 0; i < grid_->count(); ++i) {
      const auto cell = grid_->cell(i);
      if (grid_->at(cell) == Space::Free && map->at(map->cell(grid_->point(cell))) == Space::Unknown) {
        finish(State::Incomplete, "原地复核时完整地图覆盖范围缩小，保持停车");
        return;
      }
    }
  }
  grid_ = std::move(map);
  fronts_.clear();
  if (shift > 1e-5 && home_pose_ && !terminal(state_)) {
    auto pose = [&](Pose p, double stamp = 0) {
      return updatePose(p, anchors_, vertices, anchor_epochs_, stamp);
    };
    auto point = [&](Point p) { return pose({p,0}).p; };
    if (shift >= cfg_.correction_distance) {
      visual_ordered_ = false;
      correction_stamp_ = grid_->stamp();
      invalidateRoute(true);
    }
    *home_pose_ = pose(*home_pose_, trajectory_stamps_.at(0));
    for (auto& node : graph_.nodes) node.pose = pose(node.pose, node.created);
    for (auto& [id, edge] : graph_.paths) {
      auto& e = edge.entrance;
      const auto updated = pose({e.center,e.angle});
      e.center = updated.p;
      e.angle = updated.yaw;
      e.goal = point(e.goal);
      for (Point& p : edge.trajectory) p = point(p);
    }
    for (std::size_t i = 0; i < trajectory_.size(); ++i)
      trajectory_[i] = pose({trajectory_[i],0}, trajectory_stamps_.at(i)).p;
    for (auto* series : {&visual_pending_, &visual_sweeps_, &surveyed_surfaces_})
      for (Point& p : *series) p = point(p);
    for (auto& v : frontier_visits_) {
      v.boundary = point(v.boundary);
      v.view = point(v.view);
    }
    if (frontier_after_return_) *frontier_after_return_ = point(*frontier_after_return_);
    if (motion_ == Motion::Home)
      target_ = returnPose().p;
    else if (returning())
      target_ = graph_.nodes.at(graph_.stack.at(graph_.stack.size() -
                                  (motion_ == Motion::Backtrack ? 2 : 1)).node).pose.p;
    else if (motion_ != Motion::None)
      target_ = point(target_);
    if (!reobserving_ && !route_.empty() &&
        distance(route_.back(),target_) > cfg_.goal_position_tolerance)
      invalidateRoute(false);
  }
  if (anchor_epochs_.empty() || vertices.rbegin()->first > anchor_epochs_.rbegin()->second)
    anchor_epochs_[grid_->stamp()] = vertices.rbegin()->first;
  anchors_ = vertices;
  if (!route_.empty()) {
    Point p = scan_.base.p;
    for (std::size_t i = std::min(next_,route_.size()-1); i < route_.size(); ++i) {
      if (!grid_->clearSegment(p,route_[i])) {
        invalidateRoute(false);
        break;
      }
      p = route_[i];
    }
  }
}

bool Explorer::checkArrival() {
  const Signature* expected = nullptr;
  if (motion_ == Motion::Home && !cfg_.return_to_initial_node && home_signature_)
    expected = &*home_signature_;
  else if (motion_ == Motion::Home && !graph_.nodes.empty())
    expected = &graph_.nodes.front().feature;
  else if (returning()) {
    const auto& stack = graph_.stack;
    const int node = stack.at(stack.size() - (motion_ == Motion::Backtrack ? 2 : 1)).node;
    expected = &graph_.nodes.at(node).feature;
  }
  const bool revisit = returning() || motion_ == Motion::Home;
  if (!scan_.local || scan_.local->distance + 1e-6 < arrival_min_travel_ ||
      (revisit && (!expected || signatureDifference(*expected, signature(scan_, *grid_, cfg_)) >
                                 cfg_.feature_tolerance))) {
    emergency("SLAM 到达复核未通过，里程或激光特征不符，保留 DFS 栈");
    return false;
  }
  arrival_min_travel_ = 0;
  return true;
}
}  // namespace ae
