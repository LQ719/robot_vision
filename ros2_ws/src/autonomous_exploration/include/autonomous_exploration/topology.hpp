#pragma once
#include "autonomous_exploration/perception.hpp"
#include <filesystem>
#include <map>
namespace ae {
enum class PathState { Unexplored, Exploring, Explored, Blocked, Unreachable, Observed };
const char* pathStateName(PathState);
// 每个观察节点保存进入时的位姿、父节点和相连边的 ID。
struct TopoNode {
  int id{}, parent{-1};
  Pose pose;
  double created{};
  bool visited{}, complete{};
  Signature feature;
  std::vector<int> paths;
};
struct TopoPath {
  int id{}, from{}, to{-1};
  Entrance entrance;
  double length{};
  int attempts{};
  PathState state{PathState::Unexplored};
  std::vector<Point> trajectory;
  std::string failure;
  double retry_after{};
  std::vector<std::size_t> attempt_starts{};
  int entrance_id{-1};             // 全局开口编号；全局补查转场没有几何入口
  std::optional<bool> passable{};  // 最近一次实际通行/受阻证据，独立于分支处理状态
};
// 一帧同时记录当前节点和进入它的边，物理回溯确认后才弹栈。
struct Frame {
  int node{}, entered{-1};
};
struct MatchReport {
  int pose_candidates{}, feature_rejections{};
};
// 路径作为无向边共享状态，两个端点都持有同一个 ID，避免双向状态不一致。
class Topology {
 public:
  int createNode(Pose, int parent, double stamp, const Signature&);
  int match(Pose, const Signature&, const Config&, MatchReport* report = nullptr,
            const Grid* grid = nullptr) const;
  int addPath(int from, const Entrance&, const Config&, const Grid* grid = nullptr);
  int newPath(int from, const Entrance&, bool opens_branch = true);
  void connect(int path, int to, const Config* cfg = nullptr);
  std::vector<int> neighbors(int node) const;
  // 物理到达后连接双向边，若目标已在栈中则只登记环边。
  bool arriveVia(int path, int node, const Config&);
  void beginAttempt(int path, Point start);
  void record(int path, Point p, double spacing);
  int other(int path, int node) const;
  bool onStack(int node) const;
  bool hasPending(int node) const;
  void save(const std::filesystem::path&) const;
  static Topology load(const std::filesystem::path&);
  std::vector<TopoNode> nodes;
  std::map<int, TopoPath> paths;
  std::vector<Frame> stack;
  int matches{};

 private:
  int next_path_{};
};
}  // namespace ae
