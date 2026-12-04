# 五类模型的 RK3576 巡检

首次操作可按终端顺序从启动仿真走到停车和查看报告。[小车巡检快速启动教程](patrol-quickstart.md)

板端工程在 `/home/cat/robot_vision`，仿真电脑工程在 `/home/lzl1/rk3576_robot`。板端直接订阅域 20 的 ROS 2 图像。原 COCO 配置保存在 `config/vision.json`，巡检使用独立的 `config/patrol.json`。现场部署沿用原控制保护节点。

## 已部署模型

板端权重的 SHA256 为 `52eb55bf79371f390b352bf893d9000e8f3cad85f9f0edbc6c04fb948cf94821`，与电脑发布清单一致。训练 data.yaml、classes.txt 和发布 model.json 给出的顺序如下。

| ID | 英文名 | 含义 |
|---:|---|---|
| 0 | table | 桌子 |
| 1 | chair | 椅子 |
| 2 | cardboard_box | 纸箱 |
| 3 | cabinet | 储物柜 |
| 4 | bottle | 瓶子 |

巡检加载了原发布包校验通过的 `detector.py`，复用其 letterbox、decode_heads 和 postprocess。输入是 RGB uint8 NHWC，640×480 上下各补 80 像素至 640×640，填充值为 114。除以 255 已包含在模型中。九个输出依次为步长 8、16、32 的 64 路 DFL、5 路概率和 1 路辅助输出。逐类 NMS IoU 为 0.45，裁回原图后框的短边至少 3 像素，最多 300 框。默认置信阈值为 0.25。

现板已完成导入。在重新部署的板上，可从工程根目录自动定位已上传的 best.rknn 和同目录的发布文件。

```bash
cd /home/cat/robot_vision
.venv/bin/python -m vision.patrol_model
```

配套的 `validation/patrol/patrol-board.tar.gz` 含巡检代码、已校验的模型、原解码器副本和启动脚本，适用于已有部署工程。可先解压到单独的目录检查，顶层为 `robot_vision`。运行环境可用 `scripts/install board` 安装；包内自带自定义模型，通常直接运行 `scripts/start-patrol` 即可。电脑只需较小的查看器包。

导入器核对摘要，将当前版本的权重和已核验解码器保存在 `models/indoor-rk3576`，以原子替换更新小型清单。多个 best.rknn 可用 `--weights` 指定。若只有权重且还没有类别依据，诊断输出会使用数值类别。可在仿真电脑执行配套的 `scripts/sync-patrol-release`，从电脑实际 best.rknn 计算 SHA256，经现有 OpenSSH 同步训练类别和发布元数据，并与板端比对。OpenSSH 在终端处理认证。

## 启动与停车

先在仿真电脑按原工程入口运行 Gazebo、ROS 桥和控制保护程序。板端可用下面的探测命令确认实际发布者和图像，再单独启动巡检。以下 `env` 只设置本次进程的域。

```bash
cd /home/cat/robot_vision
env ROS_DOMAIN_ID=20 scripts/run inspect --camera /camera/image_raw --seconds 8 \
  --output runs/patrol-camera.json --image runs/patrol-camera.png
env ROS_DOMAIN_ID=20 scripts/start-patrol --mode auto --duration 240 --wait-input 30
```

自动模式等待真实图像、推进中的仿真时钟、新鲜激光、里程计和激光 TF，并检查 Gazebo 桥参数与控制发布/订阅者。在现有链路中只向 /cmd_vel 发送 Twist，由 /control_guard 发往 /sim/cmd_vel_safe。若发现 NavigateToPose、地图和对应客户端，巡检将可达观测点交给已有 Nav2，由其做路径规划。无导航服务时使用激光自由栅格、障碍膨胀及可达路径进行巡检，途中分段环视。接近画面中央的小瓶子前要有前向激光余量。感知超时、时钟回退、失去保护输出、检测到其他控制者或里程计停滞会终止自动模式。随时可以 Ctrl+C，也可从同域终端请求停止。

短时缺帧立即给保护节点发零速度，前沿巡检在两秒内重新取得新鲜传感器和控制链后才恢复。桥传输动态 TF 有延迟时，板端可用 TF2 在两条真实里程计消息之间插值，并组合相应时刻的传感器外参。运行中随后接着巡检，可在新的命令后加 `--resume-coverage 上次运行目录`。系统会检查同一 odom 系、里程计时间顺序、停车反馈、相距小于 10 厘米及方向差小于 0.15 弧度。相隔超过十分钟仿真时间须重新建局部覆盖图。每次运行都另存日志和跟踪序号，summary.json 中会标明接续图的来源。

```bash
env ROS_DOMAIN_ID=20 ros2 service call /vision/stop std_srvs/srv/Trigger '{}'
```

人工驾驶使用下列命令，然后通过原手动操作界面移动虚拟机器人。视觉节点只记录观测，不取得速度控制权。进程先等输入，首帧之后开始计算运行时限。每次启动创建独立目录，同一板端同一域只允许一个巡检进程。

```bash
cd /home/cat/robot_vision
env ROS_DOMAIN_ID=20 scripts/start-patrol --mode manual --wait-input 60 --duration 600
```

需要回退时先停止自定义巡检，再在板端执行 `env ROS_DOMAIN_ID=20 scripts/start-board --camera /camera/image_raw --backend npu`，电脑端使用原 `scripts/start-pc`。如已有 COCO 视觉服务在运行，实测自定义模型的性能时先停止该视觉服务以免争用 NPU。原仿真和底盘控制程序照常运行。

本工程另有板端 `ros2_ws/src/autonomous_exploration`。由该节点执行探索时，板端视觉选用上述 `--mode manual`，可在原节点自动驾驶期间持续检测。探索节点独占速度输出。该节点自身的 `/exploration/stop` 服务负责停车，`/vision/stop` 结束视觉记录。原工作区的 Gazebo 入口为 `ros2 launch robot_bringup simulation.launch.py`。启动和故障快照恢复命令见[原有探索程序](../ros2_ws/src/autonomous_exploration/README.md)。

## 仿真电脑窗口

电脑上已有更新后的 robot_vision 时，在它的根目录执行 `env ROS_DOMAIN_ID=20 scripts/view-patrol --scene-json runs/pc-objects.json`。独立查看器压缩包也可解压到电脑工程工作目录。

```bash
cd /home/lzl1/rk3576_robot
mkdir -p .work/vision
scp cat@192.168.137.229:/home/cat/robot_vision/validation/patrol/pc-viewer.tar.gz /tmp/pc-viewer.tar.gz
tar -xzf /tmp/pc-viewer.tar.gz -C .work/vision
cd .work/vision/patrol-viewer
scripts/install pc
env ROS_DOMAIN_ID=20 scripts/view-patrol --scene-json runs/pc-objects.json
```

显示端可在无桌面环境保存接收到的真实图像。要在运行中调整阈值，在另一个同域终端执行参数命令。生效值写入每个检测帧。

```bash
env ROS_DOMAIN_ID=20 scripts/view-patrol --headless --frames 20 \
  --save runs/pc-last.jpg --scene-json runs/pc-objects.json
env ROS_DOMAIN_ID=20 ros2 param set /indoor_patrol confidence 0.25
env ROS_DOMAIN_ID=20 ros2 param set /indoor_patrol nms_iou 0.45
```

| 话题 | 类型 | 消息 |
|---|---|---|
| /vision/detections | std_msgs/msg/String | JSON，源时间戳、类别 ID/英文名、原图 xyxy、置信度、局部跟踪 ID、位姿、性能及阈值 |
| /vision/image_annotated | sensor_msgs/msg/CompressedImage | JPEG，保留原相机 header，画面含类别、置信度、轨迹号、本帧数量、FPS 和耗时 |
| /vision/objects | std_msgs/msg/String | 可靠且 transient-local 的对象、局部轨迹和激光关联清单 |
| /vision/performance | std_msgs/msg/String | 与检测结果同序号的性能 JSON |
| /vision/status | std_msgs/msg/String | 等待、控制接管、巡检、停止状态及原因 |
| /vision/display_latency | std_msgs/msg/String | 可选 PC 窗口回执，含原 JPEG 时间戳和相机采集至 Tk 提交的仿真时钟差。无桌面接收器不发送显示回执 |

## 日志与坐标

每次巡检在 `runs/patrol/本地日期T时间时区-运行编号/` 中生成逐帧 detections.jsonl、目标明细 detections.csv、轨迹 objects.csv、性能 performance.csv、显示回执 display_latency.csv、runtime.log、errors.log、summary.json、report.md、plots 和 snapshots。另存 objects.json、mission.json、覆盖数组 coverage.npz。截图包括同源时间戳的原图、带框图和 JSON。默认上限 48 组、256 MiB，采样写图使用有界队列。videos 目录预留。网络等待时间和运行时限按板端单调时钟计算。

当前版本截图原图保存为无损 PNG，带框图保存为 JPEG。可使用原采集器在低帧率下独立保存待标注原图。采集组按连续路线划分，同一路线的图像应进入同一个训练、验证或测试集合。

```bash
env ROS_DOMAIN_ID=20 scripts/run capture --camera /camera/image_raw \
  --out datasets/patrol_review/raw --group route_01 --hz 0.5 --frames 48
```

位姿字段注明 odom 系和邻近消息时间。轻量级同类别 IoU 关联维护连续轨迹。跨视角地标使用经时戳与 TF 对齐的激光回波，要求回波投影与框有充分重合、两侧有深度边缘且归属唯一。不同位置重复支持后才计入地标估计。只有一部分目标能与激光扫描平面相交。未定位轨迹、遮挡产生的新轨迹和房间唯一物体数分别报告，无法推断的结果为 null。

在有对应时间的相机标定和里程计变换、相机平移不超过 10 厘米时，跟踪器先按相机旋转投影上一观测框，再作同类别一对一匹配。这样能关联环视时移动多个框宽的小瓶子；每帧的 `tracking_reference` 标明可用的依据。数据不足时按原图框匹配，单独的二维轨迹不会计作跨房间地标。

覆盖图按里程计坐标区分激光已知自由、障碍、相机视场投影内已观察自由区域、机器人经过区域和未知区域。已观测矩形内的未知面积与整个房间覆盖率分别保存。运行结束原因、累计里程和最后停车反馈可在 mission.json 核对。

performance.csv 中的 preprocess_ms、inference_ms、postprocess_ms 分别计时。local_arrival_to_result_ms 从板端 ROS 收图计至本地检测结果。sim_header_to_result_ms 取最近的有效 /clock 与图像 header 的差。真实 PC 图形窗口的匹配回执另记在 display_latency.csv。跨设备物理显示时延要求两端同步测量。温度读自 thermal sysfs，NPU 核负载优先读 rknpu debugfs，权限不足时尝试 devfreq 并标记来源。缺失读数保留 null。

按先后顺序合并使用 `--resume-coverage` 串联的各段，可生成局部语义图、分段记录及以 odom 表示的已支持激光表面点。只对同类、互相唯一且距离接近的跨段候选归并；单目标总数和整个场景面积缺乏依据时为 null。

```bash
.venv/bin/python -m vision.patrol_survey "$RUN1" "$RUN2" --out runs/survey
```

## 精度评估

带真值的测试只在独立离线程序中执行。标准 YOLO 数据根目录应包含 data.yaml、images/test 和 labels/test。在板端执行下面命令即可对实际 INT8 输出计算 Precision、Recall 和 mAP。人工复核组也可直接评估。

```bash
cd /home/cat/robot_vision
.venv/bin/python -m training.evaluate "$TEST_DATASET" --config config/patrol.json \
  --manifest models/indoor-rk3576/model.json --backend npu --split test \
  --out validation/patrol/held-out-rk3576.json
.venv/bin/python -m training.patrol_review \
  --group datasets/sim_indoor/raw/sim_20261203_135022 --classes datasets/sim_indoor/classes.json
```
