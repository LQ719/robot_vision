#include "profile.hpp"
#include "autonomous_exploration/grid.hpp"
#include <fstream>
#include <iomanip>
#include <yaml-cpp/yaml.h>
namespace ae {
// 把车体外接圆和安全余量换算成栅格偏移核，后续可快速判断某个格心能否容纳整车。
Grid::Grid(const Config& cfg, Footprint body, Point first)
    : Grid(cfg, body, cfg.map_cells, cfg.map_cells, cfg.map_resolution) {
  const double r = resolution();
  if ((body.radius + cfg.safety_margin) * 4 > width() * r)
    throw std::invalid_argument("足迹超出地图适用范围");
  origin_ = {std::floor(first.x / r) * r - width() * r / 2,
             std::floor(first.y / r) * r - height() * r / 2};
  votes_.assign(count(), 0);
}

Grid::Grid(const Config& cfg, Footprint body, int w, int h, double r)
    : cfg_(cfg), body_(body), width_(w), height_(h) {
  cfg_.validate();
  body_.validate();
  const double radius = body.radius + cfg.safety_margin;
  if (!std::isfinite(r) || r < .00999999 || r > .5 || radius / r > 100 ||
      w < 1 || h < 1 || w > cfg.map_max_cells || h > cfg.map_max_cells)
    throw std::invalid_argument("地图尺寸、分辨率或足迹超出适用范围");
  cfg_.map_resolution = r;
  odds_.assign(count(), 0);
  free_cover_.assign(count(), 0);
  const int n = static_cast<int>(std::ceil(radius / r + 0.5));
  for (int y = -n; y <= n; ++y)
    for (int x = -n; x <= n; ++x) {
      // 将障碍格看成完整方块；与安全圆相交的每一格都必须有自由证据。
      if (std::hypot(std::max(0.0, std::abs(x) - 0.5), std::max(0.0, std::abs(y) - 0.5)) * r <= radius)
        kernel_.push_back({x, y});
    }
}
// 先覆盖这次扫描需要的范围再投射，扩图时同时平移旧数据的索引，使同一世界坐标仍对应原证据。
void Grid::expandFor(const Scan& scan) {
  int min_x = 0, min_y = 0, max_x = width() - 1, max_y = height() - 1;
  for (const auto& ray : scan.rays) {
    if (ray.echo == Echo::Invalid)
      continue;
    for (const Point p : {ray.origin, ray.end}) {
      if (!std::isfinite(p.x) || !std::isfinite(p.y))
        continue;
      const Cell c = cell(p);
      min_x = std::min(min_x, c.x);
      min_y = std::min(min_y, c.y);
      max_x = std::max(max_x, c.x);
      max_y = std::max(max_y, c.y);
    }
  }
  const int required = std::max(max_x - min_x + 1, max_y - min_y + 1);
  if (required <= width())
    return;
  int next_size = width();
  while (next_size < required && next_size < cfg_.map_max_cells)
    next_size = std::min(cfg_.map_max_cells, next_size * 2);
  if (next_size == width())
    return;

  // 保留旧地图的所有世界坐标，优先让本帧两端全部进入新地图。
  // 达到上限时仍保留旧图，实际出界由 cast() 设置截断标记。
  const int added = next_size - width();
  auto offset = [&](int low, int high) {
    const int lower = std::max(0, -low);
    const int upper = std::min(added, next_size - 1 - high);
    return lower <= upper ? std::clamp(added / 2, lower, upper) : std::clamp(added / 2, 0, added);
  };
  const int shift_x = offset(min_x, max_x), shift_y = offset(min_y, max_y);
  const int old_size = width();
  const std::size_t new_count = static_cast<std::size_t>(next_size) * next_size;
  std::vector<std::int8_t> odds(new_count, 0), votes(new_count, 0);
  std::vector<int> coverage(new_count, 0);
  for (int y = 0; y < old_size; ++y) {
    for (int x = 0; x < old_size; ++x) {
      const int old_index = y * old_size + x;
      const int nx = x + shift_x, ny = y + shift_y;
      odds[ny * next_size + nx] = odds_[old_index];
      if (classify(odds_[old_index]) != Space::Free)
        continue;
      // 新边界附近的覆盖计数也必须包含旧图中的自由格。
      for (const Cell k : kernel_) {
        const int tx = nx + k.x, ty = ny + k.y;
        if (tx >= 0 && ty >= 0 && tx < next_size && ty < next_size)
          ++coverage[ty * next_size + tx];
      }
    }
  }
  origin_.x -= shift_x * resolution();
  origin_.y -= shift_y * resolution();
  width_ = height_ = next_size;
  odds_.swap(odds);
  votes_.swap(votes);
  free_cover_.swap(coverage);
  ++revision_;
}
// 原点是地图边界。向下取整后，负方向和正方向的点都按所在格归类。
Point Grid::local(Point p) const {
  if (yaw_ == 0) return p;
  return transform({origin_, -yaw_}, {p.x - origin_.x, p.y - origin_.y});
}
Cell Grid::cell(Point p) const { return localCell(local(p)); }
Point Grid::point(Cell c) const {
  const auto p = localPoint(c);
  if (yaw_ == 0) return p;
  return transform({origin_, yaw_}, {p.x - origin_.x, p.y - origin_.y});
}
Cell Grid::localCell(Point p) const {
  if (!std::isfinite(p.x) || !std::isfinite(p.y))
    return {-1, -1};
  auto axis = [this](double d) {
    return static_cast<int>(std::floor(std::clamp(d / resolution(), -1e8, 1e8)));
  };
  return {axis(p.x - origin_.x), axis(p.y - origin_.y)};
}
Point Grid::localPoint(Cell c) const {
  return {origin_.x + (c.x + 0.5) * resolution(), origin_.y + (c.y + 0.5) * resolution()};
}
Space Grid::classify(int v) const {
  return v < 0 ? Space::Free : (v > 0 ? Space::Occupied : Space::Unknown);
}
Space Grid::at(Cell c) const { return contains(c) ? classify(odds_[index(c)]) : Space::Unknown; }
bool Grid::safe(Cell c) const {
  return contains(c) && free_cover_[index(c)] == static_cast<int>(kernel_.size());
}
// 软代价只在硬约束之外生效。在贴墙且尚有其他可选路线时，优先选更靠通道中央的格。
bool Grid::comfortable(Cell c) const {
  for (Cell o : std::array<Cell, 4>{{{2, 0}, {-2, 0}, {0, 2}, {0, -2}}})
    if (!safe({c.x + o.x, c.y + o.y}))
      return false;
  return safe(c);
}
// 当前位姿可落在格子任意位置，用圆与邻近完整方格的距离核查实际足迹。
bool Grid::clearFootprint(Point p) const {
  p = local(p);
  const double radius = body_.radius + cfg_.safety_margin, r = resolution();
  const Cell lo = localCell({p.x - radius, p.y - radius}), hi = localCell({p.x + radius, p.y + radius});
  if (!contains(lo) || !contains(hi))
    return false;
  for (int y = lo.y; y <= hi.y; ++y)
    for (int x = lo.x; x <= hi.x; ++x) {
      if (at({x, y}) == Space::Free)
        continue;
      Point center = localPoint({x, y});
      const double dx = std::max(0., std::abs(center.x - p.x) - r / 2);
      const double dy = std::max(0., std::abs(center.y - p.y) - r / 2);
      if (dx * dx + dy * dy <= radius * radius)
        return false;
    }
  return true;
}
// 将沿线运动视为圆盘扫过一段线段，核查包围框内每个未知或占据方格。
bool Grid::clearSegment(Point from, Point to, double extra_radius) const {
  from = local(from);
  to = local(to);
  if (!std::isfinite(from.x) || !std::isfinite(from.y) || !std::isfinite(to.x) ||
      !std::isfinite(to.y) || !std::isfinite(extra_radius) || extra_radius < 0)
    return false;
  const double radius = body_.radius + cfg_.safety_margin + extra_radius, r = resolution();
  const Cell lo = localCell({std::min(from.x, to.x) - radius, std::min(from.y, to.y) - radius});
  const Cell hi = localCell({std::max(from.x, to.x) + radius, std::max(from.y, to.y) + radius});
  if (!contains(lo) || !contains(hi))
    return false;
  const double vx = to.x - from.x, vy = to.y - from.y, length2 = vx * vx + vy * vy;
  auto pointSegment2 = [&](Point p) {
    const double t = length2 > 0 ? std::clamp(((p.x - from.x) * vx + (p.y - from.y) * vy) / length2,
                                               0., 1.)
                                 : 0.;
    const double dx = p.x - (from.x + t * vx), dy = p.y - (from.y + t * vy);
    return dx * dx + dy * dy;
  };
  for (int y = lo.y; y <= hi.y; ++y) {
    for (int x = lo.x; x <= hi.x; ++x) {
      if (at({x, y}) == Space::Free)
        continue;
      const Point c = localPoint({x, y});
      const double x0 = c.x - r / 2, x1 = c.x + r / 2, y0 = c.y - r / 2, y1 = c.y + r / 2;
      auto endpoint2 = [&](Point p) {
        const double dx = std::max({x0 - p.x, 0., p.x - x1});
        const double dy = std::max({y0 - p.y, 0., p.y - y1});
        return dx * dx + dy * dy;
      };
      // 线段穿过方格时距离为零；否则最短距离位于端点或四个格角。
      double enter = 0, exit = 1;
      auto clip = [&](double p, double d, double low, double high) {
        if (d == 0)
          return p >= low && p <= high;
        double a = (low - p) / d, b = (high - p) / d;
        if (a > b)
          std::swap(a, b);
        enter = std::max(enter, a);
        exit = std::min(exit, b);
        return enter <= exit;
      };
      if (clip(from.x, vx, x0, x1) && clip(from.y, vy, y0, y1))
        return false;
      const double nearest = std::min({endpoint2(from), endpoint2(to), pointSegment2({x0, y0}),
                                       pointSegment2({x0, y1}), pointSegment2({x1, y0}),
                                       pointSegment2({x1, y1})});
      if (nearest <= radius * radius + 1e-12)
        return false;
    }
  }
  return true;
}
bool Grid::safeDeparture(Point from, Point to) const {
  from = local(from);
  to = local(to);
  // 只接到邻格。用覆盖两端圆盘的轴对齐包络检查整个短位移，
  // 在起点靠近格界而所属格心不安全时也能给出可验证的出发段。
  if (distance(from, to) > 2 * resolution())
    return false;
  const double radius = body_.radius + cfg_.safety_margin, r = resolution();
  double x0 = std::min(from.x, to.x), x1 = std::max(from.x, to.x);
  double y0 = std::min(from.y, to.y), y1 = std::max(from.y, to.y);
  Cell lo = localCell({x0 - radius, y0 - radius}), hi = localCell({x1 + radius, y1 + radius});
  if (!contains(lo) || !contains(hi))
    return false;
  for (int y = lo.y; y <= hi.y; ++y)
    for (int x = lo.x; x <= hi.x; ++x) {
      if (at({x, y}) == Space::Free)
        continue;
      Point c = localPoint({x, y});
      double dx = std::max({x0 - c.x - r / 2, c.x - r / 2 - x1, 0.});
      double dy = std::max({y0 - c.y - r / 2, c.y - r / 2 - y1, 0.});
      if (dx * dx + dy * dy <= radius * radius)
        return false;
    }
  return true;
}
// 走对角线还要验证两个正交邻格，避免在格点处抄近路。
bool Grid::step(Cell a, Cell b) const {
  if (!safe(a) || !safe(b) || std::abs(a.x - b.x) > 1 || std::abs(a.y - b.y) > 1)
    return false;
  return a.x == b.x || a.y == b.y || (safe({a.x, b.y}) && safe({b.x, a.y}));
}
bool Grid::line(Point from, Point to, bool inflated) const {
  return traceLine(from, to, inflated, false);
}
bool Grid::seesUnknown(Point from, Cell unknown) const {
  return contains(unknown) && at(unknown) == Space::Unknown &&
         traceLine(from, point(unknown), false, true);
}
// 按下一条横、纵格线的交点向前走。恰好穿过格角时，两侧格也会影响可视或可行判定。
bool Grid::traceLine(Point from, Point to, bool inflated, bool allow_unknown_end) const {
  // 遍历线段实际穿过的格子。恰过格角时同时检查两个侧格，避免抄近路切墙角。
  const auto world_from = from, world_to = to;
  from = local(from);
  to = local(to);
  Cell a = localCell(from), b = localCell(to);
  const auto pass = [&](Cell c) {
    return inflated ? safe(c) : (at(c) == Space::Free || (allow_unknown_end && c == b));
  };
  if (!pass(a) || !pass(b))
    return false;
  const double dx = to.x - from.x, dy = to.y - from.y, r = resolution();
  const int sx = (dx > 0) - (dx < 0), sy = (dy > 0) - (dy < 0);
  const double tx = sx ? r / std::abs(dx) : infinity, ty = sy ? r / std::abs(dy) : infinity;
  double vx = sx ? (origin_.x + (a.x + (sx > 0)) * r - from.x) / dx : infinity;
  double vy = sy ? (origin_.y + (a.y + (sy > 0)) * r - from.y) / dy : infinity;
  while (!(a == b)) {
    if (a.x == b.x) {
      a.y += sy;
      vy += ty;
    } else if (a.y == b.y) {
      a.x += sx;
      vx += tx;
    } else if (std::abs(vx - vy) < 1e-10) {
      if (!pass({a.x + sx, a.y}) || !pass({a.x, a.y + sy}))
        return false;
      a.x += sx;
      a.y += sy;
      vx += tx;
      vy += ty;
    } else if (vx < vy) {
      a.x += sx;
      vx += tx;
    } else {
      a.y += sy;
      vy += ty;
    }
    if (!pass(a))
      return false;
  }
  return !inflated || clearSegment(world_from, world_to);
}
int Grid::unknownNear(Point center, double radius) const {
  const Cell c = cell(center);
  const int extent = static_cast<int>(std::ceil(radius / resolution()));
  int count = 0;
  for (int y = -extent; y <= extent; ++y)
    for (int x = -extent; x <= extent; ++x)
      if ((x * x + y * y) * resolution() * resolution() <= radius * radius &&
          at({c.x + x, c.y + y}) == Space::Unknown)
        ++count;
  return count;
}
// 同一帧的一格只记一次票，命中优先于穿过，避免密集光束把墙反复冲成自由格。
void Grid::vote(Cell c, bool hit) {
  const int i = index(c);
  if (!votes_[i])
    touched_.push_back(i);
  if (hit || !votes_[i])
    votes_[i] = hit ? 2 : 1;
}
// 证据发生分类变化才更新已知格数和周围的足迹覆盖计数。
void Grid::apply(int i, int inc) {
  const auto before = classify(odds_[i]);
  odds_[i] =
      static_cast<std::int8_t>(std::clamp(odds_[i] + inc, -cfg_.evidence_limit, cfg_.evidence_limit));
  const auto after = classify(odds_[i]);
  if (before == after)
    return;
  known_ += (before == Space::Unknown) - (after == Space::Unknown);
  const int delta = (after == Space::Free) - (before == Space::Free);
  if (delta) {
    const Cell c = cell(i);
    for (Cell k : kernel_) {
      Cell target{c.x + k.x, c.y + k.y};
      if (contains(target))
        free_cover_[index(target)] += delta;
    }
  }
  ++revision_;
}
// 从光束起点逐格清空，到命中端点改投障碍票。无回波时只积累自由证据。
void Grid::cast(Point origin, Point end, bool hit) {
  Cell p = cell(origin);
  const double dx = end.x - origin.x, dy = end.y - origin.y, r = resolution();
  // 在格界上的回波归入射线入射侧的下一格，消除同一平面因舍入在两行之间跳动。
  if (hit) {
    end.x += dx * 1e-9;
    end.y += dy * 1e-9;
  }
  const Cell q = cell(end);
  const int sx = (dx > 0) - (dx < 0), sy = (dy > 0) - (dy < 0);
  const double tx = sx ? r / std::abs(dx) : infinity, ty = sy ? r / std::abs(dy) : infinity;
  double vx = sx ? (origin_.x + (p.x + (sx > 0)) * r - origin.x) / dx : infinity;
  double vy = sy ? (origin_.y + (p.y + (sy > 0)) * r - origin.y) / dy : infinity;
  // 连续坐标 DDA。以两个格心连线做 Bresenham 在擦墙时会过早进入墙体一侧，
  // 错误地清除墙内一长排格。本遍历只清除真实射线穿过的格，命中末端单独投票。
  while (contains(p)) {
    const bool last = p == q;
    vote(p, last && hit);
    if (last)
      return;
    if (p.x == q.x) {
      p.y += sy;
      vy += ty;
    } else if (p.y == q.y) {
      p.x += sx;
      vx += tx;
    } else if (std::abs(vx - vy) < 1e-12) {
      p.x += sx;
      p.y += sy;
      vx += tx;
      vy += ty;
    } else if (vx < vy) {
      p.x += sx;
      vx += tx;
    } else {
      p.y += sy;
      vy += ty;
    }
  }
  clipped_ = true;
  last_scan_clipped_ = true;
}

// 墙面贴近格线时，命中墙面的光束和掠过墙面的光束可能穿过同一格的不同部分。
// 先保留实测命中。只有相邻三次真实回波共同支持一个局部平面时，
// 才沿墙面内侧补充半格的占据证据。
// 缺束、墙角和孤立回波均不足以确定朝向墙内的法向。
static std::optional<Point> surfaceInterior(const Ray& before, const Ray& ray, const Ray& after,
                                            double resolution, double max_angle, double max_span) {
  if (before.echo != Echo::Hit || ray.echo != Echo::Hit || after.echo != Echo::Hit)
    return {};
  const double left = wrap(ray.angle - before.angle), right = wrap(after.angle - ray.angle);
  if (left * right <= 0 || std::max(std::abs(left), std::abs(right)) > max_angle)
    return {};
  const Point a{ray.end.x - before.end.x, ray.end.y - before.end.y};
  const Point b{after.end.x - ray.end.x, after.end.y - ray.end.y};
  const double la = std::hypot(a.x, a.y), lb = std::hypot(b.x, b.y);
  if (std::min(la, lb) < 1e-5 || std::max(la, lb) > max_span ||
      a.x * b.x + a.y * b.y < 0.97 * la * lb)
    return {};
  const double chord = std::hypot(a.x + b.x, a.y + b.y);
  Point n{-(a.y + b.y) / chord, (a.x + b.x) / chord};
  const double incidence = (ray.end.x - ray.origin.x) * n.x + (ray.end.y - ray.origin.y) * n.y;
  if (std::abs(incidence) < 0.35 * distance(ray.origin, ray.end))
    return {};
  const double inset = std::copysign(0.5 * resolution, incidence);
  return Point{ray.end.x + inset * n.x, ray.end.y + inset * n.y};
}

// 先汇总各束端点和相邻束之间的补充观测，再统一更新本帧触及的格子。
void Grid::integrate(const Scan& scan) {
  if (external()) throw std::logic_error("禁止对 SLAM 栅格进行射线积分");
  if (!scan.reliable)
    return;
  profile::Scope update("map_update");
  update.add("width",width()); update.add("height",height());
  update.add("rays",scan.rays.size());
  last_scan_clipped_ = false;
  expandFor(scan);
  for (std::size_t i = 0; i < scan.rays.size(); ++i) {
    const auto& a = scan.rays[i];
    if (a.echo == Echo::Invalid)
      continue;
    cast(a.origin, a.end, a.echo == Echo::Hit);
    const auto& b = scan.rays[(i + 1) % scan.rays.size()];
    if (scan.rays.size() >= 3) {
      const auto& previous = scan.rays[(i + scan.rays.size() - 1) % scan.rays.size()];
      const auto inner = surfaceInterior(previous, a, b, resolution(), cfg_.beam_fill_angle,
                                         body_.width * 0.5);
      if (inner && contains(cell(*inner)))
        vote(cell(*inner), true);
    }
    // 相邻窄束中只清空较短回波之前的扇面，避免远距射线之间形成条纹前沿。
    // 碰到缺测或偏大的角间隔就中断。深度不连续时保留遮挡边缘后的未知格。
    const double gap = wrap(b.angle - a.angle);
    if (b.echo == Echo::Invalid || std::abs(gap) > cfg_.beam_fill_angle)
      continue;
    const double depth = std::min(distance(a.origin, a.end), distance(b.origin, b.end));
    const int steps = static_cast<int>(std::ceil(depth * std::abs(gap) / resolution()));
    const bool join =
        a.echo == Echo::Hit && b.echo == Echo::Hit &&
        distance(a.end, b.end) <= std::min(body_.width * .5, std::hypot(depth * gap, 2 * resolution()));

    for (int j = 1; j < steps; ++j) {
      const double t = static_cast<double>(j) / steps;
      Point o{a.origin.x + t * (b.origin.x - a.origin.x), a.origin.y + t * (b.origin.y - a.origin.y)};
      Point end = along(o, a.angle + t * gap, std::max(0., depth - resolution()));
      if (join)
        end = {a.end.x + t * (b.end.x - a.end.x), a.end.y + t * (b.end.y - a.end.y)};
      cast(o, end, join);
    }
  }
  profile::Scope inflation("inflation");
  inflation.add("cells",touched_.size());
  for (int i : touched_) {
    apply(i, votes_[i] == 2 ? cfg_.hit_evidence : -cfg_.free_evidence);
    votes_[i] = 0;
  }
  touched_.clear();
}
std::vector<std::int8_t> Grid::data() const {
  std::vector<std::int8_t> result;
  result.reserve(count());
  for (int v : odds_)
    result.push_back(static_cast<std::int8_t>(classify(v)));
  return result;
}
// PGM 供人查看三值地图。恢复任务还需要带符号的原始证据，才能继续累加观测。
void Grid::save(const std::filesystem::path& dir) const {
  std::ofstream image(dir / "map.pgm", std::ios::binary), yaml(dir / "map.yaml");
  image.exceptions(std::ios::badbit | std::ios::failbit);
  yaml.exceptions(std::ios::badbit | std::ios::failbit);
  image << "P5\n" << width() << " " << height() << "\n255\n";
  for (int y = height() - 1; y >= 0; --y)
    for (int x = 0; x < width(); ++x) {
      const auto s = at({x, y});
      image.put(static_cast<char>(s == Space::Occupied ? 0 : (s == Space::Free ? 254 : 205)));
    }
  yaml << std::setprecision(16) << "image: map.pgm\nmode: trinary\nresolution: " << resolution()
       << "\norigin: [" << origin_.x << ", " << origin_.y
       << ", " << yaw_ << "]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n";
  image.close();
  yaml.close();
  if (external()) return;
  // 保存原始证据以支持断点恢复。PGM 只有三值分类，不能还原多帧融合权重。
  std::ofstream raw(dir / "map_odds.bin", std::ios::binary);
  raw.exceptions(std::ios::badbit | std::ios::failbit);
  raw.write(reinterpret_cast<const char*>(odds_.data()), static_cast<std::streamsize>(odds_.size()));
  raw.close();
}
// 用图像与原始证据交叉核对几何和分类，并重建自由足迹计数。
std::unique_ptr<Grid> Grid::loadSnapshot(const Config& cfg, Footprint body,
                                         const std::filesystem::path& dir, bool clipped) {
  const auto metadata = YAML::LoadFile((dir / "map.yaml").string());
  const auto origin = metadata["origin"];
  if (!origin || origin.size() != 3 || std::abs(origin[2].as<double>()) > 1e-9 ||
      std::abs(metadata["resolution"].as<double>() - cfg.map_resolution) > 1e-9)
    throw std::invalid_argument("快照地图分辨率或坐标原点不兼容");
  std::ifstream image(dir / "map.pgm", std::ios::binary);
  std::string magic;
  int width = 0, height = 0, maximum = 0;
  image >> magic >> width >> height >> maximum;
  image.get();
  if (!image || magic != "P5" || width != height || width < 32 || width > cfg.map_max_cells ||
      maximum != 255)
    throw std::invalid_argument("快照 PGM 尺寸或格式无效");
  Config saved_cfg = cfg;
  saved_cfg.map_cells = width;
  auto grid = std::make_unique<Grid>(saved_cfg, body, Point{0, 0});
  grid->origin_ = {origin[0].as<double>(), origin[1].as<double>()};
  if (!std::isfinite(grid->origin_.x) || !std::isfinite(grid->origin_.y))
    throw std::invalid_argument("快照地图原点无效");
  std::ifstream raw(dir / "map_odds.bin", std::ios::binary);
  raw.read(reinterpret_cast<char*>(grid->odds_.data()),
           static_cast<std::streamsize>(grid->odds_.size()));
  if (!raw || raw.peek() != std::char_traits<char>::eof())
    throw std::invalid_argument("快照缺少完整原始栅格证据");
  std::vector<unsigned char> pixels(static_cast<std::size_t>(width) * height);
  image.read(reinterpret_cast<char*>(pixels.data()), static_cast<std::streamsize>(pixels.size()));
  if (!image || image.peek() != std::char_traits<char>::eof())
    throw std::invalid_argument("快照 PGM 数据不完整");
  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const int index = y * width + x;
      const int value = grid->odds_[index];
      if (std::abs(value) > cfg.evidence_limit)
        throw std::invalid_argument("快照栅格证据超出参数限制");
      const auto state = grid->classify(value);
      const unsigned char expected = state == Space::Occupied ? 0 : (state == Space::Free ? 254 : 205);
      if (pixels[(height - 1 - y) * width + x] != expected)
        throw std::invalid_argument("快照图像与原始栅格证据不一致");
      if (state != Space::Unknown)
        ++grid->known_;
      if (state != Space::Free)
        continue;
      for (const Cell k : grid->kernel_) {
        const Cell target{x + k.x, y + k.y};
        if (grid->contains(target))
          ++grid->free_cover_[grid->index(target)];
      }
    }
  }
  grid->clipped_ = clipped;
  ++grid->revision_;
  return grid;
}
}  // namespace ae
