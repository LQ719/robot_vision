# 自定义场景采集、训练和 RK3576 部署

## 确认类别并采集

在仿真电脑打开实际场景模型清单，逐项核对模型名称、可见外观和机器人视角。复制 config/candidate_classes.json 到工作数据目录，保留实际存在的类别，按需要增加其它物品，固定类别顺序。候选清单含 table、chair、cardboard_box、cabinet、bottle、door。请记录门扇与门洞、柜子与纸箱、一般桌子与餐桌的标注边界。墙和地面可留给分割模型。

```bash
cd ~/robot_vision
mkdir -p datasets/site
cp -n config/candidate_classes.json datasets/site/classes.json
# 核对并编辑 datasets/site/classes.json 后开始采集
scripts/run capture --camera "$CAMERA_TOPIC" --out datasets/site/raw --group roomA_layout1 --hz 1
```

从仿真机器人的相机采集，每张图都带有同名可追溯标识，组内 frames.jsonl 保存源时间、坐标系、分辨率和话题。用现有控制走完一圈，在远、中、近距离、转弯和斜视条件下观察。改变仿真器已有的灯光、遮挡布局和背景。包括开关门、部分出框、易混物体以及确实没有目标的画面。仿真平台启动和场景随机化接口需要从实际源码确认。

同一连续轨迹、同一布局的往返、同一实例的相邻视角放入同一组。多次采集时可复用同一组名。以独立的房间布局、巡检路线或仿真会话建立至少三组，用以分别构建三个数据集合。相机采集可在电脑本地运行，也可在板端运行。

## 生成 YOLO 标签

**人工标注。** 在有桌面的电脑上为一组图片打开编辑器。选择类别后拖动鼠标画框。可以撤销末框、跳过待核实的图片或保存并前进。保存无框图片时会要求确认负样本。再次打开会定位到首张未标注图片。Pillow/Tk 随 scripts/install pc 安装。

```bash
.venv/bin/python -m training.annotate datasets/site/raw/roomA_layout1 --classes datasets/site/classes.json
```

**离线实例掩膜。** 若仿真器支持实例分割，从同一次传感器渲染导出相同时间、光学视角、分辨率的 RGB 和可见实例 ID 图。将 RGB 放到组内 images，将配对图放到 masks，用相同文件主名。掩膜为无损整数单通道 PNG，16 位 ID 受支持。实例会随场景变化时，给每帧配同名 JSON，键为仿真器实际整数 ID 的字符串，值为已核实的类别名。背景和有意忽略的实例显式写为 null。固定 ID 映射也可通过 --mapping 传入。映射文件由场景导出器提供，不预置任何实例编号。

```bash
.venv/bin/python -m training.dataset masks datasets/site/raw/roomA_layout1 \
  --classes datasets/site/classes.json
```

掩膜程序取每个可见实例的最小外接框。遮挡后的可见区域决定边界，每个实例独立生成一行。生成的 labels/文件名.txt 采用从零编号的 class_id 和归一化 center_x center_y width height。已有人工标注存在差异时会报告对应文件。也可直接导入外部工具导出的相同格式。正式检测服务的输入只有相机像素和模型权重，地面真值文件只由离线标注及评估程序使用。

## 建立三个独立集合

```bash
.venv/bin/python -m training.dataset prepare datasets/site/raw datasets/site/yolo \
  --classes datasets/site/classes.json --seed 3576
```

程序按整组分配，默认各留约 15% 的组作验证和测试，至少各一组。若物理布局或轨迹间有相关性，请使用 --assignment 指定 JSON，顶层 train、val、test 三个数组分别列出实际组名。所有组必须在文件中恰好出现一次。工具会拒绝缺失标签、越界框、坏图片及跨集合的相同解码图像。复核 splits.json 的各集合类别实例数，尤其是稀有类别。相近但非完全相同的画面依靠采集分组隔离。

输出有 images/{train,val,test}、labels/{train,val,test}、data.yaml、splits.json 和 calibration_train.txt。校准列表只引用训练图片。data.yaml 的 path 指向生成时的根目录；若把数据复制到另一台电脑，请同步调整该字段。

## 训练、导出和转换

建议在电脑运行训练与转换。CPU 可运行全部步骤，GPU 训练可用与电脑驱动匹配的 PyTorch wheel 源，通过 TORCH_INDEX_URL 传给安装脚本，并在训练时指定 --device 0。默认训练环境与板端 .venv 独立。示例运行名由 Ultralytics 管理，重复训练时用当次输出的 best.pt。

```bash
scripts/install train
scripts/fetch-models --weights
.trainenv/bin/python -m training.model train --data datasets/site/yolo/data.yaml \
  --weights models/yolov8n.pt --epochs 80 --batch 8 --device cpu --out runs/site-training
.trainenv/bin/python -m training.model export runs/site-training/train/weights/best.pt \
  --size 640 --out runs/site-onnx
.trainenv/bin/python -m training.model convert runs/site-onnx/model.json \
  --precision int8 --calibration datasets/site/yolo/calibration_train.txt --out runs/site-rk3576
```

训练输出权重、学习曲线和 train/test_metrics.json，含保留测试集的逐类 precision、recall、AP50、AP50–95 与平均值。测试集用于最终报告，阈值调整、样本补采及模型选择使用训练和验证集。未出现真值的类别保留 null。定位门框、部分遮挡柜体等误差要回查原图与标签。

导出器从经过训练的 YOLOv8 Detect 头读取真实类别顺序。每个尺度导出 DFL、sigmoid 类别概率和概率汇总，共九个静态 NCHW 张量。程序检查 ONNX 图，并在真实图像上对照每个 PyTorch 和 ONNX 输出。RKNN 转换固定 target_platform 为 rk3576，将 /255 归一化编入模型。校准图使用与部署相同的等比缩放、填充色和 RGB 顺序。默认从列表中确定性选取最多 128 张，可通过 --count 调整。--precision fp16 可作为量化误差对照，不需要校准列表。每次导出使用新目录，完整模型和配置一起发布。[瑞芯微模型输出约定](https://github.com/airockchip/rknn_model_zoo/tree/main/examples/yolov8) · [RKNN-Toolkit2](https://github.com/airockchip/rknn-toolkit2)

## 板端实测与精度比较

将 runs/site-rk3576 整个目录复制到鲁班猫。若要做板端测试集评估，也复制数据集目录。板端从清单中同时读取模型布局、真实类别顺序和 SHA-256。下面的命令假定复制后仍使用这些项目相对路径。

```bash
scripts/run one runs/first-camera.jpg --manifest runs/site-rk3576/model.json \
  --backend npu --warmup 3 --repeat 30 --annotated runs/site-preview.jpg --json runs/site-bench.json
scripts/start-board --manifest runs/site-rk3576/model.json --camera "$CAMERA_TOPIC"
# 单独运行测试集评估时先结束实时服务，以免相互竞争算力
.venv/bin/python -m training.evaluate datasets/site/yolo --manifest runs/site-rk3576/model.json \
  --backend npu --split test --out runs/site-rk3576-test.json
.venv/bin/python -m training.evaluate datasets/site/yolo --manifest runs/site-rk3576/model.json \
  --backend cpu --split test --out runs/site-onnx-test.json
```

板端评估按类别和置信度排序，在每张图内一对一匹配真值，输出测试图数、真值数、TP、FP、FN、precision、recall、AP50 和 AP50–95。P/R 采用配置的运行阈值和 IoU 0.5。AP 从置信度 0.001 起计算，在 IoU 0.50 至 0.95 的十个阈值上作 101 点插值。它面向本项目的 YOLO 框数据。比较 ONNX 和 INT8 时使用相同的测试集、阈值与 NMS 设置。

公开照片的三类训练与板端评估已跑通；实际场景的六类权重和指标取决于本场景数据。公开测试的输入、运行条件和结果见实测记录。[公开数据回归记录](../validation/README.md)
