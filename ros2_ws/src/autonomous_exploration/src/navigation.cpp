#include "autonomous_exploration/navigation.hpp"
#include <queue>
namespace ae {
namespace {
constexpr std::array<Cell, 8> neighbors{
    {{1, 0}, {0, 1}, {-1, 0}, {0, -1}, {1, 1}, {1, -1}, {-1, 1}, {-1, -1}}};
struct Work {
  double priority, cost;
  int id;
  bool operator<(const Work& b) const { return priority > b.priority; }
};
std::vector<double> search(const Grid& g, Cell start, std::optional<Cell> goal,
                           std::vector<int>* parent) {
  std::vector<double> d(g.count(), infinity);
  if (!g.safe(start) || (goal && !g.safe(*goal)))
    return d;
  auto h = [&](Cell c) {
    return goal ? std::hypot(c.x - goal->x, c.y - goal->y) * g.resolution() : 0.;
  };
  std::priority_queue<Work> queue;
  int first = g.index(start);
  d[first] = 0;
  queue.push({h(start), 0, first});
  while (!queue.empty()) {
    auto cur = queue.top();
    queue.pop();
    if (cur.cost > d[cur.id])
      continue;
    Cell c = g.cell(cur.id);
    if (goal && c == *goal)
      break;
    for (Cell offset : neighbors) {
      Cell n{c.x + offset.x, c.y + offset.y};
      if (!g.step(c, n))
        continue;
      const double length = (offset.x && offset.y ? std::sqrt(2.0) : 1.0) * g.resolution();
      const double candidate = cur.cost + length * (goal && !g.comfortable(n) ? 1.8 : 1.0);
      const auto i = g.index(n);
      if (candidate + 1e-10 >= d[i])
        continue;
      d[i] = candidate;
      if (parent)
        (*parent)[i] = cur.id;
      queue.push({candidate + h(n), candidate, i});
    }
  }
  return d;
}
}  // namespace
// 原始连续位姿可能靠近格边，其格心刚好落入膨胀带。只有整个安全圆
// 与邻格间的连续扫掠都落在已观测自由区时，才允许接入栅格图。
static std::optional<Point> startAnchor(const Grid& g, Point start) {
  if (!g.clearFootprint(start))
    return {};
  if (g.safe(g.cell(start)))
    return start;
  const Cell c = g.cell(start);
  double nearest = infinity;
  std::optional<Point> anchor;
  for (Cell o : neighbors) {
    Cell n{c.x + o.x, c.y + o.y};
    Point p = g.point(n);
    if (g.safe(n) && distance(start, p) < nearest && g.safeDeparture(start, p)) {
      nearest = distance(start, p);
      anchor = p;
    }
  }
  return anchor;
}
std::vector<double> travelCosts(const Grid& g, Point start) {
  const auto anchor = startAnchor(g, start);
  if (!anchor)
    return std::vector<double>(g.count(), infinity);
  return search(g, g.cell(*anchor), {}, nullptr);
}
std::vector<Point> plan(const Grid& g, Point start, Point goal, std::string* failure) {
  if (failure)
    failure->clear();
  auto fail = [&](const char* reason) {
    if (failure)
      *failure = reason;
    return std::vector<Point>{};
  };
  if (!g.contains(g.cell(start)))
    return fail("起点超出地图范围");
  if (!g.contains(g.cell(goal)))
    return fail("目标超出地图范围");
  if (!g.safe(g.cell(goal)))
    return fail("目标格的膨胀足迹包含障碍物或未知区域");
  if (!g.clearFootprint(goal))
    return fail("目标位置的实际足迹包含障碍物或未知区域");
  if (!g.clearFootprint(start))
    return fail("起点的实际足迹包含障碍物或未知区域");
  const Point actual = start;
  auto anchor = startAnchor(g, start);
  if (!anchor)
    return fail("起点无法安全接入相邻栅格");
  start = *anchor;
  bool direct = g.line(start, goal);
  if (direct) {
    const double d = distance(start, goal);
    for (double v = 0; v < d; v += g.resolution())
      if (!g.comfortable(g.cell(along(start, bearing(start, goal), v)))) {
        direct = false;
        break;
      }
  }
  if (direct)
    return distance(start, actual) > 0 ? std::vector<Point>{actual, start, goal}
                                       : std::vector<Point>{start, goal};
  std::vector<int> parent(g.count(), -1);
  auto costs = search(g, g.cell(start), g.cell(goal), &parent);
  int target = g.index(g.cell(goal));
  if (!std::isfinite(costs[target]))
    return fail("起点与目标之间不存在已知安全连通路径");
  std::vector<Point> path{goal};
  for (int i = target; i != -1; i = parent[i])
    path.push_back(g.point(g.cell(i)));
  path.push_back(start);
  if (distance(start, actual) > 0)
    path.push_back(actual);
  std::reverse(path.begin(), path.end());
  return path;
}
std::vector<Point> planWithinTolerance(const Grid& g, Point start, Point goal, double tolerance,
                                       PlanReport* report) {
  PlanReport local;
  auto route = plan(g, start, goal, &local.direct_failure);
  if (!route.empty()) {
    if (report)
      *report = local;
    return route;
  }
  if (!std::isfinite(tolerance) || tolerance <= 0) {
    local.final_failure = "目标位置容差无效";
    if (report)
      *report = local;
    return {};
  }
  const Cell center = g.cell(goal);
  const int extent = static_cast<int>(std::ceil(tolerance / g.resolution()));
  std::vector<std::pair<double, Point>> candidates;
  for (int dy = -extent; dy <= extent; ++dy) {
    for (int dx = -extent; dx <= extent; ++dx) {
      const Cell c{center.x + dx, center.y + dy};
      if (!g.safe(c))
        continue;
      const Point p = g.point(c);
      const double d = distance(p, goal);
      // 留出严格为正的跟踪余量。候选落点始终位于原目标的容差圆内。
      if (d < tolerance) {
        ++local.safe_candidates;
        candidates.emplace_back(d + (g.comfortable(c) ? 0.0 : g.resolution()), p);
      }
    }
  }
  std::sort(candidates.begin(), candidates.end(),
            [](const auto& a, const auto& b) { return a.first < b.first; });
  for (const auto& candidate : candidates) {
    ++local.tested_candidates;
    route = plan(g, start, candidate.second, &local.final_failure);
    if (!route.empty()) {
      local.used_tolerance = true;
      local.final_failure.clear();
      if (report)
        *report = local;
      return route;
    }
  }
  if (candidates.empty())
    local.final_failure = "目标容差范围内没有足迹安全的栅格";
  else
    local.final_failure = "目标容差范围内的安全栅格均不可达，" + local.final_failure;
  if (report)
    *report = local;
  return {};
}
std::vector<Frontier> frontiers(const Grid& g, Point start, const Config& cfg,
                                const std::vector<double>& costs,
                                const std::vector<Point>& tried_views) {
  const int count = g.count();
  // 先按未知区域连通性过滤小孔。稀疏远距射线留下的孤立单格不能成为无限往返的目标。
  std::vector<int> unknown(count, -1), area, queue;
  for (int i = 0; i < count; ++i) {
    if (unknown[i] >= 0 || g.at(g.cell(i)) != Space::Unknown)
      continue;
    const int label = static_cast<int>(area.size());
    unknown[i] = label;
    queue.assign(1, i);
    for (std::size_t k = 0; k < queue.size(); ++k) {
      const Cell c = g.cell(queue[k]);
      for (int j = 0; j < 4; ++j) {
        Cell v{c.x + neighbors[j].x, c.y + neighbors[j].y};
        if (!g.contains(v))
          continue;
        int n = g.index(v);
        if (unknown[n] < 0 && g.at(v) == Space::Unknown) {
          unknown[n] = label;
          queue.push_back(n);
        }
      }
    }
    area.push_back(static_cast<int>(queue.size()));
  }
  std::vector<char> boundary(count, 0);
  const double r = g.resolution();
  for (int i = 0; i < count; ++i) {
    const Cell c = g.cell(i);
    if (g.at(c) != Space::Free)
      continue;
    for (int j = 0; j < 4; ++j) {
      Cell n{c.x + neighbors[j].x, c.y + neighbors[j].y};
      if (!g.contains(n))
        continue;
      int label = unknown[g.index(n)];
      if (label >= 0 && area[label] * r * r >= cfg.min_gain_area) {
        boundary[i] = 1;
        break;
      }
    }
  }
  std::vector<Frontier> result;
  const int radius = static_cast<int>(std::ceil(cfg.frontier_view_range / r));
  for (int i = 0; i < count; ++i) {
    if (!boundary[i])
      continue;
    queue.assign(1, i);
    boundary[i] = 0;
    for (std::size_t k = 0; k < queue.size(); ++k) {
      const Cell c = g.cell(queue[k]);
      for (Cell o : neighbors) {
        Cell n{c.x + o.x, c.y + o.y};
        if (g.contains(n) && boundary[g.index(n)]) {
          boundary[g.index(n)] = 0;
          queue.push_back(g.index(n));
        }
      }
    }
    if (static_cast<int>(queue.size()) < cfg.frontier_min_cells)
      continue;
    Frontier f;
    f.cells = static_cast<int>(queue.size());
    f.gain = f.cells * r * cfg.frontier_view_range;
    f.boundary = g.point(g.cell(queue.front()));
    f.view = f.boundary;
    f.cost = infinity;
    double best = infinity;
    // 从边界向已知区回退，候选点必须可达并能直接看到对应边界。目标绝不落在未知格。
    bool best_fresh = false;
    auto evaluate = [&](Cell edge, int stride) {
      const Point b = g.point(edge);
      for (int dy = -radius; dy <= radius; dy += stride)
        for (int dx = -radius; dx <= radius; dx += stride) {
          Cell candidate{edge.x + dx, edge.y + dy};
          if (!g.contains(candidate))
            continue;
          const double cost = costs[g.index(candidate)];
          if (!std::isfinite(cost))
            continue;
          Point p = g.point(candidate);
          const double d = distance(p, b);
          if (d > cfg.frontier_view_range || d < r)
            continue;
          const bool fresh = distance(p, start) > cfg.goal_position_tolerance &&
                             std::none_of(tried_views.begin(), tried_views.end(), [&](Point tried) {
                               return distance(tried, p) < cfg.node_match_distance;
                             });
          if (best_fresh && !fresh)
            continue;
          const double score = 0.12 * cost +
                               std::abs(d - (g.footprint().radius + cfg.safety_margin + 2 * r)) +
                               (g.comfortable(candidate) ? 0 : r);
          if ((fresh == best_fresh && score >= best) || !g.line(p, b, false))
            continue;
          best = score;
          best_fresh = fresh;
          f.boundary = b;
          f.view = p;
          f.cost = cost;
          f.reachable = true;
        }
    };
    const auto stride = std::max<std::size_t>(1, queue.size() / 24);
    for (std::size_t k = 0; k < queue.size(); k += stride)
      evaluate(g.cell(queue[k]), std::max(1, radius / 8));
    // 粗采样可能刚好遗漏窄通道。宣布不可达前，对该簇全部边界和候选格复查。
    if (!f.reachable)
      for (int id : queue)
        evaluate(g.cell(id), 1);
    if (!f.reachable)
      f.reason = "no_safe_visible_viewpoint";
    result.push_back(f);
  }
  (void)start;
  std::stable_sort(result.begin(), result.end(), [&](const Frontier& a, const Frontier& b) {
    if (a.reachable != b.reachable)
      return a.reachable;
    if (!a.reachable)
      return false;
    return cfg.gain_weight * std::log1p(a.gain) - cfg.distance_weight * a.cost >
           cfg.gain_weight * std::log1p(b.gain) - cfg.distance_weight * b.cost;
  });
  return result;
}
Guidance followRoute(const Grid& g, const std::vector<Point>& path, std::size_t& next, Pose pose,
                     const Config& cfg, std::optional<double> yaw) {
  // safe(cell) 只证明格心安全；机器人偏离格心时仍可能压入膨胀区。
  if (path.empty() || !g.safe(g.cell(path.back())) || !g.clearFootprint(pose.p))
    return {};
  if (!g.safe(g.cell(pose.p))) {
    if (next >= path.size() || !g.safeDeparture(pose.p, path[next]))
      return {};
    return {true, path[next], distance(pose.p, path[next]) + distance(path[next], path.back()), yaw};
  }
  const double final_distance = distance(pose.p, path.back());
  if (final_distance <= cfg.goal_position_tolerance)
    return {true, path.back(), final_distance, yaw};
  // 只跨越有直视通行证据的航点；对角相邻格也受同一足迹检查。
  if (next >= path.size())
    next = path.size() - 1;
  while (next + 1 < path.size() && distance(pose.p, path[next]) <= cfg.lookahead &&
         g.line(pose.p, path[next + 1]))
    ++next;
  if (!g.line(pose.p, path[next]))
    return {};
  double remaining = distance(pose.p, path[next]);
  for (std::size_t i = next + 1; i < path.size(); ++i)
    remaining += distance(path[i - 1], path[i]);
  return {true, path[next], remaining, yaw};
}
bool safelyStoppable(const Grid& g, Pose pose, const Config& c, Velocity previous, Velocity requested,
                     double measured, double map_age) {
  for (double v : {pose.p.x, pose.p.y, pose.yaw, previous.linear, previous.angular, requested.linear,
                   requested.angular, measured, map_age})
    if (!std::isfinite(v))
      return false;
  if (map_age < 0 || map_age > c.scan_timeout || measured < -0.005 || previous.linear < -0.005 ||
      requested.linear < -0.005)
    return false;  // 当前控制器只规划前进；意外后退时不推测其安全性。
  const double speed = std::max({0., measured, previous.linear, requested.linear});
  const double reaction = c.reaction_time + map_age;
  const double travel = speed * reaction + speed * speed / (2 * c.brake_deceleration);
  // 制动期间允许最大角速度持续作用。对直线制动走廊额外膨胀一个保守侧向包络，
  // 使有转弯的轨迹也被包含；任何未知或占据格都会阻止该命令。
  const double turn_time = reaction + speed / c.brake_deceleration;
  const double turning_margin = travel * std::min(2., c.max_angular_velocity * turn_time);
  return g.clearSegment(pose.p, along(pose.p, pose.yaw, travel), turning_margin);
}
ControlResult control(const Guidance& guide, Pose pose, const Scan& scan, Footprint body,
                      const Config& c, Velocity previous, double dt, double measured) {
  if (!scan.reliable || scan.near_return)
    return {{}, true};
  double forward = infinity;
  const double co = std::cos(pose.yaw), si = std::sin(pose.yaw),
               radius = body.radius + c.emergency_clearance;
  for (const auto& ray : scan.rays) {
    if (ray.echo != Echo::Hit)
      continue;
    double x = ray.end.x - pose.p.x, y = ray.end.y - pose.p.y;
    if (std::hypot(x, y) <= radius)
      return {{}, true};
    const double longitudinal = x * co + y * si, lateral = -x * si + y * co;
    if (longitudinal > 0 && std::abs(lateral) < radius)
      forward = std::min(forward, longitudinal - std::sqrt(radius * radius - lateral * lateral));
  }
  if (!guide.active)
    return {};
  const double tolerance = guide.tolerance > 0 ? guide.tolerance : c.goal_position_tolerance;
  const bool at_goal = guide.remaining <= tolerance;
  const double error = at_goal && guide.final_yaw ? wrap(*guide.final_yaw - pose.yaw)
                                                  : wrap(bearing(pose.p, guide.carrot) - pose.yaw);
  if (at_goal && (!guide.final_yaw || std::abs(error) <= c.goal_yaw_tolerance))
    return {};
  const double v = std::max(previous.linear, std::abs(measured));
  if (forward <= v * c.reaction_time + v * v / (2 * c.brake_deceleration))
    return {{}, true};
  const double delay = c.brake_deceleration * c.reaction_time;
  const double safe_speed = std::sqrt(delay * delay + 2 * c.brake_deceleration * forward) - delay;
  const double wanted = at_goal ? 0.0
                                : std::min({c.max_linear_velocity, std::max(0., safe_speed),
                                            std::sqrt(2 * c.brake_deceleration *
                                                      std::max(0., guide.remaining - tolerance / 2))}) *
                                      std::clamp(1 - std::abs(error) / 0.65, 0., 1.);
  const double w = std::clamp(2.0 * error, -c.max_angular_velocity, c.max_angular_velocity);
  dt = std::clamp(dt, 0., 2 / c.control_frequency);
  return {{std::clamp(wanted, previous.linear - c.brake_deceleration * dt,
                      previous.linear + c.linear_acceleration * dt),
           std::clamp(w, previous.angular - c.angular_acceleration * dt,
                      previous.angular + c.angular_acceleration * dt)},
          false};
}
}  // namespace ae
