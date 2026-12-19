# 原工程核查与 ROS 2 接口

## 原仿真接口

在鲁班猫的 `~/robot_vision/ros2_ws` 完成编译。2026 年 12 月 4 日在域 20 读取了正在运行的 `/robot_description`、`/scan`、`/odom`、`/joint_states`、`/tf_static`、桥参数及控制保护参数。仿真电脑工程在 `/home/lzl1/rk3576_robot/simulation_ws`。现场 WSL 使用 `ros2 launch robot_bringup simulation.launch.py` 启动原仿真。运行时世界为 `/tmp/rk3576-fortress-2plxonpl/worlds/indoor_lab.sdf`，完整启动文件和生成世界已存入本次实验参考包。板端通过 DDS 使用原仿真，探索包的 launch 启动探索节点和可选 RViz2。

| 核查项 | 联机结果 |
| --- | --- |
| 碰撞外形 | 主体盒 0.35 × 0.28 × 0.12 m。车轮中心距 0.32 m，每轮圆柱轴向长 0.035 m，整车最大宽 0.355 m。全碰撞体转动半径保守上界约 0.228 m。0.10 m 单侧余量对应最小几何开口 0.555 m；规划还检查转动包络、栅格及整段路径。 |
| 雷达 | `planar_lidar` 为 gpu_lidar，360 束、10 Hz、0.12–8 m。`/scan` 首束约 −π，每束增量约 0.0174533 rad，末束约 3.12414 rad。实测 frame 为 `laser_link`，安装平移在 `base_link` 中为 (0.015, 0, 0.238) m。 |
| 定位 | `/odom` 从 `odom` 到 `base_link`，URDF 中 DiffDrive 的 odom 发布频率为 30 Hz。`base_link → laser_link / imu_link / caster_link` 为固定变换，车轮由 joint states 驱动。 |
| 驱动 | Fortress 的 `libignition-gazebo-diff-drive-system.so` 独占两个轮关节，半径 0.05 m，轮距 0.32 m。ROS Twist 经 `/cmd_vel → /control_guard → /sim/cmd_vel_safe → /sim_bridge` 到 Transport 的 `/model/rk_rover/cmd_vel`。 |
| 时钟及保护 | 桥使用仿真时间，本次 `config_file` 为 `/tmp/rk3576-fortress-2plxonpl/bridge.yaml`，此临时路径随启动变化。保护节点为 20 Hz，速度超时 500 ms、时钟停滞 250 ms，保护层上限 0.30 m/s、1.0 rad/s。启动前现场只有保护节点订阅 `/cmd_vel`。 |

雷达安装位置、底盘宽度、ROS 域和时钟信息均可在新部署时重新核对。从 URDF 所有碰撞体计算足迹，支持盒体、球体与圆柱，支持当前车轮的同轴转动。遇到缺失模型、未知网格外形或无法确定的可动包络会报告原因。默认运动只通过仿真保护链接，真实电机部署需另行提供与验证驱动保护接口。[Fortress ROS 2 桥文档](https://gazebosim.org/docs/fortress/ros2_integration/)

## SLAM 的附加接口

默认 `localization:=slam` 启动唯一的 /slam_toolbox，使用标准 map → odom → base_link → laser_link。仿真侧独占后两段，探索与相机节点只查 TF。不要再启动 IMU 融合或第二个 map → odom 发布者。详见 [部署与恢复](slam.md)。

| 输入或服务 | 类型与用途 |
| --- | --- |
| /map | nav_msgs/msg/OccupancyGrid，可靠、transient-local、深度 1，唯一规划图来源 |
| /pose | geometry_msgs/msg/PoseWithCovarianceStamped，成功匹配心跳、时间及协方差检查 |
| /slam_toolbox/graph_visualization | visualization_msgs/msg/MarkerArray，提取 slam_toolbox 命名空间的稳定顶点 ID 和优化位置 |
| /slam_toolbox/serialize_map | slam_toolbox/srv/SerializePoseGraph，写出位姿图和传感器数据 |
| /exploration/status | 增加 fixed_frame、last_scan_pose_yaw、current_motion、map_source、map_width、map_height、map_stamp、map_revision 和 slam_corrections。旧 map_cells 保留为宽度 |
| /exploration/slam_anchors | std_msgs/msg/String，深度 1。启用语义时由 C++ 地图回调校验后发布 JSON，包含 frame、stamp_ns 及所有 [id, x, y] 顶点。相机按曝光时间关联，语义融合复核顶点。 |

## 输入输出

| 输入 | 类型与处理 |
| --- | --- |
| /scan | sensor_msgs/msg/LaserScan，SensorDataQoS。按消息元数据处理正负角增量、正无穷、有限回波、超量程和连续盲区。 |
| /odom | nav_msgs/msg/Odometry，SensorDataQoS 可匹配现有可靠发布者。短历史缓冲供插值，控制使用最新位姿和实测速度。 |
| /imu、/joint_states | sensor_msgs/msg/Imu、sensor_msgs/msg/JointState。保留最新消息，状态附带 IMU 坐标系、偏航角速度及关节数。 |
| /tf、/tf_static | tf2_msgs/msg/TFMessage。雷达 frame 取实时消息头，按扫描采集时刻查询安装变换。 |
| /robot_description、/clock | std_msgs/msg/String 使用可靠、transient-local；rosgraph_msgs/msg/Clock 由 ROS 仿真时钟接收。 |

| 输出 | 类型与内容 |
| --- | --- |
| /cmd_vel | geometry_msgs/msg/Twist，可靠、深度 1。任务运行中由墙钟控制定时器发布。 |
| /exploration/map | nav_msgs/msg/OccupancyGrid，可靠、transient-local。-1 未知、0 自由、100 占据。 |
| /exploration/global_path、/exploration/trajectory | nav_msgs/msg/Path。当前安全规划路径及按位移采样的实际里程计轨迹。 |
| /exploration/topology | visualization_msgs/msg/MarkerArray。节点有唯一 N 编号，当前节点橙色、普通节点蓝色、N0 有独立标识，轨迹和连接共用边 ID。E 标签标识入口，P 标签标识路径。候选为黄色，已探索为绿色，受阻为橙色，不可达为红色，已感知为青绿。边只连同一次尝试的实走采样。DFS、回溯、Frontier、返航轨迹分别为蓝、橙、紫、青绿，起点旁有图例。 |
| /exploration/frontiers | visualization_msgs/msg/MarkerArray。显示最近一次全局检查的紫色边界栅格。状态话题给出该次检查的扫描时间。 |
| /exploration/target | geometry_msgs/msg/PoseStamped。有活动导航目标时发布。 |
| /exploration/status | std_msgs/msg/String，可靠、transient-local。内容是 YAML，包括当前和前一状态、节点、父节点、路径、DFS 栈、规划尝试次数、已完成路径数、最后一次全局检查时间和可达前沿数、最近错误与任务耗时。 |
| /exploration/start、pause、resume、recover、stop、save | 均为 std_srvs/srv/Trigger，完整路径以 /exploration/ 开头。`recover` 读取 `recovery_directory`，复核现场、地图和 DFS 栈，成功后仍需 start 才能行驶。响应 success 与 message 说明是否生效、失败原因或保存位置。 |

仅在 `localization:=imu` 时使用 `/exploration/imu_odom` 为地图、规划和轨迹提供统一位姿。IMU 绝对航向经安装变换校正，在轮式测量时间插值。车体的平移增量按同一时间段的中点航向积分。每次启动定位节点均建立独立固定系，可用 `ros2 param get /autonomous_exploration fixed_frame` 查询。选用 `localization:=wheel` 时，固定系由原始轮式里程计提供。仿真速度链存在其他指令发布者时，启动会拒绝接管；运行中失去时钟、模型或有效数据会制动。更换命名空间时同时配置节点全名、话题、frame ID 和 RViz 显示项。

IMU 启动文件每次生成独立的里程计坐标系。运行 `ros2 param get /autonomous_exploration fixed_frame` 可读取本次名称，将其填入 RViz 的 Fixed Frame 可以观察该定位系中的固定墙面与回溯轨迹。

### 补拍和归档状态

`/exploration/status` 中的 `visual_stations_completed`、`visual_stations_skipped` 统计已完成和跳过的站位。`visual_stations_queued` 仅计还在排队的站位，当前站另计。新识别到的目标可能增加站位。在 `VISUAL_SURVEY` 且 `current_motion=VISUAL` 时，`visual_turning=true` 表示正在原地环视，`visual_turn_percent` 表示本站已完成的实测转角百分比。前往下一站时不显示这个百分比。

终态自动保存期间，`archive_state=SAVING`，`input_ready=false`。正常返航时对外的 `state` 先显示 `SAVING`，写入结束后再显示 `COMPLETED`。故障或停止原因保持可见。归档成功时 `archive_state=SAVED`，失败时为 `FAILED`，未触发终态导出时为 `NONE`。任务完成与文件完整性分别判断。手动 `/exploration/save` 的结果以服务响应为准。

## 排查与恢复

- 启动被拒绝时，在同一域确认 `/clock` 正在递增，`/scan`、`/odom` 的时间戳同源并持续更新。检查 TF 和 URDF 的雷达帧、odom 父子帧。查看 `ros2 topic info /cmd_vel -v` 判断是否有其他指令发布者。
- 在 RViz 中同时显示 LaserScan、机器人模型和栅格。墙体在转弯后出现多层影像时，核对扫描时间、安装外参及轮式里程计漂移。里程计和 IMU 的航向差可以用于诊断。
- EMERGENCY_STOP 中速度保持为零。排除异常后恢复会重新验证路径。仿真时钟回退使原会话的图和位姿失去同一时间基准，需要保存、停止并重新开始。
- ERROR 时先保存 `summary.yaml`、`topology.yaml` 和地图。检查栈顶位置、父节点、失败边、剩余前沿和实际轨迹。INCOMPLETE 且存在 `home_error_m` 表示已经返航，缺少该值表示没有确认返航。
- 膨胀、速度与制动参数应来自碰撞几何、停车性能和控制链时延。若窄门只有在特定航向可过，优先检查保守转动包络和栅格分辨率。
