#pragma once
#include "autonomous_exploration/perception.hpp"
#include <filesystem>
#include <map>
namespace ae {
enum class PathState { Unexplored, Exploring, Explored, Blocked, Unreachable, Observed };
const char* pathStateName(PathState);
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
};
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
  int match(Pose, const Signature&, const Config&, MatchReport* report = nullptr) const;
  int addPath(int from, const Entrance&, const Config&);
  int newPath(int from, const Entrance&);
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
