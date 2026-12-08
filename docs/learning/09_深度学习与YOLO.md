# 09　深度学习与YOLO

[手册目录](README.md)

## 学习目标

从像素解释检测框、轨迹及地图实例的差别和训练误差来源。

## 前置知识

矩阵乘法、导数、图像坐标。

## 基础概念

标签监督单帧像素框，跨帧身份和三维估计需要额外观测。

## 数学原理

二分类交叉熵 $L=-[y\log p+(1-y)\log(1-p)]$，对 logit 的梯度为 $p-y$。

## 项目实际源码分析

### 从一个神经元推到三尺度特征

神经元 $z=w^\top x+b,\ a=\phi(z)$。MLP 堆叠线性层和非线性激活，否则多层仍等价一次线性映射。sigmoid 把 logit 映到 $(0,1)$，ReLU 取 $\max(0,z)$，SiLU 为 $z\sigma(z)$。反向传播用链式法则把损失对输出的梯度乘局部导数，梯度下降 $w\leftarrow w-\eta\nabla_w L$。以标量 $x=2,y=1,w=b=0$、sigmoid+BCE 为例，$p=.5,\partial L/\partial w=(p-y)x=-1$，一步 $\eta=.1$ 后 $w=.1,b=.05$。带动量的 SGD 平滑梯度，Adam 类优化器估计梯度一、二阶矩。项目训练函数委托 Ultralytics 管学习率、反传、优化器及增强，调用点只显式传一部分参数，不应由此断定所有训练轮次用了某一优化器。[train · model.py L178](../../training/model.py#L178)、[训练记录 · RK3576_MODEL.md L9](../../gazebo-yolov8n-int8-gv4BtPdb/RK3576_MODEL.md#L9)。

卷积核跨空间位置共享。令输入宽 $W$、padding 为 $p$、步长 $s$、核宽 $k$、膨胀率为 1，输出宽 $\lfloor(W+2p-k)/s\rfloor+1$。连续层的采样间距 $j_l=s_lj_{l-1}$，感受野 $r_l=r_{l-1}+(k_l-1)j_{l-1}$。例如两个 3×3、步长 2 的卷积使一个输出依赖 7×7 原图邻域。BatchNorm 在训练时按批均值方差归一，推理时使用已学习的运行统计，导出前 `eval()` 很重要。输入归一化与 BatchNorm 作用在不同阶段。[export · model.py L22](../../training/model.py#L22)。

本地训练环境 Ultralytics 8.3.168 中，v8 的 n 尺度配置为深度/宽度 0.33/0.25。Backbone 用步进卷积、C2f、末端 SPPF 提取不同尺度纹理和形状。Neck 上采样并拼接浅层细节，再下采样拼接深层信息。Detect 在 P3、P4、P5 产生分类和回归两路。仓库代码在导出时核对三尺度、16 个回归 bin，并把头改为可部署的分支输出。本地 class_order 和摘要约束室内五类的顺序。[export · model.py L22](../../training/model.py#L22)、[expected_outputs · model.json L34](../../models/indoor-rk3576/model.json#L34)、[Ultralytics 模型结构文件](https://github.com/ultralytics/ultralytics/blob/v8.3.168/ultralytics/cfg/models/v8/yolov8.yaml)。

### 手算一次检测

1. Letterbox 等比缩放 $s=\min(W_t/W,H_t/H)$，居中填充 114，按实现返回的偏移反算 $u=(u'-p_x)/s,\ v=(v'-p_y)/s$。640×480 → 640×640 时上下各补 80 像素，网络框 `(100,100,200,220)` 还原为 `(100,20,200,140)`。原图外裁剪，小框可被过滤。[letterbox · detector.py L12](../../vision/detector.py#L12)、[postprocess · release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py L72](../../models/indoor-rk3576/release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py#L72)。
2. 室内模型对每个 $H_i\times W_i\in\{80^2,40^2,20^2\}$ 输出 64 个边距 logit、5 个已 sigmoid 的类分数、1 个截断和辅助通道。共有 8,400 个网格位置。DFL 对每条边做 $p_k=\exp(z_k)/\sum_j\exp(z_j)$，得 $d=\sum_{k=0}^{15}kp_k$。若两个相邻 bin 2、3 的概率为 .25、.75，则期望 2.75。stride=8 对应 22 像素。以格中心 $(j+.5,i+.5)$ 减左/上、加右/下，再乘 stride。训练的 DFL 理解为将连续标签分到相邻两 bin 的加权交叉熵。[export.branches · model.py L37](../../training/model.py#L37)、[decode_heads · release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py L30](../../models/indoor-rk3576/release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py#L30)。
3. IoU $=|A\cap B|/(|A|+|B|-|A\cap B|)$。两个 4×4 同高框横移 1，交 12、并 20、IoU=.6。NMS 按分数从高到低取框，抑制同类重叠超过阈值的候选。相邻不同类别另算。阈值变小会合掉相邻同类。室内语义运行阈值为基础 .35、椅 .75、桌 .70、柜 .60，局部窗口优先瓶子。独立巡检的 .25 与这些数值属于不同入口。[postprocess · release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py L72](../../models/indoor-rk3576/release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py#L72)、[accepted_boxes · semantic_camera.py L128](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L128)、[min_confidence_by_class · semantics.yaml L17](../../ros2_ws/src/autonomous_exploration/config/semantics.yaml#L17)、[confidence · patrol.json L13](../../config/patrol.json#L13)。
4. 同一图像的整图、局部窗口先换回同一坐标再去重。连续帧由 `Scene.update` 按同类别、重叠和时间更新短期轨迹。默认语义统计随后通过多视角证据求独立实例。一个 ID 被遮挡切断可造成多个片段，两个并行物体则可能挤成一条，需检查同帧共现。[detect_room · semantic_camera.py L69](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L69)、[Scene.update · scene.py L41](../../vision/scene.py#L41)、[resolve_class · semantic_fusion.py L195](../../vision/semantic_fusion.py#L195)。

### 数据、训练、评价和能下的结论

`from_masks` 用实例标记生成可见范围框。编辑器用于人工修订。YOLO 标签为 `class cx cy w h`，后四项相对原图宽高归一化。按独立采集组/场景拆 train/val/test，`prepare` 检查跨 split 的图像摘要，防止完全重复。不同编码的相邻帧仍须靠分组避免泄漏。训练可在训练集做缩放、颜色变化、翻转等增强，框要同步变换，为真实相机设计的颜色扰动须用独立工况验证。增强类型和概率以该运行的训练 args 为准。[mask_labels · dataset.py L64](../../training/dataset.py#L64)、[Editor.save · annotate.py L113](../../training/annotate.py#L113)、[split_groups · dataset.py L112](../../training/dataset.py#L112)、[prepare · dataset.py L126](../../training/dataset.py#L126)、[train · model.py L178](../../training/model.py#L178)。

对每类把预测按分数排序，同帧同类与未使用的真值一对一匹配。$P=TP/(TP+FP),R=TP/(TP+FN),F_1=2PR/(P+R)$。AP 对分数扫描形成的 PR 曲线积分，项目用 101 个召回水平的插值精度。mAP50–95 对 IoU .50 至 .95 多档和有效类平均。无该类真值时 AP 无定义。一间房 10 件位置正确是对象级指标，不能替代测试集的逐图 mAP。[class_metrics · evaluate.py L15](../../training/evaluate.py#L15)、[evaluate · evaluate_semantics.py L94](../../ros2_ws/src/autonomous_exploration/test/evaluate_semantics.py#L94)、[tight_gate_20cm · room-accuracy.json L2234](../../ros2_ws/src/autonomous_exploration/docs/validation/room-accuracy.json#L2234)。

检查过拟合可以画分组训练/验证损失和召回随 epoch 的变化。训练差、验证也差应先查标签、优化和容量。公开三类小实验只取 7/4/4 张、训练 1 epoch，四张测试图的 INT8 mAP50 为 0.00133。独立巡检中的十张人工挑选困难样本未经第二人复标，不能推出整房分布的泛化精度。板端五类权重来自发布包，不能用通用三类训练记录代替其训练谱系。[0.00133 · README.md L37](../../validation/README.md#L37)、[未经第二人独立复核 · field-validation.md L16](../../validation/patrol/mission/field-validation.md#L16)、[RK3576_MODEL.md L5](../../gazebo-yolov8n-int8-gv4BtPdb/RK3576_MODEL.md#L5)。

## 设计原因

多尺度特征兼顾小瓶与柜体，场景内标签顺序须与模型保持一致。

## 算法优缺点

裁剪放大小目标，同时增加推理次数与截边误检的风险。

## 常见故障

误把概率再次 sigmoid，或者把同一视频的相邻帧分到训练和测试。

## 调试与验证方法

固定原始帧、检查张量、坐标复原、逐类一对一匹配，最后查跨帧关联。

## 独立实践任务

完成 E09–E12，用五类中的至少两类构造混淆和重复框。

## 知识掌握检查清单

- [ ] 能形容网络各层张量如何变化
- [ ] 能从一个假阳性追到样本和阈值

## 推荐参考资料

[train · model.py L178](../../training/model.py#L178)、[Ultralytics YOLOv8 结构](https://github.com/ultralytics/ultralytics/blob/main/ultralytics/cfg/models/v8/yolov8.yaml)。
