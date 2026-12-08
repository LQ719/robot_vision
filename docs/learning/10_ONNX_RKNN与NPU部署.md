# 10　ONNX_RKNN与NPU部署

[手册目录](README.md)

## 学习目标

从权重、计算图、量化模型到 RK3576 运行时建立可审计契约。

## 前置知识

第 09 章，张量形状、布局、统计分位。

## 基础概念

权重只是参数。计算图包含算子、连接、输入输出顺序与形状。

## 数学原理

仿射量化 $\hat x=s(q-z)$。同一整数在不同张量上可能代表不同实数。

## 项目实际源码分析

### 先分清两条模型谱系

| 谱系 | 可追到的事实 | 可重复的验证 |
|---|---|---|
| 仓内通用训练/转换 | 分组数据 → `YOLO.train` → 最佳 PT → 三尺度九输出 ONNX → Toolkit2 → 模型清单与 SHA → ONNX Runtime 或 RKNNLite。转换阶段拒绝覆盖已有输出。[train · model.py L178](../../training/model.py#L178)、[export · model.py L22](../../training/model.py#L22)、[convert · model.py L99](../../training/model.py#L99)、[main · model.py L229](../../training/model.py#L229) | 从公开样例重跑，比较 PT/ORT 的每个输出，并在板卡对同一 PNG 做框配对。[export_check.json L1](../../validation/exported/export_check.json#L1)、[README.md L1](../../validation/README.md#L1) |
| 当前默认五类 indoor | 原始训练和发布路径/摘要在配套说明，本机仓提供 RKNN、标签、发布解码器及校验。清单没有五类 ONNX 项。默认 NPU 分支加载那份 RKNN。[RK3576_MODEL.md L5](../../gazebo-yolov8n-int8-gv4BtPdb/RK3576_MODEL.md#L5)、[model.json L1](../../models/indoor-rk3576/model.json#L1)、[install · patrol_model.py L33](../../vision/patrol_model.py#L33) | 比较同一发布包在板上的两套解码输出。8 帧 14 框类别与数目一致，最大坐标差约 0.005 px。这个试验验证解码兼容性，不能推作五类 PT、ONNX、INT8 三方等价。[release-decoder-parity.json L1](../../validation/patrol/release-decoder-parity.json#L1) |

### 训练到推理的接口契约

`export` 切到 CPU/float/eval，限制边长是 32 的倍数，替换 Detect 的 forward，只导出 DFL、分类概率、概率和。以 opset 12 导出、检查 ONNX 图，再对同一张图逐输出 `assert_allclose(rtol=.002, atol=.0004)`。固定形状提高转换可预测性，不支持的动态维度、算子或输出重排都可破坏协议。模型权重编码参数。ONNX 编码算子、图连接和张量，RKNN 是目标芯片编译后的产物。[export · model.py L22](../../training/model.py#L22)。

`convert` 验证输入摘要。INT8 必须提供校准列表，去重排序后按 3576 固定种子取样，用部署同款 letterbox 生成临时图片、记录每个源图 SHA。配置目标 rk3576 和内嵌输入归一化，再依次 load_onnx、build、export_rknn，finally 释放工具。`precision=fp16` 分支关闭显式整数校准。具体算子精度须核查编译器产物。选择训练集的代表性明暗、尺度、空帧和物类，保持 test 封存。[convert · model.py L99](../../training/model.py#L99)。

FP32、FP16 和 INT8 每标量占 4、2、1 B，实际模型大小还受算子及对齐影响。仿射量化 $q=\mathrm{clip}(\mathrm{round}(x/s)+z,q_{\min},q_{\max})$，反量化 $\hat x=s(q-z)$。例 $s=.02,z=-3,x=.115$，得到 $q=3,\hat x=.12$。截断外的误差可远大于半个量化步长。离群校准值会扩大尺度、粗化常见小值，窄范围会让高值饱和。应对每个输出量纲比较误差。零点和 scale 要使用运行时张量属性，不能默认所有张量共有同一组。[反量化 · RK3576_MODEL.md L34](../../gazebo-yolov8n-int8-gv4BtPdb/RK3576_MODEL.md#L34)、[Rockchip RKNN Toolkit2](https://github.com/airockchip/rknn-toolkit2)。

ONNX 路径喂 `[1,3,640,640] float32 RGB /255`，RKNNLite 外部喂 `[1,640,640,3] uint8 NHWC`，归一化嵌入 RKNN。`Detector` 用模型输入属性、标签、可选哈希及发布解码器哈希交叉检查。RKNN 初始化失败释放资源并抛错。Python 分支在 CPU 上做图像处理、框解码及 NMS。C/C++ Runtime API 是补充迁移路径，典型顺序 `rknn_init → rknn_query → rknn_inputs_set → rknn_run → rknn_outputs_get → rknn_outputs_release → rknn_destroy`，要明确 want_float、布局、stride 和缓冲生命周期。仓内默认导航是 C++，YOLO 使用 Python RKNNLite。[Detector.__init__ · detector.py L89](../../vision/detector.py#L89)、[Detector.detect · detector.py L164](../../vision/detector.py#L164)、[Rockchip Runtime 与头文件](https://github.com/airockchip/rknn-toolkit2/tree/master/rknpu2)。

### 一致性与性能实验

| 层级 | 同一输入下记录 | 失败时先查 |
|---|---|---|
| 输入 | 原图 SHA、RGB 顺序、填充边、布局、dtype、归一化 | 小图红/蓝色块、非方形输入、非连续数组。[letterbox · detector.py L12](../../vision/detector.py#L12) |
| 图输出 | 三尺度 × 三张量的名称、形状、量纲、最大绝对误差和相对误差 | 相同列代表同一算子、分类是否已 sigmoid、量化张量是否已反量化。[export · model.py L22](../../training/model.py#L22) |
| 框 | 同一类按 IoU 配对，报告漏/多、像素差、分数差，分开记录 NMS 前后 | 阈值附近小扰动会改变最终框数，不可只看平均绝对误差。[postprocess · release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py L72](../../models/indoor-rk3576/release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py#L72)、[release-decoder-parity.json L1](../../validation/patrol/release-decoder-parity.json#L1) |
| 任务 | 留出不同场景，复核 AP、对象数与位置误差。记录部署哈希及采样窗口 | 区分识别、定位、跟踪和导航失败。[evaluate · evaluate.py L61](../../training/evaluate.py#L61)、[evaluate · evaluate_semantics.py L94](../../ros2_ws/src/autonomous_exploration/test/evaluate_semantics.py#L94) |

实做一次图输出核对。用通用 COCO 模型和同一张公交图，归档有九个输出。第一个张量为 `dfl_s8`，形状 `[1,64,80,80]`，PT 与 ONNX 的最大绝对误差为 $4.58\times10^{-5}$。第二个 `cls_s8` 是 `[1,80,80,80]`，最大绝对误差约 $3.95\times10^{-7}$。第二维 80 对应 COCO 类数，不能直接用于五类室内头。公开三类小模型的测试集只有四张图，其中瓶子真值 1 个、椅子 6 个、餐桌 5 个。阈值 .30 时三类 TP 都为零，降到 .001 才构造 AP 曲线。这同时解释了固定阈值没有真阳性和很小的非零 mAP 为什么能出现在同一份报告里。[max_abs_error · export_check.json L70](../../validation/exported/export_check.json#L70)、[output_shapes · export_check.json L14](../../validation/exported/export_check.json#L14)、[ap_conf_floor · public_npu_metrics.json L8](../../validation/public_npu_metrics.json#L8)、[class_metrics · evaluate.py L15](../../training/evaluate.py#L15)。

NPU 调用时间不含等下一帧、DDS、解码、缩放、NMS、关联、写盘、展示。双次推理亦会消耗两个调用窗口。串行单工近似 $T_f=T_{\rm prep}+\sum T_{\rm infer}+T_{\rm post}+T_{\rm wait}$。流水线稳态吞吐受最慢阶段与供帧上限共同限制。$FPS=N/(t_{\rm last}-t_{\rm first})$ 须注明首末计数口径。P50/P95/P99 是按同一阶段样本排序的分位数，例如按 nearest-rank 取 $\lceil pN\rceil$。项目具体报表依 NumPy 分位实现。最终房间任务报告 7,618 帧、墙钟 4.66 FPS、两次调用合计中位 69.22 ms、P95 114.88 ms。$1/.06922$ 不能代表整趟帧率，配置还把处理频率限制到 5 Hz。优化时分别测不编码 JPEG、有/无裁剪、不同限速，用同批原图核对漏检。[detect_room · semantic_camera.py L69](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L69)、[SemanticCamera.run · semantic_camera.py L370](../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L370)、[max_fps · semantics.yaml L5](../../ros2_ws/src/autonomous_exploration/config/semantics.yaml#L5)、[69.22 ms · room-semantics.md L151](../../ros2_ws/src/autonomous_exploration/docs/room-semantics.md#L151)。

## 设计原因

先对齐浮点张量，再拆分量化精度损失与几何后处理误差。

## 算法优缺点

板端可加速受支持的算子。拷贝、CPU 预处理、帧限速仍计入总耗时。

## 常见故障

重复除 255、套错类别表、只比较最后的框。

## 调试与验证方法

并排记录模型哈希、九个输出、框配对、掉帧与时延分布。

## 独立实践任务

按 E13、E14 验证同一静态图片。

## 知识掌握检查清单

- [ ] 能解释输入布局的两种形式
- [ ] 能说明 8 帧解码器对照证明的范围

## 推荐参考资料

[convert · model.py L99](../../training/model.py#L99)、[Rockchip RKNN 工具链](https://github.com/airockchip/rknn-toolkit2)、[ONNX 图与张量的 Python 接口](https://onnx.ai/onnx/intro/python.html)。
