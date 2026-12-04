# 公开回归样本

| 本地文件 | 来源与用途 |
| --- | --- |
| bus.jpg | Rockchip YOLOv8 示例原图。用于 CPU/NPU 单图对照，大小 640×640。[上游图片](https://github.com/airockchip/rknn_model_zoo/blob/837db8e992815ff8647eadb709f07067f4bc3a71/examples/yolov8/model/bus.jpg) |
| meeting.jpg | COCO 图像 465822，500×375。用于横向画幅和连续观察。[上游文件](https://github.com/airockchip/rknn_model_zoo/blob/837db8e992815ff8647eadb709f07067f4bc3a71/datasets/COCO/subset/000000465822.jpg) · [COCO 图像记录](https://cocodataset.org/#explore?id=465822) |
| table.jpg | COCO 图像 419312，375×500。用于纵向画幅和重连后的真实模型检测。[上游文件](https://github.com/airockchip/rknn_model_zoo/blob/837db8e992815ff8647eadb709f07067f4bc3a71/datasets/COCO/subset/000000419312.jpg) · [COCO 图像记录](https://cocodataset.org/#explore?id=419312) |

三个原图的 SHA-256 写入 scripts/fetch-models，测试用照片及其数字变体存放在 assets 和 validation。新采集的机器人画面应使用独立的数据集目录。模型权重所附许可位于 models/LICENSE.yolov8。
