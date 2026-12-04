# 实验记录

## 原 Gazebo Fortress 房间 · 2026-12-04

鲁班猫 3 原生运行 ROS 2 Humble 节点，域 20。仿真电脑运行原房间、模型、DiffDrive 和保护链。两次任务在同一次仿真中先后执行，复测从首轮停车位置开始，各自选择 N0。两次运动均使用轮式里程计定位。仿真数据证据保存在工作区同级工程的 [原房间实验目录](../../../../runs/exploration_fortress_20261204/)。

| 项目 | 首轮 | 复测 |
| --- | ---: | ---: |
| 终态 | ERROR | ERROR |
| 仿真时间（s） | 156.19 | 185.31 |
| 里程计运动距离（m） | 12.285 | 12.741 |
| 其中回溯距离（m） | 1.062 | 4.735 |
| 节点 / 拓扑边 | 12 / 32 | 3 / 8 |
| 已确认回溯次数，含失败探查后的返回 | 7 | 6 |
| 单目标规划轮次 / 失败目标数 | 44 / 8 | 27 / 6 |
| 重复节点匹配 / 激光紧停 | 0 / 0 | 0 / 0 |
| 峰值 RSS（KiB） | 33,928 | 33,976 |
| 进程 CPU（单核 100%） | 80.79% | 74.79% |
| 返航位置误差 / 接触碰撞数 | 未确认 / 无接触真值 | 未确认 / 无接触真值 |

两次均成功建立初始观察节点、生成入口、驱动原差速底盘并确认过子路径回溯。首轮暂停服务生效后读取的 `/sim/cmd_vel_safe` 六个分量均为零，恢复服务成功。首轮回程起点的精确余量与所属格心余量有分歧。在不放宽安全距离的前提下，增加了连续足迹到安全邻格的接入检查、历史节点容差圆内的停靠点、带额外净空偏好的规划和重复分支筛选。

复测采用 0.12 m/s、0.30 rad/s、0.45 rad/s²、0.75 m 节点间距和 20 s 导航进展超时，详见 [当次完整参数](../../../../runs/exploration_fortress_20261204/retest/params.yaml)。N0 位于 odom 的 (2.273, 0.021) m。最终停在 (2.948, −2.457) m，保留栈 N0 → N1。按保存地图的占据格方形边界计算，N0 的净空为 0.181 m。车体安全圆需要 0.3275 m，即使在 0.10 m 到点容差内另选位置，也无法满足约束。首轮停车时 IMU 与里程计偏航角分别为 1.9542、2.4208 rad；两轮地图均出现墙面重影。更换定位源之前，原房间的完整探索与成功返航仍待验证。

运动距离由里程计采样累加，零激光紧停不代表零碰撞。原房间两次保存时 CPU 为任务启动至保存的进程均值，含停车后的等待；当前源码在进入终态时冻结该均值。原仿真未发布可用于计数的碰撞真值，两个快照的返航误差均为空。图示和原始轨迹可用于复核控制行为。[两轮里程计建图对照](../../../../runs/exploration_fortress_20261204/odometry-maps.png) · [首轮状态日志](../../../../runs/exploration_fortress_20261204/mission.jsonl) · [复测状态日志](../../../../runs/exploration_fortress_20261204/retest/mission.jsonl)

## 可重放的独立闭环

`test_scenes.cpp` 生成差速运动、360 束激光、近距障碍和可控里程计漂移。测试程序读取墙体和真值位姿，探索库只收到扫描、里程计与时间。测试在同一块 ARM64 板上加速运行。矩形测试障碍模拟桌、椅、柜、箱在扫描平面的投影。另有回溯中轮子卡死的测试，验证规划重试耗尽后保留来边及栈深。

真值分母是**整个测试场景**中可由可达基座位置经无遮挡、有限量程激光观测到的自由格，包括底盘不能驶入但传感器可以看到的地面。分子是这些格中估计图正确标为自由的数量。离线 flood-fill 与射线评价独立于算法安全地图。地图裁剪测试也使用全场景分母。测试使用 0.32 m 宽、0.20 m 物理转动半径；这是二维夹具的几何。场景中的碰撞次数用底盘包络与真实墙体检测。该夹具的真值仅用于对应场景。

在工作区根目录执行下列命令可导出当前版本的逐场景统计。设置 `AE_TRACE=1` 会输出每次状态转换及目标，`AE_ARTIFACT_DIR` 指定每个场景的快照保存目录。独立 ROS 联测使用本机隔离 DDS 域，覆盖服务生命周期、零速度、里程计和雷达超时、无效扫描、TF 缺失、时钟暂停及回退。

```bash
source /opt/ros/humble/setup.bash
source install/setup.bash
AE_ARTIFACT_DIR=/tmp/exploration-replay build/autonomous_exploration/test_scenes
colcon test --packages-select autonomous_exploration
colcon test-result --verbose
```

### 本次板端复测结果

colcon 汇总 36 项，0 错误、0 失败、0 跳过。10 个二维场景均回到各自 N0，几何碰撞合计 0 次。8 个场景完成；狭缝和裁剪场景返回 INCOMPLETE。环廊已感知整个可观测区域，闭合环边、祖先不重复压栈以及重访时登记新分支另有专门单测。开阔场景实际通过前沿补查继续 DFS。完整的时间、路程、节点、边、匹配、回溯、规划、碰撞、CPU 和 RSS 数据见 [逐场景 CSV](scene-metrics.csv)。CPU 为加速测试进程在闭环迭代期间的测量；峰值 RSS 为进程累计高水位。

| 场景 | 终态 | 分子 / 分母（自由格） | 真值覆盖率 | 实际返航误差（m） | 确认回溯 / 前沿访问 |
| --- | --- | ---: | ---: | ---: | ---: |
| 单间 | COMPLETED | 5120 / 5120 | 100.00% | 0.000 | 0 / 0 |
| 相连房间 | COMPLETED | 9356 / 9360 | 99.96% | 0.085 | 2 / 0 |
| 十字岔路与盲端 | COMPLETED | 4112 / 4112 | 100.00% | 0.078 | 2 / 0 |
| 环廊 | COMPLETED | 7840 / 7840 | 100.00% | 0.078 | 6 / 1 |
| 家具遮挡 | COMPLETED | 7915 / 7917 | 99.97% | 0.085 | 8 / 3 |
| 0.76 m 窄门 | COMPLETED | 4856 / 4864 | 99.84% | 0.087 | 1 / 0 |
| 0.22 m 狭缝 | INCOMPLETE | 3354 / 3754 | 89.34% | 0.089 | 3 / 3 |
| 轮式里程计距离漂移 0.3% | COMPLETED | 9165 / 9360 | 97.92% | 0.076 | 3 / 1 |
| 需前沿补查的开阔区 | COMPLETED | 5806 / 5808 | 99.97% | 0.073 | 5 / 3 |
| 配置地图裁剪 | INCOMPLETE | 9216 / 40000 | 23.04% | 0.000 | 0 / 0 |

## 用原房间参考图计算覆盖率

离线评价器 `test/evaluate_map.py` 使用 trinary 格式的 YAML 和图像。先从实际 launch 和运行时 world 确认出生点及 odom 原点在世界系中的位姿。评价器在参考图中计算物理可达基座和可观测自由格，将估计地图按独立的变换投影到参考格心。不同任务的估计图分别评价；地图裁剪区域计作未观测。评价结果包含分子、分母、可观测区内尚未知与误报占据的格数、不可观测自由格、不可驶入的自由格、地图外格数以及叠加图。

```bash
python3 test/evaluate_map.py --reference "$LASER_TRUTH_YAML" --floor "$BODY_TRUTH_YAML" \
  --estimate "$RUN/map.yaml" --start-world "$SPAWN_X" "$SPAWN_Y" \
  --world-from-odom "$ODOM_X" "$ODOM_Y" "$ODOM_YAW" \
  --radius 0.2275 --range 8 --output "$RUN/coverage.json"
```

若底盘碰撞与雷达高度使用同一套二维障碍，可省略 `--floor`。叠加图中绿色为已正确建图的自由区，黄色为可观测但仍未知，红色为可观测自由区被标为占据。计数使用参考图坐标系和分辨率；仅提供图片而缺失尺度、原点或出生姿态时无法核算真值覆盖率。

本次域 20 的桥参数指向 WSL 的 `/tmp/rk3576-fortress-2plxonpl/bridge.yaml`。板端没有挂载 WSL 工作区，不能从板端直接打开 `~/rk3576_robot/simulation_ws`。在运行场景的 WSL 终端可用以下命令传回源 launch、已安装场景、运行时生成文件、可见参考栅格和记录场景路径的 manifest。若参考 YAML 在工作区外，在第二条命令末尾加 `--reference /实际路径/map.yaml`。

```bash
scp cat@192.168.137.229:/home/cat/robot_vision/ros2_ws/src/autonomous_exploration/test/collect_fortress_reference.py /tmp/collect_fortress_reference.py
python3 /tmp/collect_fortress_reference.py "$HOME/rk3576_robot/simulation_ws" /tmp/fortress-reference.tar.gz --runtime /tmp/rk3576-fortress-2plxonpl
scp /tmp/fortress-reference.tar.gz cat@192.168.137.229:/home/cat/robot_vision/runs/exploration_fortress_20261204/
```

WSL 已传回当前实际运行的 world 和模型。运行时 world 与安装目录 world 的 SHA-256 均为 `f734c14597a8ebba917b5bdfd51fb85868803c428e7ef9e013c8c13c78098f10`，归档中没有现成的占据栅格。评价使用 [reference_from_sdf.py](../test/reference_from_sdf.py) 将实际 world 的静态模型生成 0.05 m 的独立参考图。激光平面取世界高度 0.241 m，底盘碰撞范围取世界高度 0.003–0.256 m，格心落入几何体即标为占据。地面可观测范围按半径 0.2275 m 的可转动机器人和 8 m 激光计算。

原场景配置的默认出生位姿为世界系 `(-3.4, 0, 0)`。当前计算暂用该位姿作为世界到里程计坐标变换，实际启动命令是否覆盖 `spawn_x`、`spawn_y` 或 `spawn_yaw` 仍待核对；因此以下数字为**按默认出生位姿假设得到的暂定值**。轮式里程计产生的地图漂移保留在估计图中，因而结果也反映几何错位导致的误分类。

| 实验 | 可观测自由格中正确标为自由 | 分母 | 暂定覆盖率 | 标为未知 | 误标为占据 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 首轮 | 29,831 | 37,132 | 80.34% | 5,476 | 1,825 |
| 复测 | 28,859 | 37,132 | 77.72% | 5,353 | 2,920 |

静态 SDF 真值是二维离散近似，车体采用保守外接圆。地图估计将分别有 1,710 与 1,870 个参考障碍格标为自由，这反映地图和真值几何错位的影响，需结合 odom 漂移检查。两次探索均在回程规划失败后停车，覆盖率结果不代表任务完成或成功返航。[首轮评价数据](../../../../runs/exploration_fortress_20261204/reference/first_assumed_spawn.json) · [复测评价数据](../../../../runs/exploration_fortress_20261204/reference/retest_assumed_spawn.json) · [参考图与叠加图](../../../../runs/exploration_fortress_20261204/reference/)

