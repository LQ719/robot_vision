#include "autonomous_exploration/grid.hpp"

namespace ae {
// 按行保留完整安全圆的截面。前缀和使每个截面只查两次，图外也按未知处理。
std::unique_ptr<Grid> Grid::fromOccupancy(const Config& cfg, Footprint body, int w, int h,
    double r, Pose origin, const std::vector<std::int8_t>& data, std::uint64_t revision, double stamp) {
  if (w < 1 || h < 1 || w > cfg.map_max_cells || h > cfg.map_max_cells ||
      data.size() != static_cast<std::size_t>(w) * h ||
      !std::isfinite(origin.p.x) || !std::isfinite(origin.p.y) || !std::isfinite(origin.yaw) ||
      !std::isfinite(stamp) || stamp <= 0 || !revision)
    throw std::invalid_argument("SLAM 栅格尺寸、原点、时间或版本无效");
  auto grid = std::unique_ptr<Grid>(new Grid(cfg, body, w, h, r));
  grid->origin_ = origin.p;
  grid->yaw_ = wrap(origin.yaw);
  grid->revision_ = revision;
  grid->stamp_ = stamp;
  std::vector<Cell> spans;
  for (const auto k : grid->kernel_)
    if (k.x <= 0 && (spans.empty() || spans.back().y != k.y))
      spans.push_back({-k.x, k.y});
  std::vector<int> prefix(w + 1);
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const int id = grid->index({x,y}), v = data[id];
      if (v < -1 || v > 100)
        throw std::invalid_argument("占据概率超出 [-1,100]");
      // 与导出 trinary 阈值一致，证据不充分的格子不可通行。
      const int state = v > 65 ? 1 : (v >= 0 && v < 20 ? -1 : 0);
      grid->odds_[id] = state;
      grid->known_ += state != 0;
      prefix[x + 1] = prefix[x] + (state < 0);
    }
    for (const auto span : spans) {
      const int dest = y + span.y, dx = span.x;
      if (dest < 0 || dest >= h) continue;
      auto row = grid->free_cover_.data() + dest * w;
      for (int x = dx; x < w - dx; ++x)
        row[x] += prefix[x + dx + 1] - prefix[x - dx];
    }
  }
  if (!grid->known_) throw std::invalid_argument("SLAM 尚无已知栅格");
  return grid;
}
}  // namespace ae
