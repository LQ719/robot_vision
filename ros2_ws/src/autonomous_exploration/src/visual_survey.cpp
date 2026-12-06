#include "autonomous_exploration/explorer.hpp"

namespace ae {
namespace {
// Cover reachable free space with overlapping camera viewpoints. Walls separate nearby
// samples. Only live occupancy and the measured robot pose enter station selection.
std::vector<Point> stations(const Grid& grid, Point origin, const Config& cfg) {
  const auto travel = travelCosts(grid, origin);
  const int stride = std::max(1, static_cast<int>(std::round(0.35 / grid.resolution())));
  const auto sample_radius = std::ceil(cfg.visual_station_radius / (stride * grid.resolution()));
  const int radius = static_cast<int>(std::min(sample_radius, double(grid.size() / stride + 1)));
  std::vector<Cell> cells;
  std::vector<int> lookup(grid.count(), -1);
  for (int y = 0; y < grid.size(); y += stride)
    for (int x = 0; x < grid.size(); x += stride) {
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
  std::vector<Point> result;
  while (static_cast<int>(result.size()) < cfg.visual_station_limit) {
    int best = -1;
    double best_score = 0;
    for (std::size_t i = 0; i < cells.size(); ++i) {
      // Even in a narrow passage, a station must cover enough new floor to justify a sweep.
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
}  // namespace

void Explorer::surveyOrHome(double now) {
  if (cfg_.visual_survey && !visual_started_ && partial_reason_.empty()) {
    visual_started_ = true;
    visual_pending_ = stations(*grid_, scan_.base.p, cfg_);
    nextVisualStation(now);
    return;
  }
  dispatch(returnPose().p, Motion::Home, now);
}

void Explorer::nextVisualStation(double now) {
  visual_turning_ = false;
  guidance_ = {};
  if (!visual_pending_.empty()) {
    const auto costs = travelCosts(*grid_, scan_.base.p);
    auto best = visual_pending_.end();
    double cost = infinity;
    for (auto it = visual_pending_.begin(); it != visual_pending_.end(); ++it) {
      const Cell c = grid_->cell(*it);
      if (grid_->contains(c) && grid_->clearFootprint(*it) && costs[grid_->index(c)] < cost) {
        cost = costs[grid_->index(c)];
        best = it;
      }
    }
    if (best != visual_pending_.end()) {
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

void Explorer::visualTick(double now) {
  if (!visual_turning_) {
    motionTick(now);
    return;
  }
  if (!grid_->clearFootprint(scan_.base.p)) {
    failed(now, "视觉观察站不再满足转动安全足迹");
    return;
  }
  if (scan_.stamp > visual_stamp_) {
    const double turn = wrap(scan_.base.yaw - visual_yaw_);
    visual_swept_ += turn;
    if (turn > 0.003)
      visual_progress_ = now;
    visual_yaw_ = scan_.base.yaw;
    visual_stamp_ = scan_.stamp;
  }
  if (visual_swept_ >= 2 * pi - 0.08) {
    ++stats_.visual_stations;
    nextVisualStation(now);
    return;
  }
  if (now - visual_progress_ > cfg_.progress_timeout) {
    failed(now, "视觉观察站转向未取得进展");
    return;
  }
  // Use the normal pose controller, footprint sweep and command guard for every yaw step.
  guidance_ = {true, scan_.base.p, 0, wrap(scan_.base.yaw + 0.55), cfg_.goal_position_tolerance};
}
}  // namespace ae
