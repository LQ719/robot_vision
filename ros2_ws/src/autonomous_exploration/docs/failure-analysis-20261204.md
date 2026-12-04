# 原 Fortress 房间回溯失败分析与修复记录

## 结论和范围

已修复历史节点容差内安全格被提前排除的规划缺陷，并在 RK3576 上重新编译、安装和测试。原房间中从原故障地图和六层 DFS 栈恢复后，第一次重规划生成了安全路径；转向期间新激光更新了地图，使父节点附近不再满足原安全余量，随后有限重试并停车。**原房间的完整探索和返航尚未成功，当前仍为 ERROR。**

同一次原地转向的扫描角度变化与里程计有明显差异，足以解释墙面在里程计地图中的相对位移；这是需要进一步核查的定位一致性问题。原始要求使用轮式里程计作为默认定位，本次没有把 IMU 融入默认定位，也没有改变机器人模型、室内场景、运动安全余量或目标到达容差。

## 原错误的完整调用链

1. `Explorer::tick` 进入 `selectPath`：子节点 N8 无可继续的分支，调用 `backtrack`。
2. `backtrack` 读取 DFS 栈的倒数第二帧 N5，将其历史位姿作为目标，`dispatch` 进入 `PLANNING`。
3. `planTick` 调用 `plan`。原目标格的膨胀足迹含障碍或未知格，直接规划失败。
4. 原版 `planTick` 尝试寻找替代格心，却要求格心距目标 `d < goal_position_tolerance - map_resolution / 4`。本次容差 0.10 m、分辨率 0.05 m，因此只检查 `d < 0.0875 m` 的格心。
5. 实际存在格心 `(1.475, 1.875)`，到原目标 `(1.56852363736218, 1.85792654416561)` 的距离是 0.0950693 m，在原始 0.10 m 到达容差内；按原地图的完整碰撞外形加安全余量检查是安全的，A* 可生成 37 点路径。旧阈值把它排除。
6. 有限次重试耗尽后，`failed` 调用 `finish(ERROR, ...)`，停止引导，保留 DFS 栈。**错误地排除该候选是已经复现的规划缺陷；保留未确认到达的栈本身是正确的安全行为。**

原故障机器人位姿（odom）为 `(1.9257841, 3.5260405, -2.3488919)`；栈为 `N0 → N1 → N3 → N4 → N5 → N8`，对应来边 `[-1, 0, 7, 10, 13, 15]`。旧程序当时没有导出活动目标及原始对数几率；已在旧进程停车后只读提取这些内存字段。原始占据证据与旧程序保存的三值 PGM 逐格分类一致。恢复副本使用的是故障停车后静止采集的扫描特征，**不是旧程序未保存的故障瞬时原始扫描**；来源详见 [快照来源](../../../../runs/exploration-fix-HY2AAh/snapshot_provenance.md)。

重放证据：[旧逻辑候选与安全路径](../../../../runs/exploration-fix-HY2AAh/before_fix_replay.txt)、[修复后候选](../../../../runs/exploration-fix-HY2AAh/after_fix_replay.txt)、[原始证据恢复和逐段检查](../../../../runs/exploration-fix-HY2AAh/recovery_replay_final.log)。重放不等同于实际到达。

## 地图裁剪、节点匹配和传感器检查

- 旧地图固定为 512 × 512、0.05 m，原点 `(-9.9, -15.3)`，北边界为 `y = 10.3 m`。在故障位置，静止采集的真实扫描有 14 个有效端点落在该地图边界外。`Grid::cast` 遇到出界便置位累计 `map_clipped`，因此它持续为 true；不能将这个历史事实清除。
- 新地图从 512 边长按需扩展，本次恢复时扩展至 1024；后续 `last_scan_clipped=false`，历史 `map_clipped=true` 保留。默认最大边长 2048；超过上限时仍报告裁剪，历史裁剪也使任务不能声称完整成功。
- 旧版 `node_matches` 主要统计寻找新节点时的匹配，沿已知 DFS 边回父节点没有调用匹配，所以旧值为零不能单独证明匹配实现失效，也不能反证已识别过真实环路。新版新增匹配尝试、位姿候选、特征拒绝和确认重访计数；只有真的匹配到对应节点才统计确认重访。本次恢复未到达父节点，新增计数均为零，不能据此宣称真实环境匹配已验证成功。
- `detectEntrances` 的候选要通过开口宽度、完整足迹和直线自由区域检查；全局前沿视点还要有已知安全连通路径。本次失败目标为历史父节点，并非证据表明感知候选产生了错误目标，故未为了本错误改动 `perception.cpp` 的入口门限。
- `sensors.cpp::poseAt` 按时间在轮式里程计缓存中插值，拒绝过大的时间间隔；`decodeRange` 区分无效、命中和无回波。本次没有证据表明其数值解码导致错误，未修改该文件。`ros_scan.cpp::processScan` 将中点位姿的时间戳改为扫描首末时间的中点；本场景 `time_increment=0`，该问题不是本次转角差异的原因。

## 原房间真实回归和新的限制

原 Gazebo Fortress 房间与域 20 桥接保持运行；只重启板端探索节点以加载新二进制。恢复原故障快照后：

1. 服务返回成功，原始目标、拓扑和六层栈均被加载；地图扩展至 1024 × 1024。
2. 第一次规划使用容差内的 `(1.475, 1.875)`，规划事件记录为成功；底盘实际开始原地转向，但没有抵达 N5，回溯次数仍为 18。
3. 同一原地转向，轮式里程计的偏航变化为 `0.359688 rad`。前后 360° 激光范围按角度作相关比较，误差最小的相对转角约为 `0.4015 rad`；IMU 的前后姿态变化约为 `0.40117 rad`。扫描匹配这里只用于离线诊断；激光安装偏移、时间、物理轮滑与 IMU 坐标等仍需要进一步标定，不能把相关结果当作标定后的真值位姿。诊断脚本和原始输入见 [角度比较](../../../../runs/exploration-fix-HY2AAh/compare_stationary_scans.txt)。
4. 新一帧投图后，坐标 `(1.775, 1.775)` 的栅格由自由证据 `-32` 变为占据证据 `+32`；当前激光确有回波在该格附近。与原选中点的最近方格边界距离约 0.285 m，小于完整转动半径与安全余量之和 `0.2275 + 0.10 = 0.3275 m`。在原目标 0.10 m 范围内以 1 mm 间隔对连续位置采样，最大净空约 0.290 m。该结果说明**当前里程计地图**不支持安全到达，不能仅据此判断物理世界中的障碍真值。参见 [地图差异](../../../../runs/exploration-fix-HY2AAh/compare_failure_maps.txt)。
5. 两次后续规划都未找到容差内足迹安全格，自动进入 ERROR、速度为零、DFS 栈仍为原六帧。最终版本从第二个故障快照再次恢复，三次重新规划仍无安全候选，原地停车，六帧仍完整。最终快照保留两次恢复共 6 条规划事件，保存 360 束投图射线及参数和传感器诊断。

两次在线回归记录分别为 [首次恢复记录](../../../../runs/exploration-fix-HY2AAh/fortress-regression.jsonl)、[最终安全恢复记录](../../../../runs/exploration-fix-HY2AAh/fortress-regression-final.jsonl)。[最终故障快照](../../../../runs/exploration-fix-HY2AAh/regression_snapshots/failure-1796366746002907520-19198/summary.yaml) 中的 `observable_free_coverage`、`collisions` 和 `home_error_m` 为空：本次没有有效证据得出真实覆盖率、碰撞次数或已返航误差。

## 每个修改文件和逻辑

| 文件 | 函数或作用 | 修改前 → 修改后 |
| --- | --- | --- |
| `src/explorer.cpp` | `planTick`、`motionTick`、`reached`、`failed`、`finish` | 固定扣除四分之一格的候选范围 → 对完整配置容差内安全格重新规划；针对原目标及完整安全足迹确认实际到达，返航还确认角度；失败保存目标、用途、次数及栈深，仍有限重试和停车。 |
| `src/explorer.cpp` | `matchObservation`、`matchNode`、`tick`、`discover` | 仅新节点检查计数 → 已确认回父节点后也比较历史特征，统计候选、拒绝与匹配；特征不一致时不覆盖历史特征。 |
| `src/navigation.cpp` | `plan`、`planWithinTolerance` | 空路径没有细分原因 → 区分越界、起点或终点足迹不安全、连通性失败，并遍历实际容差内的安全格心；每个候选仍须通过原完整 A* 安全检查。 |
| `src/grid.cpp` | `expandFor`、`integrate`、`loadSnapshot` | 固定地图出界即裁剪 → 根据当前扫描扩展，保留旧坐标、证据与膨胀覆盖；恢复时验证 PGM、原始证据长度和分类一致性；最大尺寸外仍明确标记裁剪。 |
| `src/topology.cpp` | `match`、`connect` | 无匹配候选诊断、几何相似可能清理未处理反向边 → 返回匹配统计，仅合并已为 OBSERVED 的重复边，保留 UNEXPLORED、BLOCKED 等尚待处理分支。 |
| `src/ros_scan.cpp` | `processScan` | 中点位姿使用首束时间 → 使用首末扫描时间中点，扫描束仍依据采集时间插值。 |
| `src/types.cpp`、`include/autonomous_exploration/config.def`、`config/exploration.yaml` | `Config::validate`、参数 | 增加地图最大边长及有效范围校验；保留实际 URDF 碰撞外形和原安全、速度、到达容差。 |
| `src/save.cpp` | `Explorer::save` | 原三值地图与部分统计 → 增加故障目标、位姿、栈、规划事件、完整参数、原始地图证据和逐束投图射线；轨迹保存双精度。 |
| `src/recovery.cpp` | `Explorer::recover` | 新增：验证快照、同一坐标系配置、图栈、现场位姿与激光特征、完整足迹和新鲜数据；恢复地图、栈、轨迹和规划历史后重新规划。 |
| `src/ros_control.cpp` | `work`、`recover`、`saveSnapshot` | 异常停车后自动原子保存快照；增加显式恢复服务和保护链检查，记录保存时最新里程计与 IMU 及各自时间戳。 |
| `src/ros_node.cpp`、`src/ros_output.cpp` | 节点构造、`publishOutputs` | 增加恢复参数和服务；状态显示地图大小、历史/最新裁剪以及匹配诊断。 |
| `include/autonomous_exploration/{explorer,grid,navigation,topology,ros_node}.hpp` | 类型与声明 | 增加规划报告、故障上下文、匹配统计、地图扩展和恢复接口。 |
| `CMakeLists.txt` | 核心库构建 | 把 `recovery.cpp` 加入 C++ 库。 |
| `test/test_core.cpp`、`test/test_scenes.cpp`、`test/test_ros_safety.py` | 测试 | 增加容差内可达格、不安全候选、地图扩展与上限、未确认回溯保栈、恢复验证、异常快照和 ROS 恢复服务检查。 |
| `README.md`、`docs/algorithm.md`、`docs/interfaces.md`、本文 | 使用和实验说明 | 记录动态地图、快照、服务使用、限制及本次真实回归结果。 |

`perception.cpp`、`sensors.cpp`、机器人 URDF/SDF、Gazebo 底盘驱动和保护链在本次修复中没有修改。

## 构建与下一步

RK3576 上 `colcon build` 成功，`colcon test-result --verbose` 为 **42 tests, 0 errors, 0 failures, 0 skipped**。其中包含模拟故障现场的恢复测试和 10 个传感器驱动的二维闭环场景；这些夹具不是原 Fortress 房间。详细输出：[构建日志](../../../../runs/exploration-fix-HY2AAh/colcon-build-final.log)、[测试日志](../../../../runs/exploration-fix-HY2AAh/colcon-test-final.log)。最终二进制已在板上运行，当前状态仍为 ERROR。

应先核对原底盘轮滑、编码器/轮距参数、扫描与里程计时间和 IMU/雷达安装变换，并评估能否通过独立的扫描匹配或定位融合获得可靠、连续的位姿。若改变定位模式或重建地图，应作为新的测试条件单独记录，并处理旧拓扑和轨迹的坐标一致性；不能直接将已有误差的历史图当成定位真值。当前条件下反复调用恢复并不能创造安全通路。
