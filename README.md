# 鲁班猫 3 机器人视觉

**[在线体验 RobotScope · ROS 2 与通信回放](https://lq719.github.io/robot_vision/#network)**　[全链路时延分析](https://lq719.github.io/robot_vision/#latency) · [探索地图](https://lq719.github.io/robot_vision/#exploration) · [实验对比](https://lq719.github.io/robot_vision/#experiments) · [下载离线包](https://github.com/LQ719/robot_vision/archive/refs/heads/gh-pages.zip)

用桌面浏览器直接打开，无需安装 ROS 2 或连接开发板。点击「起点」再「播放」可以回看 RK3576 的通信记录。点击「定位最慢帧」对比第 30 帧与中位帧，查看这次约 231 ms 的视觉处理里，图像排队占了多少时间。[回放数据与离线使用说明](robotscope/showcase/README.md)

工作区的 [RobotScope V3.1 数据准确性修复](robotscope/docs/DATA_ACCURACY_REMEDIATION.md) 已生成两份独立离线回放，尚未部署到上述网址。旧片段的 NPU 调频读数无法还原为真实忙碌率。新片段的[实机分核读数](robotscope/docs/v3.1/public/npu.png)与[复现方法](robotscope/docs/v3.1/runbook.md)可供核对。

RobotScope 支持从系统负载追到单帧视觉结果、ROS 2 回调、规划任务和控制周期。打开“性能分析 → 全链路时延分析”，选中趋势上的异常点，可核对同帧瀑布、相邻资源快照和故障证据。[启动与使用](robotscope/README.md) · [架构](robotscope/docs/v3_architecture.md) · [板端测量与验收范围](robotscope/docs/v3_acceptance_report.md)

默认探索入口支持异步 YOLO 识别、跨视角物体计数、RViz 语义标记和返航后的房间总结图。[运行、图片位置与板端实测](ros2_ws/src/autonomous_exploration/docs/room-semantics.md)

ROS 2 工作区中的 C++17 自主探索包使用 360° 激光、轮式里程计、动态拓扑 DFS 和 A*。原 Fortress 房间与独立二维场景的测试数据可在包内查阅。[自主探索构建与运行](ros2_ws/src/autonomous_exploration/README.md) · [探索实验记录](ros2_ws/src/autonomous_exploration/docs/experiments.md)

已增加面向 Gazebo 五类迁移模型的独立巡检入口，支持 RK3576 真机推理、PC 预览、受保护运动、位姿与激光关联、逐帧日志和中文报告。[自动巡检、手动模式与回退命令](docs/patrol.md)

五类 INT8 模型的三段自动巡检共处理 10,195 帧，板端平均 7.14 FPS，NPU 调用中位 48.12 ms。报告收录同帧原图、带框图、误判柜子的样例、停车反馈及局部覆盖图。[巡检实测汇总](validation/patrol/mission/report.md)

鲁班猫 3 已通过 ROS 2 接收虚拟机器人自身摄像头的画面，在 RK3576 NPU 上运行 YOLOv8n，并发布 JPEG 预览和 JSON。真实巡检的两个运动窗口共处理 437 帧，实测 9.51 FPS，模型调用中位数 32.21 ms。正式阈值 0.30 下没有检出物体，独立的低阈值在线测试捕获了一个椅子框。原图、两种阈值的同帧结果、训练样本和电脑端启动命令见联调记录。[真实仿真联调](runs/sim_20261203_135022_Pdqq/REPORT.md) · [早期板内测试](validation/README.md)

## RobotScope 系统监控、时延分析与故障诊断

RobotScope 还可在电脑录制 ROS 2 原始传感器，并将探索控制器的决策导出为可供 Python/PyTorch 读取的导航 NPZ。采集、补传、故障窗口与隔离回放共用会话 ID。[录制入口](robotscope/README.md#传感器录制回放与导航训练) · [训练数据字段](docs/learning/RobotScope/数据采集与训练/03_决策与训练数据契约.md)

RobotScope 使用独立 C++17 Agent 采集 Linux、进程线程、FD、网络与板端硬件，经带心跳和重连的 TCP 传给 Server。浏览器可查看实时曲线、回放 SQLite 会话，按时间线核对故障前后数据和 GDB 等诊断归档。ROS 2 观察器复用视觉性能与探索状态。三轮板内 RKNN 开关对照的六个 20 秒窗口各收到 158 条结果，开启组 Agent 单核平均 CPU 为 1.83%～2.04%。跨设备物理链路仍待联调。[核心源码与部署](robotscope/README.md) · [架构图](docs/learning/RobotScope/16_软件架构.md) · [学习专题](docs/learning/RobotScope/README.md) · [测试与性能条件](docs/learning/RobotScope/17_测试与验证.md)

## 在本机回放 RobotScope 历史记录

[公开回放](https://lq719.github.io/robot_vision/#network)可直接打开，单文件离线交互式 Web 应用构建。下列命令适用于保留了本次验收数据库的开发机，原始 SQLite 文件未随项目分发。

```bash
cd /home/cat/robot_vision

python3 -m http.server 9413 --bind 127.0.0.1 --directory robotscope/build-showcase-v31
```
旧服务器被占时，获取PID

```bash
sudo ss -ltnp | grep ':9410'
```
获取之后执行下面一段指令
```bash
kill -TERM PID
```
生成html指令
```bash
cd ~/rk3576_robot/.work/robotscope-publish/robot_vision/robotscope && \
out="build-pc/github/$(date +%Y%m%d-%H%M%S)" && \
./export-robotscope.sh --latest --approve-room-summary --out "$out" && \
explorer.exe "$(wslpath -w "$PWD/$out")"
```

启动后打开[本机监控界面](http://127.0.0.1:9410/#network)。停服后再次执行上面的命令即可回放同一份历史。

<img src="robotscope/docs/screenshots/stats.png" alt="RK3576 视觉回放的时延分布与异常帧" width="680">

# 启动

第一步：电脑端（VS Code 的 WSL 终端），打开两个终端。

第一个终端
执行：
```bash
cd ~/rk3576_robot
export ROS_DOMAIN_ID=20
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
./scripts/start_simulation.sh
```
第二个终端
```bash
cd ~/rk3576_robot/.work/robotscope
./rs start
./rs open
```

保持仿真运行，不要关闭终端。

第二步：RK3576 开发板终端

启动算法：

打开两个终端。


终端 1 在鲁班猫上启动 SLAM Toolbox、探索和 RKNN 识别。新版本已默认使用 SLAM，下例显式指定。只启动一个实例。

```bash
cd ~/robot_vision/ros2_ws

source ../robotscope/build-v31/trace-env.bash

export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export VISION_PYTHON="$HOME/robot_vision/.venv/bin/python"
unset ROS_LOG_DIR

ros2 launch autonomous_exploration exploration.launch.py localization:=slam
```
终端 2 先检查状态。确认 `map_source: slam_toolbox`、`fixed_frame: map`、`state: IDLE`、`input_ready: true`，仿真在运行且控制链安全后，再单独执行启动服务。
```bash
source /opt/ros/humble/setup.bash

export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic echo /exploration/status --field data --once
```

```bash
ros2 service call /exploration/start \
  std_srvs/srv/Trigger '{}'
```

在 [RobotScope 自主探索](http://127.0.0.1:9410/#exploration) 选择“自动跟随最新任务”。物体位置和实走轨迹可分别下载。已启用同步时无需再次操作。见 [SLAM 安装与恢复](ros2_ws/src/autonomous_exploration/docs/slam.md) 和 [归档复核](ros2_ws/src/autonomous_exploration/docs/room-semantics.md)。

Git 中的运行记录可用于查看地图、轨迹和语义结果。恢复 SLAM 任务还需要板端原始快照中的 `slam.data` 和 `slam.posegraph`，这两个大文件只保存在本地。迁移任务时请单独复制完整快照。

首次配置归档同步时，在 WSL 终端执行以下命令。
```bash
scp cat@192.168.137.229:robot_vision/robotscope/build-edge/robotscope-auto.pyz ~/robotscope-auto.pyz
```
```bash
cd ~/rk3576_robot/.work/robotscope
./rs start
./mission-sync on
./rs open
```

脚本生成工程专用实例令牌。直接使用 ros2 launch 启动的实例，在其终端按 Ctrl+C 退出。关闭两个可视化客户端可执行 `./scripts/start_simulation.sh gui:=false rviz:=false`。相机和 GPU LiDAR 仍在服务端渲染。本机默认自动为 Gazebo 选用 llvmpipe。仿真时钟回拨后，保护节点在相机、雷达、IMU 恢复当前时间戳前保持零速。


## 现有工程与接入决策

| 核查项 | 在当前设备取得的证据 |
| --- | --- |
| 硬件与系统 | 设备树为 EmbedFire LubanCat-3 / Rockchip RK3576，aarch64，Ubuntu 22.04.5 LTS，内核 6.1.99-rk3576，Python 3.10.12。 |
| 工作区 | 检查了用户工作区、挂载目录、ROS 安装、启动环境及板载测试目录。可见用户目录只有系统和开发工具配置、ROS 日志等。未找到机器人仓库、工作区叠加层、场景工程、机器人启动脚本或场景图片。板载 /rockchip-test 中的是厂商硬件测试。 |
| 通信 | ROS 2 Humble、Fast DDS。板端当前登录 shell 未设置 ROS_DOMAIN_ID。在线比对两个已有发现进程，域 20 可见 /sim_bridge 和 /control_guard。本次仅为新增视觉和测试进程选择该域。 |
| 现场探测 | /sim_bridge 在 /camera/image_raw 发布 640×480、rgb8、camera_optical_frame 的彩色图像，Best Effort、Volatile、Keep Last 2。406 秒内独立订阅者收到 3,953 帧。桥配置路径带有 fortress，仿真电脑上的版本和场景资产清单仍待核对。 |
| 定位与导航 | /scan、/odom、/tf、/tf_static 及 /camera/camera_info 已验收。按相机时间戳可查 odom 到相机的变换。本次话题图未发现深度图、地图或导航动作。 |
| NPU | rknpu 驱动 0.9.8，系统 librknnrt.so 2.1.0。开发前未装 Lite2 和 ONNX Runtime 的 Python 模块。项目 .venv 中已装 Lite2 2.3.2 和 CPU 调试依赖。 |

视觉模块复用现有 DDS 和摄像头。仿真和手动驾驶沿用原工程入口，本次授权移动经 /cmd_vel、/control_guard 和 /sim/cmd_vel_safe 到达 /sim_bridge。[在线域发现](runs/sim_20261203_135022_Pdqq/existing-graphs.json) · [相机及 TF 实测](runs/sim_20261203_135022_Pdqq/sensor-audit.json)

## 在两台设备启动

**1. 准备环境。** 当前板上的运行环境和基线权重已就绪。在新板或新电脑上将本项目解压到用户目录，在项目根目录运行对应角色的安装脚本。支持 Ubuntu 22.04、ROS 2 Humble 和系统 Python 3.10。已安装 ROS 的电脑先加载原项目环境，保留其域、RMW 和 DDS 网络配置。全新 Ubuntu 需要先启用官方 ROS 软件源，安装脚本会检查系统包并在项目内建虚拟环境。[ROS 2 Humble 安装说明](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html)

交付包 robot_vision-deploy.tar.gz 包含源代码、模型、中文教程及测试记录。在电脑上可用 `tar -xzf robot_vision-deploy.tar.gz -C ~` 解压，在该设备上运行安装脚本创建适配本机架构的 Python 环境。

```bash
cd ~/robot_vision
# 新板
scripts/install board
scripts/fetch-models
# 仿真电脑，在该电脑上的项目目录执行
scripts/install pc
```

**2. 从原入口启动仿真和摄像头。** 原启动文件当前不可见。请在与控制通信相同的终端环境里运行以下命令，两端使用仿真实际配置的 ROS_DOMAIN_ID。报告列出节点、话题类型、发布者、QoS 和动作。成功收到图像时会给出实测分辨率、编码、源时间戳速率、接收速率及保存的图片。

```bash
scripts/run inspect --seconds 10 --output runs/discovery.json --image runs/first-camera.jpg
```

本次联调确认机器人可见光相机为 /camera/image_raw。其他项目可用上面的 inspect 命令查找实际话题。仅有一个来源时服务会自动选择。

```bash
CAMERA_TOPIC=/camera/image_raw
scripts/run inspect --camera "$CAMERA_TOPIC" --seconds 8 --image runs/first-camera.jpg
scripts/run one runs/first-camera.jpg --backend npu --json runs/first-detections.json
```

**3. 启动板端和电脑端。** 在板端运行第一个命令，在有图形桌面的仿真电脑运行第二个命令。唯一相机时可以省略 --camera 参数。用原有手动控制在各房间移动和转弯，窗口会更新原相机画面、检测框、类别、置信度、轨迹编号、FPS、模型调用耗时及数量。窗口右侧也会显示可用位姿。按 Ctrl+C 结束板端服务，会保存最终场景文件。

```bash
# 鲁班猫，使用上面选定的话题
scripts/start-board --camera "$CAMERA_TOPIC"
# 仿真电脑
scripts/start-pc --scene-json runs/pc-scene.json
```

无桌面时可直接接收带框 JPEG 和结构化结果。单帧测试中的文件时间戳为 null。CPU 调试通过参数显式启用，NPU 加载失败会报告错误并退出。

```bash
scripts/start-pc --headless --frames 5 --save runs/last-preview.jpg
scripts/run one assets/meeting.jpg --backend npu --annotated runs/meeting.jpg --json runs/meeting.json
scripts/run one assets/bus.jpg --backend cpu --warmup 2 --repeat 10 --json runs/cpu.json
```

## 图像传输

| 仿真端现状 | 接法 |
| --- | --- |
| 已有 ROS 2 图像发布者 | 板端订阅 sensor_msgs/msg/Image 或 sensor_msgs/msg/CompressedImage，直接使用原 header 的时间和 frame_id。 |
| 已有原始 ROS 图像，跨机原始图带宽过大 | 在电脑启动 JPEG 转发，在板端显式选择 relay_topic。它只在有订阅者时发布压缩帧。 |
| 摄像头只通过仿真器原生回调提供 RGB 像素 | 在仿真电脑已有 ROS 节点上创建 vision.simulator.CameraPublisher(node, cfg)，在机器人相机回调传入 offer_rgb(rgb_uint8, sec, nanosec, optical_frame)，结束时调用 close()。参数分别取自原始图像、该帧仿真采集时间及真实光学坐标系。实例化和回调接线需要实际仿真源码。 |
| 尚无机器人相机 | 在实际机器人模型上添加相机传感器，确认安装位姿、光学坐标系及本机图像输出后按上述方式接入。当前板端证据不足以选择仿真器专用插件。 |

```bash
# 电脑，在已确认原始话题的终端
scripts/run relay --camera "$CAMERA_TOPIC"
# 板端，以下名称来自随附配置，是本模块新增话题
scripts/start-board --camera /robot_vision/camera/compressed
```

图像采用 best-effort、keep-last 1。回调只替换单帧缓冲，限速、解码、推理、存盘与 JPEG 编码在视觉工作线程执行。服务定期重新发现发布端，检测发布者身份变化或仿真时间回退，开启新的跟踪时段。max_age_s 限制图像在板端接收后的等待时间。跨机单向时延需要两端时钟同步。

## 配置、识别记录与去重

修改 config/vision.json 可以选择模型清单、后端、话题、检测阈值、限速、JPEG 质量、跟踪参数和输出目录。命令支持 --config 指向另一份配置，文件中的模型路径和记录路径均相对该配置文件解析。每个模型清单绑定类别顺序、输入尺寸、填充色和权重校验值。默认 COCO 模型保留 bottle、chair、dining table 等原始类别。一般桌子、纸箱、门及储物柜以实际场景标注和自训练模型为准。[自定义数据与训练教程](docs/training.md)

| 输出 | 内容 |
| --- | --- |
| /robot_vision/results | 新增 std_msgs/msg/String，内容为 UTF-8 JSON。含源时间戳 stamp_ns、光学坐标系、原图宽高、检测类别、置信度、原图像素 bbox_xyxy、track_id、object_id、地图位置及性能。坐标右、下边界采用开区间。 |
| /robot_vision/scene | 新增可靠、transient-local 的 std_msgs/msg/String。定期发送完整场景 JSON，服务正常退出前发送最后一份。仿真端晚加入时可取得最近清单。--scene-json 将收到的清单原子保存到电脑端指定文件。桌面窗口可滚动查看物体 ID、类别、观测次数和可用地图位置。 |
| /robot_vision/preview/compressed | 新增 sensor_msgs/msg/CompressedImage，保留源 header，只有预览订阅者在线时编码。 |
| runs/会话/frames.jsonl | 每行一个处理过的源帧。逐帧保存识别列表、时间、关联、计数、可用位姿、模型调用和整个检测耗时、实际吞吐、进程 CPU 与 RSS。 |
| runs/会话/scene.json | 定期原子更新，退出时再写入。每个对象保存会话内 ID、类别、最高置信度、首次与最后源时间、观测次数、轨迹 ID 列表及最近有效地图位置。重启服务创建新会话。 |

counts.visible 统计当前帧。counts.recorded 统计本次会话累计记录。RGB 模式在相同相机、同类和短时间内按框重叠一对一关联，同一轨迹的多次观察只增加 observations。物体离开视野后重访、快速转动、遮挡或多个同类交叉均可能改变 ID。RGB 累计记录适合复核观察历史，不能据此推算全屋唯一物体总数。counts.map_anchored 单独统计有位置的记录。跟踪关闭时每帧仍保存检测，轨迹编号和对象编号为 null。

### 已具备定位时

在 spatial 中填写已核实的 map_frame 和 base_frame 可记录帧时间对应的机器人位姿。进一步填写 **已配准到 RGB 且已校正的深度** 话题与对应 CameraInfo，确认图像尺寸、光学系和时间基准一致。深度支持 16UC1 毫米和 32FC1 米。系统检查 RGB/深度时间差、相同光学系、内参和深度有效性，并查询该帧的 TF。0 时间戳不用于查询最新 TF。CameraInfo 可以使用相近时间戳或显式零时间戳的静态标定。

框中央深度区域足够一致时，将可见表面点变换到地图系，单位为米。相同类别和时段内，只有半径门控给出唯一双向候选时，才允许空间重关联。阈值需要用现场同类相邻物体和同一物体多视角复核。机器人位姿、物体位置和覆盖图在条件不足时为 null。配置 occupancy_topic 并收到同地图系的平面 OccupancyGrid 后，visited_free 记录实际机器人位姿经过的自由栅格。有有效深度射线时另外记录已观察和未观察的已知自由栅格，遇到障碍或未知栅格停止。仅有位姿时，视野覆盖字段保持 null。

具备已验证的 SLAM、TF、地图和导航动作服务后，可在原工程中运行已有探索任务，视觉节点会持续接收沿途图像。本次实施没有可供联机验收的导航服务。

## 测试与复测

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
.venv/bin/python -m unittest discover -v -s tests
.venv/bin/python -m tests.ros_loop --backend npu
scripts/run one assets/bus.jpg --backend npu --warmup 3 --repeat 30 --json runs/npu-bench.json
```

回环测试在独立的本机 DDS 域使用两张公开照片、真实 NPU 和暂存目录，也会测试停止和重启 JPEG 发布者。可在带桌面的设备加 --gui。单图跑分中的 detection_fps 覆盖预处理、推理和后处理。运行中 FPS 取最近最多 30 次完成间隔，包含等帧和限速。CPU 百分比按单核为 100% 计，RSS 单位为 MiB。[分阶段文件、指令与验收边界](validation/README.md)

## 虚拟机器人仿真平台

本项目采用半实物仿真架构，将 RK3576 开发板端与
电脑端虚拟机器人仿真环境分离部署。

虚拟机器人仿真平台独立存放于另一个 GitHub 仓库，
基于 ROS 2 Humble、Gazebo Fortress 和 RViz2 实现，
用于机器人运动控制、传感器数据模拟及软硬件联合调试。

### 仿真项目地址

- [RK3576 虚拟机器人仿真项目](https://github.com/LQ719/rk3576_robot)

### 系统组成

- 电脑端：运行 Gazebo 虚拟机器人及仿真环境。
- 开发板端：运行 RK3576 机器人控制程序。
- 通信方式：通过 ROS 2 DDS 实现跨设备通信。
- 数据交互：运动控制指令、RGB 图像、激光雷达、IMU 和轮反馈数据。

具体的仿真环境搭建、启动流程、配置修改及联调方法，
请参考虚拟机器人仿真项目中的 README.md。

