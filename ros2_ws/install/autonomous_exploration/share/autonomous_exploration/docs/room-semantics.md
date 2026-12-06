# 在探索过程中识别与清点房间物体

默认启动入口会同时启动导航、独立视觉推理和语义标记发布。导航在普通探索后增加视觉补查，视觉节点负责处理相机、激光、定位及任务事件。仿真电脑运行 Fortress 并渲染传感器，鲁班猫上的 ROS 2 节点接收 DDS 数据，RK3576 NPU 执行 YOLOv8n 推理。

## 部署和启动

在已有 ROS 2 Humble 仿真工作区的电脑上启动原工程。仓库中的测试场景配置包含两桌、两椅、两瓶、三个纸箱和一个柜子，其中一个瓶子放在桌上。可以将该 YAML 复制到仿真电脑，传给原工程的场景生成器。在已有这个房间的仿真上可直接使用当前实例。

```bash
source /opt/ros/humble/setup.bash
source ~/rk3576_robot/simulation_ws/install/setup.bash
export ROS_DOMAIN_ID=20
ros2 launch robot_bringup simulation.launch.py \
  scene_config:="$HOME/robot_vision/ros2_ws/src/autonomous_exploration/test/fixtures/semantic_room/indoor_lab.yaml"
```

板端在完整 robot_vision 仓库中编译。首次部署用项目已有安装器安装视觉环境、Pillow 和已配套的 RKNN Lite。构建步骤将视觉模块、对应模型清单、权重和校验解码器安装到 ROS 包。已有 .venv 时可直接从 colcon 步骤开始。

```bash
cd ~/robot_vision
scripts/install board
source /opt/ros/humble/setup.bash
cd ros2_ws
MAKEFLAGS="-j2" colcon build --packages-select autonomous_exploration
source install/setup.bash
export ROS_DOMAIN_ID=20
ros2 launch autonomous_exploration exploration.launch.py
```

另开板端终端启动任务。启动视觉无需第二条服务调用。

```bash
source /opt/ros/humble/setup.bash
source ~/robot_vision/ros2_ws/install/setup.bash
export ROS_DOMAIN_ID=20
ros2 service call /exploration/start std_srvs/srv/Trigger '{}'
```

- 默认 `vision_model:=indoor vision_backend:=npu` 使用仿真专用五类模型，支持桌子、椅子、纸箱、柜子、瓶子。
- `visual_survey:=true` 为默认设置。前沿确认后，导航从实测栅格选出分布在不同区域、可以安全抵达的观察点。每到一处，用原控制器转动一周，实际转角由定位量测。路上的平移也为物体三角定位提供基线。默认覆盖半径 1.45 米，最多选 48 站，实际数量取决于地图。报告的 `visual_stations_completed`、`visual_stations_skipped` 和 `visual_distance_m` 记录补查代价。加 `visual_survey:=false` 可沿原探索路线采集视觉。
- `vision_model:=coco vision_backend:=npu` 选择通用 YOLOv8n。当前配置保留 18 类室内物体，包含餐桌、椅子、沙发、床、电视、笔记本电脑、瓶子。两套已部署权重都缺少垃圾桶类。“电脑”在 COCO 配置中对应笔记本电脑。每次报告记录实际模型、哈希、后端和类别。
- 在带 ROS Humble 的 x86 电脑上可用项目安装器 `scripts/install cpu`，启动时加 `vision_model:=coco vision_backend:=cpu`。专用五类发布包只有 RKNN 权重。显式传 `vision_python:=/绝对路径/bin/python` 可选用其他已装 ROS 与视觉依赖的环境。
- `rviz:=true` 打开地图、原有轨迹及 Semantic objects 标记。通过 `/exploration/semantic_detections` 可实时取得带采集时间的类别、分数和像素框。`/exploration/semantic_objects` 和 `/exploration/semantic_markers` 约每 25 秒墙钟时间刷新。后者为 RViz MarkerArray。
- `semantics:=false` 可单独运行原导航。另有 `semantic_config:=/绝对路径/semantics.yaml`，可设置相机话题、模型清单、置信度、同步窗口、采样频率及截图开关。该文件中的模型路径相对于配置文件所在目录。导航的 scan_topic 和定位方式自动传给视觉节点。

跨机链路也可使用项目已有的 JPEG 转发器。在仿真电脑运行 `scripts/run relay --camera /camera/image_raw`，在板端配置中设置 `camera_transport: compressed` 和 `camera_topic: /robot_vision/camera/compressed`。转发器保留原 header 和图像尺寸，相机内参仍来自 /camera/camera_info。本次闭环测试使用原始 RGB 话题。

## 取回图片和原始记录

在上述工作目录启动时，最近一次导出的高清图片在以下位置。原参数 `save_directory` 决定保存根目录，相对路径从启动探索的当前目录解析。每次任务都有独立目录；中途手动保存也会更新最新图链接。

```bash
cd ~/robot_vision/ros2_ws
readlink -f exploration_runs/latest-room-summary.png
run_dir=$(dirname "$(readlink -f exploration_runs/latest-room-summary.png)")
ls "$run_dir"
```

| 文件 | 内容 |
| --- | --- |
| room-summary.png | 左侧占据栅格、完整分阶段轨迹、类别与编号。右侧二维框数、已定位实例数、柱状图。下方距离、仿真耗时、状态与返航误差。 |
| objects.json | 任务和地图坐标系、实际处理帧数、类别计数、模型信息和性能。每个已定位物体记录 OBJ 编号、类别、最高/平均置信度、米制平面坐标、定位方法、几何误差尺度、观测帧数、时间范围、来源轨迹和截图。地图上的数字是 OBJ 编号末尾的数字。 |
| objects/*.jpg | 当前物体的较高置信度带框相机原图。选择截图时优先考虑完整出现在画面内的物体。JSON 给出了该帧的检测框和置信度。 |
| detections.jsonl | 逐帧传感器证据，包括未能定位的框、图像尺寸、来源轨迹、可用时的地图系视线/相机位置、激光支撑和推理性能。像素框顺序为左、上、右、下。 |
| first-lidar-scan.json | 保存本次初始实测激光点，用于离线配准和精度复核。 |
| semantic-capture.json | 视觉分段、任务 ID、标定相关参数、固定系和已分配的物体编号，可随快照一起归档。 |
| trajectory-map.png、map.pgm、trajectory_modes.csv、summary.yaml | 原有的探索轨迹图、占据栅格、各阶段实走轨迹及任务状态。 |

正常返航会自动导出。需要提前结束时使用 `ros2 service call /exploration/stop std_srvs/srv/Trigger '{}'`。在探索 launch 的终端按一次 Ctrl+C 并等待进程退出，也会保存当前任务。提前结束的目录前缀为 `failure-`，图中的 `INCOMPLETE` 表示该次任务提前停止。在运行中调用 `/exploration/save` 可以保存该时刻的快照。已经保存快照时，可以用以下命令离线重画。

```bash
ros2 run autonomous_exploration render_semantic.py "$run_dir"
```

运行中的观测以行缓冲日志写在 `exploration_runs/.semantic-sessions/<任务编号>/`。报告只纳入与任务编号、固定坐标系、起止时间匹配的观测。保留此目录可复核所有候选截图和初始实测激光。物体身份由 mission_id 和 OBJ 编号共同确定。早期候选撤回后编号可以跳号。复制完整快照后，报告可用其中的 detections.jsonl、已有截图和归档信息离线重建。一次新的 start 重新清点。从故障快照调用 recover 时报告中的 scope 为 since_recovery，物体清点从此次恢复起算，距离和轨迹沿用导航的累计记录。

## 位姿、关联与计数口径

640 × 480 为本次仿真提供的 RGB 图像尺寸。程序从匹配消息读取图像尺寸和相机投影矩阵。图像须与 CameraInfo 的光学坐标系和尺寸一致，当前实现支持无畸变的单目相机或已经校正的图像。同步窗口默认为 80 ms。相机和激光分别在各自采集时刻变换到**本任务的探索地图系**。默认使用 IMU 修正里程计；视觉和导航使用相同的米制坐标轴。图像新鲜度以本地到达时间和同期激光时间戳核对，视觉推理无需订阅仿真每个物理步的时钟。某一帧缺少标定或采集时刻位姿时，二维检测仍会保存。新实物相机需要提供其实际内参、相机/激光外参以及对应的定位和时钟。

1. RKNN 在独立进程中对最新帧推理，配置上限为每墙钟秒 5 帧。室内模型对整帧和一个轮换的重叠局部窗口各推理一次。局部窗口用于放大小瓶子，坐标换回原图后剔除被窗口裁切的框，并按同类重叠框去重。椅子、桌子、柜子的分数下限分别为 0.75、0.70、0.60，其余类别为 0.35。短期图像轨迹使用同类别、一对一的检测框关联，并用已知相机旋转补偿。
2. 当激光扫过物体，先把回波投到图像，仅接受框内独占、前后景有深度边缘、角跨度足够的回波簇。平面雷达通常扫不到高处瓶子。对于完整框，利用多个有平移的相机位置所测视线估算位置；约束正深度、视差、重投影残差、尺寸一致性及相机视点覆盖。几何候选覆盖激光高度时，再用探索实际测得的栅格验证附近是否存在支撑。
3. 桌子可用多个分离的激光支撑点定位，椅子的支撑假设需要四个尺寸和形状一致的实测腿部回波。柜体可用紧凑占据区定位。长边与两侧面之间出现小段空隙时，算法在柜体朝向上检查两端同侧的实际回波与进深。候选几何会按采集时刻的相机姿态和内参投回图像，检查横向框重合、扫描高度和遮挡。至少三个平移视点的同类图像检测提供一致证据时才采用支撑区域的中心。
4. 关联使用同类、不同时间和空间一致性，同帧共现的两个目标不能共享 ID。重访、转向、遮挡造成的图像轨迹片段可关联到已定位物体。跨时段确证的 ID 写入本任务的登记文件。单帧、纯原地摆头且视差不足、缺位姿或存在歧义的片段保留在 unlocalized_tracks，map_xy_m 为 null。
5. confirmed_total 统计已获得空间证据的独立物体。detections_2d 表示检测框总数。两项使用不同分母。laser_surface 标的是测到的表面，multiview_bearings 估计可见框中心，multiview_lidar_footprint 标记实测支撑区域中心。uncertainty_m 是视差和残差推算的几何尺度。遮挡、轮式里程计漂移、目标移动和模型漏检都可能改变结果。房间清点假定物体静止。

## 重复验证

```bash
cd ~/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=20
# Gazebo 与探索 launch 已就绪、机器人待命时，自动启动一个任务并检查返航与产物。
python3 src/autonomous_exploration/test/run_semantic_room.py
# 如单独验证提前结束，用以下命令启动另一趟，在收到 20 帧真实推理结果后调用 stop 并检查报告。
# python3 src/autonomous_exploration/test/run_semantic_room.py --stop-after-frames 20
# 在有 NumPy、SciPy、PyYAML、Pillow 的环境离线评分，run_dir 指向刚才的快照。
run_dir=$(dirname "$(readlink -f exploration_runs/latest-room-summary.png)")
../.trainenv/bin/python src/autonomous_exploration/test/evaluate_semantics.py "$run_dir" \
  --output "$run_dir/semantic-evaluation.json"
```

评价程序使用独立场景真值和保存的实测激光配准两个坐标系，然后按类别做有距离门限的一对一匹配。默认门限 0.65 m，并输出每件的实际误差、漏报和多报。场景文件、参考地图和评测标签只进入离线评分器。运行时节点只接收实际传感器观测、导航地图及任务事件。单元测试另外覆盖转向重访、相隔 0.31 m 的两个同类目标、无视差、丢失定位、激光表面定位、任务时间截断与离线重导出。返航误差取自导航在本任务定位系中上报的 home_error_m。

从仓库根目录可用板上模型对已有 YOLO 标注的相机原图逐框评分。同类框按 IoU ≥ 0.5 一对一匹配，输出原整帧检测和部署配置的 TP、FP、FN。空标注文件表示已确认的空画面，缺少标注的图像单独计数并排除。需要复核新任务的原始照片时，在语义配置中设置 `review_interval_s: 0.5`，每张照片与逐帧日志中的时间戳、标定和位姿关联，保存在该任务的 `.semantic-sessions/<任务编号>/raw/`。

```bash
source /opt/ros/humble/setup.bash
.venv/bin/python ros2_ws/src/autonomous_exploration/test/evaluate_camera_boxes.py \
  datasets/patrol_review/visually_checked datasets/sim_indoor/raw/sim_20261203_135022 \
  --manifest models/indoor-rk3576/model.json --output /tmp/camera-box-scores.json
```

检查漏检时，可在评分命令中加入 `--probe table_bottle 0.90 --probe assembly_chair 0.46`。参数为场景实例名和相对地板的标注高度（米）。offline_image_probes 记录有标定的帧数、标注点进入相机视场的帧数、落在同类检测框内的帧数以及其中框完整的帧数。

## 换用实物传感器

真实房间优先选通用权重 `vision_model:=coco vision_backend:=npu`。将校正后的 RGB 图像、对应的 CameraInfo、平面激光、轮速里程计、IMU 接入同一 ROS 时间基准。驱动或 robot_state_publisher 应提供 base_link 到相机光学系和激光系的实测外参。现有探索节点启动时强制检查 `use_sim_time=true`、底盘描述和受保护的速度控制链。本次板端闭环使用仿真电脑的 `/sim_bridge` 与 `/control_guard`。实体小车自主行驶还需要适配并验证底盘驱动、实时时钟和相应的控制保护链。

仿真无畸变图像可用默认的 `camera_pixels: raw`。对于带畸变的实物单目相机，订阅驱动或 image_proc 产出的校正图像，并设置 `camera_pixels: rectified`。程序会按 CameraInfo 的校正投影矩阵 P 和旋转 R 反投影，可接受 CameraInfo 中保留的原始畸变系数。两种模式都要求单目投影中心与光学系原点一致。JPEG 或 raw 消息传输方式由独立的 camera_transport 决定。

观察 `/exploration/semantic_detections` 的 `geometry` 可以区分输入问题。缺对应标定时检查 `no_synchronized_rectified_camera_info`，缺图像采集时刻的位姿时检查 `no_camera_tf_at_image_stamp`。仅缺同期激光时仍可积累有位移的多视角观测。每份 objects.json 中的 geometry_frames 和 sampling_gaps_s 可用于检查整趟输入质量。

## RK3576 与 Gazebo 闭环实测

2026-12-06 在同一间 Fortress 房间验证。场景含 10 件物体，共 5 类。传感器由仿真电脑产生，定位、导航、NPU 推理、去重和自动出图均在鲁班猫 3 上运行。第一、二趟记录了独立的完整往返，表中这两行是用最终估计器重算的结果。最后一趟从房间东北侧另一起点重新探索，表中使用返航时自动生成的原始报告。[高清总结图](validation/room-semantics.png) · [逐实例误差、观测次数、模型与资源实测 JSON](validation/room-semantics.json)

| 数据 | 实走距离 | 仿真耗时 | 返航误差 | 匹配 / 真值 | 多报 / 重复 | 匹配物体定位误差中位 / P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 第一趟采集后重算 | 102.55 m | 1086.12 s | 3.18 cm | 9 / 10 | 0 / 0 | 7.6 / 39.8 cm |
| 第二趟采集后重算 | 91.78 m | 890.60 s | 5.08 cm | 9 / 10 | 0 / 0 | 4.0 / 18.9 cm |
| 另一起点独立运行、自动导出 | 68.64 m | 651.26 s | 4.57 cm | 8 / 10 | 0 / 0 | 2.5 / 7.8 cm |

- 第二趟旧算法只匹配到 6 件，另有一个桌子标记位置错误。桌板框中心会随观察方向偏移。利用不同视角的框重新投影地图中实际测得的支撑点后，用同一批数据定位出两张桌子、两把椅子、三个纸箱、一个柜子和一个瓶子。该瓶子累计出现 665 帧，13 段跟踪共用一个物体 ID。
- 独立运行确认两张桌子、一把椅子、三个纸箱、一个柜子和一个瓶子。8 个标记全部匹配，各保存一张带框截图。漏掉工作台上的瓶子和工作台旁的椅子。离线把两件物体的场景标注中心投回该趟已保存的图像，工作台瓶子中心没有落在任何瓶子框中，椅子中心落在椅子框中的 11 帧全部截边。视线落入相机视场仍可能受到墙壁或家具遮挡。
- 独立运行实际处理 3,248 帧，墙钟吞吐 4.76 帧/秒，配置上限 5 帧/秒。RKNN 调用耗时中位 38.31 ms、P95 74.76 ms，包含预处理及解码的检测耗时中位 63.87 ms。视觉进程 CPU 中位 70.7%（单核满载为 100%），RSS 峰值 172.43 MiB。3,245 帧同时有有效标定、位姿及激光，另 3 帧保留相机位姿。独立传感器与进程采样见实测 JSON。
- 前两趟各因里程计时效检查保护停车一次，输入恢复后调用原有 resume 服务。最后一趟从启动到返航没有干预。另外一趟采到 2,755 帧时启动进程收到终止信号，未产生导航终态快照，单独记在 other_attempts 中。
- 通用 COCO 权重另外在同一块板上用两张实拍照片测试了 RKNN 和 ONNX CPU。会议照片在两个后端都检出笔记本电脑、椅子、瓶子和时钟，餐桌照片都检出餐桌。两张图上的 NPU 模型调用中位数分别为 24.81 ms、22.38 ms。卧室、客厅和实体底盘上的整屋准确率仍待实地测试。
- 在同一开发板另开两次短任务，分别用 stop 服务和探索 launch 的 Ctrl+C 结束。两次均自动生成 1950 × 1335 PNG、地图、逐帧记录和独立的 objects.json，状态为 INCOMPLETE，分别保留 20 帧和 21 帧。短任务的已定位计数都为零。
- 板端构建通过。colcon 结果汇总为 54 项、0 失败，包含原导航回放、保护停车和 ROS 生命周期检查。语义回归脚本运行 9 个用例，项目 Python 测试运行 34 个用例。另用隔离的 ROS 域验证了 JPEG 输入在缺标定时仍输出真实二维框。
