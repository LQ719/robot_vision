#pragma once
#include "autonomous_exploration/types.hpp"
#include <filesystem>
#include <memory>
namespace ae {
enum class Space : std::int8_t { Unknown = -1, Free = 0, Occupied = 100 };
// 地图有配置的最大尺寸，按观测需要扩展。栅格分类变化时增量更新足迹覆盖计数。
class Grid {
 public:
  Grid(const Config&, Footprint, Point first_position);
  int size() const { return size_; }
  int count() const { return size() * size(); }
  double resolution() const { return cfg_.map_resolution; }
  Point origin() const { return origin_; }
  double shortcutLength() const { return cfg_.shortcut_length; }
  Footprint footprint() const { return body_; }
  bool contains(Cell c) const { return c.x >= 0 && c.y >= 0 && c.x < size() && c.y < size(); }
  // 展平时横坐标变化最快。点转格与格中心转世界坐标是独立的两步。
  int index(Cell c) const { return c.y * size() + c.x; }
  Cell cell(int i) const { return {i % size(), i / size()}; }
  Cell cell(Point) const;
  Point point(Cell) const;
  Space at(Cell) const;
  bool safe(Cell) const;
  bool step(Cell from, Cell to) const;
  bool comfortable(Cell) const;
  bool clearFootprint(Point) const;
  // 检查真实连续线段上整个圆形足迹，额外半径用于运动及制动不确定性。
  bool clearSegment(Point from, Point to, double extra_radius = 0) const;
  bool safeDeparture(Point, Point) const;
  bool seesUnknown(Point from, Cell unknown) const;
  bool line(Point from, Point to, bool inflated = true) const;
  void integrate(const Scan&);
  int unknownNear(Point center, double radius) const;
  int known() const { return known_; }
  bool clipped() const { return clipped_; }
  bool lastScanClipped() const { return last_scan_clipped_; }
  std::uint64_t revision() const { return revision_; }
  std::vector<std::int8_t> data() const;
  void save(const std::filesystem::path&) const;
  static std::unique_ptr<Grid> loadSnapshot(const Config&, Footprint, const std::filesystem::path&,
                                            bool clipped);

 private:
  bool traceLine(Point from, Point to, bool inflated, bool allow_unknown_end) const;
  void expandFor(const Scan&);
  void cast(Point origin, Point end, bool hit);
  void vote(Cell, bool hit);
  void apply(int id, int increment);
  Space classify(int value) const;
  Config cfg_;
  Footprint body_;
  Point origin_;
  int size_{};
  // odds_ 跨帧积累证据，votes_ 和 touched_ 只描述当前扫描，free_cover_ 用于快速查足迹。
  std::vector<std::int8_t> odds_, votes_;
  std::vector<int> touched_, free_cover_;
  std::vector<Cell> kernel_;
  int known_{};
  bool clipped_{}, last_scan_clipped_{};
  std::uint64_t revision_{};
};
}  // namespace ae
