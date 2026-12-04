#pragma once
#include "autonomous_exploration/topology.hpp"
#include <memory>
#include <chrono>
#include <ctime>

namespace ae {
enum class State {
  Initializing,
  Idle,
  FindingNode,
  Scanning,
  DetectingPaths,
  SelectingPath,
  Planning,
  Exploring,
  NodeMatching,
  Backtracking,
  CheckingFrontier,
  ExploringFrontier,
  ReturningHome,
  Paused,
  Completed,
  Incomplete,
  Error,
  EmergencyStop
};
const char* stateName(State);
bool terminal(State);
struct Statistics {
  double start_time{}, elapsed{}, distance{}, backtrack_distance{};
  std::optional<double> home_error;
  int backtracks{}, plans{}, obstacle_stops{}, failed_goals{}, frontier_visits{}, emergencies{};
  int match_attempts{}, match_pose_candidates{}, match_feature_rejections{}, confirmed_revisits{};
};
struct PlanningEvent {
  double time{};
  Pose robot;
  Point goal, selected;
  std::string motion;
  PlanReport report;
  int attempt{};
  bool planned{};
};
struct FailureContext {
  double time{};
  Pose robot;
  Point goal;
  std::string motion, reason;
  int active_path{-1}, plan_attempts{};
  std::size_t stack_depth{};
};

// 单写者状态机。ingest 输入同一里程计坐标系下、已按采集时刻变换的扫描。
// tick 只推进一个决策或导航步骤。图、栈、规划结果由同一个工作线程管理。
class Explorer {
 public:
  Explorer(Config, Footprint);
  static std::unique_ptr<Explorer> recover(Config, Footprint, const std::filesystem::path&,
                                           const Scan& current, double now);
  void ingest(const Scan&);
  bool start(double now, std::string& reason);
  bool pause(std::string& reason);
  bool resume(std::string& reason);
  void stop();
  void emergency(const std::string& reason, bool obstacle = false);
  void requestSafetyReplan(double now);
  void clockReset();
  void tick(double now);
  void save(const std::filesystem::path&) const;
  State state() const { return state_; }
  const std::string& reason() const { return reason_; }
  const Grid* grid() const { return grid_.get(); }
  const Topology& topology() const { return graph_; }
  const std::vector<Frontier>& frontierList() const { return fronts_; }
  const std::vector<Point>& route() const { return route_; }
  const std::vector<Point>& trajectory() const { return trajectory_; }
  const Statistics& statistics() const { return stats_; }
  Guidance guidance() const { return guidance_; }
  Point target() const { return target_; }
  double lastScanStamp() const { return scan_.stamp; }

 private:
  enum class Motion { None, Initial, Branch, Frontier, Backtrack, LoopReturn, FailedReturn, Home };
  static const char* motionName(Motion);
  struct Visit {
    Point boundary, view;
    int attempts{};
  };
  void dispatch(Point, Motion, double);
  void planTick(double);
  void motionTick(double);
  void reached(double);
  void failed(double, const std::string&);
  void backtrack(double, Motion);
  void discover(double);
  void selectPath(double);
  void matchNode(double);
  int matchObservation(const Signature&);
  void checkFrontiers(double);
  void finish(State, const std::string&);
  std::optional<double> cpuPercent() const;
  bool returning() const;
  int current() const { return graph_.stack.back().node; }

  Config cfg_;
  Footprint body_;
  std::unique_ptr<Grid> grid_;
  Scan scan_;
  Topology graph_;
  std::vector<Frontier> fronts_;
  std::vector<Point> route_, trajectory_;
  std::vector<Visit> frontier_visits_;
  std::vector<PlanningEvent> planning_events_;
  std::optional<FailureContext> last_failure_;
  State state_{State::Initializing}, saved_state_{State::Idle};
  Motion motion_{Motion::None};
  Guidance guidance_;
  std::size_t next_{}, frontier_trace_begin_{};
  Point target_, last_branch_check_;
  int active_path_{-1}, inspecting_{-1}, align_node_{-1}, plan_attempts_{}, max_known_{};
  double retry_at_{}, last_progress_{}, last_map_progress_{}, best_remaining_{infinity};
  double arrival_stamp_{-1}, last_tick_{}, paused_at_{};
  bool loop_return_{}, relocated_{}, clock_invalid_{}, revisit_pending_{}, refresh_feature_{true};
  std::string reason_, partial_reason_;
  std::chrono::steady_clock::time_point wall_start_;
  std::clock_t cpu_start_{-1};
  std::optional<double> final_cpu_percent_;
  Statistics stats_;
};
}  // namespace ae
