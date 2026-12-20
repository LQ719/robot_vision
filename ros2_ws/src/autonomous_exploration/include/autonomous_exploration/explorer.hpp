#pragma once
#include "autonomous_exploration/topology.hpp"
#include <memory>
#include <chrono>
#include <deque>
#include <ctime>
#include <unordered_map>

namespace ae {
// 状态反映当前决策步骤，行驶阶段另用于累计实测里程。一次回溯可以经历多次规划。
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
  VisualSurvey,
  ReturningHome,
  Paused,
  Completed,
  Incomplete,
  Error,
  EmergencyStop
};
const char* stateName(State);
bool terminal(State);
enum class TravelPhase { Unknown, Dfs, Backtrack, Frontier, Home, Visual };
const char* phaseName(TravelPhase);
struct Statistics {
  double start_time{}, elapsed{}, distance{}, backtrack_distance{};
  double dfs_distance{}, frontier_distance{}, home_distance{}, repeated_failure_distance{},
      unclassified_distance{};
  bool complete_history{true};
  double visual_distance{};
  int visual_stations{}, visual_skipped{};
  int planning_failures{};
  std::optional<double> last_plan_ms;
  std::optional<double> home_error;
  int backtracks{}, plans{}, obstacle_stops{}, failed_goals{}, frontier_visits{}, emergencies{};
  int match_attempts{}, match_pose_candidates{}, match_feature_rejections{}, confirmed_revisits{};
};
// 每次求路都保留原请求、选中落点与失败原因，便于比较相邻扫描的不同决策。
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
  std::string state, previous_state, planning_reason;
  int node{-1}, parent{-1};
  std::vector<Frame> stack;
  double time_detected{};
};
struct BrakingEvent {
  double time{}, age{}, measured{};
  Pose pose;
  Velocity previous, requested;
  std::string reason;
};

// 单写者状态机。ingest 输入同一规划坐标系下、已按采集时刻变换的扫描。
// tick 只推进一个决策或导航步骤。图、栈、规划结果由同一个工作线程管理。
// 核心状态机持有地图、拓扑和路线。ROS 层送入扫描，并定时取出跟踪引导。
struct StateChange {
  uint64_t sequence;
  int64_t monotonic_ns;
  State from, to;
};
using Anchors = std::map<int, Point>;  // Humble graph_visualization 的 Karto 顶点 ID
class Explorer {
 public:
  Explorer(Config, Footprint);
  static std::unique_ptr<Explorer> recover(Config, Footprint, const std::filesystem::path&,
                                           const Scan& current, double now,
                                           std::shared_ptr<Grid> live = {}, const Anchors& anchors = {});
  void setSlamMap(std::shared_ptr<Grid>, const Anchors&);
  bool awaitingCorrection() const { return correction_stamp_ > 0; }
  const Anchors& anchors() const { return anchors_; }
  std::uint64_t corrections() const { return corrections_; }
  void ingest(const Scan&);
  void observeTableCentres(std::vector<Point> centres) { visual_surfaces_ = std::move(centres); }
  bool start(double now, std::string& reason);
  bool pause(std::string& reason);
  bool resume(std::string& reason);
  void stop();
  void emergency(const std::string& reason, bool obstacle = false);
  void requestSafetyReplan(const BrakingEvent&);
  void clockReset();
  void tick(double now);
  Explorer snapshot() const {
    Explorer result(*this);
    // SLAM 地图发布后不再写入。旧模式需要复制下一帧会修改的证据。
    if (grid_ && !grid_->external()) result.grid_ = std::make_shared<Grid>(*grid_);
    return result;
  }
  void save(const std::filesystem::path&) const;
  State state() const { return state_; }
  const std::string& reason() const { return reason_; }
  const Grid* grid() const { return grid_.get(); }
  const Topology& topology() const { return graph_; }
  const std::vector<Frontier>& frontierList() const { return fronts_; }
  const std::vector<Point>& route() const { return route_; }
  const std::vector<Point>& trajectory() const { return trajectory_; }
  const Statistics& statistics() const { return stats_; }
  State previousState() const { return previous_state_; }
  const std::deque<StateChange>& stateChanges() const { return state_changes_; }
  int64_t stateEpoch() const { return state_epoch_; }
  const std::optional<Pose>& homePose() const { return home_pose_; }
  Pose returnPose() const;
  const std::vector<TravelPhase>& trajectoryPhases() const { return phases_; }
  const std::vector<FailureContext>& failures() const { return failures_; }
  double frontierCheckStamp() const { return frontier_check_stamp_; }
  const Pose& robotPose() const { return scan_.base; }
  const char* currentMotion() const { return motionName(motion_); }
  // 已排入队列的站位与当前站分开统计。识别到新桌子后仍可能增加站位。
  std::size_t visualQueued() const { return visual_pending_.size(); }
  bool visualTurning() const {
    return state_ == State::VisualSurvey && motion_ == Motion::Visual && visual_turning_;
  }
  double visualTurnFraction() const {
    return visualTurning() ? std::clamp(visual_swept_ / visual_turn_goal_, 0., 1.) : 0.;
  }
  int activePath() const { return active_path_; }
  int attempts() const { return plan_attempts_; }
  const std::optional<FailureContext>& lastFailure() const { return last_failure_; }
  Guidance guidance() const { return guidance_; }
  Point target() const { return target_; }
  bool stationaryReview() const { return !review_source_.empty(); }
  bool reobserving() const { return reobserving_; }
  int reobservationAttempts() const { return reobservation_attempts_; }
  const std::optional<Point>& reobservationView() const { return reobservation_view_; }
  double lastScanStamp() const { return scan_.stamp; }

 private:
  enum class Motion { None, Initial, Branch, Frontier, Backtrack, LoopReturn, FailedReturn, Home, Visual };
  static const char* motionName(Motion);
  struct Visit {
    Point boundary, view;
    int attempts{}, failures{}, unknown_cells{-1};
    double last_time{};
    std::string reason{};
    std::optional<double> normal{};
  };
  int frontier_confirmed_{}, active_visit_{-1};
  double frontier_check_stamp_{-1};
  bool final_home_check_{};
  // 只复核已停靠的未决边界，不恢复任何运动目标。
  std::string review_source_;
  double review_map_stamp_{};
  std::optional<LocalMotion> review_origin_;
  std::optional<Point> frontier_after_return_;
  void dispatch(Point, Motion, double);
  void planTick(double);
  void motionTick(double);
  void retryRoute(double now, const std::string& reason);
  void reached(double);
  void failed(double, const std::string&);
  void backtrack(double, Motion);
  void discover(double);
  void selectPath(double);
  void matchNode(double);
  int matchObservation(const Signature&);
  void checkFrontiers(double);
  void visitFrontier(Point view, double now);
  void surveyOrHome(double now);
  void nextVisualStation(double now);
  void visualTick(double now);
  std::vector<Point> visual_pending_, visual_surfaces_, surveyed_surfaces_, visual_sweeps_;
  bool visual_started_{}, visual_turning_{}, visual_ordered_{};
  static constexpr double visual_turn_goal_ = 2 * pi - 0.08;
  double visual_yaw_{}, visual_swept_{}, visual_progress_{}, visual_stamp_{}, visual_start_distance_{};
  void finishHome();
  void transition(State);
  void recordTravel(bool force = false);
  void noteVisited(Point, double distance);
  void recordFailure(double, const std::string&);
  void finish(State, const std::string&);
  std::optional<double> cpuPercent() const;
  bool returning() const;
  int current() const { return graph_.stack.back().node; }

  Config cfg_;
  Footprint body_;
  void invalidateRoute(bool correction);
  bool checkArrival();
  std::shared_ptr<Grid> grid_;
  Anchors anchors_;
  // 每次接收图时的最大 Karto ID，限定历史观测可用的顶点区间。
  std::map<double, int> anchor_epochs_;
  std::optional<Signature> home_signature_;
  std::optional<Scan> reference_scan_;
  double frontier_distance_begin_{}, traveled_at_sample_{}, correction_stamp_{}, verify_after_{}, arrival_min_travel_{};
  std::uint64_t corrections_{}, checked_revision_{};
  Scan scan_;
  Topology graph_;
  std::vector<Frontier> fronts_;
  std::vector<Point> route_, trajectory_;
  std::vector<TravelPhase> phases_;
  std::vector<double>
      trajectory_stamps_;  // Source scan time. Recovered legacy points have no stamp.
  TravelPhase phase_{TravelPhase::Dfs};
  std::unordered_map<std::uint64_t, unsigned> first_visit_;
  unsigned goal_serial_{};
  double repeated_goal_distance_{};
  int known_at_departure_{}, max_known_on_goal_{};
  std::vector<Visit> frontier_visits_;
  std::vector<PlanningEvent> planning_events_;
  std::optional<FailureContext> last_failure_;
  std::optional<Pose> home_pose_;
  std::vector<FailureContext> failures_;
  std::vector<BrakingEvent> braking_events_;
  State state_{State::Initializing}, previous_state_{State::Initializing}, saved_state_{State::Idle};
  std::deque<StateChange> state_changes_;
  int64_t state_epoch_ = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now().time_since_epoch()).count();
  Motion motion_{Motion::None};
  Guidance guidance_;
  std::size_t next_{}, frontier_trace_begin_{};
  Point target_, last_branch_check_;
  std::optional<Point> reobservation_view_;
  double view_arrival_stamp_{-1};
  int active_path_{-1}, inspecting_{-1}, align_node_{-1}, plan_attempts_{}, max_known_{};
  int reobservation_attempts_{};
  int64_t replan_ns_{};
  double retry_at_{}, last_progress_{}, last_map_progress_{}, best_remaining_{infinity};
  double arrival_stamp_{-1}, last_tick_{}, paused_at_{};
  bool loop_return_{}, relocated_{}, clock_invalid_{}, revisit_pending_{}, refresh_feature_{true};
  bool reobserving_{};
  std::string reason_, partial_reason_;
  std::chrono::steady_clock::time_point wall_start_;
  std::clock_t cpu_start_{-1};
  std::optional<double> final_cpu_percent_;
  Statistics stats_;
};
}  // namespace ae
