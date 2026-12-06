# 让 Gazebo 小车自动巡检并显示识别画面

Gazebo 在仿真电脑上运行。鲁班猫 3 执行 `scripts/start-patrol --mode auto` 后，会从机器人的相机收图，在 RK3576 NPU 上识别物体，并通过原控制保护节点驱动仿真小车。看画面时，在仿真电脑上另开一个 Ubuntu/WSL 终端。

## 1. 准备 Gazebo

如果 Gazebo 已经运行，保持仿真处于播放状态，直接进行第 2 步。以后从关机状态重新启动时，在**仿真电脑的 Ubuntu/WSL 终端**执行下面的命令，并保持这个终端打开。

```bash
cd /home/lzl1/rk3576_robot/simulation_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
env ROS_DOMAIN_ID=20 ros2 launch robot_bringup simulation.launch.py
```

## 2. 让小车开始自动巡检

从电脑新开一个终端，登录鲁班猫。如果 VS Code 终端已经连接到 `cat@lubancat`，可以直接使用当前终端。

```bash
ssh cat@192.168.137.229
```

登录成功后，在**鲁班猫终端**用下面两行启动巡检。

```bash
cd /home/cat/robot_vision
env ROS_DOMAIN_ID=20 ./scripts/start-patrol --mode auto --wait-input 30 --duration 240
```

保持这个终端打开。程序会打印本次运行目录并加载已部署的五类模型。收到相机首帧，确认激光、里程计和保护控制链可用后，小车会先原地环视，再沿可通行区域移动，同时记录识别结果。这个入口自行开始运动，无需再调用探索启动服务。

`--wait-input 30` 允许最多等 30 秒获取首帧。首帧后开始计算 `--duration 240` 的 4 分钟时限。希望巡检 10 分钟可改为 `--duration 600`。需要保留当前小车位置、先验证摄像头和识别画面时，把 `--mode auto` 改为 `--mode manual`，视觉节点就只负责识别和记录。

## 探索整个房间并沿途识别

需要让小车逐个探索岔路、返回路口并检查地图上的未知边界时，使用板端的 `autonomous_exploration`。让它独占速度控制，在另一终端以 `manual` 模式运行视觉识别。先结束第 2 步的自动巡检和键盘遥控。

**鲁班猫终端一**启动探索节点，保持打开。该入口将真实 IMU 朝向与轮式里程计行程按时间戳对齐，使用原激光、DFS 和控制保护节点。每次启动建立独立的探索坐标系。

```bash
cd /home/cat/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
env ROS_DOMAIN_ID=20 ros2 launch autonomous_exploration exploration.launch.py
```

**鲁班猫终端二**运行视觉记录。这里的 `manual` 表示视觉进程只收图和识别，车辆仍由终端一的探索节点自动驾驶。

```bash
cd /home/cat/robot_vision
env ROS_DOMAIN_ID=20 ./scripts/start-patrol --mode manual --wait-input 30 --duration 3600
```

**鲁班猫终端三**启动任务并查看状态。状态中的 `distance_m` 表示行程，`nodes` 表示已建立的探索路口或观察点。

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20
ros2 service call /exploration/start std_srvs/srv/Trigger '{}'
ros2 topic echo /exploration/status --field data
```

在状态终端按 Ctrl+C 只会退出状态显示。要停车，在同一终端执行下面的第一条命令。要保存当前地图和轨迹，执行第二条，返回值给出板端目录。结束视觉日志使用第三条。

```bash
ros2 service call /exploration/stop std_srvs/srv/Trigger '{}'
ros2 service call /exploration/save std_srvs/srv/Trigger '{}'
ros2 service call /vision/stop std_srvs/srv/Trigger '{}'
```

任务自行进入 `COMPLETED` 时，直接执行保存和结束视觉日志的命令。电脑端的 RViz 固定系使用 `ros2 param get /autonomous_exploration fixed_frame` 返回的名称，添加 Map 话题 `/exploration/map` 与 Path 话题 `/exploration/trajectory`。蓝图上未知区域和实际行车轨迹应分别查看。纯轮式里程计对照实验可在启动命令末尾加 `localization:=wheel`。

## 3. 在电脑上打开实时画面

**首次安装查看器**时，在仿真电脑的 **Ubuntu/WSL 本地终端**执行。这些命令会从鲁班猫复制已经打包好的查看器。

```bash
cd /home/lzl1/rk3576_robot
mkdir -p .work/vision
scp cat@192.168.137.229:/home/cat/robot_vision/validation/patrol/pc-viewer.tar.gz /tmp/pc-viewer.tar.gz
tar -xzf /tmp/pc-viewer.tar.gz -C .work/vision
cd .work/vision/patrol-viewer
./scripts/install pc
```

**每次看画面**时，在仿真电脑的 Ubuntu/WSL 终端打开查看器。

```bash
cd /home/lzl1/rk3576_robot/.work/vision/patrol-viewer
env ROS_DOMAIN_ID=20 ./scripts/view-patrol --scene-json runs/pc-objects.json
```

查看器可以在巡检前打开等待。收到图像后，窗口会显示英文类别、置信度、跟踪 ID、FPS 和推理耗时。关闭查看窗口后，板端巡检仍按原时限运行。

## 4. 停车并查看报告

需要提前结束时，在运行 `start-patrol` 的鲁班猫终端按 **Ctrl+C**，等它打印运行目录和结束原因。也可在另一个同域终端调用停车服务。

```bash
source /opt/ros/humble/setup.bash
env ROS_DOMAIN_ID=20 ros2 service call /vision/stop std_srvs/srv/Trigger '{}'
```

巡检结束后，可在鲁班猫上用下面的命令读取最新报告并列出截图。

```bash
cd /home/cat/robot_vision
patrol_dir=$(ls -1d runs/patrol/20* | sort | tail -n 1)
cat "$patrol_dir/report.md"
ls "$patrol_dir/snapshots"
```

目录中的 `detections.jsonl` 记录逐帧检测，`objects.csv` 记录目标跟踪，`performance.csv` 记录性能，`mission.json` 中的 `stopped_verified` 记录是否收到停车反馈。

## 启动后小车没有移动

另开一个鲁班猫终端，读取巡检节点的当前状态。

```bash
source /opt/ros/humble/setup.bash
env ROS_DOMAIN_ID=20 ros2 topic echo /vision/status --field data --once
```

| 看到的状态或现象 | 对应操作 |
|---|---|
| `observing_in_place` | 小车正在环视。保持仿真播放，随后可进入 `following_laser_route`。 |
| `waiting_for_idle_guard` | 用 `env ROS_DOMAIN_ID=20 ros2 topic info /cmd_vel -v` 查看发布者。结束仍占用速度话题的键盘遥控或另一自动驾驶程序，保持 `/control_guard` 和 `/sim_bridge` 运行。 |
| `camera_input_timeout` | 检查 Gazebo 是否暂停。然后在鲁班猫工程目录执行 `env ROS_DOMAIN_ID=20 ./scripts/run inspect --camera /camera/image_raw --seconds 6`，看到收到相机帧之后重新启动巡检。 |
| 没有弹出画面 | 在仿真电脑带图形桌面的 Ubuntu/WSL 终端运行第 3 步的查看器。可以先用 `env ROS_DOMAIN_ID=20 ros2 topic info /vision/image_annotated` 查看板端是否在发布。 |

模型校验、人工驾驶、外部探索节点配合和 COCO 回退见[部署说明](patrol.md)。
