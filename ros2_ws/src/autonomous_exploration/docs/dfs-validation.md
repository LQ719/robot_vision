# 动态 DFS 故障复核与验证

2026 年 12 月 19 日新增 [SLAM 回放与验证边界](slam.md)。下列原 Fortress 实验记录均保留当时的定位来源及统计口径。

## 2026 年 12 月 6 日原 Fortress 在线复测

旧任务走了 29.87 m，在回溯到 N0 时报告 `ERROR`。默认定位当时使用轮式偏航投影激光，历史墙面落入了起点附近的安全余量。西侧复测将同一起点对齐后的两种位姿分别用于投影同一批 520 帧激光。纯轮式与 IMU 航向的最大分歧为 71.6°，18.53 万个回波距房间模型表面的第 95 百分位误差分别为 1.754 m 和 0.0142 m。[旧任务](../../../exploration_runs/failure-1796526600230160511-4847/summary.yaml) · [同批激光对照图](../../../../runs/fortress-live-20261206/west-same-scans.png) · [对照数据](../../../../runs/fortress-live-20261206/west-odometry-comparison.json)

改用对时 IMU 航向后的第一轮已返航，剩余一处不可观测边界仍使状态为 `INCOMPLETE`。冻结地图中，走廊箱体背面的封闭连通区有 47 个未知格。每格的任意位置到已知占据方格的距离上界最多为 0.20 m，车体转动半径为 0.2275 m。修复后的前沿搜索保留未知格，并穷举连通安全视点核对未知侧可见性。回放确认只有这一簇符合排除条件。回归测试还分别验证存在观察孔和换用小车体的情形。[冻结快照](../../../exploration_runs/failure-1796530544921229984-11526/summary.yaml) · [冻结回放](../../../../runs/fortress-live-20261206/pocket-replay.txt)

第二轮在西侧起点附近停车，用默认入口从空地图自主运行。规划只使用实时传感器。离线评价用静止启动扫描配准独立 SDF 房间模型，一次确定坐标变换，再评价全图。另用结束扫描独立估计停车位置。

| 西侧在线运行 | 结果 |
| --- | --- |
| 终态、路程、用时 | `COMPLETED`，56.19 m，519.60 s 仿真时间 |
| 返航位置误差 | 定位记录 2.55 cm，激光独立复核 2.44 cm |
| 参考地图中正确标为自由的车体可达格 | 27,657 / 27,662（99.98%） |
| 参考地图中正确标为自由的雷达可见格 | 36,439 / 37,132（98.13%） |
| 估计障碍格中心距模型表面的第 95 百分位 | 3.16 cm，地图分辨率 5 cm |
| 最终检查 | 剩余可达前沿 0，未完成拓扑分支 0，急停 0。途中一处局部补查路径受阻，后续复核及返航完成 |

终态归档包含地图、分段采样的轨迹、规划事件和生成的 PNG。停车后连续采集的 71 条保护输出和 104 条轮式里程计消息均为零速。[在线轨迹图](../../../exploration_runs/completed-1796531466927652618-15305/trajectory-map.png) · [运行摘要](../../../exploration_runs/completed-1796531466927652618-15305/summary.yaml) · [独立地图评价](../../../../runs/fortress-live-20261206/west-quality.json) · [停车记录](../../../../runs/fortress-live-20261206/west-stopped.json)

## 故障现场

2026-12-04 17:43 的快照与带红色终点的轨迹图对应。基线提交为 `fda9dde`。本次任务使用独立的 IMU 航向里程计系。较早轮式里程计任务中出现过的 N5 容差圆问题有单独记录。

| 项目 | 快照或源代码的证据 | 修复与验证 |
| --- | --- | --- |
| 回溯终止 | `last_failure.motion=BACKTRACK`，来边 22，N16 要回到 N0。3 次规划机会用尽后，`ExplorationNode::controlTick → Explorer::requestSafetyReplan → failed → finish(ERROR)`。保留两层栈。 | 用故障原始栅格证据重规划，并在相同冻结地图比较基线和修改后的制动控制。控制日志记录实测速度、前次指令、请求速度、地图龄期及位姿。 |
| 故障点净空 | 扫描中心 (7.157465, 12.684197) m 到最近非自由格方形的距离 0.346771 m。该格位于 (413,256)，证据 +32。车体转动半径 0.2275 m，加 0.10 m 余量后剩 0.019271 m。父节点净空 0.897249 m。 | 静止与运动制动必须分别验证。对更低速度仍使用同一连续扫掠、实测速度、反应时间和制动距离。 |
| 未执行最终返航 | 栈为 N0 → N16，停车时尚有未处理前沿。初始轨迹点为 (−0.599134, 12.335421) m，N0 为 (−0.262267, 12.002835) m，相差约 0.473 m。原 `reached` 与 `checkFrontiers` 只认 N0。 | 单独保存启动位姿和 N0，按配置返回，确认位置及可选航向后才报告成功。 |
| 走廊往返 | 已确认回溯 19 次，回溯采样距离 63.931 m，总距离 137.776 m。五条较长全局补查连接从 N0 发出，边 15、17、19、21、22 分别为 6.06、6.59、8.39、7.69、7.66 m。多次从同一根节点发起补查可解释部分走廊重复。 | 区分显式栈回溯、全局转场和已走过的失败探查。分模式采样并在同一测试场景比较轨迹。 |
| 数据与指标 | 快照中 `emergency_stops=0`，`map_clipped=false`，ROS 日志只报告自动保存。旧二进制没有保存触发控制样本，扫描后 0.213 s 的诊断里程计已经接近静止。 | 精确瞬时速度、地图龄期和是否接触物体均无法从旧文件确定。不能据地图重影或孤立家具点推断本次根因。 |

故障前共运行 1,183.70 s，发起 54 轮规划，记录 5 个失败目标、17 个节点、23 条候选及已连路径、9 次前沿派发。旧快照的返航误差与碰撞计数为空。它记录的进程平均 CPU 为 39.06%，峰值常驻内存为 34,824 KiB。[故障摘要](../../../exploration_runs/failure-1796377424679128024-9933/summary.yaml) · [原轨迹](../../../exploration_runs/failure-1796377424679128024-9933/trajectory-map.png) · [拓扑及轨迹](../../../exploration_runs/failure-1796377424679128024-9933/topology.yaml) · [较早任务](failure-analysis-20261204.md)

## 故障地图上的制动对照

从保存的原始占据证据、故障位姿和父节点坐标开始，固定地图并按同一方法合成扫描。分别编译基线和修订版，使用故障任务的参数、三次尝试上限和 0.10 m 到点容差。两版使用同一车体和障碍余量。地图龄期是实验控制量，历史快照没有保存它。

| 地图龄期 | 基线规划轮数 / 制动拒绝数 | 基线是否到父节点 | 修订版规划轮数 / 制动拒绝数 | 修订版到父节点误差 |
| --- | ---: | --- | ---: | ---: |
| 0.05 s | 2 / 1 | 是 | 1 / 0 | 0.0950 m |
| 0.15 s | 3 / 2 | 是 | 1 / 0 | 0.0950 m |
| 0.30 s | 3 / 3 | 否，移动 0.0438 m，距父节点 7.408 m | 1 / 0 | 0.0950 m |

基线能够在同一地图规划出路线。即使起点静态净空合格，连续制动扫掠也可能拒绝跟踪速度，随后的同目标规划再次遇到这一约束。修订版在三个条件下均行进 7.585 m，保留实测速度保护，在 133 个控制周期限制了加速。P0 的独立结果已经通过三档重放。后续家具遮挡测试发现相邻两帧间还需预留制动距离，最终版把一个控制周期以及新鲜地图允许的最大龄期计入预判。[制动对照 CSV](validation/braking-comparison.csv) · [板端 P0 重放](../../../../runs/dfs-validation/p0-replay.log) · [最终重放](../../../../runs/dfs-validation/after-replay.log)

## 原房间几何的闭环对照

从归档 Fortress 世界 `indoor_lab.sdf` 提取两个 0.05 m 栅格。雷达使用 0.241 m 高度的可见几何，碰撞检查使用车体高度 0.003–0.256 m 内的碰撞几何和 0.2275 m 外接半径。该静态房间内两种截面栅格化后的占据格恰好相同。夹具以 10 Hz 生成 360 束、8 m 量程的激光，以 20 Hz 积分理想差速运动并独立检查接触。两个起点位于同一连通房间，位置与朝向均不同。探索核心从空图开始，只接收生成的激光与里程计。所有版本均按相同世界坐标离线评价。[参考来源与几何清单](../test/fixtures/fortress_room/reference_metadata.json) · [闭环测试实现](../test/room_replay.cpp)

| 出生位姿 (x, y, yaw) | 版本与终态 | 总里程 | 回溯里程 | 仿真时间 | 最终距真实起点 | 几何碰撞 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 西侧 (−3.5, 0, 0) | 基线 INCOMPLETE | 90.68 m | 43.60 m | 773.40 s | 0.235 m | 0 |
| 西侧 | 修订版 COMPLETED | 54.82 m | 15.57 m | 487.05 s | 0.044 m | 0 |
| 北侧 (2.5, 2.5, 1.2) | 基线 INCOMPLETE | 115.64 m | 56.94 m | 1,010.40 s | 0.692 m | 0 |
| 北侧 | 修订版 COMPLETED | 62.83 m | 21.41 m | 565.95 s | 0.056 m | 0 |

西侧基线因长期无进展留下未决任务，北侧基线留下一处不可接近或无进展前沿。初始节点和真实起点分开计量。修订版两次到家的航向误差分别为 0.0915、0.0909 rad，最后一次全图检查的可达前沿均为 0。两个起点的总里程分别下降 39.5%、45.7%，确认回溯次数从 12、21 次降至 10、14 次，全局补查派发从 6、7 次降至 4、2 次。西侧生成的节点从 12 个增至 15 个，北侧从 18 个降至 17 个。图中圆圈为起点，叉号为终点。基线只保存单色采样。[同坐标轨迹对比图](validation/room-trajectories.png) · [全部性能指标 CSV](validation/room-comparison.csv)

| 独立评价指标 | 西侧基线 | 西侧修订版 | 北侧基线 | 北侧修订版 |
| --- | ---: | ---: | ---: | ---: |
| 正确建图的可达自由格 / 全部可达自由格 | 27,662 / 27,662 | 27,662 / 27,662 | 27,662 / 27,662 | 27,662 / 27,662 |
| 正确建图的雷达可见自由格 / 全部可见自由格 | 37,042 / 37,132 | 37,074 / 37,132 | 37,086 / 37,132 | 37,081 / 37,132 |
| 真实中心轨迹经过的可达格比例 | 4.53% | 3.64% | 6.07% | 4.31% |
| 实走完成通路 + 已充分观测路径 / 全部候选 | 未记录分类统计 | (14 + 11) / 25 | 未记录分类统计 | (16 + 11) / 27 |

按物理包络从出生格连通搜索，可达自由面积为 69.155 m²。这项感知覆盖率在四次理想定位实验中均为 100%。修订版西、北两次仍有 40、35 个雷达可见自由格在估计图中为未知，其格心距最近障碍格心均为 0.05–0.10 m。另有 18、16 个可见自由格被估计为占据，分别有 5、0 个参考障碍格被估计为自由。北侧修订版比基线少正确标出 5 个雷达可见自由格。CPU 指标使用进程 CPU 时间除以墙钟时间，离线夹具尽快推进，接近一个逻辑核满载。修订版两个独立进程的峰值常驻内存分别为 10,824、10,880 KiB，均约 10.6 MiB。板端在线历史任务的 CPU 统计包含 ROS 通信与调度，工作负载不同。[分母与投影实现](../test/evaluate_map.py) · [逐项对照](validation/room-comparison.csv)

## 其他场景和验证边界

RK3576 原生 Release 构建成功。CTest 的 10 个入口全部通过，colcon 连同入口与所含测试用例共汇总 57 项，错误、失败、跳过均为 0。测试覆盖核心、足迹、真实快照恢复、制动、十个室内场景、原房间两种出生位姿、独立地图评价和 ROS 安全链。成功场景逐节点检查局部分支完成标志，转场边保留旧 DFS 根的完成状态。[构建日志](../../../../runs/dfs-validation/verified-build.log) · [测试汇总](../../../../runs/dfs-validation/verified-result.txt)

十个几何场景中，单间、双室、岔路、环路、家具、窄门、带里程计尺度偏差的双室、开阔区域均完成。封闭前沿和地图裁剪两个场景均返回 INCOMPLETE。十个场景的几何碰撞计数均为 0。家具里程从 37.50 m 降至 25.72 m，带漂移双室从 19.37 m 降至 12.40 m。岔路从 7.08 m 增至 9.97 m，环路从 21.42 m 增至 22.32 m。场景 CSV 的 `edges` 包括每条已发现的候选路径。旧夹具的 `true_home_error_m` 相对 N0，修订夹具相对任务起点。两版在原房间对照表中的返航距离均用同一真实起点重算。[十场景对照 CSV](validation/scene-comparison.csv) · [原场景和各项断言](../test/test_scenes.cpp)

本板可运行 ROS 2 Humble。本次在独立 DDS 域启动了真正的探索节点，用测试发布器验证状态和停车、发布订阅保护、TF/里程计/激光异常、暂停后继续以及终态快照。测试直接向核心加载历史故障快照，确认它恢复到 N16 和来边 22 并成功规划回程。原双机域 20 在复核时 `/scan` 发布者数为 0，板端也没有 Fortress 服务端或桥，未获得本次修改的在线物理仿真轨迹、接触真值或实时 CPU。二维试验采用理想定位，只在另设的漂移夹具中加入小幅轮程比例误差。历史 N16 任务缺少同刻的世界真值与 IMU 里程计系配准，无法核验该次的 99% 目标。[DDS 检查](../../../../runs/dfs-validation/fortress-detection.txt) · [原现场恢复测试](../test/test_saved_stack.cpp) · [历史带假设的世界配准](experiments.md)

复测原 Fortress 物理世界时，应在出生时记录世界到当次 IMU 里程计系的变换、世界真值轨迹和接触事件，随后用同一独立评价器核算覆盖及返航误差。若出现墙面重影，可将轮式与 IMU 航向时间序列和真值同步比较，再决定是否需要修正定位。岔路、环路仍可用分段轨迹比较新分支带来的额外停靠开销。

## FSM 故障入口与处置

`Explorer::planTick` 检查缺失导航用途。`backtrack` 检查回溯帧及来边。`reached` 再次确认回程位姿与足迹。`matchNode` 检查全局转场是否还有需要回溯的帧。`tick/FindingNode` 处理找不到安全初始观察位。`failed` 接收规划受阻、路径失效、控制制动拒绝、跟踪或对准超时、节点重访不一致。分支失败时保留原因和尝试次数，返回分支所有者后再尝试其他目标。父节点或返航目标持续不可达时停车并保留图栈。`finishHome` 在最后一轮全图检查后复验位置、朝向和足迹，其中任一失效均会停车并保存 ERROR。

ROS 的激光失效、近距障碍、定位/TF 超时、控制链中断及仿真时钟回退通过 `signalFault/emergency` 抑制运动。接到停止服务或尚有未决探索目标时使用 INCOMPLETE。原任务的规划事件中能看到早先 Frontier 目标的足迹失效，这些事件与最后制动拒绝的时间、目标和运动用途均不同。

## 工程核查

ROS 外壳在 `ros_node.cpp/ros_scan.cpp/ros_control.cpp/ros_output.cpp`。订阅、话题类型、保护链与 TF 见接口表。核心库中，节点生成与入口几何在 `perception.cpp`，拓扑在 `topology.cpp`，DFS 与任务管理共用 `explorer.cpp`，前沿、规划和控制在 `navigation.cpp`。原始占据证据和增量膨胀分别存储，`grid.cpp` 使用连续坐标 DDA，射线同帧命中优先。`sensors.cpp` 区分无回波、无效、近距和有效命中。扫描按首末时刻插值，ROS 适配器使用实际雷达安装 TF 和 URDF 完整外形。原场景雷达截面可见桌椅腿。本节历史实验的默认定位为轮式里程计，可选启动文件接入 IMU 航向适配器。当前主入口默认 SLAM Toolbox，复现旧轮式实验请指定 `localization:=wheel`。[ROS 接口与 TF](interfaces.md)

## 修改文件与作用

| 文件（相对功能包） | 行为、影响及验证 |
| --- | --- |
| `include/autonomous_exploration/explorer.hpp`、`src/explorer.cpp` | 单写 FSM 保存最近确认的 DFS 帧。回溯用实际来边，安全拒绝与规划失败有有限预算。记录 HomePose、N0、分阶段里程、连续全图检查和返航停靠复核。卡轮测试检查失败保栈，Home 测试从偏心位置验证两种返航策略。 |
| `include/autonomous_exploration/navigation.hpp`、`src/navigation.cpp` | 八连通 A* 防切角。路径简化要求整段连续足迹及额外净空，窄处保留稠密航点。降速后再次验证当前速度、反应时延、地图龄期和制动扫掠。前沿按聚类选安全已知视点。故障地图重放和几何闭环共用控制函数。 |
| `src/perception.cpp`、`include/autonomous_exploration/types.hpp` | 初始观察位置和门后候选使用归一化评分。入口须有足够开口宽度、连续通道与安全停靠位置。保留全周扫描特征和目标锁定。 |
| `include/autonomous_exploration/topology.hpp`、`src/topology.cpp` | 跨观测点匹配入口，结合宽度、方位、两侧通视与已知连接，保存通行与探索状态。近距离匹配要求两点间可安全连通，更新已有节点。测试覆盖隔墙、同门多视角、环边和旧快照加载。 |
| `include/autonomous_exploration/grid.hpp`、`src/grid.cpp` | 计算局部未知面积和已知格到首个未知格的可视性，为前沿重查和视点评分提供依据。 |
| `src/ros_node.cpp`、`src/ros_control.cpp` | 同一管理器锁内验证指引与制动。新增里程计偏航跳变检查，所有任务终态停车后自动保存。隔离 DDS 测试覆盖正常完成、用户停止、时钟、雷达、里程计和 TF 异常。 |
| `src/ros_output.cpp`、`rviz/exploration.rviz` | 发布入口 ID、按模式分色的实际轨迹、边界栅格、失败点、图例和运行状态。 |
| `src/save.cpp`、`src/recovery.cpp` | 保存诊断、按阶段轨迹和统计 CSV。恢复时校验外形、坐标系、现场观测、拓扑、返航策略及轨迹。旧会话缺少原始启动航向，继续使用其 N0 返航策略，旧里程缺失的分类保留为未知。 |
| `include/autonomous_exploration/config.def`、`src/types.cpp`、`config/exploration.yaml` | ROS 参数、默认值和范围验证。完整配置随实验保存。 |
| `CMakeLists.txt`、`test/replay_braking.cpp`、`test/room_replay.cpp`、`test/fixtures/fortress_room/` | 构建重放程序。colcon 自动测试原房间的两个起点，核验终态、几何碰撞和真实起点误差。仓库中存在归档故障图时还自动测试现场栈恢复与制动。 |
| `test/test_core.cpp`、`test/test_scenes.cpp`、`test/test_saved_stack.cpp`、`test/test_ros_safety.py` | 直接读取最新故障快照验证恢复后仍在物理回溯，覆盖完整制动包络、隔墙与开口、实际返航与逻辑根、同一帧重复检查、分阶段里程和成功任务自动存盘。 |
| `test/evaluate_map.py`、`test/test_reference.py`、`test/compare_room_runs.py` | 分别计算可达自由格、雷达可见自由格、车体中心经过格的覆盖率，输出同场景统计 CSV 和等比例轨迹。 |
| `README.md`、`docs/algorithm.md`、`docs/interfaces.md`、本报告及实验附件 | 启动、参数、可视化、实验边界与对比结果。 |

## 参数与指标口径

两个房间对照实验在基线中使用 49 个核心参数。修订版保留这些参数的数值，新增 14 个参数控制返航策略、前沿历史与评分、去重、跟踪和偏航跳变。ROS 话题、坐标系和传感器选项同列在完整 YAML。每个参数的单位和含义可在配置文件同行查到。[完整 YAML](../config/exploration.yaml) · [实际实验参数逐项对比](validation/parameter-comparison.csv) · [基线快照](../../../../runs/dfs-validation/before/fortress_west/summary.yaml) · [修订版快照](../../../../runs/dfs-validation/after/fortress_west/summary.yaml)

- `return_to_initial_node=false` 返回启动位姿，设为 true 返回 N0。`require_home_yaw=true` 同时校验最终航向。位置与角度容差沿用 0.10 m 和 0.10 rad。
- `frontier_confirmations=3` 要求连续三帧检查。`frontier_cooldown=8.0` s 和 `frontier_change_area=0.06` m² 控制视点历史重新开放。`frontier_cluster_angle` 用于区分相邻遮挡面的方向。`frontier_incidence_weight`、`frontier_turn_weight` 和 `frontier_failure_weight` 分别控制掠射观察、转向和历史失败的代价。
- `entrance_width_ratio=0.6` 为匹配开口的最小窄宽比。节点评分四项权重沿用 YAML 的 `clearance_weight`、`visibility_weight`、`gain_weight`、`distance_weight`，旧的视距和开口权重参与各项内部归一化。
- `shortcut_length=0.8` m 限制 A* 局部简化跨度。`tracking_turn_angle=0.65` rad 和 `tracking_heading_gain=2.0` 控制转向减速及角速度。`odom_jump_angle=0.35` rad 为相邻定位容许的额外角差。现有完整转动包络、障碍安全余量及速度保护链参与所有运动验证。
- `metrics.csv` 随终态快照生成。`distance_m` 为分段里程计采样距离。`repeated_failed_travel_m` 只计失败探查中重走先前位置、且该次已知面积增长低于阈值的路段，是可测的无效重复距离下界。必要回溯和成功转场各自计量。
- `topological_processing_fraction` 为 EXPLORED 与 OBSERVED 条数之和除以发现的路径总数，零路径留空。`connected_edges` 只统计已有两个端点的实走通路。`planning_failures` 计单轮规划最终没有路径，`failed_goals` 计导航目标失败。`reachable_frontiers_at_last_check` 与 `frontier_check_stamp` 配对，任务未进行全局检查时留空。
- 独立评价器从出生位置在真实碰撞截面上按车体包络计算可达格。分子为其中估计为自由的格，估计图外格也保留在分母中。另报雷达截面可见自由格，以及真值轨迹中心实际经过的可达格比例。在线任务无接触或真值数据时，碰撞与真值覆盖率均留空。

## 复测命令

在板端仓库根目录运行。编译与测试目录独立于仓库已有安装。

```bash
source /opt/ros/humble/setup.bash
ws="$PWD/ros2_ws"
src="$ws/src/autonomous_exploration"
out="$PWD/runs/dfs-validation"
MAKEFLAGS=-j2 colcon --log-base "$out/log" build --base-paths "$ws/src" \
  --build-base "$out/build" --install-base "$out/install" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
source "$out/install/setup.bash"
AE_ARTIFACT_DIR="$out/after" colcon --log-base "$out/log" test --base-paths "$ws/src" \
  --build-base "$out/build" --install-base "$out/install" --return-code-on-test-failure
colcon --log-base "$out/log" test-result --test-result-base "$out/build" --verbose
bin="$out/build/autonomous_exploration"
snap="$ws/exploration_runs/failure-1796377424679128024-9933"
"$bin/replay_braking" "$snap" 0.30 "$out/after-braking.csv"
ref="$src/test/fixtures/fortress_room"
"$bin/room_replay" "$ref" "$src/config/exploration.yaml" -3.5 0 0 "$out/after/fortress_west"
"$bin/room_replay" "$ref" "$src/config/exploration.yaml" 2.5 2.5 1.2 "$out/after/fortress_north"
```

参考碰撞截面、雷达截面及其来源清单位于 `test/fixtures/fortress_room/`，只在离线夹具和评价器中读取。下面的适配选项使夹具调用基线实际使用的制动判据。三个基线重放命令按本次结果均以状态码 1 结束，输出文件已在退出前写入。单独运行这些命令可看到对应的失败或未完成原因。

```bash
mkdir -p "$out/baseline_src"
git archive fda9dde:ros2_ws/src/autonomous_exploration | tar -x -C "$out/baseline_src"
MAKEFLAGS=-j2 colcon --log-base "$out/baseline_log" build --base-paths "$out/baseline_src" \
  --build-base "$out/baseline_build" --install-base "$out/baseline_install" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
for name in room_replay replay_braking; do
  g++ -std=c++17 -O2 -DAE_BASELINE_CONTROL -I"$out/baseline_src/include" "$src/test/$name.cpp" \
    "$out/baseline_build/autonomous_exploration/libexploration_core.a" -lyaml-cpp -o "$out/baseline-$name"
done
"$out/baseline-replay_braking" "$snap" 0.30 "$out/baseline-braking.csv"
"$out/baseline-room_replay" "$ref" "$out/baseline_src/config/exploration.yaml" -3.5 0 0 "$out/before/fortress_west"
"$out/baseline-room_replay" "$ref" "$out/baseline_src/config/exploration.yaml" 2.5 2.5 1.2 "$out/before/fortress_north"
python3 "$src/test/compare_room_runs.py" --before "$out/before" --after "$out/after" \
  --reference "$ref" --scene fortress_west --scene fortress_north --output "$out/comparison"
```

绘图脚本使用 NumPy、Pillow、PyYAML 和 Matplotlib。本板的 `.trainenv/bin/python` 已具备这些依赖。下列命令适用于连接原仿真电脑时的复测。先在 PC 启动原世界、桥和控制保护，在板端加载刚编译的安装目录。确认域内只有这一个探索控制节点后，在第二个已加载同一 ROS 环境和 DDS 域的终端调用启动服务。原故障使用 IMU 航向适配器。下例的独立安装对应当时的版本。当前主入口的轮式对照使用 `exploration.launch.py localization:=wheel`。[启动和服务](../README.md)

```bash
# 仿真 PC，原 simulation_ws 已构建
source /opt/ros/humble/setup.bash
source ~/rk3576_robot/simulation_ws/install/setup.bash
ROS_DOMAIN_ID=20 ros2 launch robot_bringup simulation.launch.py

# 鲁班猫，使用本次独立编译的版本
source /opt/ros/humble/setup.bash
source ~/robot_vision/runs/dfs-validation/install/setup.bash
export ROS_DOMAIN_ID=20
ros2 launch autonomous_exploration exploration_imu.launch.py

# 同域的第二个终端，仿真已提供雷达、里程计和保护链
ros2 service call /exploration/start std_srvs/srv/Trigger '{}'
ros2 topic echo /exploration/status --field data
```
