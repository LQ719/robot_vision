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
// 在基座坐标原点周围构造极坐标截面。除了固定近截面，还在遮挡边缘的
// 远侧取截面，这样距离机器人两米的门不会被一米处的开阔空间掩盖。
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
        for (double d = far; d >= std::max(nearest_node, depth + r) - 1e-9; d -= r) {
          Point goal = along(scan.base.p, angle, d);
          if (!grid.line(scan.base.p, goal))
            continue;
          const bool duplicate = std::any_of(found.begin(), found.end(), [&](const Entrance& e) {
            return std::abs(wrap(e.angle - angle)) < cfg.branch_angle &&
                   distance(e.center, center) < std::max(cfg.node_min_distance, width_min);
          });
          if (!duplicate)
            found.push_back({center, goal, angle, width});
          break;
        }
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
      double visible = 0, range = 0, gain = 0, clearance = infinity;
      std::array<bool, 16> open{};
      int openings = 0;
      for (int k = 0; k < 16; ++k) {
        double a = 2 * pi * k / 16, free_distance = 0;
        for (double d = grid.resolution(); d <= cfg.branch_range; d += grid.resolution()) {
          auto s = grid.at(grid.cell(along(p, a, d)));
          if (s == Space::Occupied)
            break;
          if (s == Space::Unknown) {
            gain += 1;
            break;
          }
          free_distance = d;
        }
        visible += free_distance * free_distance;
        range += free_distance;
        clearance = std::min(clearance, free_distance);
        open[k] = free_distance >= cfg.branch_depth;
      }
      for (int k = 0; k < 16; ++k)
        openings += open[k] && !open[(k + 15) % 16];
      if (!openings && open[0])
        openings = 1;
      const double score = cfg.clearance_weight * clearance + cfg.visibility_weight * visible / 16 +
                           cfg.range_weight * range / 16 + cfg.entrance_weight * openings / 16 +
                           cfg.gain_weight * gain / 16 - cfg.distance_weight * cost;
      if (score > best) {
        best = score;
        selected = p;
      }
    }
  }
  return selected;
}
}  // namespace ae
