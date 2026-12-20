#include "profile.hpp"
#include "autonomous_exploration/navigation.hpp"
#include <queue>
#include <unordered_map>
namespace ae {
namespace {
constexpr std::array<Cell, 8> neighbors{
    {{1, 0}, {0, 1}, {-1, 0}, {0, -1}, {1, 1}, {1, -1}, {-1, 1}, {-1, -1}}};
// 堆中分别保留排序用的 f 和已走代价 g，同一格可能有多次入堆记录。
struct Work {
  double priority, cost;
  int id;
  bool operator<(const Work& b) const { return priority > b.priority; }
};
// 八邻域搜索共用这一段松弛循环。有目标时启用欧氏启发式，无目标时计算起点的距离场。
std::vector<double> search(const Grid& g, Cell start, std::optional<Cell> goal,
                           std::vector<int>* parent) {
  profile::Scope search_span(goal?"astar":"distance_field");
  size_t expanded=0;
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
    // 堆不支持原地降低优先级。已被更短路线替代的旧条目出堆时直接跳过。
    if (cur.cost > d[cur.id])
      continue;
    ++expanded;
    Cell c = g.cell(cur.id);
    if (goal && c == *goal)
      break;
    for (Cell offset : neighbors) {
      Cell n{c.x + offset.x, c.y + offset.y};
      // step 同时检查目标格和对角线两侧，阻止车体从两个障碍的夹角穿过。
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
  search_span.add("nodes",expanded);
  return d;
}
// 简化折线只使用额外净空充足的走廊。完整足迹可通行但余量较小的位置
// 保留稠密航点，使差速底盘不因长弦而提前切入内角。
bool comfortableLine(const Grid& g, Point a, Point b) {
  if (!g.comfortable(g.cell(a)) || !g.comfortable(g.cell(b)) || !g.line(a, b))
    return false;
  const double length = distance(a, b);
  if (length == 0)
    return true;
  for (double d = g.resolution(); d < length; d += g.resolution()) {
    const double t = d / length;
    if (!g.comfortable(g.cell(Point{a.x + t * (b.x - a.x), a.y + t * (b.y - a.y)})))
      return false;
  }
  return true;
}
}  // namespace
// 原始连续位姿可能靠近格边，其格心刚好落入膨胀带。只有整个安全圆
// 与邻格间的连续扫掠都落在已观测自由区时，才允许接入栅格图。
static std::optional<Point> startAnchor(const Grid& g, Point start) {
  if (!g.clearFootprint(start))
    return {};
  if (g.safe(g.cell(start)) && g.clearSegment(start, g.point(g.cell(start))))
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
// 前沿与拍摄站比较可达路程时，只需各格代价，无需保存父节点。
std::vector<double> travelCosts(const Grid& g, Point start) {
  const auto anchor = startAnchor(g, start);
  if (!anchor)
    return std::vector<double>(g.count(), infinity);
  return search(g, g.cell(*anchor), {}, nullptr);
}
// 输入是连续世界坐标。先鉴别起点、终点和接入格，再对栅格搜索结果做连续足迹检查。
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
  if (!g.clearFootprint(start))
    return fail("起点的实际足迹包含障碍物或未知区域");
  const Point actual = start;
  auto anchor = startAnchor(g, start);
  if (!anchor)
    return fail("起点无法安全接入相邻栅格");
  if (!g.contains(g.cell(goal)))
    return fail("目标超出地图范围");
  if (!g.safe(g.cell(goal)))
    return fail("目标格的膨胀足迹包含障碍物或未知区域");
  if (!g.clearFootprint(goal))
    return fail("目标位置的实际足迹包含障碍物或未知区域");
  start = *anchor;
  if (comfortableLine(g, start, goal))
    return distance(start, actual) > 0 ? std::vector<Point>{actual, start, goal}
                                       : std::vector<Point>{start, goal};
  std::vector<int> parent(g.count(), -1);
  auto costs = search(g, g.cell(start), g.cell(goal), &parent);
  int target = g.index(g.cell(goal));
  if (!std::isfinite(costs[target]))
    return fail("起点与目标之间不存在已知安全连通路径");
  // 从目标沿父格索引回到起点，随后按行驶方向排列航点，保留原始连续端点。
  profile::Scope path_trace("path_generation");
  std::vector<Point> path{goal};
  for (int i = target; i != -1; i = parent[i]) {
    const Point center = g.point(g.cell(i));
    if (distance(center, path.back()) > 1e-9)
      path.push_back(center);
  }
  if (distance(path.back(), start) > 1e-9)
    path.push_back(start);
  if (distance(start, actual) > 0)
    path.push_back(actual);
  std::reverse(path.begin(), path.end());
  // 在 A* 折线上做有界直线简化。每次取代多段折线都须验证连续圆形足迹，
  // 低净空处保留原航点；控制器随后按差速底盘的航向、速度限幅连续跟踪。
  std::vector<Point> simplified{path.front()};
  for (std::size_t i = 0; i + 1 < path.size();) {
    std::size_t end = i + 1;
    if (!g.clearSegment(path[i], path[end]))
      return fail("栅格连接端的连续足迹受阻");
    while (end + 1 < path.size() && distance(path[i], path[end + 1]) <= g.shortcutLength() &&
           g.comfortable(g.cell(path[end])) && comfortableLine(g, path[i], path[end + 1]))
      ++end;
    simplified.push_back(path[end]);
    i = end;
  }
  return simplified;
}
// 目标中心受阻时，在原到达容差内寻找可实测抵达的替代点。报告保留各阶段的失败原因。
std::vector<Point> planWithinTolerance(const Grid& g, Point start, Point goal, double tolerance,
                                       PlanReport* report) {
  PlanReport local;
  auto route = plan(g, start, goal, &local.direct_failure);
  if (!route.empty()) {
    if (report)
      *report = local;
    return route;
  }
  // 所有目标候选共享同一个起点。起点本身不安全或无法接入安全格时，
  // 换终点不能修复问题，也不应误报为所有目标不可达。
  if (!g.contains(g.cell(start)) || !g.clearFootprint(start) || !startAnchor(g, start)) {
    local.final_failure = local.direct_failure;
    if (report)
      *report = local;
    return {};
  }
  if (!std::isfinite(tolerance) || tolerance <= 0) {
    local.final_failure = "目标位置容差无效";
    if (report)
      *report = local;
    return {};
  }
  const Cell center = g.cell(goal);
  const int extent = static_cast<int>(std::ceil(tolerance / g.resolution()));
  // 先尝试安全格心，便于直接复用栅格搜索。容差圆还可能只覆盖格子的一角。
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
  // 如果容差圆里的安全格心不存在或不可达，尝试格内连续位置。
  // 每个落点必须位于原容差内、完整足迹安全，并通过连续安全段接到已知可达格心。
  // 采样有界；仅将验证过的落点作为候选，不把未验证区域视为自由。
  struct ContinuousCandidate {
    Point point;
    double slack;
  };
  std::vector<ContinuousCandidate> points;
  const double spacing = std::max(g.resolution() / 20, tolerance / 80);
  const int samples = static_cast<int>(std::ceil(tolerance / spacing));
  for (int dy = -samples; dy <= samples; ++dy) {
    for (int dx = -samples; dx <= samples; ++dx) {
      const Point p{goal.x + dx * spacing, goal.y + dy * spacing};
      const double remaining = tolerance - distance(p, goal);
      if (remaining <= 0 || !g.clearFootprint(p))
        continue;
      ++local.continuous_candidates;
      // 优先选择同时具有目标容差和完整足迹净空余量的落点。
      double low = 0, high = remaining;
      for (int k = 0; k < 8; ++k) {
        const double mid = (low + high) / 2;
        if (g.clearSegment(p, p, mid))
          low = mid;
        else
          high = mid;
      }
      points.push_back({p, low});
    }
  }
  struct ContinuousOption {
    Point point;
    Cell anchor;
    double slack, cost;
  };
  std::vector<ContinuousOption> options;
  if (!points.empty()) {
    const auto costs = travelCosts(g, start);
    for (const auto& candidate : points) {
      const Cell c = g.cell(candidate.point);
      for (int dy = -1; dy <= 1; ++dy) {
        for (int dx = -1; dx <= 1; ++dx) {
          const Cell anchor{c.x + dx, c.y + dy};
          if (!g.safe(anchor) || !std::isfinite(costs[g.index(anchor)]))
            continue;
          if (g.clearSegment(g.point(anchor), candidate.point))
            options.push_back({candidate.point, anchor, candidate.slack, costs[g.index(anchor)]});
        }
      }
    }
  }
  std::sort(options.begin(), options.end(), [](const auto& a, const auto& b) {
    return a.slack == b.slack ? a.cost < b.cost : a.slack > b.slack;
  });
  // 多个连续落点可能共用同一锚点，只对每个锚点计算一次实际 A* 路径。
  std::unordered_map<int, std::vector<Point>> anchor_routes;
  for (const auto& option : options) {
    const int id = g.index(option.anchor);
    auto it = anchor_routes.find(id);
    if (it == anchor_routes.end()) {
      ++local.tested_candidates;
      it = anchor_routes.emplace(id, plan(g, start, g.point(option.anchor), &local.final_failure)).first;
    }
    if (it->second.empty())
      continue;
    route = it->second;
    if (distance(route.back(), option.point) > 1e-9)
      route.push_back(option.point);
    local.used_tolerance = true;
    local.used_continuous = true;
    local.final_failure.clear();
    if (report)
      *report = local;
    return route;
  }
  if (candidates.empty() && points.empty())
    local.final_failure = "目标容差范围内没有安全栅格中心或已验证的连续落点";
  else if (options.empty() && candidates.empty())
    local.final_failure = "目标容差内的连续安全落点无法连接已知安全空间";
  else
    local.final_failure = "目标容差范围内的安全落点均不可达，" + local.final_failure;
  if (report)
    *report = local;
  return {};
}
// 新观察点需要已知自由通路和对原目标的视线。它提供新的扫描角度，原目标仍由调用方保存。
std::vector<Point> planReobservation(const Grid& g, Point start, Point goal, const Config& cfg) {
  // 全程只经过已知安全空间，并且视点必须从明显不同的方位看见原目标。
  // 该点只是新的观测位置，不参与原目标的到达判定。
  if (!g.contains(g.cell(goal)) || g.at(g.cell(goal)) != Space::Free ||
      !g.clearFootprint(start))
    return {};
  const auto costs = travelCosts(g, start);
  const double initial_bearing = bearing(goal, start);
  const Cell center = g.cell(goal);
  const int extent = static_cast<int>(std::ceil(cfg.frontier_view_range / g.resolution()));
  struct Candidate { Point point; double score; };
  std::vector<Candidate> candidates;
  for (int dy = -extent; dy <= extent; ++dy) {
    for (int dx = -extent; dx <= extent; ++dx) {
      const Cell c{center.x + dx, center.y + dy};
      if (!g.contains(c) || !g.safe(c) || !std::isfinite(costs[g.index(c)]))
        continue;
      const Point p = g.point(c);
      const double target_distance = distance(p, goal);
      if (target_distance > cfg.frontier_view_range ||
          target_distance <= cfg.goal_position_tolerance ||
          distance(p, start) < 2 * cfg.goal_position_tolerance ||
          std::abs(wrap(bearing(goal, p) - initial_bearing)) < pi / 4 ||
          !g.line(p, goal, false))
        continue;
      candidates.push_back({p, target_distance + .1 * costs[g.index(c)]});
    }
  }
  std::sort(candidates.begin(), candidates.end(),
            [](const Candidate& a, const Candidate& b) { return a.score < b.score; });
  // 有界尝试实际 A*；Dijkstra 可达并不代替连续足迹检查。
  const std::size_t limit = std::min(candidates.size(), std::size_t(cfg.observation_samples));
  for (std::size_t i = 0; i < limit; ++i) {
    auto route = plan(g, start, candidates[i].point);
    if (!route.empty())
      return route;
  }
  return {};
}
// 若两格的格心距离不大于物理转动半径，则候选格内任意一点到已知
// 占据方格的距离也不大于该半径。只用占据证据，不把未知当障碍。
static bool cannotFitInCell(const Grid& grid, Cell cell) {
  const double radius = grid.footprint().radius / grid.resolution();
  const int extent = std::min(std::max(grid.width(), grid.height()), static_cast<int>(std::floor(radius)));
  for (int dy = -extent; dy <= extent; ++dy)
    for (int dx = -extent; dx <= extent; ++dx) {
      const Cell nearby{cell.x + dx, cell.y + dy};
      if (dx * dx + dy * dy <= radius * radius && grid.contains(nearby) &&
          grid.at(nearby) == Space::Occupied)
        return true;
    }
  return false;
}

// SLAM 外墙的背面可能有一排孤立的自由格，邻接一直延伸到图边的未知格。
// 将未知也当作可能的通路，连对角相邻都算连通。仅当整片区域与车体隔开，
// 且每一格都因已测障碍无法容纳车体时，才排除该边界。图外不提供障碍证据。
static bool blockedBorderComponent(const Grid& g, Cell start, int seed,
                                   std::vector<std::int8_t>& labels, std::vector<int>& work) {
  if (labels.empty())
    labels.resize(g.count());
  if (labels[seed])
    return labels[seed] > 0;
  // 只在同一版地图的本次检查内复用结果。-1 同时用作访问标记和未通过判定。
  work.assign(1, seed);
  labels[seed] = -1;
  bool blocked = true;
  for (std::size_t i = 0; i < work.size(); ++i) {
    const Cell cell = g.cell(work[i]);
    blocked = blocked && !(cell == start) && cannotFitInCell(g, cell);
    for (Cell d : neighbors) {
      const Cell n{cell.x + d.x, cell.y + d.y};
      if (g.contains(n) && !labels[g.index(n)] && g.at(n) != Space::Occupied) {
        labels[g.index(n)] = -1;
        work.push_back(g.index(n));
      }
    }
  }
  if (blocked)
    for (int id : work) labels[id] = 1;
  return blocked;
}

// 先标记未知连通域，再把相邻自由边界聚成簇。一个前沿包含边界位置和实际可驶达的观测位置。
std::vector<Frontier> frontiers(const Grid& g, Point start, const Config& cfg,
                                const std::vector<double>& costs,
                                const std::vector<Point>& tried_views) {
  const int count = g.count();
  // 先按未知区域连通性过滤小孔。稀疏远距射线留下的孤立单格不能成为无限往返的目标。
  std::vector<int> unknown(count, -1), area, queue;
  std::vector<bool> extends_outside, cannot_fit;
  for (int i = 0; i < count; ++i) {
    if (unknown[i] >= 0 || g.at(g.cell(i)) != Space::Unknown)
      continue;
    const int label = static_cast<int>(area.size());
    unknown[i] = label;
    bool touches_border = false;
    queue.assign(1, i);
    for (std::size_t k = 0; k < queue.size(); ++k) {
      const Cell c = g.cell(queue[k]);
      touches_border |= c.x == 0 || c.y == 0 || c.x == g.width() - 1 || c.y == g.height() - 1;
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
    extends_outside.push_back(touches_border);
    cannot_fit.push_back(!touches_border &&
                         queue.size() * g.resolution() * g.resolution() >= cfg.min_gain_area &&
                         std::all_of(queue.begin(), queue.end(), [&](int id) {
                           return cannotFitInCell(g, g.cell(id));
                         }));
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
  std::vector<std::int8_t> border_labels;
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
    Point centroid{}, normal{};
    bool confined = true;
    for (int id : queue) {
      Point p = g.point(g.cell(id));
      f.boundary_points.push_back(p);
      for (int j = 0; j < 4; ++j) {
        const Cell c = g.cell(id), n{c.x + neighbors[j].x, c.y + neighbors[j].y};
        const int label = g.contains(n) ? unknown[g.index(n)] : -1;
        if (label >= 0 && area[label] * r * r >= cfg.min_gain_area) {
          f.touches_map_border |= extends_outside[label];
          confined = confined && cannot_fit[label];
          normal.x += neighbors[j].x;
          normal.y += neighbors[j].y;
        }
      }
      centroid.x += p.x;
      centroid.y += p.y;
    }
    if (std::hypot(normal.x, normal.y) >= 1)
      f.normal = std::atan2(normal.y, normal.x);
    centroid.x /= f.cells;
    centroid.y /= f.cells;
    f.boundary = *std::min_element(
        f.boundary_points.begin(), f.boundary_points.end(),
        [&](Point a, Point b) { return distance(a, centroid) < distance(b, centroid); });
    f.view = f.boundary;
    f.cost = infinity;
    double best = infinity;
    // 从边界向已知区回退，候选点必须可达并能直接看到对应边界。目标绝不落在未知格。
    bool best_fresh = false, connected_view = false;
    auto evaluate = [&](Cell edge, int stride, double range) {
      // 搜索由相邻自由格起算。多查一格，才能覆盖量程边缘所有能照到未知格心的视点。
      const double search_range = confined ? range + r : range;
      const int extent = static_cast<int>(std::min(std::ceil(search_range / r), double(std::max(g.width(), g.height()))));
      const Point b = g.point(edge);
      for (int dy = -extent; dy <= extent; dy += stride)
        for (int dx = -extent; dx <= extent; dx += stride) {
          Cell candidate{edge.x + dx, edge.y + dy};
          if (!g.contains(candidate))
            continue;
          const double cost = costs[g.index(candidate)];
          if (!std::isfinite(cost))
            continue;
          Point p = g.point(candidate);
          const double d = distance(p, b);
          if (d > search_range || (!confined && d < r))
            continue;
          connected_view = true;
          const bool fresh = distance(p, start) > cfg.goal_position_tolerance &&
                             std::none_of(tried_views.begin(), tried_views.end(), [&](Point tried) {
                               return distance(tried, p) < cfg.node_match_distance;
                             });
          if (best_fresh && !fresh)
            continue;
          // 擦边视线可看到自由格却看不到其背后。让正对未知侧的安全视点优先，
          // 实际量程回波与随后地图变化决定前沿是否消失。
          double incidence = -1;
          bool sees_unknown = false;
          for (int j = 0; j < 4; ++j) {
            const auto offset = neighbors[j];
            const Cell n{edge.x + offset.x, edge.y + offset.y};
            if (!g.contains(n) || unknown[g.index(n)] < 0 ||
                area[unknown[g.index(n)]] * r * r < cfg.min_gain_area)
              continue;
            incidence = std::max(incidence, ((b.x - p.x) * offset.x + (b.y - p.y) * offset.y) /
                                                std::max(r, d));
          }
          double score =
              0.12 * cost + std::abs(d - (g.footprint().radius + cfg.safety_margin + 2 * r)) +
              (g.comfortable(candidate) ? 0 : r) + cfg.frontier_incidence_weight * (1 - incidence);
          if ((fresh == best_fresh && score >= best) || (!confined && !g.line(p, b, false)))
            continue;
          for (int j = 0; j < 4 && !sees_unknown; ++j) {
            const Cell n{edge.x + neighbors[j].x, edge.y + neighbors[j].y};
            if (g.contains(n) && unknown[g.index(n)] >= 0 && distance(p, g.point(n)) <= cfg.lidar_max_range &&
                area[unknown[g.index(n)]] * r * r >= cfg.min_gain_area)
              sees_unknown = g.seesUnknown(p, n);
          }
          if (confined && !sees_unknown)
            continue;
          if (!sees_unknown)
            score += r;
          if (fresh == best_fresh && score >= best)
            continue;
          f.reason = sees_unknown ? "" : "inspect_occlusion_boundary";
          best = score;
          best_fresh = fresh;
          f.view = p;
          f.cost = cost;
          f.reachable = true;
        }
    };
    const auto stride = std::max<std::size_t>(1, queue.size() / 24);
    for (std::size_t k = 0; k < queue.size(); k += stride)
      evaluate(g.cell(queue[k]), std::max(1, radius / 8), cfg.frontier_view_range);
    // 粗采样可能刚好遗漏窄通道。宣布不可达前，对该簇全部边界和候选格复查。
    if (!f.reachable || !best_fresh)
      for (int id : queue) evaluate(g.cell(id), 1, cfg.frontier_view_range);
    if ((!f.reachable || !best_fresh) && cfg.lidar_max_range > cfg.frontier_view_range)
      for (int id : queue) evaluate(g.cell(id), 1, cfg.lidar_max_range);
    if (!f.reachable) {
      // 前沿簇本身按八邻域连接，故只需从其中一个边界格计算整片非占据区。
      const bool isolated_border = g.external() && f.touches_map_border && connected_view &&
          !g.clipped() && blockedBorderComponent(g, g.cell(start), i, border_labels, queue);
      f.occluded_pocket = isolated_border || (confined && connected_view && !g.clipped());
      f.reason = isolated_border ? "occluded_footprint_blocked_border" :
                 f.occluded_pocket ? "occluded_footprint_blocked_pocket" :
                 connected_view ? "occluded_from_connected_viewpoints" : "no_connected_safe_viewpoint";
    }
    result.push_back(f);
  }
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
// next 由调用者跨周期保存，carrot 是本周期有通行证据的前视点。
Guidance followRoute(const Grid& g, const std::vector<Point>& path, std::size_t& next, Pose pose,
                     const Config& cfg, std::optional<double> yaw) {
  // safe(cell) 只证明格心安全；机器人偏离格心时仍可能压入膨胀区。
  if (path.empty() || !g.clearFootprint(path.back()) || !g.clearFootprint(pose.p))
    return {};
  const bool continuous_goal = !g.safe(g.cell(path.back()));
  if (!g.safe(g.cell(pose.p))) {
    if (next >= path.size() ||
        (continuous_goal
             ? (distance(pose.p, path[next]) > 2 * g.resolution() ||
                !g.clearSegment(pose.p, path[next]))
             : !g.safeDeparture(pose.p, path[next])))
      return {};
    return {true, path[next], distance(pose.p, path[next]) + distance(path[next], path.back()), yaw};
  }
  const double final_distance = distance(pose.p, path.back());
  if (final_distance <= cfg.goal_position_tolerance)
    return {true, path.back(), final_distance, yaw};
  // 只跨越有直视通行证据的航点；对角相邻格也受同一足迹检查。
  if (next >= path.size())
    next = path.size() - 1;
  const auto visible = [&](std::size_t index) {
    // 普通路径保持栅格通行检查。仅最后的格内连续落点没有安全格心，
    // 该短段由完整圆形足迹的连续扫掠来验证。
    return continuous_goal && index + 1 == path.size()
               ? g.clearSegment(pose.p, path[index])
               : g.line(pose.p, path[index]);
  };
  while (next + 1 < path.size() && distance(pose.p, path[next]) <= cfg.lookahead &&
         visible(next + 1))
    ++next;
  if (!visible(next))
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
  // 用实测、上一条命令和候选中的最大前速估计停距，刚发零速时车仍可能向前滑行。
  const double speed = std::max({0., measured, previous.linear, requested.linear});
  const double reaction = c.reaction_time + map_age;
  const double travel = speed * reaction + speed * speed / (2 * c.brake_deceleration);
  // 制动期间允许最大角速度持续作用。对直线制动走廊额外膨胀一个保守侧向包络，
  // 使有转弯的轨迹也被包含；任何未知或占据格都会阻止该命令。
  const double turn_time = reaction + speed / c.brake_deceleration;
  const double turning_margin = travel * std::min(2., c.max_angular_velocity * turn_time);
  return g.clearSegment(pose.p, along(pose.p, pose.yaw, travel), turning_margin);
}
bool limitBrakingSpeed(const Grid& grid, Pose pose, const Config& cfg, Velocity previous,
                       Velocity& requested, double measured, double age, double dt, std::string& why) {
  why.clear();
  // 新扫描到达时地图龄期会周期性降到零。仅按此刻余量加速，下一控制帧可能
  // 已来不及在同一包络内减速。按最老可用地图为候选速度预留一个控制周期；
  // 真实速度、前条命令和当前地图龄期仍须独立通过下面的硬制动检验。
  Config preview = cfg;
  preview.reaction_time += std::clamp(dt, 0., 2 / cfg.control_frequency);
  auto admissible = [&](Velocity candidate) {
    return safelyStoppable(grid, pose, cfg, previous, candidate, measured, age) &&
           safelyStoppable(grid, pose, preview, {}, candidate, 0., cfg.scan_timeout);
  };
  if (admissible(requested))
    return true;
  // 之前的命令、里程计实测速度和地图龄期始终参与验证。不能靠把候选速度设为零，
  // 假定正在行驶的车能瞬间停车。二分只在满足加减速度限制的命令区间内进行。
  double low = std::max(0., previous.linear - cfg.brake_deceleration * dt);
  double high = requested.linear;
  Velocity slower{low, requested.angular};
  if (low > high || !safelyStoppable(grid, pose, cfg, previous, slower, measured, age)) {
    if (!grid.clearFootprint(pose.p))
      why = "当前定位足迹已有障碍或未知格";
    else if (measured < -0.005)
      why = "里程计检测到未规划的倒退";
    else
      why = "以当前速度和地图龄期无法验证安全制动";
    return false;
  }
  for (int i = 0; i < 8; ++i) {
    slower.linear = (low + high) / 2;
    if (admissible(slower))
      low = slower.linear;
    else
      high = slower.linear;
  }
  requested.linear = low;
  return true;
}
// 先把雷达点变到车头方向检查前方净距，再将前视点的角度误差换算为限幅速度。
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
  // SLAM 在停车后仍会细化航向。控制死区小于状态机的停靠门限，避免卡在验收边界。
  const double yaw_deadband = c.goal_yaw_tolerance * (c.use_slam ? .5 : 1.);
  if (at_goal && (!guide.final_yaw || std::abs(error) <= yaw_deadband))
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
                                      std::clamp(1 - std::abs(error) / c.tracking_turn_angle, 0., 1.);
  const double w =
      std::clamp(c.tracking_heading_gain * error, -c.max_angular_velocity, c.max_angular_velocity);
  dt = std::clamp(dt, 0., 2 / c.control_frequency);
  return {{std::clamp(wanted, previous.linear - c.brake_deceleration * dt,
                      previous.linear + c.linear_acceleration * dt),
           std::clamp(w, previous.angular - c.angular_acceleration * dt,
                      previous.angular + c.angular_acceleration * dt)},
          false};
}
}  // namespace ae
