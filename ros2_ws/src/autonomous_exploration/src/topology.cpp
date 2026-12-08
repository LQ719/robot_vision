#include "autonomous_exploration/topology.hpp"
#include <yaml-cpp/yaml.h>
#include <fstream>
#include <set>
namespace ae {
const char* pathStateName(PathState state) {
  switch (state) {
    case PathState::Unexplored:
      return "UNEXPLORED";
    case PathState::Exploring:
      return "EXPLORING";
    case PathState::Observed:
      return "OBSERVED";
    case PathState::Explored:
      return "EXPLORED";
    case PathState::Blocked:
      return "BLOCKED";
    case PathState::Unreachable:
      return "UNREACHABLE";
  }
  return "UNREACHABLE";
}
// 节点保存实际观察位姿和扫描特征，parent 记录第一次进入时的父节点。
int Topology::createNode(Pose p, int parent, double stamp, const Signature& feature) {
  const int id = static_cast<int>(nodes.size());
  nodes.push_back({id, parent, p, stamp, true, false, feature, {}});
  return id;
}
// 邻近只缩小候选范围。墙的另一侧也可能很近，因此还要验证通行几何和扫描相似度。
int Topology::match(Pose p, const Signature& f, const Config& cfg, MatchReport* report,
                    const Grid* grid) const {
  int best = -1;
  double best_score = infinity;
  MatchReport local;
  for (const auto& n : nodes) {
    const double d = distance(p.p, n.pose.p);
    if (d > cfg.node_match_distance || (grid && !grid->clearSegment(p.p, n.pose.p)))
      continue;
    ++local.pose_candidates;
    const double feature = signatureDifference(f, n.feature);
    if (feature > cfg.feature_tolerance)
      ++local.feature_rejections;
    const double score = feature + d / cfg.node_match_distance * 0.2;
    if (feature <= cfg.feature_tolerance && score < best_score) {
      best = n.id;
      best_score = score;
    }
  }
  if (report)
    *report = local;
  return best;
}
// 比较入口几何及可视性，复用同一开口的边编号，避免重访时重复创建分支。
int Topology::addPath(int from, const Entrance& e, const Config& cfg, const Grid* grid) {
  // 入口位置、轴向、宽度和墙体可见性共同约束身份。未确认的通道只在同侧去重。
  // 到达反端后使用实走轨迹的局部切向，弯曲通道的端点连线可能指向墙内。
  int entrance_id = -1;
  for (const auto& [id, path] : paths) {
    if (path.entrance_id < 0)
      continue;
    const auto& old = path.entrance;
    const bool reverse = path.to == from;
    double direction = reverse ? wrap(old.angle + pi) : old.angle;
    if (reverse && path.trajectory.size() >= 2) {
      const auto end = path.trajectory.back();
      for (auto it = path.trajectory.rbegin(); it != path.trajectory.rend(); ++it) {
        if (distance(end, *it) >= cfg.node_match_distance) {
          direction = bearing(end, *it);
          break;
        }
      }
    }
    if (std::abs(wrap(e.angle - direction)) >= cfg.branch_angle ||
        std::min(e.width, old.width) < cfg.entrance_width_ratio * std::max(e.width, old.width))
      continue;
    const bool same_center = distance(old.center, e.center) <=
                             std::max(cfg.node_match_distance, std::min(e.width, old.width) / 2);
    const bool known_end =
        reverse && distance(nodes.at(path.from).pose.p, e.goal) < cfg.node_min_distance;
    if ((!same_center && !known_end) || (grid && !grid->line(old.center, e.center, false)))
      continue;
    if (path.from == from || reverse)
      return id;
    if (!grid || !grid->line(nodes.at(from).pose.p, old.center, false))
      continue;
    entrance_id = path.entrance_id;
    if (path.to >= 0 || (onStack(path.from) && path.state != PathState::Unreachable) ||
        path.state == PathState::Observed)
      return id;
  }
  const int id = newPath(from, e);
  paths.at(id).entrance_id = entrance_id >= 0 ? entrance_id : id;
  return id;
}
int Topology::newPath(int from, const Entrance& e, bool opens_branch) {
  auto& node = nodes.at(from);
  const int id = next_path_++;
  paths.emplace(id, TopoPath{id, from, -1, e, 0, 0, PathState::Unexplored, {}, {}});
  node.paths.push_back(id);
  if (opens_branch)
    node.complete = false;
  return id;
}
// 两端共享同一条拓扑边，回访时还可以利用反方向已经确认的开口。
void Topology::connect(int path, int to, const Config* cfg) {
  auto& edge = paths.at(path);
  if (to == edge.from)
    throw std::invalid_argument("连接路径不能指向自身");
  if (edge.to >= 0 && edge.to != to)
    throw std::invalid_argument("路径已经连接其他节点");
  edge.to = to;
  edge.passable = true;
  auto& ids = nodes.at(to).paths;
  // 实际穿越后清理另一端对同一开口的推测。已确认的不同线路仍可连接同一对节点。
  if (cfg) {
    const Point origin = nodes[to].pose.p, source = nodes[edge.from].pose.p;
    const double reverse = bearing(origin, source);
    ids.erase(
        std::remove_if(
            ids.begin(), ids.end(),
            [&](int candidate) {
              const auto& p = paths.at(candidate);
              // 未处理或受阻分支仍需保留，几何上的相似不能替代实际探索。
              if (candidate == path || p.to >= 0 || p.from != to || p.state != PathState::Observed)
                return false;
              if (std::abs(wrap(p.entrance.angle - reverse)) >= cfg->branch_angle ||
                  (distance(p.entrance.center, edge.entrance.center) > cfg->node_min_distance &&
                   distance(p.entrance.goal, source) > cfg->node_min_distance))
                return false;
              paths.erase(candidate);
              return true;
            }),
        ids.end());
  }
  if (std::find(ids.begin(), ids.end(), path) == ids.end())
    ids.push_back(path);
}
// 记录已实测连通的端点，判断是否还需将该节点加入当前 DFS 栈。
bool Topology::arriveVia(int path, int node, const Config& cfg) {
  connect(path, node, &cfg);
  if (onStack(node))
    return false;
  stack.push_back({node, path});
  return true;
}
// 新一次尝试单独标出起点，统计边长时能避开两次尝试之间的跳变。
void Topology::beginAttempt(int path, Point start) {
  auto& edge = paths.at(path);
  // 两次探查之间经历了回程，不能把前次停点与下次出发点连成一段虚构的运动距离。
  edge.attempt_starts.push_back(edge.trajectory.size());
  edge.trajectory.push_back(start);
}
void Topology::record(int path, Point p, double spacing) {
  if (path < 0)
    return;
  auto& e = paths.at(path);
  if (!e.trajectory.empty()) {
    double d = distance(e.trajectory.back(), p);
    if (d <= spacing)
      return;
    e.length += d;
  }
  e.trajectory.push_back(p);
}
int Topology::other(int path, int node) const {
  const auto& p = paths.at(path);
  if (p.from == node)
    return p.to;
  if (p.to == node)
    return p.from;
  throw std::invalid_argument("节点与路径不相邻");
}
std::vector<int> Topology::neighbors(int node) const {
  std::set<int> adjacent;
  for (int id : nodes.at(node).paths) {
    const int neighbor = other(id, node);
    if (neighbor >= 0)
      adjacent.insert(neighbor);
  }
  return {adjacent.begin(), adjacent.end()};
}
bool Topology::onStack(int node) const {
  return std::any_of(stack.begin(), stack.end(), [node](auto f) { return f.node == node; });
}
// 终止判定需要检查该节点剩余的可尝试边，单个 visited 标记不足以表示分支已耗尽。
bool Topology::hasPending(int node) const {
  for (int id : nodes.at(node).paths) {
    auto s = paths.at(id).state;
    if (s == PathState::Unexplored || s == PathState::Blocked)
      return true;
  }
  return false;
}
void Topology::save(const std::filesystem::path& file) const {
  YAML::Emitter out;
  out << YAML::BeginMap << YAML::Key << "version" << YAML::Value << 2 << YAML::Key << "matches"
      << YAML::Value << matches;
  out << YAML::Key << "nodes" << YAML::Value << YAML::BeginSeq;
  for (const auto& n : nodes) {
    out << YAML::BeginMap << YAML::Key << "id" << YAML::Value << n.id << YAML::Key << "parent"
        << YAML::Value << n.parent << YAML::Key << "pose" << YAML::Value << YAML::Flow << YAML::BeginSeq
        << n.pose.p.x << n.pose.p.y << n.pose.yaw << YAML::EndSeq << YAML::Key << "created"
        << YAML::Value << n.created << YAML::Key << "visited" << YAML::Value << n.visited << YAML::Key
        << "complete" << YAML::Value << n.complete << YAML::Key << "ranges" << YAML::Value << YAML::Flow
        << YAML::BeginSeq;
    for (double v : n.feature.ranges)
      out << v;
    out << YAML::EndSeq << YAML::Key << "neighbors" << YAML::Value << YAML::Flow << neighbors(n.id)
        << YAML::Key << "paths" << YAML::Value << YAML::Flow << n.paths << YAML::Key << "openings"
        << YAML::Value << n.feature.openings << YAML::Key << "free_mask" << YAML::Value
        << n.feature.free_mask << YAML::Key << "known_mask" << YAML::Value << n.feature.known_mask
        << YAML::EndMap;
  }
  out << YAML::EndSeq << YAML::Key << "paths" << YAML::Value << YAML::BeginSeq;
  for (const auto& [id, p] : paths) {
    const bool branch_complete = p.state == PathState::Observed ||
                                 (p.state == PathState::Explored && p.to >= 0 && nodes.at(p.to).complete);
    out << YAML::BeginMap << YAML::Key << "id" << YAML::Value << p.id << YAML::Key << "from"
        << YAML::Value << p.from << YAML::Key << "to" << YAML::Value << p.to << YAML::Key << "center"
        << YAML::Value << YAML::Flow << YAML::BeginSeq << p.entrance.center.x << p.entrance.center.y
        << YAML::EndSeq << YAML::Key << "goal" << YAML::Value << YAML::Flow << YAML::BeginSeq
        << p.entrance.goal.x << p.entrance.goal.y << YAML::EndSeq << YAML::Key << "angle" << YAML::Value
        << p.entrance.angle << YAML::Key << "width" << YAML::Value << p.entrance.width << YAML::Key
        << "length" << YAML::Value << p.length << YAML::Key << "entrance_id" << YAML::Value
        << p.entrance_id << YAML::Key << "traversed" << YAML::Value << (p.to >= 0) << YAML::Key
        << "passability" << YAML::Value << (p.passable ? (*p.passable ? "OPEN" : "BLOCKED") : "UNKNOWN")
        << YAML::Key << "branch_complete" << YAML::Value << branch_complete
        << YAML::Key << "attempts" << YAML::Value << p.attempts << YAML::Key << "state" << YAML::Value
        << pathStateName(p.state) << YAML::Key << "failure" << YAML::Value << p.failure << YAML::Key
        << "retry_after" << YAML::Value << p.retry_after << YAML::Key << "attempt_starts" << YAML::Value
        << YAML::Flow << p.attempt_starts << YAML::Key << "trajectory" << YAML::Value << YAML::BeginSeq;
    for (auto pt : p.trajectory)
      out << YAML::Flow << YAML::BeginSeq << pt.x << pt.y << YAML::EndSeq;
    out << YAML::EndSeq << YAML::EndMap;
  }
  out << YAML::EndSeq << YAML::Key << "stack" << YAML::Value << YAML::BeginSeq;
  for (auto f : stack)
    out << YAML::Flow << YAML::BeginSeq << f.node << f.entered << YAML::EndSeq;
  out << YAML::EndSeq << YAML::EndMap;
  std::ofstream output(file);
  output.exceptions(std::ios::failbit | std::ios::badbit);
  output << out.c_str();
  output.close();
}
// 从文件恢复节点、边和栈后验证它们互相引用的 ID，防止旧快照接错父节点。
Topology Topology::load(const std::filesystem::path& file) {
  auto root = YAML::LoadFile(file.string());
  const int version = root["version"].as<int>();
  if (version != 1 && version != 2)
    throw std::invalid_argument("不支持的拓扑文件版本");
  Topology graph;
  graph.matches = root["matches"].as<int>();
  for (const auto& item : root["nodes"]) {
    auto p = item["pose"];
    Signature s;
    auto ranges = item["ranges"];
    if (ranges.size() != s.ranges.size())
      throw std::invalid_argument("节点特征长度无效");
    for (std::size_t i = 0; i < s.ranges.size(); ++i)
      s.ranges[i] = ranges[i].as<double>();
    s.openings = item["openings"].as<unsigned>();
    s.free_mask = item["free_mask"].as<unsigned>();
    s.known_mask = item["known_mask"].as<unsigned>();
    if (item["id"].as<int>() != static_cast<int>(graph.nodes.size()))
      throw std::invalid_argument("节点编号不连续");
    int id = graph.createNode({{p[0].as<double>(), p[1].as<double>()}, p[2].as<double>()},
                              item["parent"].as<int>(), item["created"].as<double>(), s);
    const auto& node = graph.nodes[id];
    if (!std::isfinite(node.pose.p.x) || !std::isfinite(node.pose.p.y) ||
        !std::isfinite(node.pose.yaw) || node.parent >= id || node.parent < -1)
      throw std::invalid_argument("拓扑节点位姿或父节点无效");
    graph.nodes[id].visited = item["visited"].as<bool>();
    graph.nodes[id].complete = item["complete"].as<bool>();
  }
  for (const auto& item : root["paths"]) {
    int id = item["id"].as<int>(), from = item["from"].as<int>(), to = item["to"].as<int>();
    if (id < 0 || id >= std::numeric_limits<int>::max() || graph.paths.count(id) || from < 0 ||
        from >= static_cast<int>(graph.nodes.size()) || to < -1 ||
        to >= static_cast<int>(graph.nodes.size()) || to == from)
      throw std::invalid_argument("拓扑路径无效");
    auto c = item["center"], g = item["goal"];
    TopoPath p{id,
               from,
               to,
               {{c[0].as<double>(), c[1].as<double>()},
                {g[0].as<double>(), g[1].as<double>()},
                item["angle"].as<double>(),
                item["width"].as<double>()},
               item["length"].as<double>(),
               item["attempts"].as<int>(),
               PathState::Unexplored,
               {},
               {}};
    p.retry_after = item["retry_after"].as<double>(0.);
    if (!std::isfinite(p.retry_after) || p.retry_after < 0)
      throw std::invalid_argument("路径重试时间无效");
    // v1 的传感器开口目标至少在门后一个栅格。仅全局转场把同一个实际停点
    // 同时写为 center 和 goal。旧文件只记实走端点，无法据此恢复最近的通行判断。
    if (version == 1) {
      const bool transfer = to >= 0 && p.entrance.center.x == p.entrance.goal.x &&
                            p.entrance.center.y == p.entrance.goal.y;
      p.entrance_id = transfer ? -1 : id;
    } else {
      p.entrance_id = item["entrance_id"].as<int>();
      if (p.entrance_id < -1)
        throw std::invalid_argument("入口编号无效");
    }
    const auto pass = item["passability"].as<std::string>("UNKNOWN");
    if (pass == "OPEN" || pass == "BLOCKED")
      p.passable = pass == "OPEN";
    else if (pass != "UNKNOWN")
      throw std::invalid_argument("通行状态无效");
    if (item["failure"])
      p.failure = item["failure"].as<std::string>();
    const auto state = item["state"].as<std::string>();
    if (state == "EXPLORING")
      p.state = PathState::Exploring;
    else if (state == "OBSERVED")
      p.state = PathState::Observed;
    else if (state == "EXPLORED")
      p.state = PathState::Explored;
    else if (state == "BLOCKED")
      p.state = PathState::Blocked;
    else if (state == "UNREACHABLE")
      p.state = PathState::Unreachable;
    else if (state != "UNEXPLORED")
      throw std::invalid_argument("路径状态无效");
    for (auto pt : item["trajectory"])
      p.trajectory.push_back({pt[0].as<double>(), pt[1].as<double>()});
    if (item["attempt_starts"]) {
      for (const auto& offset : item["attempt_starts"]) {
        const auto index = offset.as<std::size_t>();
        if (index >= p.trajectory.size() ||
            (!p.attempt_starts.empty() && index <= p.attempt_starts.back()))
          throw std::invalid_argument("路径尝试的轨迹偏移无效");
        p.attempt_starts.push_back(index);
      }
    }
    graph.paths.emplace(id, std::move(p));
    graph.next_path_ = std::max(graph.next_path_, id + 1);
    graph.nodes[from].paths.push_back(id);
    if (to >= 0)
      graph.nodes[to].paths.push_back(id);
  }
  std::set<int> active;
  for (auto item : root["stack"]) {
    Frame f{item[0].as<int>(), item[1].as<int>()};
    if (f.node < 0 || f.node >= static_cast<int>(graph.nodes.size()) || !active.insert(f.node).second ||
        f.entered < -1 || (f.entered >= 0 && !graph.paths.count(f.entered)))
      throw std::invalid_argument("DFS 栈无效");
    if (graph.stack.empty()
            ? ((version == 1 && f.node != 0) || f.entered != -1)
            : (f.entered < 0 || graph.other(f.entered, f.node) != graph.stack.back().node))
      throw std::invalid_argument("栈中相邻帧没有相应通路");
    graph.stack.push_back(f);
  }
  return graph;
}
}  // namespace ae
