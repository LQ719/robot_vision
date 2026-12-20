# Humble 二维 SLAM 部署和验收

2026-12-19，在鲁班猫 3 的 ARM64 Ubuntu 22.04 上验证了 Humble slam_toolbox 2.6.10。域 20 的早期任务曾受控停车并经人工核验恢复。后续双机 Fortress 任务 147294 一次完成探索与返航，全程无重载、急停或规划失败。通过该次仿真和隔离域安全测试后，将 `exploration.launch.py` 默认值改为 `slam`。更新后的补拍策略已做离线和闭环场景测试，尚未再次跑完整的 PC 与开发板联合任务。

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
MAKEFLAGS=-j1 CMAKE_BUILD_PARALLEL_LEVEL=1 colcon build --packages-select autonomous_exploration \
  --base-paths "$AE_SRC" --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
source install/setup.bash
PYTHONDONTWRITEBYTECODE=1 colcon test --packages-select autonomous_exploration --base-paths "$AE_SRC"
colcon test-result --verbose
```

4 GB 板端建议用单编译线程，并避开运行中的高负载仿真。查看 `ros2 pkg xml slam_toolbox | grep '<version>'` 核实版本。C++ 算法通过标准消息接入 Toolbox，运行期依赖由 package.xml 声明。服务类型在独立 Python 导出进程中加载。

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

这台板上使用 RobotScope 跟踪时，从 `~/robot_vision/ros2_ws` 执行 `source ../robotscope/build-v31/trace-env.bash`，再执行上面的单条 launch。这样仍将结果写入同步脚本监视的 `ros2_ws/exploration_runs`。通过 `ros2 pkg prefix autonomous_exploration` 核对所用构建。默认定位的启动测试不传 localization，实际检查 /slam_toolbox 参数服务、/map、探索状态的 map_source 与 fixed_frame、停车、位姿图导出和重新加载。缺少依赖、TF 或地图时不能自动降级到里程计运动。

`exploration_imu.launch.py` 仍固定选择 imu。RobotScope 沿用 `record_decisions:=true` 及原有采集工具。不要同时启动两种定位、另一套 SLAM、静态 map → odom 或其他速度源。切换模式前先 stop，等待 launch 完整退出。

在设备树包含 rockchip,rk3576、可用 CPU 为 0 至 7 且有 /usr/bin/taskset 的板上，SLAM 加 NPU 视觉默认使用 `rk3576_affinity:=auto`。两个视觉进程使用核 0 至 3，探索节点使用核 3 至 6，SLAM Toolbox 使用核 4 至 7。该配置只选择各进程可以使用的核，不修改系统调频、实时优先级或其他应用。可传入 `rk3576_affinity:=off` 使用系统默认调度。关闭语义、CPU 推理、其他平台、受限 CPU 集合或其他定位模式均不会自动绑定。长任务需同时关注视觉吞吐和定位、控制时延。

**重复启动排查**。同一 Linux 网络命名空间和 ROS_DOMAIN_ID 内，本包的 slam、imu、wheel 三种入口共用一个启动锁。后台服务和终端也共用这个锁。后启动的 launch 会在创建节点前退出，原进程仍可用。原 launch 退出后系统自动释放，无需删除锁文件。外部遥控器、其他机器和旧版本仍由运行时的 ROS 话题检查拦截。

遇到“检测到其他速度指令发布者”，先检查 `ros2 topic info /cmd_vel -v`。正常只有一个 `/autonomous_exploration` 发布者，订阅者包括 `/control_guard`。两个同名发布者的 GID 不同也表示冲突。通过 `pgrep -af 'ros2 launch autonomous_exploration'` 确认是否同时运行了终端和后台实例。若两套 SLAM 已经同时运行并产生两份地图或“历史顶点丢失”，请确认停车，退出冲突实例，核实 `/cmd_vel` 和 `/map` 不再有发布者后只重启一套。不要跨图续接任务。仅在一套 SLAM 且 `input_ready` 为 true 时才能启动新任务。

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
- 20 Hz 墙钟控制使用独立回调组，不等待规划锁。新图尚未提交、校正待复核或路径不可用时先发零。地图转换、规划、图优化和磁盘写入都在其他执行路径。手动保存先冻结探索状态，再释放管理锁进行导出。连接检查与保护节点参数回调使用默认互斥组，与可能耗时数秒的恢复文件校验分开。有效检查超过 2.5 秒未刷新仍会锁存停车。激光局部制动独立于地图更新。速度只经过 /cmd_vel → /control_guard → /sim/cmd_vel_safe → /sim_bridge。
- 激光、里程计、IMU、关节和 SLAM 位姿使用独立的互斥回调组，避免同一订阅的后到帧先写入缓存。时间确实倒退的里程计消息仍触发保护。激光对时、地图更新、语义解析、服务和 20 Hz 控制在组外运行。
- 对比本机收包间隔与仿真时间。/odom 限 0.30 s，/scan 限 0.50 s，有效采样 TF 限 0.40 s，成功匹配的 /pose 限 1.60 s，/map 与图顶点分别限 3.50 s。监测协方差、激光盲区、跳变、保护链参数和重复源。仿真时钟停止或回拨会制动，SLAM 时间回拨后须重启本次进程。/exploration/status 的 input_reason、reason、map_revision、map_stamp 和 slam_corrections 可用于排查。

### 慢仿真与停车排查

- SLAM 模式下，里程计收包间隔超过 0.30 s 时立即发零、暂停决策并拒绝启动与恢复。若时间戳仍在 0.30 s 以内且其他检查正常，最多等到上次有效收包后的 `min(scan_timeout, 2 × odom_timeout)`，默认 0.50 s。新里程计通过检查后才能继续。重复戳不会延长等待。到达等待上限、数据无效或时间戳超限仍锁存急停。wheel 与 imu 的超时策略不变。
- 可选的 [Humble 加速库](../tools/humble_grid/README.md) 在本项目的 SLAM 仿真启动中兼顾传感器时间与墙钟时间。若 0.70 s 内还未选中下一帧，它允许时间戳前进的新扫描提前进入匹配。正常等速仿真仍按 0.50 s 的传感器间隔选帧。只有实际成功的匹配才刷新定位心跳。原版 Toolbox 不识别此选项。
- 当 /pose 仍在到达而采样时间持续落后时，检查建图端的激光积压。上述加速库在本项目的异步单帧配置下将建图端的 DDS 历史深度与 TF 队列都设为 1，跳过已经超过变换等待时限的后续候选扫描。控制节点订阅和 1.60 s 定位时间戳保护不变。`test/check_slow_slam.py` 覆盖旧扫描、恢复新扫描、慢仿真和时钟冻结。
- 区分 TF 消息接收时间与变换时间戳。双机运行期间，同一只读节点用两种 QoS 同时订阅 290 秒。map → odom 的最长收包间隔在 Reliable 下为 2.022 秒，Best Effort 下为 0.094 秒。两者也都出现过消息仍在到达而变换戳没有更新的情况。该观测不能单独确定某次急停的原因。为减少重传等待，探索节点的 SLAM 模式单独使用 Best Effort 接收动态 /tf，深度仍为 100。/tf_static 保留 Reliable 和 Transient Local。Best Effort 可能丢帧，动态链按采样时刻查不到时仍制动。IMU、wheel 和地图的订阅策略不变。
- 地图和顶点提交期间，接收端可能已对齐新帧，决策端仍持有上一帧。旧观测过期就发零。若队列中已有更晚的有效观测，先取出并处理新帧，再重新判断是否能决策。这段等待不刷新引导或规划时间戳。没有新帧可用时仍锁存停车。

- 单独检查匹配心跳的时间戳和收包间隔。若仅墙钟间隔超过 1.60 s，立即停车，仿真时间内仍新鲜的匹配最多可等待一个对时周期。墙钟间隔超过 2.00 s 或仿真戳超过 1.60 s 时锁存。定位无效、协方差异常直接锁存。

- 默认在有效激光对时年龄超过 0.40 s 时立即制动。前一帧已正确对时、仿真戳仍在 0.40 s 内、没有未解决的 TF 缺口，且只是在等下一帧或新帧刚进入一个调度周期时，SLAM 模式保持零速、暂停决策。慢仿真中允许在制动状态下等到上次有效对时或收包后的 0.80 s，先到者为准。达到上限即锁存。收到有效新帧才允许继续已启动的任务。不会用最新 TF 补历史缺口。
- 区分已对时旧帧的年龄和队首帧的等待时间。旧帧过期即停车。已启动的 SLAM 任务在雷达持续到达、队列中仍有最近 0.40 s 内的扫描、其余检查通过时，允许在零速下再等一个对时周期。通常距最后有效帧的仿真时间或接收墙钟达到 0.80 s 即锁存急停。队列中迟到的过期帧不能刷新计时。除上述已对时且仿真戳仍新鲜的等待窗口外，雷达断流 0.50 s 即锁存。里程计异常、定位失效及其他故障仍单独处理。
- 连续回环优化时，全局 TF 可能迟到。仅当同一采样时刻的 odom 变换与里程计一致、全局变换查询仍在等待插值、发零后有新鲜的静止里程计反馈时，允许在制动状态下等待至定位心跳时限或四个对时周期，以较短者为准，默认 1.60 s。仿真时间和墙钟仍从最后有效帧独立计时。等待时禁止启动和恢复，规划暂停，控制持续发零。锁存后即使 TF 补齐也必须显式解锁。
- 检查 `/exploration/status` 的 `reason` 和 `input_reason`。前者保留停车原因，后者反映当前输入。诊断中的 rx_s 表示距上次收到激光的墙钟秒数，aligned_s 表示距上次成功完成对时的墙钟秒数，sim_s 是扫描在仿真时钟下的年龄，queue 是待处理帧数，pending_s 和 newest_s 分别表示队首和队尾采集时间距仿真当前时间的秒数。
- 只有原探索进程仍在，且输入和现场安全复核通过，才能显式请求 `/exploration/resume`。开发板重启后内存中的栈和位姿图已丢失。仅有语义分段、旧 IMU 地图或截图都不能恢复 SLAM 任务。须有同一任务的完整校验快照，否则按新任务处理。
- RobotScope 使用[板端采集和 PC 显示说明](../../../../robotscope/docs/user_guide.md)。启用语义时，两个 Python 节点使用 C++ 提取的带时间戳顶点，避免分别反序列化完整 RViz 图。相机在推理线程等曝光 TF 的截止时间为收图后 280 ms，不阻塞运动控制。

### 闭环和语义

对比扣除 odom 相对运动后的扫描位姿以及同 ID 的图顶点。平移修正达 0.08 m 或航向差达 0.08 rad 时清空引导与失效候选，等待校正后地图、更新的观测与安全足迹，再重新规划。历史坐标按局部顶点变化重新投影，启动位姿、节点及轨迹依据采样时间限定顶点区间。DFS 栈保存 ID，返航与父节点还需核对激光特征，校正跳入容差圆时必须有独立的里程证据。无法确认就保持停车和原栈。

Humble 顶点标记只提供优化位置。局部转角依据邻近、长度稳定的 ID 基线估计，退化时导航只修正平移，并复核可行性。这个近似无法重建每一次曝光的精确优化姿态。相机按曝光时刻查询 map TF，扫描支撑按其采样时间另查 TF。将检测射线、相机原点与激光命中绑定到近期顶点，再投影后去重、融合和绘图。缺历史 TF、锚点丢失或方向不确定时舍弃相应定位证据。恢复后视觉开新段，保留旧快照的物体结果。

## 参数与调试

以[上游 2.6.10 异步配置](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/config/mapper_params_online_async.yaml)、[Humble 版处理逻辑](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/slam_toolbox_common.cpp)和[图顶点发布实现](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/loop_closure_assistant.cpp)为依据。板上首帧后读取的 45 个 ROS 参数与 [slam_humble.yaml](../config/slam_humble.yaml) 一致，另有 40,000,000 字节栈大小由[异步入口的临时节点](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/slam_toolbox_async_node.cpp)读取，已核对启动日志。没有使用其他发行版的 restamp_tf。需要替换 YAML 可指定 `slam_params_file:=/绝对路径.yaml`。

| 参数组 | 当前值与调试依据 |
| --- | --- |
| 模式与时钟 | mapping、use_sim_time=true，map、odom、base_link、/scan |
| 雷达与栅格 | 360 束、10 Hz、0.12 至 8 m，0.05 m/格，min_pass_through=2，occupancy_threshold=0.1。该阈值在 Karto 生成三值栅格前使用 |
| 频率与 TF | map_update_interval=2.0 s，transform_publish_period=0.04 s，transform_timeout=0.46 s，tf_buffer_duration=10 s，scan_queue_size=1。降低大图重建频率，限制进入匹配器的积压。Humble 将 transform_timeout 加到最近收到的雷达时间上发布 map → odom。0.46 s 覆盖 10 Hz 雷达四个周期及传输抖动，仅用于 Toolbox 发布变换。过大将推迟闭环校正生效，探索侧独立的制动期限仍为 0.40 s |
| 匹配 | use_scan_matching=true，minimum_travel_distance=0，minimum_travel_heading=0.08，minimum_time_interval=0.5 s。Humble 的外层距离门限会过滤纯转动，时间限频仍允许静止时有匹配心跳。长时间静止也会增加图规模 |
| 闭环与优化 | do_loop_closing=true，Ceres SPARSE_NORMAL_CHOLESKY，link_scan_maximum_distance=1 m，闭环搜索距离 0.8 m，搜索域 2 m，粗细匹配门限 0.50、0.60。重复墙面误匹配时先复核扫描和 TF，再检查搜索距离与门限。缩紧会漏掉部分真实闭环 |
| 板端 | OMP 和 OpenBLAS 各限 1 线程。Ceres 仍使用自身线程池，本机日志显示 50 线程请求被运行库限制到 8。监控 /pose 间隔、地图周期、内存与控制 P95，时延超限先停车排查 |

### 大图重建和重复闭环

在 [2.6.10 Karto 源码](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/lib/karto_sdk/src/Mapper.cpp) 中，FindPossibleLoopClosure 按 loop_search_maximum_distance 挑选候选链，LinkChainToScan 又以 link_scan_maximum_distance 判断能否连边。匹配通过后 TryCloseLoop 会调用 CorrectPoses。当候选距离超过连边门限时，可能反复求解仍无法形成对应边。默认保留闭环，使用 0.8 m 搜索半径和 1.0 m 连边门限。较大房间或漂移更明显的传感器需重新评估闭环召回率。

同一份 5,554 个顶点的现场图与停车扫描在隔离域分别回放 22 秒。原半径 1.5 m 的 17 个不同状态样本均未就绪，改为 0.8 m 后 22 个样本均就绪。两次进程日志中的 Ceres 线程数提示分别为 44 和 1 条，仅用于对比求解活动，不能当成闭环成功次数。

对于已经很密集的旧图，可以在重载命令中显式加 `slam_dense_graph:=true`。它在 `slam_params_file` 后覆盖三个 Humble 参数，分别将 link_scan_maximum_distance 设为 0.60 m，loop_search_maximum_distance 设为 0.45 m，map_update_interval 设为 2.3 s。保留扫描匹配、闭环与 3.5 s 地图超时。默认关闭，较小的半径可能漏掉大漂移后的真实闭环。9,866 顶点返航现场的停车扫描回放中，常规设置有 5/20 个状态样本就绪，上述设置有 17/21 个样本就绪。这是短时对比，只在该次返航尾段用过这组参数，尚未验证全程采用它的效果。

[可选的板端并行栅格重建](../tools/humble_grid/README.md) 在 Toolbox 中合并整数计数，保留原算法的占据阈值。以下为初版四路并行的测量。RK3576 上使用同一时刻 4,969 至 4,979 帧的扫描集合做了六次双路计算，宽高 199 × 199，两个结果逐格相同。并行耗时中位数 416 ms，串行 1,157 ms。这是隔离回放计时，在线运行关闭双路比对。

### 补拍期间的闭环

补拍站点和控制目标使用 map 坐标。环视时用激光中点对应的 odom 航向累计带符号的实际转角，防止校正跳变被当成转动。SLAM 校正会撤销速度引导，等待新地图与扫描复核。到站时先按原规划目标验证容差，随后以实际停车点复核。若当前位置仍在同一个站点容差内且足迹安全，沿用实测转角。若校正后离开站点，重新规划，重新抵达再从零开始环视。

已到站的原地环视中，每版新地图最多更新一次累计校正的参考扫描。扫描必须晚于该地图，到站后连续里程增量不超过 1 mm，当前位姿与站点偏差小于校正距离阈值的一半，单次实测正转角大于 0.003 rad，足迹和站点容差均通过。单帧跳变和累计偏差检查先于此步骤。等待校正、行驶或没有新图时不重置参考。站点、实测转角和总里程保持不变。

## 停车、保存与恢复

正常返航后无需再调用保存服务。节点先停车，冻结探索快照和语义会话的截止时刻，后台串行执行该快照的写盘、图序列化和出图。状态线程仍定期发布进度。此时不要关闭 Toolbox，等待 `archive_state=SAVED` 再退出。自动导出尚未结束时，启动、恢复和重复保存请求会被拒绝。停止服务会释放管理锁再等待导出结果。若看到 `FAILED`，保留现场并检查节点日志、图片和位姿图清单，切勿仅凭 `COMPLETED` 推断快照可恢复。

在板端工作区的 `exploration_runs` 中，用 `readlink -f latest-room-summary.png` 与 `readlink -f latest-trajectory.png` 核对两个文件是否属于同一个任务。独立 PC 的图片同步操作见 [RobotScope 使用手册](../../../../robotscope/docs/user_guide.md#让导航页在任务结束后自动换图)。同步到监控页的文件不包含 SLAM 恢复所需的整套位姿图。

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

launch 校验文件摘要、v2 版本、map/odom/base_link、校正状态和有限位姿，以 map_file_name 与 map_start_pose 恢复。recover 复核地图时间、分辨率、外形、栈帧和来边、现场激光签名、静止速度、足迹和可达路径，成功后仍停车。start 再核验，resume 无法跳过此流程。支持可验证的回溯、闭环返回、失败返回和返航上下文，另允许有一致活动边的暂停 BRANCH 、已回到根节点的 CHECKING_FRONTIER，以及根栈唯一且没有未完成分支的暂停 FRONTIER。前沿途中必须能与原观测记录、现场位姿和回根路径匹配，拒绝未完成的重新观察。通过后从当前地点重新搜索前沿，保留原栈和起点。未完成建栈、无法确认的转场、完成与主动停止的记录不能直接续跑。响应的 message 会说明拒绝原因。

补拍中的暂停快照要用 `semantics:=true visual_survey:=true` 恢复。要求保留唯一的 DFS 根，已无待探索分支，当前站位及返航路径均能复核。保存已完成点和待拍点 `visual_pending_xy_m`，从未完成的站位重新规划，半圈不能算完成。旧版缺少待拍点时，只允许在首个站点原地、没有已完成或跳过记录时根据现场地图重新选站。其他情况拒绝恢复。

补拍或最终返航中若已因有效匹配心跳超时锁存急停，不能在活动进程中用 recover 解锁。更换进程后，只有快照的故障记录、任务栈、目标、停车姿态、后续扫描和剩余站位全部一致，且重载时通过现场定位、地图、扫描和保护链复核，才可显式 recover 到停车待启动状态。另需显式 start 才能继续。近障、协方差异常、时钟回退及站位变化等情况均不适用于这一入口。

最终返航的急停记录必须同时对应 HOME 与 RETURNING_HOME、唯一根栈、没有活动边，且目标仍为原返航点。若已经到达、存在待走分支、待补拍点、前沿转场、未完的重观察或部分完成原因，均拒绝继续。重新规划从核验后的当前位置开始，沿用原起点、里程和已完成的站点。大图校验通过服务线程执行，控制链发现与保护参数回调独立执行。

### 返航停车后的前沿复核

当已保存的 SLAM 任务在返航到位后的 `CHECKING_FRONTIER` 阶段结束，且
`INCOMPLETE` 的唯一原因是不可达前沿，可用上面的快照加载和恢复流程原地复核。
保留原始目录。需要同一仿真现场、连续的仿真时钟、更新的完整地图、匹配的位姿图和激光，
以及已结束的 DFS 分支和补拍队列。用户中止、未返航、地图裁剪和仍有可达目标的快照均不适用。

`recover` 验证后保持 `PAUSED`，服务消息明确提示“原地复核”。确认仿真停车后调用
`start`，控制循环只发布零速度。复核期间每次确认要求新的地图时间戳、版本和激光帧。
出现运动、地图覆盖损失、定位异常或未决前沿时无法通过。达到
`frontier_confirmations` 次且停车位姿、足迹、激光特征均满足要求后才提交完成结果。
新归档的 `stationary_review_of` 和 `stationary_review_confirmations` 记录原目录名与确认次数。
相机观测沿用原归档副本，不产生新的补拍数据。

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
- 上述隔离测试不覆盖 PC 的 Fortress、网络丢包、原 control_guard 和 sim_bridge 的联动、RViz 图形界面、实时摄像头与 RobotScope 全链路。两套模式需从相同初始条件分别多次运行，独立记录时钟中断、定位丢失、地图扩展、闭环与近障制动。本节实验当时保留 imu 为默认值。后续切换依据见下文单次完整返航与本页开头。

### 隔离域双房间对照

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

双房间对照时，原生 C++17 构建成功。colcon 执行 13 个 CTest 目标，test-result 汇总 80 项，0 错误、0 失败、0 跳过。另在快照副本上按文件分别篡改地图、位姿图、顶点表、时间索引、拓扑，5 项全部拒绝。视觉环境单独执行的 4 张图像检测耗时为 36.16 至 53.50 ms/张，包含原模型的局部补检。验证时使用临时目录中的 Humble arm64 发行包与构建依赖，未向系统安装软件，未写原工作区构建目录和历史数据。新部署需按前文安装依赖。

## 2026-12-19 双机任务 21182 的复核

这趟使用域 20、Fast DDS、PC 仿真和 RK3576 实际板端，保留 control_guard、sim_bridge、RKNN 和 RobotScope。期间分段更新程序并核验后恢复，不能作为一次无干预通过的样本。返航尾段使用上文的大图参数。终态目录为 `completed-1797671921474062721-136137`，程序报告 COMPLETED、returned_home 为真、无未完成原因。停车后关闭了本次运行的算法节点，另一个只读订阅窗口连续收到 80 条零速的 /sim/cmd_vel_safe。

| 实测项 | 结果 |
| --- | --- |
| 地图 | slam_toolbox，199 × 200 格，0.05 m/格，10,049 个图顶点 |
| 任务 | 18 个拓扑节点，14 次回溯，28 次前沿访问，末次可达前沿为 0 |
| 规划和补拍 | 253 次规划，0 次规划失败，34 个站位完成，0 个跳过 |
| 路程和时间 | 按 odom 累计 142.93 m，节点记录仿真时间 3,476.35 s，含恢复段，不含全部重启等待 |
| 返航和定位 | 节点报告距原起点 2.78 cm，离线首尾激光拟合相距 1.44 cm，终点平移估计与拟合相差 2.12 cm |
| 地图离线复核 | 自由格覆盖 35,853 / 37,132，约 96.56%，可达自由格覆盖 27,655 / 27,662，约 99.97%，占据格中心至场景表面距离 P95 为 7.47 cm |
| 保护停车 | 22 次，包含 9 次历史定位或 TF、10 次 SLAM 匹配检查、2 次里程计、1 次决策缺少及时的定位扫描 |

首帧确定地图与参考场景的对齐关系，终点用末帧激光独立拟合。参考几何只用于离线评分。最后一次返航停车时 /pose 的仿真时间年龄为 1.617 s，超过 1.60 s。重载 9,866 个顶点的停车快照在隔离域另行验证，保留 142.36 m 里程、根栈与 34 个已完成站位，进入 PAUSED，全程没有非零指令。

16 时 13 分 34 秒至 16 时 39 分 59 秒的实测窗口含临时停车，31,674 个控制周期间隔的中位数为 50.003 ms，P95 为 50.607 ms，最长 80.845 ms。四个算法进程 CPU 平均合计 305.63%（一核为 100%），RSS 合计峰值 719.73 MiB，共享页可能重复。该进程后续计时缓冲区写满，丢弃 44,230 条诊断记录，无法推断全程控制周期分布。最终返航进程的抽样窗口有 459 个间隔，中位数 50.014 ms，P95 为 50.879 ms，计时记录未丢弃。

最终进程自己的 objects.json 和 room-summary.png 只包含该段。按每个可信快照的时间范围与任务标识收集 9 段记录，校验所有历史锚点 ID 仍在终图中，用终图重投影后离线融合，18,803 帧中有 14,910 帧具备有效几何信息，确认 5 类 13 个物体。未经核验的停驻与重启间隙未合并。这是模型估计，未用物体真值验证精确率。各段原档案保持独立。

### 2026-12-19 单次完整返航

本次由用户显式启动 SLAM，终态归档为 `completed-1797675256802170703-147294`。PC 运行仿真，RK3576 运行 SLAM Toolbox、探索节点和 RKNN 视觉。仿真任务在线完成，未重载。归档时间为北京时间 18 时 14 分 16 秒。任务结束后只读监听到连续 81 条零速的 /sim/cmd_vel_safe。后续板端重启，已再次验证 SLAM 清单和原图。

| 实测项 | 结果 |
| --- | --- |
| 地图 | 198 × 199，0.05 m/格，4,868 个图顶点 |
| 状态机 | COMPLETED，18 个拓扑节点，15 次回溯，18 次前沿访问，最后可达前沿数 0 |
| 规划与保护 | 242 次规划，失败 0，急停 0，近障停车 0 |
| 里程和时间 | 连续里程计 126.94 m，仿真用时 2,443.84 s |
| 视觉 | 36 站完成，0 跳过，9,997 帧中 8,678 帧有有效几何，定位 5 类 16 个物体 |
| 返航 | 程序报告 6.20 cm，离线首尾激光拟合 6.84 cm，终点位置估计与拟合相差 0.73 cm |
| 离线地图 | 自由格覆盖 36,035 / 37,132，约 97.05%。可达自由格 27,655 / 27,662，约 99.97%。占据格中心到场景表面的距离 P95 为 5.47 cm |
| 探索进程 | 平均 CPU 49.09%（一核为 100%），峰值 RSS 58,776 KiB。未统计本次全链路 CPU 和控制周期分位数 |

独立场景几何只供离线评分。物体数量是模型估计，未按真值验证。上述在线结果对应优化前版本。最后一次环视时，局部里程计未平移，SLAM 全局校正航向累计变化约 0.652 rad，导致多次复核。记录的 440 次校正事件不等同于闭环次数。终态导出期间两次状态接收相隔 18.995 秒，现场 RobotScope 保护档上报间隔为 4 秒，均可使 2 秒时效的当前状态缺失。

对原地环视窗口的历史 TF 插值，在固定锚点、合成安全地图和激光条件下，以 10 Hz 向新旧 C++ 核心各输入 248 次。更新参考扫描后，校正事件从 7 次减至 1 次，处于等待校正的样本从 85 个减至 2 个，两者实测新增里程均为 0，未将不足一圈的转动记成完成。回放仅检验该逻辑。异步导出和环视优化尚待再次双机跑完整任务验证。

### 2026-12-19 任务 147294 的离线复核

复核归档 `completed-1797679743520703286-12990` 和任务 147294 的地图、位姿图、里程及轨迹相同。按原采集时间重投影和融合 9,997 帧，在独立评分脚本中以初始激光对齐场景，采用同类 0.20 m 一对一匹配。物体真值仅用于离线评分。以下两组记录来自同一个仿真房间，已用于排查误报，不代表新房间泛化精度。

| 记录 | 匹配 | 误报 | 漏报 | 匹配误差中位数 | P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 147294 原报告 → 复核 | 10 → 10 | 6 → 0 | 0 → 0 | 3.9 → 2.4 cm | 8.5 → 5.1 cm |
| 21182 起始的九段合并记录，18,803 帧 | 10 → 10 | 3 → 0 | 0 → 0 | 3.8 → 2.8 cm | 14.6 → 5.7 cm |

原任务有 58.57 m 用于视觉补拍。用归档终图、进入补拍前的瞬时位置、实测桌面中心和原返航点分别计算新旧策略。一次性选站由 32 降至 15 站，分段 A* 路长含返航由 59.61 m 降至 48.54 m。这是固定地图估算，实际任务的 36 站和 126.94 m 总里程未改写。新路线下的相机曝光、真实补拍用时和最终定位质量需要双机联测。
