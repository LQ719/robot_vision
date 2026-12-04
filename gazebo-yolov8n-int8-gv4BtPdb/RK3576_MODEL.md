# Gazebo YOLOv8n 的 RK3576 板端配置

此目录配套已上传的 `best.rknn`。板端入口 `board_live.py` 从脚本所在目录读取 `model.json` 和模型文件，并检查 RKNN SHA256。推理使用 `/camera/image_raw` 的 rgb8 像素。

## 模型、训练数据和原始发布清单

|项目|电脑端原始路径|SHA256|
|---|---|---|
|训练记录|`/home/lzl1/rk3576_robot/.work/vision/training/fit/args.yaml`|`4730af79fb0b0e749dc972f0cbe2dd0288ba42290d2ea6229778edc01e716452`|
|训练数据定义|`/home/lzl1/rk3576_robot/.work/vision/indoor/dataset/data.yaml`|`9055a6500d9610cb36862ccce3d6f8667e893cb1dc460c1b161fd6eee4ad01ca`|
|RKNN|`/home/lzl1/rk3576_robot/.work/vision/model/best.rknn`|`52eb55bf79371f390b352bf893d9000e8f3cad85f9f0edbc6c04fb948cf94821`|
|完整发布包|`/home/lzl1/rk3576_robot/.work/vision/releases/gazebo-yolov8n-243d2d313d94b082.tar.gz`|`a7b3408ea2fd7682257d3b3bd4ec9ba7582202f91a72786ec2d6f4f0cdf8d276`|
|原始发布清单|`/home/lzl1/rk3576_robot/.work/vision/releases/gazebo-yolov8n-243d2d313d94b082/SHA256SUMS`|`243d2d313d94b0823699a9b347a91c74368961d396c35b479ea37576d03fc63a`|

`data.yaml` 按训练实参的 data 路径逐字节复制，保留电脑端数据目录。原始 `names` 是 YAML 列表，类别索引从 0 起。与发布包的 `classes.txt`、`model.json` 逐项相同。

|类别索引|训练名称|
|---:|---|
|0|table|
|1|chair|
|2|cardboard_box|
|3|cabinet|
|4|bottle|

## 输入与阈值

- 单图输入为 RGB uint8 NHWC，形状 `[1, 640, 640, 3]`。ROS rgb8 可直接使用。OpenCV 读取的 BGR 彩色图先用 `COLOR_BGR2RGB` 转换。
- `detector.letterbox` 等比缩放，OpenCV 双线性插值，按原图宽高比居中填充 RGB `(114, 114, 114)`。640×480 相机画面尺寸不变，上下各补 80 像素。返回的偏移与缩放用于恢复原图坐标。
- 已归档的 `predict.py` 构建代码指定 `mean_values=[[0,0,0]]`、`std_values=[[255,255,255]]`。归一化为逐通道 `(x-0)/255`，由 RKNN 处理。RKNNLite 直接传入 0–255 的 `uint8`，形如 `engine.inference(inputs=[square[None]], data_format=["nhwc"])`。PT/ONNX 对照在电脑端转为 `[1,3,640,640]` float32 并除以 255。
- 实时阈值取自 `model.json` 的 `conf=0.25` 和 `nms_iou=0.45`。置信度取五类最大 sigmoid 概率，按类做 NMS。保留最多 300 个框，裁回原图后保留最短边至少 3 像素的框。批量预测脚本默认保留 0.01 以上分数用于 AP 对照，复现实时阈值可传 `--conf 0.25 --iou 0.45`。

## 输出与配套程序

三组输出对应步长 8、16、32，表中为配套 Python 解码器读取的 NCHW 形状。输出顺序按发布版 `model.json`，已对照原 ONNX 图。转换日志记录输入和九个输出的原生量化类型为 INT8。Python 解码器读取 Runtime 反量化后的浮点 DFL 和分类输出。若使用原生 C 接口取原始量化输出，需要用各张量实际属性的 scale、zero point 反量化。

|顺序|名称|形状|
|---:|---|---|
|0|dfl_s8|1 × 64 × 80 × 80|
|1|scores_s8|1 × 5 × 80 × 80|
|2|sum_s8|1 × 1 × 80 × 80|
|3|dfl_s16|1 × 64 × 40 × 40|
|4|scores_s16|1 × 5 × 40 × 40|
|5|sum_s16|1 × 1 × 40 × 40|
|6|dfl_s32|1 × 64 × 20 × 20|
|7|scores_s32|1 × 5 × 20 × 20|
|8|sum_s32|1 × 1 × 20 × 20|

`detector.py` 的 `decode_heads` 将 64 路回归分为四边、每边 16 个 bin，对每边做 softmax 和期望，再结合网格中心和步长解码。五路 `scores` 已做 sigmoid。`sum` 是五类概率之和截断到 [0,1] 的辅助输出，配套解码使用各类概率。`postprocess` 完成逐类 NMS、反填充、裁框和小框过滤。原包中的 `board_live.py` 用于 ROS 2 实时识别，`predict.py` 的 `board` 后端用于在 RK3576 上对图片批量推理。

## 同目录补传与验证

在电脑的 Windows PowerShell 中执行下列命令。脚本调用 Windows OpenSSH 的 scp.exe。终端如提示认证，直接在本机终端完成。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File '\\wsl.localhost\Ubuntu-22.04\home\lzl1\rk3576_robot\.work\vision\rk3576-companion-243d2d313d94b082\upload_companion.ps1' -Board cat@192.168.137.229
```

程序在 `/home/cat/robot_vision` 下按文件名与完整 SHA256 匹配模型。若有多份相同模型，优先选择唯一符合前次上传命令命名的独立目录。仍有多个候选时会列出路径，可在上述命令后加 `-ModelDir '/home/cat/robot_vision/实际目录'` 精确选择。找到后先 SCP 到专用临时目录，再核对全部文件。相同内容复用，已有同名且内容不同的文件会使安装在写入前停止。上传完成会打印实际目录。

在板端切换到打印出的模型目录后可运行以下命令。`SHA256SUMS` 是原始发布清单，包含模型以及五个配套文件。`COMPANION.sha256` 另覆盖本次补充的训练数据定义和说明。

```bash
sha256sum -c SHA256SUMS
sha256sum -c COMPANION.sha256
```
