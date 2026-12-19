#include <chrono>
#include "autonomous_exploration/explorer.hpp"

namespace ae {
namespace {
// 用可互相补充的相机站位覆盖可达自由区，隔墙的近邻位置要分别判断。
// 选站依据当前占据图与实测位姿。
// 每次优先选能覆盖最多尚未覆盖采样格的站点，之后只更新从该处可见的格子。
std::vector<Point> stations(const Grid& grid, Point origin, const Config& cfg,
                            std::vector<Point> result = {}) {
  const auto travel = travelCosts(grid, origin);
  const int stride = std::max(1, static_cast<int>(std::round(0.35 / grid.resolution())));
  const auto sample_radius = std::ceil(cfg.visual_station_radius / (stride * grid.resolution()));
  const int radius = static_cast<int>(std::min(sample_radius, double(std::max(grid.width(), grid.height()) / stride + 1)));
  std::vector<Cell> cells;
  std::vector<int> lookup(grid.count(), -1);
  for (int y = 0; y < grid.height(); y += stride)
    for (int x = 0; x < grid.width(); x += stride) {
      const Cell c{x, y};
      if (std::isfinite(travel[grid.index(c)]) && grid.safe(c)) {
        lookup[grid.index(c)] = static_cast<int>(cells.size());
        cells.push_back(c);
      }
    }
  std::vector<std::vector<int>> neighbors(cells.size());
  for (std::size_t i = 0; i < cells.size(); ++i) {
    const auto p = grid.point(cells[i]);
    for (int y = -radius; y <= radius; ++y)
      for (int x = -radius; x <= radius; ++x) {
        const Cell c{cells[i].x + x * stride, cells[i].y + y * stride};
        if (!grid.contains(c) || lookup[grid.index(c)] < 0)
          continue;
        const auto q = grid.point(c);
        if (distance(p, q) <= cfg.visual_station_radius && grid.line(p, q, false))
          neighbors[i].push_back(lookup[grid.index(c)]);
      }
  }
  std::vector<bool> covered(cells.size());
  // 已有桌面补拍站可同时覆盖可见地面，先扣除其覆盖再计算新增收益。
  for (Point site : result)
    for (std::size_t j = 0; j < cells.size(); ++j) {
      const auto p = grid.point(cells[j]);
      if (distance(site, p) <= cfg.visual_station_radius && grid.line(site, p, false))
        covered[j] = true;
    }
  while (static_cast<int>(result.size()) < cfg.visual_station_limit) {
    int best = -1;
    double best_score = 0;
    for (std::size_t i = 0; i < cells.size(); ++i) {
      // 相邻的自由格可能只在墙角多看到几个样本，不需要在同一侧再转一整圈。
      const auto candidate = grid.point(cells[i]);
      if (std::any_of(result.begin(), result.end(), [&](Point site) {
            return distance(candidate, site) < .5 * cfg.visual_station_radius &&
                   grid.line(candidate, site, false);
          })) continue;
      // 即使在窄道里，新增可见地面也要足够多，才值得停下来环视一圈。
      const auto gain = std::count_if(neighbors[i].begin(), neighbors[i].end(),
                                      [&](int j) { return !covered[j]; });
      if (gain < 3)
        continue;
      const double score = gain + (grid.comfortable(cells[i]) ? 0.8 : 0.0);
      if (score > best_score) {
        best = static_cast<int>(i);
        best_score = score;
      }
    }
    if (best < 0)
      break;
    result.push_back(grid.point(cells[best]));
    for (int j : neighbors[best])
      covered[j] = true;
  }
  return result;
}

bool nearAny(Point p, const std::vector<Point>& sites, double separation) {
  return std::any_of(sites.begin(), sites.end(), [=](Point q) { return distance(p, q) < separation; });
}

// 已计划的地面环视也能看向桌面。只补可通视且方位不同的视角，避免绕桌逐扇区补拍。
std::vector<Point> tableStations(const Grid& grid, Point origin, const Config& cfg,
                                 const std::vector<Point>& tables, const std::vector<Point>& sweeps,
                                 int budget) {
  const auto travel = travelCosts(grid, origin);
  std::vector<Point> result;
  constexpr int directions = 24, views = 3;
  constexpr double separation = pi / 4;
  for (const Point centre : tables) {
    std::vector<double> angles;
    auto gap = [&](double a) {
      double d = pi;
      for (double b : angles) d = std::min(d, std::abs(wrap(a - b)));
      return d;
    };
    auto visible = [&](Point q) {
      const double range = distance(q, centre) / cfg.visual_table_range;
      const double a = std::atan2(q.y - centre.y, q.x - centre.x);
      const Cell c = grid.cell(q);
      return range >= .77 && range <= 1.26 && grid.safe(c) &&
             std::isfinite(travel[grid.index(c)]) && grid.line(q, along(centre, a, .40), false);
    };
    auto count = [&](Point q) {
      const double a = std::atan2(q.y - centre.y, q.x - centre.x);
      if (visible(q) && gap(a) >= separation) angles.push_back(a);
    };
    for (Point q : sweeps) count(q);
    for (Point q : result) count(q);
    while (static_cast<int>(angles.size()) < views && static_cast<int>(result.size()) < budget) {
      double score = -infinity;
      std::optional<Point> best;
      for (int i = 0; i < directions; ++i) {
        for (double scale : {1., .89, 1.12, .78, 1.25}) {
          const Cell c = grid.cell(along(centre, 2 * pi * i / directions, scale * cfg.visual_table_range));
          if (!grid.safe(c)) continue;
          const Point q = grid.point(c);
          const double a = std::atan2(q.y - centre.y, q.x - centre.x);
          const double diversity = gap(a);
          if (diversity < separation || nearAny(q, sweeps, .65) || nearAny(q, result, .70) ||
              !visible(q)) continue;
          // 视差优先，其次考虑曝光距离、净空和到站代价。
          const double value = diversity - 1.8 * std::abs(scale - 1.) -
                               (grid.comfortable(c) ? 0. : .22) - .025 * travel[grid.index(c)];
          if (value > score) {
            score = value;
            best = q;
          }
        }
      }
      if (!best) break;
      result.push_back(*best);
      count(*best);
    }
  }
  return result;
}

// 用膨胀栅格的真实通行代价为站位排序，固定当前位置和返航点。仅在增站时
// 做一次有界的 2-opt。大地图、断开的站点或超时均回退到逐站选最近可达点。
bool canOrder(const Grid& grid, std::size_t n) {
  return n > 0 && n <= 24 && grid.count() <= static_cast<int>(1000000 / (n + 1));
}

bool optimizeOrder(const Grid& grid, Point origin, Point home, std::vector<Point>& sites) {
  if (!canOrder(grid, sites.size()) || sites.size() < 2) return false;
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(140);
  std::vector<Point> points{origin};
  points.insert(points.end(), sites.begin(), sites.end());
  points.push_back(home);
  const std::size_t n = points.size();
  std::vector<std::vector<double>> d(n, std::vector<double>(n));
  for (std::size_t i = 0; i + 1 < n; ++i) {
    if (std::chrono::steady_clock::now() >= deadline) return false;
    const auto cost = travelCosts(grid, points[i]);
    for (std::size_t j = i + 1; j < n; ++j) {
      const Cell c = grid.cell(points[j]);
      if (!grid.contains(c) || !std::isfinite(cost[grid.index(c)])) return false;
      d[i][j] = d[j][i] = cost[grid.index(c)];
    }
  }
  std::vector<std::size_t> order(n), best;
  double min_cost = infinity;
  // 逐个试选首站，既能避开门洞两侧的来回折返，也不会把终点固定在离家最远的一端。
  for (std::size_t first = 1; first + 1 < n; ++first) {
    if (std::chrono::steady_clock::now() >= deadline) return false;
    for (std::size_t i = 0; i < n; ++i) order[i] = i;
    std::swap(order[1], order[first]);
    for (std::size_t i = 2; i + 1 < n; ++i) {
      const auto& row = d[order[i - 1]];
      auto next = std::min_element(order.begin() + i, order.end() - 1,
                                   [&](auto a, auto b) { return row[a] < row[b]; });
      std::iter_swap(order.begin() + i, next);
    }
    for (std::size_t pass = 0; pass < n; ++pass) {
      bool improved = false;
      for (std::size_t i = 1; i + 2 < n; ++i) {
        for (std::size_t j = i + 1; j + 1 < n; ++j) {
          const auto a = order[i - 1], b = order[i], c = order[j], e = order[j + 1];
          if (d[a][c] + d[b][e] + grid.resolution() < d[a][b] + d[c][e]) {
            std::reverse(order.begin() + i, order.begin() + j + 1);
            improved = true;
          }
        }
      }
      if (!improved) break;
    }
    double cost = 0.;
    for (std::size_t i = 1; i < n; ++i) cost += d[order[i - 1]][order[i]];
    if (cost < min_cost) {
      best = order;
      min_cost = cost;
    }
  }
  for (std::size_t i = 0; i < sites.size(); ++i) sites[i] = points[best[i + 1]];
  return true;
}
}  // namespace

// 完成导航探索后根据任务配置决定是否补拍，保留后续返航流程。
void Explorer::surveyOrHome(double now) {
  if (cfg_.visual_survey && !visual_started_ && partial_reason_.empty()) {
    visual_started_ = true;
    visual_pending_.clear();
    nextVisualStation(now);
    return;
  }
  dispatch(returnPose().p, Motion::Home, now);
}

// 将新发现桌子的站点与待拍和已拍位置去重，再从当前可达站点中选择下一站。
void Explorer::nextVisualStation(double now) {
  visual_turning_ = false;
  guidance_ = {};
  std::vector<Point> newly_seen;
  for (const auto centre : visual_surfaces_)
    if (!nearAny(centre, surveyed_surfaces_, 0.60)) {
      surveyed_surfaces_.push_back(centre);
      newly_seen.push_back(centre);
    }
  const int budget = cfg_.visual_station_limit - stats_.visual_stations - stats_.visual_skipped -
                     static_cast<int>(visual_pending_.size());
  const bool initial = !stats_.visual_stations && !stats_.visual_skipped;
  bool changed = initial;
  if (budget > 0 && !newly_seen.empty()) {
    auto existing = visual_sweeps_;
    existing.insert(existing.end(), visual_pending_.begin(), visual_pending_.end());
    const auto extra = tableStations(*grid_, scan_.base.p, cfg_, newly_seen, existing, budget);
    changed |= !extra.empty();
    visual_pending_.insert(visual_pending_.end(), extra.begin(), extra.end());
  }
  if (initial)
    visual_pending_ = stations(*grid_, scan_.base.p, cfg_, std::move(visual_pending_));
  if (!visual_pending_.empty()) {
    // 仅在本轮确实完成排序时沿用顺序。超时、旧快照恢复或地图大幅校正后，
    // 即使剩余站数降至排序阈值内，也要逐站选最近可达点。
    if (changed)
      visual_ordered_ = optimizeOrder(*grid_, scan_.base.p, returnPose().p, visual_pending_);
    const auto costs = travelCosts(*grid_, scan_.base.p);
    auto best = visual_pending_.end();
    double cost = infinity;
    for (auto it = visual_pending_.begin(); it != visual_pending_.end(); ++it) {
      const Cell c = grid_->cell(*it);
      if (grid_->contains(c) && grid_->clearFootprint(*it) && costs[grid_->index(c)] < cost) {
        cost = costs[grid_->index(c)];
        best = it;
        if (visual_ordered_ && it == visual_pending_.begin()) break;
      }
    }
    if (best != visual_pending_.end()) {
      if (best != visual_pending_.begin()) visual_ordered_ = false;
      const auto target = *best;
      visual_pending_.erase(best);
      dispatch(target, Motion::Visual, now);
      return;
    }
  }
  stats_.visual_skipped += static_cast<int>(visual_pending_.size());
  visual_pending_.clear();
  last_map_progress_ = now;
  dispatch(returnPose().p, Motion::Home, now);
}

// 到站后根据连续扫描的实测航向累加转角，完成一圈再换站。
void Explorer::visualTick(double now) {
  if (!visual_turning_) {
    motionTick(now);
    return;
  }
  if (!grid_->clearFootprint(scan_.base.p)) {
    failed(now, "视觉观察站不再满足转动安全足迹");
    return;
  }
  if (cfg_.use_slam && distance(scan_.base.p, target_) > cfg_.goal_position_tolerance) {
    // 站位确实已改变。回到路径规划，重新抵达后从零环视。
    visual_turning_ = false;
    visual_swept_ = 0;
    arrival_min_travel_ = scan_.local->distance +
        std::min(distance(scan_.base.p,target_) - cfg_.goal_position_tolerance, cfg_.trajectory_spacing);
    invalidateRoute(false);
    return;
  }
  if (scan_.stamp > visual_stamp_) {
    // 只有连续里程计的实际转动才计入补拍。校正后的地图航向仍负责控制。
    const double yaw = scan_.local ? scan_.local->pose.yaw : scan_.base.yaw;
    const double turn = wrap(yaw - visual_yaw_);
    visual_swept_ += turn;
    if (turn > 0.003)
      visual_progress_ = now;
    // 每版新图最多复核一次原地环视。仅在到站后没有平移、站位与安全足迹
    // 均已复核时，才用真实扫描更新累计偏差的起点。ingest 仍先检查单帧
    // 跳变与累计偏差，等待校正期间不会进入此处。保留实际转角与原站位。
    if (cfg_.use_slam && scan_.local && reference_scan_ && turn > 0.003 &&
        grid_->stamp() > reference_scan_->stamp && scan_.stamp > grid_->stamp() &&
        scan_.local->distance - visual_start_distance_ <= .001 &&
        distance(scan_.base.p, target_) < .5 * cfg_.correction_distance) {
      reference_scan_->stamp = scan_.stamp;
      reference_scan_->base = scan_.base;
      reference_scan_->local = scan_.local;
    }
    visual_yaw_ = yaw;
    visual_stamp_ = scan_.stamp;
  }
  if (visual_swept_ >= visual_turn_goal_) {
    ++stats_.visual_stations;
    visual_sweeps_.push_back(scan_.base.p);
    nextVisualStation(now);
    return;
  }
  if (now - visual_progress_ > cfg_.progress_timeout) {
    failed(now, "视觉观察站转向未取得进展");
    return;
  }
  // 环视的每一小步转向仍走常规位置控制、足迹扫掠和速度保护。
  guidance_ = {true, scan_.base.p, 0, wrap(scan_.base.yaw + 0.55), cfg_.goal_position_tolerance};
}
}  // namespace ae
