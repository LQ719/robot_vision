# 2026-12-03 分阶段验收记录

后续真实仿真联调已经接入 /sim_bridge 的摄像头，完成受控巡检并保存了原图、RK3576 检测框和训练样本。[真实联调与启动命令](../runs/sim_20261203_135022_Pdqq/REPORT.md)

以下保留较早的鲁班猫板内测试。当时仿真摄像头离线，板内传输测试使用仅限 localhost 的独立 DDS 域。以下数字来自该阶段的 JSON 和日志。

| 阶段 | 新增文件与实现 | 启动或复测 | 实测结果、待办与依赖 |
| --- | --- | --- | --- |
| 1　工程分析、取帧、单帧检测 | README.md、vision/inspect_ros.py、vision/rosio.py、vision/detector.py、config/vision.json | `scripts/run inspect --seconds 10 --output runs/discovery.json --image runs/camera.jpg`；单图使用 `scripts/run one assets/meeting.jpg --backend cpu` | 域 0 和历史域 20 均未发现机器人发布者。回环探测器取得真实照片像素，实测 bgr8、500×375，保存了原图。ONNX Runtime 已实际推理。仿真平台、原相机帧率和类别清单等待仿真源码或在线相机。 |
| 2　RK3576 部署 | models/coco.json、models 下的基线权重、scripts/install、scripts/fetch-models、training/model.py | `scripts/run one assets/bus.jpg --backend npu --warmup 3 --repeat 30 --json runs/npu.json` | 公开预编译模型和本次从 PT 导出并量化的 RKNN 都在 RK3576 上推理成功。驾驶场景的延迟、精度和长时间稳定性需要实际巡检数据。 |
| 3　实时回传与可视化 | vision/live.py、render.py、viewer.py、simulator.py、scripts/start-board、start-pc、tests/ros_loop.py | 板端 `scripts/start-board`，电脑端 `scripts/start-pc --scene-json runs/pc-scene.json`。多候选相机使用 --camera 选择。 | 本机 ROS 2 原始图、JPEG 转发、NPU、结果和预览整链路连续运行。重启发布者后自动恢复。原生 Tk 窗口在虚拟显示器上实际启动并接收图片。跨设备路由、DDS 配置和原仿真 GUI 仍需在仿真电脑核对。 |
| 4　自定义数据与训练 | vision/capture.py、training/annotate.py、dataset.py、model.py、evaluate.py、config/candidate_classes.json | `scripts/run capture --out datasets/site/raw --group 采集组`。标注、分组、训练、导出、量化和实机评估命令见训练教程。 | 已采集 ROS 帧、验证标注编辑器保存和 YOLO 回读。实例掩膜、分组及泄漏防护有单测。用公开原始标注跑通三类训练、导出、INT8 转换和板端测试集评估。真实室内六类需要场景清单、训练标注与分组测试集。 |
| 5　移动观察、跟踪与场景记录 | vision/scene.py、live.py、settings.py | `scripts/start-board --camera "$CAMERA_TOPIC"`，用现有控制移动，查看 runs 下最新会话 | 连续观察同一瓶子或餐桌时保持对象 ID，观测次数递增。切换来源时开启新时段。逐帧 JSONL 和最终 JSON 均通过回读。实机 RGB 记录使用局部轨迹，真实多房间去重依赖几何信息及关联评估。 |
| 6　定位、观察区域和语义地图 | vision/spatial.py、tests/test_vision.py、config/vision.json 的 spatial 配置 | 填写实测地图系、底盘系以及已有的占据图、已配准深度和标定话题，再启动同一板端服务 | 投影、无效深度、时间门控、一对一空间关联、栅格遮挡与已访问区域通过数值测试。默认真实图像测试中 pose、map_position 和覆盖图均为 null。尚待真实 TF、标定、地图、导航动作及原探索程序联机验收。 |

## RK3576 测量

| 输入与条件 | 后端 | 模型调用中位数 | 实测吞吐 | 进程资源 |
| --- | --- | ---: | ---: | --- |
| Model Zoo 的 bus.jpg，预热 3 次、计时 30 次 | 预编译 INT8 RKNN | 24.65 ms | 27.12 FPS，单图循环 | CPU 64.0%，RSS 162.10 MiB |
| 同图，PT → ONNX → 本次 INT8 RKNN，预热 3 次、计时 30 次 | 本地转换模型 / NPU | 25.08 ms | 27.31 FPS，单图循环 | CPU 66.3%，RSS 163.09 MiB |
| 同图，Zoo ONNX，2 个推理线程，预热 2 次、计时 10 次 | CPU | 599.26 ms | 1.63 FPS，单图循环 | CPU 200.0%，RSS 138.24 MiB |
| 两张不同纵横比的照片，ROS 限速 8 FPS，全程 73.53 s（含发现和断线） | 预编译 INT8 RKNN | 36.65 ms | 处理期间滚动 FPS 中位数 7.94 | CPU 中位数 84.45%，采样峰值 RSS 214.01 MiB |

73.53 秒的回环中原始发布端发送 1,330 帧，板端写入 482 个检测帧，预览订阅端收到 480 张 JPEG。两段之间关闭并重启转发进程。板端接收到检测结果就绪的本地耗时 P95 为 108.57 ms。另一轮显式 CPU 调试处理 43 帧，滚动 FPS 中位数 1.64，末帧累计丢弃了 153 个被更新或过期的本地输入。单槽缓冲按设计丢弃积压图像。整条回环的两侧共享这块板的 CPU、内存和网络栈，原机器人跨机带宽和控制延迟尚无实测值。[NPU 连续流](npu-stream/summary.json) · [实际探测图像](npu-stream/probe.json) · [CPU 连续流](cpu-loop/summary.json) · [图形窗口回环](gui-loop/summary.json)

最终版本增加了完整场景清单回传。第二轮测了 73.88 秒，落盘 482 帧，中位数 7.94 FPS。显示端在板端正常退出后保存的 JSON 与板端最终快照逐字段一致。运行中途启动的另一份 Tk 查看器也收到了清单和带框图像。[完整回传实测](pc-recording/summary.json) · [电脑端接收的场景 JSON](pc-recording/pc-scene.json) · [图形查看器接收的 JPEG](pc-recording/gui-preview.jpg)

默认 RGB 输入 640×640。板端报告原生 NHWC，调用时输入 RGB uint8，由模型内完成归一化，输出三个尺度的 DFL 和分类张量。用真实 meeting 照片测试得到椅子、瓶子、电脑等检测结果。文件输入没有相机采集时间，输出使用 null。模型文件、图片 SHA-256、每个框及实际输入输出形状可在报告中核对。[室内照片检测图](meeting_npu.jpg) · [含张量形状的结果](meeting_npu.json) · [NPU 单图](single_npu.json) · [CPU 单图](single_cpu.json)

系统 Runtime 2.1.0 与驱动 0.9.8 来自原镜像。Lite2 为项目内的 2.3.2。默认权重来自固定版本的 RK3576 YOLOv8n W8A8 发布包，板端打印编译器为 2.4.2。自转换模型由 Toolkit2 2.5.0 构建。当前 Runtime 会打印版本差异和静态形状查询警告；上表各次均取得实际输出并执行了后处理。开发期间没有刷写驱动或替换系统 Runtime。[RK3576 权重发布方](https://huggingface.co/RKNNAI/RK3576-CNN-yolov8n/tree/5062767692fac53f9d69125abf8edf9d891bff4e) · [瑞芯微 Toolkit2](https://github.com/airockchip/rknn-toolkit2)

## 导出、训练和精度报告

先以官方 YOLOv8n PT 权重导出固定尺寸 ONNX，九个张量与 PyTorch 在真实输入上的最大绝对误差为 0.00004578。用 Rockchip 公布的 20 张 COCO 照片校准 INT8，生成的 RKNN 在板上检出一辆公交车和三名行人。校准图片的 SHA-256 随结果保存。[导出对照](exported/export_check.json) · [校准记录](converted/conversion.json) · [自转换模型 NPU 实测](converted_npu.json) · [公开模型及参考实现](https://github.com/airockchip/rknn_model_zoo/tree/main/examples/yolov8)

另以 COCO128 中确有标注的 bottle、chair、dining table 测试自定义类别完整流程。按原始独立照片分组，训练 7 张、验证 4 张、测试 4 张，边长 192，CPU 训练 1 个 epoch。使用训练图片完成量化。该实验目的为验证三类检测头、标签顺序、训练入口和端侧评估。在保留的 4 张公开测试图上，INT8 的 mAP50 为 0.00133，mAP50–95 为 0.00080，置信阈值 0.30 时各类召回均为 0。这个实验模型保存在 validation，部署默认仍使用 COCO 基线。项目仿真场景的 precision、recall、mAP 和六类权重待采集训练后生成。[原始训练评估](public-train/train/test_metrics.json) · [实际板端逐类指标](public_npu_metrics.json) · [标注数据发布包](https://github.com/ultralytics/assets/releases/download/v0.0.0/coco128.zip)

## 复现命令

在板上或支持 Toolkit2 的电脑执行导出、量化。使用新的输出路径，已保存的验证数据保留供对照。

```bash
cd ~/robot_vision
scripts/fetch-models --weights
scripts/install train
.venv/bin/python -m tests.public_data calibration datasets/reproduce-coco20
.trainenv/bin/python -m training.model export models/yolov8n.pt --out runs/reproduce-onnx
.trainenv/bin/python -m training.model convert runs/reproduce-onnx/model.json \
  --calibration datasets/reproduce-coco20/images.txt --out runs/reproduce-int8
scripts/run one assets/bus.jpg --manifest runs/reproduce-int8/model.json --backend npu
```

复现公开三类训练。实际生产数据的采集、标注和参数选择见教程。[训练与部署教程](../docs/training.md)

```bash
.venv/bin/python -m tests.public_data dataset datasets/reproduce-public
.trainenv/bin/python -m training.model train --data datasets/reproduce-public/dataset/data.yaml \
  --weights models/yolov8n.pt --out runs/reproduce-train --device cpu --workers 0 --epochs 1 --size 192 --batch 2
.trainenv/bin/python -m training.model export runs/reproduce-train/train/weights/best.pt \
  --size 192 --out runs/reproduce-three-onnx
.trainenv/bin/python -m training.model convert runs/reproduce-three-onnx/model.json \
  --calibration datasets/reproduce-public/dataset/calibration_train.txt --out runs/reproduce-three-int8
.venv/bin/python -m training.evaluate datasets/reproduce-public/dataset \
  --manifest runs/reproduce-three-int8/model.json --backend npu --out runs/reproduce-three-metrics.json
```

复现带断流的连续检测和单元测试。测试用的 DDS 域、话题和样本不会写入生产配置。下列两条命令需先加载 Humble 环境。

```bash
source /opt/ros/humble/setup.bash
.venv/bin/python -m tests.ros_loop --backend npu --frames-per-phase 240 --out runs/loop-retest
.venv/bin/python -m unittest discover -v -s tests
```

已执行 20 项自动化单元测试，包括颜色通道、行填充、大小端、16 位 PNG、非方形缩放、DFL/NMS、自动选源、单槽覆盖、原生仿真相机发布适配器、跟踪、持久化、空间门控、覆盖图、实例标签、数据分组与 AP 计算。Tk 手工标注器也在虚拟显示器上按一条公开真值框坐标完成拖框、保存和读回。真实仿真验收时，请使用机器人相机重新采样，保留同一物体离开再出现、相邻同类物体和跨房间重访的记录。[单元测试输出](unit-tests.txt) · [一次巡检格式的样本](npu-stream/sessions/20261203T042556Z-bd04562e/scene.json)
