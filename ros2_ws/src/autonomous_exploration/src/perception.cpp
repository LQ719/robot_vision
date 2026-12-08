#include "autonomous_exploration/perception.hpp"
#include <chrono>
namespace ae {
namespace {
int bin(double angle) {
  int b = static_cast<int>(std::floor((wrap(angle) + pi) / (2 * pi) * 16));
  return std::clamp(b, 0, 15);
}
int bitCount(std::uint16_t x) {
  int n = 0;
  while (x) {
    n += x & 1U;
    x >>= 1U;
  }
  return n;
}
}  // namespace
// 在固定坐标系里将一圈扫描分成 16 个方向，记录量程、开口和已知自由方向以供重访匹配。
Signature signature(const Scan& scan, const Grid& grid, const Config& cfg) {
  Signature result;
  result.ranges.fill(-1);
  for (const auto& ray : scan.rays) {
    if (ray.echo == Echo::Invalid)
      continue;
    int b = bin(ray.angle);
    if (result.ranges[b] < 0)
      result.ranges[b] = ray.range;
    else
      result.ranges[b] = std::min(result.ranges[b], ray.range);
  }
  for (int b = 0; b < 16; ++b) {
    const double a = -pi + (b + 0.5) * 2 * pi / 16;
    if (result.ranges[b] > cfg.branch_depth)
      result.openings |= 1U << b;
    const Point p = along(scan.base.p, a,
                          std::max(cfg.node_min_distance, grid.footprint().radius + cfg.safety_margin));
    auto s = grid.at(grid.cell(p));
    if (s != Space::Unknown)
      result.known_mask |= 1U << b;
    if (s == Space::Free)
      result.free_mask |= 1U << b;
  }
  return result;
}
// 只在两次都有量测的方向上计算距离差，共同有效方向太少时拒绝匹配。
double signatureDifference(const Signature& a, const Signature& b) {
  double err = 0;
  int n = 0;
  for (int i = 0; i < 16; ++i)
    if (a.ranges[i] >= 0 && b.ranges[i] >= 0) {
      const double scale = std::max(0.4, std::max(a.ranges[i], b.ranges[i]));
      err += std::min(1., std::abs(a.ranges[i] - b.ranges[i]) / scale);
      ++n;
    }
  if (n < 8)
    return infinity;
  const double scan_error = err / n;
  const double openings = bitCount(a.openings ^ b.openings) / 16.0;
  const std::uint16_t shared = a.known_mask & b.known_mask;
  const int known = bitCount(shared);
  const double occupancy =
      known ? static_cast<double>(bitCount((a.free_mask ^ b.free_mask) & shared)) / known : 0.5;
  return 0.60 * scan_error + 0.25 * openings + 0.15 * occupancy;
}
// 每项归一到 [0,1]。射线遇到墙或第一层未知即停止；安全足迹与可达性由调用者硬筛。
// 将净空、可见范围和行驶代价放在同一候选观察点上比较。
static double observationQuality(const Grid& grid, Point p, const Config& cfg, double travel) {
  constexpr int directions = 16;
  double area = 0, mean_range = 0, unknown = 0, clearance = cfg.branch_range;
  std::array<bool, directions> open{};
  for (int k = 0; k < directions; ++k) {
    const double angle = 2 * pi * k / directions;
    double free_range = 0;
    for (double d = grid.resolution(); d <= cfg.branch_range; d += grid.resolution()) {
      const auto space = grid.at(grid.cell(along(p, angle, d)));
      if (space != Space::Free) {
        if (space == Space::Unknown)
          ++unknown;
        break;
      }
      free_range = d;
    }
    clearance = std::min(clearance, free_range);
    const double ratio = free_range / cfg.branch_range;
    area += ratio * ratio;
    mean_range += ratio;
    open[k] = free_range >= cfg.branch_depth;
  }
  int openings = 0;
  for (int k = 0; k < directions; ++k) openings += open[k] && !open[(k + directions - 1) % directions];
  const double d = clearance / cfg.branch_range;
  const double a = (area + cfg.range_weight * mean_range) / (directions * (1 + cfg.range_weight));
  const double i = (unknown / directions + cfg.entrance_weight * openings / (directions / 2.)) /
                   (1 + cfg.entrance_weight);
  const double l = travel / (cfg.observation_range + travel);
  return cfg.clearance_weight * d + cfg.visibility_weight * a + cfg.gain_weight * i -
         cfg.distance_weight * l;
}
// 在基座坐标原点周围构造极坐标截面。除了固定近截面，还在遮挡边缘的
// 远侧取截面，这样距离机器人两米的门不会被一米处的开阔空间掩盖。
// 按方位梳理光束并找有宽度的通道，在候选深度检查车身能否通过。
std::vector<Entrance> detectEntrances(const Scan& scan, const Grid& grid, const Config& cfg) {
  struct Beam {
    double angle, range;
    bool clear;
  };
  std::vector<Beam> beams;
  std::vector<Entrance> found;
  if (!scan.reliable)
    return found;
  for (const Ray& ray : scan.rays) {
    if (ray.echo != Echo::Invalid)
      beams.push_back(
          {bearing(scan.base.p, ray.end), distance(scan.base.p, ray.end), ray.echo == Echo::Clear});
  }
  if (beams.size() < 3)
    return found;
  std::sort(beams.begin(), beams.end(), [](auto a, auto b) { return a.angle < b.angle; });
  const int n = static_cast<int>(beams.size());
  const auto next = [n](int i) { return (i + 1) % n; };
  const auto gap = [&](int i, int j) {
    return std::fmod(beams[j].angle - beams[i].angle + 2 * pi, 2 * pi);
  };
  const double r = grid.resolution();
  const double width_min = grid.footprint().width + 2 * cfg.safety_margin;
  const double padding = grid.footprint().radius + cfg.safety_margin;
  std::vector<double> depths{cfg.branch_depth};
  for (int i = 0; i < n; ++i) {
    const auto& a = beams[i];
    const auto& b = beams[next(i)];
    const double depth = std::min(a.range, b.range) + r;
    if (gap(i, next(i)) <= cfg.max_blind_angle && std::abs(a.range - b.range) >= cfg.opening_jump &&
        depth < cfg.branch_range - padding)
      depths.push_back(std::max(depth, width_min / 2));
  }
  std::sort(depths.begin(), depths.end());
  double previous_depth = -infinity;
  for (double depth : depths) {
    if (depth - previous_depth < 2 * r)
      continue;
    previous_depth = depth;
    // 从一条短射线或角间隙后开始，跨过 ±π 的开口只会形成一个区间。
    int split = -1;
    for (int i = 0; i < n; ++i)
      if (beams[i].range <= depth || gap(i, next(i)) > cfg.max_blind_angle) {
        split = i;
        break;
      }
    if (split < 0)
      continue;
    int first = -1, last = -1;
    bool clear = false;
    auto finish = [&]() {
      if (first < 0)
        return;
      const int before = (first + n - 1) % n, after = next(last);
      const double span = gap(first, last);
      const bool shadow = std::abs(beams[before].range - beams[first].range) >= cfg.opening_jump ||
                          std::abs(beams[last].range - beams[after].range) >= cfg.opening_jump;
      const double width = 2 * depth * std::sin(std::min(span, pi) / 2);
      if ((shadow || clear) && width >= width_min) {
        const double angle = wrap(beams[first].angle + span / 2);
        const Point center = along(scan.base.p, angle, depth);
        const double nearest_node = cfg.node_min_distance + cfg.goal_position_tolerance;
        const double far =
            std::min(cfg.branch_range, std::max(nearest_node, depth + padding + nearest_node / 2));
        // A* 的目标在门后已经观测的安全格中。不能用仅门口中心安全来推断整车能穿过。
        const bool duplicate = std::any_of(found.begin(), found.end(), [&](const Entrance& e) {
          return std::abs(wrap(e.angle - angle)) < cfg.branch_angle &&
                 distance(e.center, center) < std::max(cfg.node_min_distance, width_min);
        });
        double best = -infinity;
        std::optional<Point> selected;
        for (double d = far; !duplicate && d >= std::max(nearest_node, depth + r) - 1e-9; d -= r) {
          Point goal = along(scan.base.p, angle, d);
          if (!grid.line(scan.base.p, goal))
            continue;
          const double score = observationQuality(grid, goal, cfg, d);
          if (score > best) {
            best = score;
            selected = goal;
          }
        }
        if (selected)
          found.push_back({center, *selected, angle, width});
      }
      first = last = -1;
      clear = false;
    };
    int i = next(split);
    for (int k = 0; k < n; ++k, i = next(i)) {
      if (beams[i].range <= depth) {
        finish();
        continue;
      }
      if (last >= 0 && gap(last, i) > cfg.max_blind_angle)
        finish();
      if (first < 0)
        first = i;
      last = i;
      clear = clear || beams[i].clear;
    }
    finish();
  }
  std::sort(found.begin(), found.end(), [](const auto& a, const auto& b) { return a.angle > b.angle; });
  return found;
}

// 只从候选停靠点沿已知自由空间查看第一层未知格，不能穿过墙体计算收益。
// 以一格深的扇带面积近似潜在增益，用于区分进入遮挡区和重走已全见的通道。
// 从候选位置向不同方向采样，估计可观察的未知区域，供观察点和前沿排序。
double visibleGain(const Grid& grid, Point view, const Config& cfg) {
  constexpr int directions = 64;
  double area = 0;
  for (int k = 0; k < directions; ++k) {
    const double angle = 2 * pi * k / directions;
    for (double d = grid.resolution(); d <= cfg.lidar_max_range; d += grid.resolution() * .8) {
      const auto s = grid.at(grid.cell(along(view, angle, d)));
      if (s == Space::Free)
        continue;
      if (s == Space::Unknown)
        area += 2 * pi * d * grid.resolution() / directions;
      break;
    }
  }
  return area;
}
// 先计算从当前位姿可达的栅格，再给候选观察点打分，避免选到隔墙位置。
std::optional<Point> findObservation(const Grid& grid, const Scan& scan, const Config& cfg,
                                     const std::vector<double>& costs) {
  if (!grid.clearFootprint(scan.base.p))
    return {};
  double best = -infinity;
  std::optional<Point> selected;
  const auto begin = std::chrono::steady_clock::now();
  int considered = 0;
  const int ring_count = 4, directions = std::max(4, cfg.observation_samples / ring_count);
  for (int ring = 0; ring <= ring_count; ++ring) {
    const int count = ring ? directions : 1;
    for (int i = 0; i < count && considered < cfg.observation_samples; ++i, ++considered) {
      if (std::chrono::duration<double>(std::chrono::steady_clock::now() - begin).count() >
          cfg.observation_timeout)
        return selected;
      Point p = ring ? along(scan.base.p, 2 * pi * i / count, cfg.observation_range * ring / ring_count)
                     : scan.base.p;
      Cell c = grid.cell(p);
      if (!grid.safe(c))
        continue;
      const double cost = costs[grid.index(c)];
      if (!std::isfinite(cost))
        continue;
      if (!grid.clearFootprint(p) || !grid.clearSegment(grid.point(c), p))
        continue;
      const double score = observationQuality(grid, p, cfg, cost + distance(grid.point(c), p));
      if (score > best) {
        best = score;
        selected = p;
      }
    }
  }
  return selected;
}
}  // namespace ae
