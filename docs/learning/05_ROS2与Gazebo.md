# 05　ROS2与Gazebo

[手册目录](README.md)

## 学习目标

独立判断缺消息、QoS 不匹配、错时钟和缺 TF。

## 前置知识

第 01、04 章，了解两台设备同一 DDS 域。

## 基础概念

Topic 是流，Service 是请求应答，Action 表示可取消且有反馈的长任务。

## 数学原理

消息龄期 $\Delta t=t_{\rm now}-t_{\rm acquisition}$ 只有在同一时基下可解释。

## 项目实际源码分析

### 默认探索接口表

表中类型省略统一的 `/msg/`。B 表示 Best Effort，R 表示 Reliable，V 表示 Volatile，T 表示 Transient Local。数字表示 Keep Last 深度。C++ SensorDataQoS 为 B/V/5，Python 应用的 SENSOR_QOS 为 B/V/1，双方深度可不同。传感器表中并列写发送和接收端，桥端现场信息见归档。外部仿真配置用固定版本。[ExplorationNode::ExplorationNode · ros_node.cpp L10](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L10)、[SENSOR_QOS = · rosio.py L10](../../vision/rosio.py#L10)、[active-graph.json L1](../../validation/patrol/active-graph.json#L1)、[bridge_qos.yaml L1](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge_qos.yaml#L1)。

| Topic | 类型 | 发布 → 订阅 | QoS 与作用 |
|---|---|---|---|
| `/clock` | rosgraph_msgs/Clock | sim_bridge → 使用仿真时钟的节点、guard | 桥 B/V，时钟源。墙钟看门狗另计时。[ros_topic_name: /clock · bridge.yaml L47](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge.yaml#L47) |
| `/camera/image_raw`、`/camera/camera_info` | sensor_msgs/Image、CameraInfo | sim_bridge → SemanticCamera，CameraInfo 也给 guard | 桥 B/V，语义应用订阅 B/V/1。像素尺寸、曝光戳、K/P/R 配对。[SemanticCamera.__init__ · semantic_camera.py L208](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L208) |
| `/scan`、`/imu` | sensor_msgs/LaserScan、Imu | sim_bridge → 探索。扫描另给相机，IMU 给 HeadingOdometry | 桥 B/V，导航使用 SensorDataQoS。[ExplorationNode::processScan · ros_scan.cpp L6](../../ros2_ws/src/autonomous_exploration/src/ros_scan.cpp#L6)、[HeadingOdometry.__init__ · imu_odometry.py L49](../../ros2_ws/src/autonomous_exploration/scripts/imu_odometry.py#L49) |
| `/odom`、`/joint_states` | nav_msgs/Odometry、sensor_msgs/JointState | sim_bridge → 位姿估计、轮模式探索。关节 → 探索诊断和 robot_state_publisher | 归档里程计 R/V，导航传感器订阅可接 R 和 B。关节沿桥规则。[ros_topic_name: /joint_states · bridge.yaml L34](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge.yaml#L34)、[ExplorationNode::ExplorationNode · ros_node.cpp L10](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L10) |
| `/tf`、`/tf_static` | tf2_msgs/TFMessage | 桥、robot_state_publisher、航向节点等 → TF2 Buffer | 动态 R/V、静态 R/T。动态变换要覆盖采样时刻。车体到传感器外参由模型定义。[HeadingOdometry.drain · imu_odometry.py L114](../../ros2_ws/src/autonomous_exploration/scripts/imu_odometry.py#L114)、[/tf_static · active-graph.json L69](../../validation/patrol/active-graph.json#L69) |
| `/robot_description` | std_msgs/String | robot_state_publisher → 探索 | 订阅 R/T/1，解析 collision，运行中外形改变会报告故障。[ExplorationNode::onDescription · ros_node.cpp L167](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L167) |
| `/exploration/imu_odom` | nav_msgs/Odometry | exploration_imu_odometry → 探索和语义相机 | 发布 R/V/3。默认带独立 frame。`localization:=wheel` 改走轮式位姿。[HeadingOdometry.__init__ · imu_odometry.py L49](../../ros2_ws/src/autonomous_exploration/scripts/imu_odometry.py#L49)、[nodes · exploration.launch.py L17](../../ros2_ws/src/autonomous_exploration/launch/exploration.launch.py#L17) |
| `/cmd_vel`、`/sim/cmd_vel_safe` | geometry_msgs/Twist | 探索 → guard → sim_bridge | R/V/1 的指令，跨 bridge 单向发送给 DiffDrive。图检查排查第二速度发布者。[create_publisher<Twist> · control_guard.cpp L35](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_sim_control/src/control_guard.cpp#L35)、[ExplorationNode::checkGraph · ros_node.cpp L229](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L229) |
| `/exploration/map`、`/exploration/status` | nav_msgs/OccupancyGrid、std_msgs/String | 探索 → 语义统计、RViz、CLI（按类型） | R/T/1。地图原点、分辨率、状态和终止原因。[ExplorationNode::publishOutputs · ros_output.cpp L6](../../ros2_ws/src/autonomous_exploration/src/ros_output.cpp#L6) |
| `/exploration/global_path`、`/exploration/trajectory` | nav_msgs/Path | 探索 → RViz/观测者 | R/V/1，计划与实际走过轨迹。[path_pub_ = · ros_node.cpp L46](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L46) |
| `/exploration/topology`、`/exploration/frontiers`、`/exploration/target` | visualization_msgs/MarkerArray、MarkerArray、geometry_msgs/PoseStamped | 探索 → RViz/观测者 | R/V/1。动态图、候选边界与当前目标。[topology_pub_ = · ros_node.cpp L48](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L48) |
| `/exploration/semantic_mission` | std_msgs/String | 探索 → SemanticCamera、SemanticMap | R/T/1。任务 ID、目录、frame、起止戳。[ExplorationNode::publishSemanticSession · ros_control.cpp L60](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L60) |
| `/exploration/semantic_detections` | std_msgs/String | SemanticCamera → 外部观测者 | R/V/1，逐帧 JSON。统计另读分段文件。[SemanticCamera.__init__ · semantic_camera.py L208](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L208)、[SemanticMap.refresh · semantic_map.py L78](../../ros2_ws/src/autonomous_exploration/scripts/semantic_map.py#L78) |
| `/exploration/semantic_objects`、`/exploration/semantic_markers` | std_msgs/String、visualization_msgs/MarkerArray | SemanticMap → 视觉补查/外部观测者、RViz | R/T/1，约每 25 s 刷新，含稳定 ID 和地图位置。[SemanticMap.publish · semantic_map.py L49](../../ros2_ws/src/autonomous_exploration/scripts/semantic_map.py#L49)、[ExplorationNode::onSemanticObjects · ros_node.cpp L140](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L140) |

`/exploration/start,pause,resume,recover,stop,save` 分别指同一前缀的六个服务，类型均为 `std_srvs/srv/Trigger`，由探索节点提供，CLI 或调度端请求，一次应答含 success 与 message。默认 Service QoS 可靠易失。save 分独立回调组。guard 参数由异步参数客户端查询。Action 提供 goal、feedback、result、cancel。独立巡检条件满足时创建 NavigateToPose 客户端并订阅动态发现的地图和动作状态，归档现场没有可用 Nav2 服务。[auto service = · ros_node.cpp L93](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L93)、[ExplorationNode::checkGraph · ros_node.cpp L229](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L229)、[PatrolMotion.select_navigation · patrol_motion.py L114](../../vision/patrol_motion.py#L114)、[nav2-client.json L1](../../validation/patrol/nav2-client.json#L1)。

### 另外两条入口的应用接口

| 入口 | Topic / Service、类型、方向 | QoS |
|---|---|---|
| 通用视觉 | 相机 → DetectionService。DetectionService → viewer 的 `/robot_vision/results` (String)、`/robot_vision/scene` (String)、`/robot_vision/preview/compressed` (CompressedImage)。Relay → CameraSource 的 `/robot_vision/camera/compressed` (CompressedImage)。[vision.json L1](../../config/vision.json#L1)、[DetectionService.__init__ · live.py L26](../../vision/live.py#L26)、[Relay.__init__ · live.py L152](../../vision/live.py#L152) | 结果 R/V/1，场景 R/T/1，图像 B/V/1。 |
| 五类巡检 | 室内巡检 → viewer/采集器的 `/vision/detections`、`/vision/objects`、`/vision/image_annotated` 分别复用上行三种类型与 QoS。`/vision/status`、`/vision/performance` 为 String，`/vision/display_latency` 为 viewer 回传 String。`/vision/stop` 为 Trigger 服务。[patrol.json L1](../../config/patrol.json#L1)、[PatrolVision.__init__ · patrol.py L31](../../vision/patrol.py#L31)、[view · viewer.py L16](../../vision/viewer.py#L16) | status R/T/1，performance R/V/2，显示反馈发布 R/V/1。服务默认。 |
| 可选空间输入 | 通用 Spatial 可按配置订阅已配准深度 Image、CameraInfo、OccupancyGrid。默认名字为空。巡检订阅 `/sim/cmd_vel_safe`，按运动模式申请控制。[Spatial.__init__ · spatial.py L147](../../vision/spatial.py#L147)、[PatrolMotion.__init__ · patrol_motion.py L22](../../vision/patrol_motion.py#L22) | 深度类用传感器 QoS。OccupancyGrid 晚加入应匹配订阅的持久性。 |

### 独立诊断与数据录制

1. 观察者加载 Humble 和本地 overlay，选运行现场相同域。运行 `ros2 node list`、`ros2 topic info /scan -v`、`ros2 service type /exploration/start`。无端点先核域、网络与发现。能发现却没数据再查 QoS。R 订阅无法匹配仅 B 的发布。[active-graph.json L1](../../validation/patrol/active-graph.json#L1)。
2. `ros2 topic hz /scan`、`ros2 topic echo /camera/camera_info --once --qos-reliability best_effort`。看 header 时间与 frame，不以终端打印频率代替源频率。局部积压的症状是接收持续但龄期增大。[ExplorationNode::processScan · ros_scan.cpp L6](../../ros2_ws/src/autonomous_exploration/src/ros_scan.cpp#L6)。
3. `ros2 run tf2_ros tf2_echo base_link laser_link` 先证连通。进一步必须用消息的实际 header.stamp 查询历史 TF。只在最新时刻查到变换不能证明一帧可用。`ros2 param get /autonomous_exploration fixed_frame` 读本任务 frame。[SemanticCamera.geometry · semantic_camera.py L304](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L304)。
4. 只录传感器可在观测端运行 `ros2 bag record -o /tmp/learning_sensors /clock /scan /odom /imu /tf /tf_static /camera/camera_info`，需要学习原图时再加入相机并核算磁盘。`ros2 bag info /tmp/learning_sensors` 查类型、条数与时窗。在独立的离线域仅运行读者再 `ros2 bag play /tmp/learning_sensors`，已有 /clock 时避免再造第二时钟。含静态 TF 时核查 transient-local 录制及回放配置。此为补充工具，项目专项回放使用 JSONL、CSV、栅格与轨迹。[record_sim.py L1](../../ros2_ws/src/autonomous_exploration/test/record_sim.py#L1)、[room_replay.cpp L1](../../ros2_ws/src/autonomous_exploration/test/room_replay.cpp#L1)。
5. 按观测现象定位故障。检测有框但无几何时，先查 CameraInfo、TF 与 80 ms 配对窗口。有完整路径但输出零，查控制状态、地图龄期和保护反馈。有指令但无里程计变化，查 bridge/guard/物理仿真时钟。[sync_tolerance_ms · semantics.yaml L7](../../ros2_ws/src/autonomous_exploration/config/semantics.yaml#L7)、[ExplorationNode::inputReady · ros_control.cpp L98](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L98)、[clock_stall_ms · control_guard.cpp L26](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_sim_control/src/control_guard.cpp#L26)。

### 逐个服务的应答语义

| 服务（客户端 → 提供者） | 类型、QoS、成功意味着什么 |
|---|---|
| `/exploration/start`，任务调度端 → 探索 | Trigger，默认服务 QoS。接受新任务，开始时需要有效扫描、模型和保护链。[ExplorationNode::start · ros_control.cpp L320](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L320) |
| `/exploration/pause`，任务调度端 → 探索 | Trigger，默认服务 QoS。抑制速度、保存可继续的任务状态。[ExplorationNode::pause · ros_control.cpp L379](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L379) |
| `/exploration/resume`，任务调度端 → 探索 | Trigger，默认服务 QoS。当前任务在许可状态恢复，仍须新鲜输入与安全检查。[ExplorationNode::resume · ros_control.cpp L393](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L393) |
| `/exploration/save`，资料采集端 → 探索 | Trigger，单独回调组，同默认服务 QoS。返回当前快照的路径或错误。[ExplorationNode::save · ros_control.cpp L583](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L583) |
| `/exploration/recover`，任务调度端 → 探索 | Trigger，默认服务 QoS。读取显式配置的恢复目录并校验与现场一致性。[ExplorationNode::recover · ros_control.cpp L423](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L423) |
| `/exploration/stop`，任务调度端 → 探索 | Trigger，默认服务 QoS。结束当前任务、写终态。停车反馈另看保护链。[ExplorationNode::stop · ros_control.cpp L478](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L478) |
| `/vision/stop`，巡检客户端 → 独立巡检节点 | Trigger，默认服务 QoS。巡检器处理用户结束原因。[PatrolVision.stop_cb · patrol.py L164](../../vision/patrol.py#L164) |
| `/control_guard/get_parameters`，探索参数客户端 → PC guard | `rcl_interfaces/srv/GetParameters`，ROS 参数服务。核对 timeout_ms、clock_stall_ms、use_sim_time。[ExplorationNode::checkGraph · ros_node.cpp L229](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L229) |
 
桥的规则文件分别给 RGB/CameraInfo 发布队列 2、scan/IMU/odom/joint_states 5、动态 TF 30、clock 1、受保护速度订阅队列 1。可靠性覆盖另在 bridge_qos.yaml。DDS 工具显示某实现的 depth=0 时优先记录为未报告，并保留使用的配置。通用 Spatial 对 CameraInfo 可另建 B/T/1 订阅，对地图同时兼容 B/T/1 和 B/V/1。巡检显示延迟回传订阅深度 4。框架自带的 `/parameter_events` (ParameterEvent) 和 `/rosout` (Log) 用于参数事件与日志，和控制话题分开。[bridge.yaml L1](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge.yaml#L1)、[bridge_qos.yaml L1](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge_qos.yaml#L1)、[Spatial.__init__ · spatial.py L147](../../vision/spatial.py#L147)、[PatrolVision.__init__ · patrol.py L31](../../vision/patrol.py#L31)、[parameter_events · ros_domain20.json L18](../../validation/ros_domain20.json#L18)。

## 设计原因

传感器优先新鲜度，地图晚加入者需要最后一份，速度指令要求易失。

## 算法优缺点

DDS 可按契约发现端点，网络、队列与时钟仍需独立验证。

## 常见故障

能发现话题但无样本，或消息正常却在时间查询 TF 时失败。

## 调试与验证方法

依次检查域、端点、QoS、采样时间、TF 连通、保护回调。

## 独立实践任务

在独立域通过自定义无执行器话题完成 E07。

## 知识掌握检查清单

- [ ] 能给出三个端点的实际类型和 QoS
- [ ] 能解释为何 rosbag 回放需要独立域

## 推荐参考资料

[ExplorationNode::ExplorationNode · ros_node.cpp L10](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L10)、[ROS 2 Humble QoS 文档源码](https://github.com/ros2/ros2_documentation/blob/humble/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)。
