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
  // 外部栅格按消息几何完整替换。仅旧模式拥有射线积分缓冲区。
  static std::unique_ptr<Grid> fromOccupancy(const Config&, Footprint, int width, int height,
      double resolution, Pose origin, const std::vector<std::int8_t>& data,
      std::uint64_t revision, double stamp);
  int width() const { return width_; }
  int height() const { return height_; }
  bool external() const { return stamp_ > 0; }
  double stamp() const { return stamp_; }
  double yaw() const { return yaw_; }
  int count() const { return width() * height(); }
  double resolution() const { return cfg_.map_resolution; }
  Point origin() const { return origin_; }
  double shortcutLength() const { return cfg_.shortcut_length; }
  Footprint footprint() const { return body_; }
  bool contains(Cell c) const { return c.x >= 0 && c.y >= 0 && c.x < width() && c.y < height(); }
  // 展平时横坐标变化最快。点转格与格中心转世界坐标是独立的两步。
  int index(Cell c) const { return c.y * width() + c.x; }
  Cell cell(int i) const { return {i % width(), i / width()}; }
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
  int width_{}, height_{};
  double yaw_{}, stamp_{};
  Grid(const Config&, Footprint, int width, int height, double resolution);
  Point local(Point) const;
  Point localPoint(Cell) const;
  Cell localCell(Point) const;
  // odds_ 跨帧积累证据，votes_ 和 touched_ 只描述当前扫描，free_cover_ 用于快速查足迹。
  std::vector<std::int8_t> odds_, votes_;
  std::vector<int> touched_, free_cover_;
  std::vector<Cell> kernel_;
  int known_{};
  bool clipped_{}, last_scan_clipped_{};
  std::uint64_t revision_{};
};
}  // namespace ae
