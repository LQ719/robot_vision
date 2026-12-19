# Humble 二维 SLAM 部署和验收

2026-12-19，在鲁班猫 3 的 ARM64 Ubuntu 22.04 上验证了 Humble slam_toolbox 2.6.10。默认入口仍为 `imu`。完成双机 Fortress 在线回归前，请显式选择 `slam`。测试中使用独立的本机 DDS 域，没有向现场域 20 发控制命令。

## 双机部署

PC 与板端都要使用同一 DDS 域、Fast DDS 和仿真时钟。每个操作终端先运行下面的环境设置。仅在能互通的受控局域网里开放跨机发现。

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_LOCALHOST_ONLY=0
```

PC 使用项目原仿真，确认世界未暂停，保留原来的桥、机器人描述和控制保护节点。已有仿真运行时无需再次启动。

```bash
cd ~/rk3576_robot/simulation_ws
source install/setup.bash
ros2 launch robot_bringup simulation.launch.py
```

RK3576 使用完整仓库。新板需要预先部署 Ubuntu 22.04、Humble 和 rosdep，使用视觉时先按[原视觉环境说明](room-semantics.md)执行项目的 `scripts/install board`。已有 RKNN 环境可以复用。下例使用独立构建目录，以保留旧构建和实验记录。

```bash
sudo apt update
sudo apt install ros-humble-slam-toolbox ros-humble-rmw-fastrtps-cpp \
  nlohmann-json3-dev python3-colcon-common-extensions python3-psutil python3-scipy
export AE_SRC="$HOME/robot_vision/ros2_ws/src"
rosdep install --from-paths "$AE_SRC/autonomous_exploration" --ignore-src -r -y --rosdistro humble
mkdir -p ~/ae-humble
cd ~/ae-humble
MAKEFLAGS=-j2 CMAKE_BUILD_PARALLEL_LEVEL=2 colcon build --packages-select autonomous_exploration \
  --base-paths "$AE_SRC" --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
source install/setup.bash
PYTHONDONTWRITEBYTECODE=1 colcon test --packages-select autonomous_exploration --base-paths "$AE_SRC"
colcon test-result --verbose
```

4 GB 板端若编译内存不足，将 `MAKEFLAGS=-j1 CMAKE_BUILD_PARALLEL_LEVEL=1` 放在构建命令前。查看 `ros2 pkg xml slam_toolbox | grep '<version>'` 核实版本。C++ 算法通过标准消息接入 Toolbox，运行期依赖由 package.xml 声明。服务类型在独立 Python 导出进程中加载。

### 启动与回退

板端选择以下其中一条 launch。独立安装目录不会自动找到原仓库的虚拟环境，视觉开启时设置 `VISION_PYTHON`。

```bash
cd ~/ae-humble
source install/setup.bash
export VISION_PYTHON="$HOME/robot_vision/.venv/bin/python"
ros2 launch autonomous_exploration exploration.launch.py localization:=slam semantics:=false
# 启用原 RKNN、物体融合和视觉补拍
ros2 launch autonomous_exploration exploration.launch.py localization:=slam
# 退出运行中的 launch 后，回退至 IMU 或原始轮式基线
ros2 launch autonomous_exploration exploration.launch.py localization:=imu
ros2 launch autonomous_exploration exploration.launch.py localization:=wheel semantics:=false
```

`exploration_imu.launch.py` 仍固定选择 imu。RobotScope 沿用 `record_decisions:=true` 及原有采集工具。不要同时启动两种定位、另一套 SLAM、静态 map → odom 或其他速度源。切换模式前先 stop，等待 launch 完整退出。

另一个同域终端加载板端工作区。现场确认仿真运行、TF 正常、周围安全、状态为 IDLE 且 input_ready 为 true，再显式启动。start 前探索节点不会驱动车辆。

```bash
source ~/ae-humble/install/setup.bash
ros2 topic info /cmd_vel -v
ros2 topic info /map -v
ros2 run tf2_ros tf2_echo map base_link --ros-args -p use_sim_time:=true
# 退出 tf2_echo 后查看状态
ros2 topic echo /exploration/status --once
ros2 service call /exploration/start std_srvs/srv/Trigger '{}'
```

PC 另开终端加载 Humble、设置相同 DDS 环境，运行 `rviz2 -f map --ros-args -p use_sim_time:=true`。有源码时使用配置文件。

```bash
rviz2 -d ~/robot_vision/ros2_ws/src/autonomous_exploration/rviz/exploration.rviz \
  -f map --ros-args -p use_sim_time:=true
```

在 RViz 的 Map 显示项选择 `/exploration/map` 或 `/map`，可靠性 Reliable，持久性 Transient Local。两层重叠时只显示其中一层。可叠加 /scan、RobotModel、TF、/exploration/global_path、/exploration/trajectory、/exploration/topology、/exploration/frontiers、/exploration/target 和 /exploration/semantic_markers。切回 imu 后用 `ros2 param get /autonomous_exploration fixed_frame` 查询本次独立坐标系，wheel 用 odom。

## 坐标、地图及控制

```text
map         SLAM Toolbox 只发布 map → odom
 └─ odom    PC 仿真提供 odom → base_link 及 /odom
     └─ base_link
         ├─ laser_link    仿真外参
         ├─ imu_link
         └─ 相机光学系     按图像的 frame_id 查询
```

- 原算法把 IMU 航向与轮子平移按时间插值，或直接使用轮式位姿。各束激光按首末位姿去畸变，Grid::integrate 累加射线证据，维护自由度、膨胀和地图扩展。旧实现用单边长度表达正方形。这两种模式仍可用。IMU 只在 imu 分支启动，发布独立的 exploration_imu_odom_*，不会重发 base_link。
- SLAM 直接消费 /scan 与 TF，独立进程执行异步匹配、Karto 图和 Ceres 优化。探索节点校验 /odom 速度、位姿和时间连续性，用它累计行驶距离。扫描首尾在各自非零采样时刻查询 map → base_link、odom → base_link 和雷达外参，核对 odom，逐束插值。控制用扫描中点的全局位姿和此后的局部相对运动。TF 查询失败时等同一时刻的历史数据或停车。Toolbox 接收原始扫描，探索端的逐束补偿用于局部控制与感知。
- /map 使用 nav_msgs/OccupancyGrid，深度 1、可靠、transient local。独立回调根据 width、height、resolution、平移和原点 yaw 建立一版完整 Grid，坐标逆旋转后向下取整，索引为 y × width + x。0 到 19 自由，66 到 100 占据，-1 与其余中间值未知。图外、未知和占据都会阻挡足迹。使用 URDF 全碰撞体外接圆和额外 0.10 m 安全距离，逐行计算安全圆与栅格方块的覆盖。每轴最大 2048，异常图拒收。SLAM 分支禁止调用 integrate。
- 工作线程把同一时段的地图与 /slam_toolbox/graph_visualization 中的 Karto 顶点一起提交。版本号单调递增。DFS、A*、Dijkstra、前沿、补拍、返航和制动使用同一版地图，每次换版重新检查剩余路径。/exploration/map 输出相同几何的三值栅格。多次前沿确认要求不同的地图版本。
- 20 Hz 墙钟控制使用独立回调组，不等待规划锁。新图尚未提交、校正待复核或路径不可用时先发零。地图转换、规划、图优化和磁盘写入都在其他执行路径。手动保存先冻结探索状态，再释放管理锁进行导出。激光局部制动独立于地图更新。速度只经过 /cmd_vel → /control_guard → /sim/cmd_vel_safe → /sim_bridge。
- 对比本机收包间隔与仿真时间。/odom 限 0.30 s，/scan 限 0.50 s，有效采样 TF 限 0.40 s，成功匹配的 /pose 限 1.60 s，/map 与图顶点分别限 3.50 s。监测协方差、激光盲区、跳变、保护链参数和重复源。仿真时钟停止或回拨会制动，SLAM 时间回拨后须重启本次进程。/exploration/status 的 input_reason、reason、map_revision、map_stamp 和 slam_corrections 可用于排查。

### 闭环和语义

对比扣除 odom 相对运动后的扫描位姿以及同 ID 的图顶点。平移修正达 0.08 m 或航向差达 0.08 rad 时清空引导与失效候选，等待校正后地图、更新的观测与安全足迹，再重新规划。历史坐标按局部顶点变化重新投影，启动位姿、节点及轨迹依据采样时间限定顶点区间。DFS 栈保存 ID，返航与父节点还需核对激光特征，校正跳入容差圆时必须有独立的里程证据。无法确认就保持停车和原栈。

Humble 顶点标记只提供优化位置。局部转角依据邻近、长度稳定的 ID 基线估计，退化时导航只修正平移，并复核可行性。这个近似无法重建每一次曝光的精确优化姿态。相机按曝光时刻查询 map TF，扫描支撑按其采样时间另查 TF。将检测射线、相机原点与激光命中绑定到近期顶点，再投影后去重、融合和绘图。缺历史 TF、锚点丢失或方向不确定时舍弃相应定位证据。恢复后视觉开新段，保留旧快照的物体结果。

## 参数与调试

以[上游 2.6.10 异步配置](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/config/mapper_params_online_async.yaml)、[Humble 版处理逻辑](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/slam_toolbox_common.cpp)和[图顶点发布实现](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/loop_closure_assistant.cpp)为依据。板上首帧后读取的 45 个 ROS 参数与 [slam_humble.yaml](../config/slam_humble.yaml) 一致，另有 40,000,000 字节栈大小由[异步入口的临时节点](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/slam_toolbox_async_node.cpp)读取，已核对启动日志。没有使用其他发行版的 restamp_tf。需要替换 YAML 可指定 `slam_params_file:=/绝对路径.yaml`。

| 参数组 | 当前值与调试依据 |
| --- | --- |
| 模式与时钟 | mapping、use_sim_time=true，map、odom、base_link、/scan |
| 雷达与栅格 | 360 束、10 Hz、0.12 至 8 m，0.05 m/格，min_pass_through=2，occupancy_threshold=0.1。该阈值在 Karto 生成三值栅格前使用 |
| 频率与 TF | map_update_interval=1.0 s，transform_publish_period=0.04 s，transform_timeout=0.16 s，tf_buffer_duration=10 s，scan_queue_size=2。先查时钟和桥的时延再调队列 |
| 匹配 | use_scan_matching=true，minimum_travel_distance=0，minimum_travel_heading=0.08，minimum_time_interval=0.4 s。Humble 的外层距离门限会过滤纯转动，时间限频仍允许静止时有匹配心跳。长时间静止也会增加图规模 |
| 闭环与优化 | do_loop_closing=true，Ceres SPARSE_NORMAL_CHOLESKY，link_scan_maximum_distance=1 m，闭环搜索距离 1.5 m，搜索域 2 m，粗细匹配门限 0.50、0.60。重复墙面误匹配时先复核扫描和 TF，再检查搜索距离与门限。缩紧会漏掉部分真实闭环 |
| 板端 | OMP 和 OpenBLAS 各限 1 线程。Ceres 仍使用自身线程池，本机日志显示 50 线程请求被运行库限制到 8。监控 /pose 间隔、地图周期、内存与控制 P95，时延超限先停车排查 |

## 停车、保存与恢复

推荐在活动任务中暂停，确认已停车且定位正常后保存，保持仿真时钟和 Toolbox 运行。服务返回快照的绝对目录。

```bash
ros2 service call /exploration/pause std_srvs/srv/Trigger '{}'
ros2 service call /exploration/save std_srvs/srv/Trigger '{}'
# 同一进程继续任务
ros2 service call /exploration/resume std_srvs/srv/Trigger '{}'
# 需要结束当前任务时使用
ros2 service call /exploration/stop std_srvs/srv/Trigger '{}'
```

快照包含 map.pgm、map.yaml、slam.posegraph、slam.data、slam_manifest.json、anchors.csv、anchor_epochs.csv、topology.yaml（含 DFS 栈）、trajectory*.csv、trajectory-map.png、metrics.csv、summary.yaml 和诊断数据。启用语义时还导出 detections.jsonl、objects.json 与 room-summary.png。map_odds.bin 仅为旧算法射线证据，PGM 也无法恢复位姿图。Toolbox 序列化服务与任务快照没有跨进程原子事务，恢复时要再次核对历史顶点和现场。若直接退出 launch 时 Toolbox 已离线，可能只保留诊断数据。没有有效清单的 SLAM 目录不能恢复。

在现场未移动、原仿真时钟连续的条件下退出原板端 launch，用保存返回的目录重启。

```bash
source ~/ae-humble/install/setup.bash
SNAP=/绝对路径/manual-时间戳-进程号
ros2 launch autonomous_exploration exploration.launch.py localization:=slam \
  slam_snapshot:="$SNAP" semantics:=false
# 另一同域终端，加载工作区后
ros2 topic echo /exploration/status --once
ros2 service call /exploration/recover std_srvs/srv/Trigger '{}'
# 仅在恢复返回 success=true，且确认安全后执行
ros2 service call /exploration/start std_srvs/srv/Trigger '{}'
```

launch 校验文件摘要、v2 版本、map/odom/base_link、校正状态和有限位姿，以 map_file_name 与 map_start_pose 恢复。recover 复核地图时间、分辨率、外形、栈帧和来边、现场激光签名、静止速度、足迹和可达路径，成功后仍停车。start 再核验，resume 无法跳过此流程。支持可验证的回溯、闭环返回、失败返回和返航上下文，另允许有一致活动边的暂停 BRANCH 及已回到根节点的 CHECKING_FRONTIER。未完成建栈、无法确认的转场或补拍、完成与主动停止的记录不能直接续跑。响应的 message 会说明拒绝原因。

## 回归与复测

标准 colcon 测试在源包 test 目录注册。ROS 集成测试通过本机隔离域创建合成传感器、保护端点并启动被测节点。没有本机 slam_toolbox 时真实启动用例会标记跳过。使用以下独立脚本可增加 ROS 长时闭环、归档激光回放、TF 和开发板 NPU 验证。输出目录必须尚不存在，传感器实录及归档初始评估需保留原仓库相对路径。

```bash
source /opt/ros/humble/setup.bash
source ~/ae-humble/install/setup.bash
cd ~/robot_vision/ros2_ws/src/autonomous_exploration
export PYTHONDONTWRITEBYTECODE=1 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
OUT=$(mktemp -d)
python3 test/compare_modes.py imu "$OUT/imu"
python3 test/compare_modes.py slam "$OUT/slam"
python3 test/replay_slam.py "$OUT/west" --rate 1
~/robot_vision/.venv/bin/python test/check_slam_vision.py --npu
```

| 需核对的行为 | 验证位置 |
| --- | --- |
| 矩形、旋转原点、负坐标、分辨率、未知区、外形膨胀、错误消息、地图扩展 | test_slam.cpp 的 SlamMap |
| 新障碍使直线路线失效，A* 绕行与 Dijkstra 代价改变 | ExpansionAndObstacleChangeAStarAndDijkstra |
| 近障制动、禁止二次积分、闭环不虚增里程、同坐标不同时段的轨迹校正 | test_slam.cpp 的 SlamMission |
| 时钟暂停、回拨、雷达和里程计断流、保护链、历史 TF 缺失、过期地图、丢失定位、单帧异常里程计 | test_ros_safety.py、test_ros_slam.py |
| 真实 launch 三模式、显式 start、保存、重启加载、recover 二次核验 | test_ros_slam.py |
| 外部地图双房间 DFS、返航到真实启动点、回溯中注入跳变保留原栈 | test_scenes.cpp、compare_modes.py |
| 多视角定位去重、闭环锚点重投影、曝光与激光各自取时 | test_semantics.py、check_slam_vision.py |

### 西侧 Fortress 传感器归档

原始对照见 [DFS 验证记录](dfs-validation.md) 和 `runs/fortress-live-20261206/west-quality.json`。实录取相同的 519.60 s 任务窗口，按消息时间排序，由 /odom 构造回放 TF，提供归档 /tf_static、/scan 和模拟 /clock，仅启动真实异步 Toolbox。没有发送速度指令。5,197 帧激光得到 1,292 个匹配位姿。日志中有 13 条 TF 消息过滤丢帧提示，最大匹配间隔 0.497 s。实测 1 倍速墙钟 519.94 s，Toolbox 单进程 CPU 54.39%（100% 为一个核），采样峰值 RSS 66.90 MiB。

Toolbox 完全退出后，才调用 test/evaluate_map.py 与原离线参考几何。以首帧独立配准建立固定变换，不用末帧进行二次拟合。末位姿时刻比归档结束早约 0.10 s，终点平移差用于观察漂移，无法替代完整轨迹 ATE。

| 同一西侧轨迹 | 归档 IMU 在线任务 | 当前 SLAM 等速回放 |
| --- | ---: | ---: |
| 可达自由区正确覆盖 | 27,657 / 27,662，99.98% | 27,657 / 27,662，99.98% |
| 可见自由区正确覆盖 | 36,439 / 37,132，98.13% | 35,963 / 37,132，96.85% |
| 占据格心到参考表面距离 P95 | 3.16 cm | 4.82 cm |
| 参考障碍被误判为自由的格数 | 101 | 32 |
| 末位姿相对独立末帧配准的平移差 | 1.23 mm | 3.88 mm |
| 估计终点到起点 | 2.55 cm | 2.79 cm |

归档 IMU 任务为 COMPLETED，56.19 m，激光独立测得返航误差 2.44 cm。回放遵循原记录，无法据此认定 SLAM 自主行驶路程、时间或完成率。先前宽松门限和两倍速试验中曾出现 1.42 m 位姿跳变。缩小搜索范围并切换到等速后，相邻匹配位姿最大位移 8.22 cm，两次条件不同，不能单独归因于门限变化。

### 板端视觉

测试在真实 RK3576 NPU 上读取 4 张仓库内留存图像，原检测器返回的候选数量依次为 3、0、2、2。工具链为 2.3.2，板端 librknnrt 为 2.1.0，提示版本不一致和静态模型无动态范围信息。独立几何用例使用受控标定与 TF，图像 1.50 s、扫描 1.53 s，两者按各自时间插值，验证物体落点、旋转后落点及缺历史 TF 拒绝定位。未测实时相机端到端精度或全程视觉帧率。

### 双房间 ROS 闭环与发现的问题

`test/compare_modes.py` 运行真实探索节点与所选定位节点。传感器、差速运动、控制保护与桥为隔离的测试夹具，底盘只取 /sim/cmd_vel_safe。两房总尺寸 6 × 4 m，通道宽 1 m，雷达外参向前 0.06 m，简化碰撞外形 0.35 × 0.30 m，半径 0.2305 m。轮子累计平移带 0.2% 比例误差，转角带 0.4% 比例误差及行程偏差，模拟 IMU 航向有 0.001 rad 正弦扰动。真实几何仅供夹具产生传感器观测、计算碰撞余量与离线打分，导航侧没有真值输入。

一次停靠在最终地图复核时，航向差由容差内变为 0.10032 rad，超过 0.10 rad，安全退出 ERROR。当时实际离起点 6.12 cm。现 SLAM 控制角度死区为验收值的 50%，运动状态在 75% 内转入停靠复核。最终验收位置和航向仍各为 0.10 m 和 0.10 rad。两处足迹均安全时可按原重试上限重新求路。该失败现场随验证包保存于 rooms/drive-slam。修正后的两个独立测试分别完成 7.88 m、7.12 m，回到起点误差 3.79 cm、4.68 cm。两趟均有 2 次回溯，未触发大幅闭环校正。大幅跳变、重访、拒绝错误弹栈通过另外注入的确定性用例验证。

单帧里程计连续性从节点匹配半径中分离。SLAM 平移允许 0.025 m 加按速度与时间差计算的增量余量，航向使用至多 0.05 rad 基础余量，再加允许转动量。无效值和短时不可能的位移会锁存停车。保护速度话题要求仅有一个 guard 发布端。

测试含义与限制如下。

- 覆盖率在统一的 5 cm 参考格上统计两个房间的实际自由格有多少被判定为自由。几何误差为已占据格中心到最近有限墙段的距离 P95。此口径与西侧实录的 SDF 可见区分母不同。
- 定位误差取最终位置与模拟底盘的平面距离。实际返航误差与路程来自独立的模拟底盘状态，时长取任务快照的仿真时间。速度命令生成、拓扑选择与坐标估计不读取评估结果。
- CPU 统计活动期内 launch 直接子进程的用户态及内核态 CPU 时间除以墙钟时间，100% 为一核。内存是采样时各子进程 RSS 之和的峰值，可能重复计入共享页。控制周期用 control.csv 相邻单调时钟起点计算，包含启动与停车。测试关闭视觉，同一板上也运行其他隔离域测试。小样本存在调度与路径差异，不能外推到完整 Fortress 或真实机器人。
- PC 的 Fortress、网络发现与丢包、原 control_guard 和 sim_bridge 的联动、RViz 图形界面、实时摄像头与 RobotScope 全链路仍待实机联调。两套模式需从相同初始条件分别多次运行，独立记录时钟中断、定位丢失、地图扩展、闭环与近障制动。验收前保持 imu 为默认值。

### 最终一轮对照

以下为 2026-12-19 同板双房间验收样本。两个模式分别运行在隔离域，使用最后一次安全修改后的 Release 二进制。验证包中 rooms/check-imu 与 rooms/check-slam 是本表原始数据。

| 指标 | IMU | SLAM |
| --- | ---: | ---: |
| 自由格覆盖率 | 97.83% | 97.33% |
| 占据格心到墙面距离 P95 | 2.50 cm | 4.62 cm |
| 最终定位平移误差 | 0.52 mm | 0.72 mm |
| 实际起点返航误差 | 8.33 cm | 4.49 cm |
| 完成趟数 | 1 / 1 | 1 / 1 |
| 实际路程 | 12.55 m | 7.49 m |
| 节点估计路程 | 12.58 m | 7.51 m |
| 任务仿真时间 | 133.46 s | 93.05 s |
| start 到收到终态的墙钟时间 | 134.05 s | 94.77 s |
| 平均 CPU | 59.56% | 46.89% |
| 进程 RSS 合计采样峰值 | 84.50 MiB | 72.00 MiB |
| 控制周期中位数 / P95 | 50.00 / 50.25 ms | 50.00 / 50.36 ms |
| 最长控制周期 | 72.59 ms | 69.86 ms |
| 控制周期样本 / 记录丢弃 | 2,724 / 0 | 1,919 / 0 |
| DFS 回溯 / 急停 | 3 / 0 | 2 / 0 |
| 最小中心到障碍距离 | 41.96 cm | 47.15 cm |

两者均为 COMPLETED。SLAM 快照显示地图来源为 slam_toolbox，121 × 80 格，版本 94，共 213 个顶点。该样本中 SLAM 路程较短，栅格几何误差更大，不能凭单次测试判定整体优劣。另一次 IMU 对照因前沿转场变化行驶了 25.92 m。此次未对双机在线探索通过率作推断。

原生 C++17 构建成功。colcon 执行 13 个 CTest 目标，test-result 汇总 80 项，0 错误、0 失败、0 跳过。另在快照副本上按文件分别篡改地图、位姿图、顶点表、时间索引、拓扑，5 项全部拒绝。视觉环境单独执行的 4 张图像检测耗时为 36.16 至 53.50 ms/张，包含原模型的局部补检。验证时使用临时目录中的 Humble arm64 发行包与构建依赖，未向系统安装软件，未写原工作区构建目录和历史数据。新部署需按前文安装依赖。
