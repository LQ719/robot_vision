# 仿真实测核验

12 月 3 日三段正式自动巡检通过域 20 的 /sim_bridge 获取机器人原始图像。鲁班猫 3 使用 RK3576 推理，通过原 /control_guard 驱动虚拟机器人。训练类别索引依次为 table、chair、cardboard_box、cabinet、bottle。置信阈值为 0.25，逐类 NMS IoU 为 0.45。

## 现场图像

![四组实际巡检图像](live-examples.jpg)

| 现象 | 原始证据 |
|---|---|
| 同帧检出四类，箱顶小瓶约 12 像素宽 | [无损原图](../../../runs/patrol/20261203T220946+0800-7cfc66f8/snapshots/001513-1343802040000-raw.png) · [带框图](../../../runs/patrol/20261203T220946+0800-7cfc66f8/snapshots/001513-1343802040000-annotated.jpg) · [逐框 JSON](../../../runs/patrol/20261203T220946+0800-7cfc66f8/snapshots/001513-1343802040000.json) |
| 墙地交界误报 chair | [帧 279 及原图](../../../runs/patrol/20261203T215425+0800-450ce839/field-review.md) |
| 桌腿误报 cabinet，桌体漏检 | [帧 1531 及相邻视角](../../../runs/patrol/20261203T215901+0800-c54ed813/field-review.md) |
| 灰色竖边被报为 cabinet，置信度 0.93203，画面不足以确认独立柜体 | [原图](../../../runs/patrol/20261203T215901+0800-c54ed813/field-review/matched-cabinet-raw.png) · [板端 ROS JPEG](../../../runs/patrol/20261203T215901+0800-c54ed813/field-review/matched-cabinet-annotated.jpg) |

独立 ROS 接收器按同一相机时间戳配对了 534 组原图、标注 JPEG 和检测 JSON。另按每两秒一张的上限采集了 48 张待标注图。10 张目视标注选样涵盖代表性成功和失败情况，未经第二人独立复核。[ROS 配对记录](../../../runs/patrol/20261203T215901+0800-c54ed813/field-review/matched-reception.json) · [采集清单](../../../datasets/patrol_review/collection.json) · [目视标注来源](../../../datasets/patrol_review/visually_checked/provenance.json)

## 相机、板卡与跟踪

启动探测收到 41 帧，图像为 640×480、rgb8、camera_optical_frame，板端到达频率 8.49 Hz。发布 QoS 为 Best Effort、Volatile，归档的桥配置 publisher_queue 为 2。独立采样中，激光为 360 束，按源时间戳为 10 Hz，里程计约为 30 Hz。现场未发现 Nav2 动作或深度图。[相机实测](../live-sources.json) · [激光、里程计与 TF](../live-navigation-sensors.json) · [活动节点和话题](../active-graph.json)

板端环境为 Ubuntu 22.04.5、Linux 6.1.99-rk3576、Python 3.10.12、RKNN Lite2 2.3.2、Runtime 2.1.0，NPU 驱动为 0.9.8。板端模型摘要与电脑原发布清单一致。原发布版 predict.py 和巡检解码器对相同 8 张 PNG 各自运行板端 NPU，14 个框的数量和类别逐一相符，最大坐标差 0.005 像素。[发布摘要](../release-checksums.txt) · [解码对照](../release-decoder-parity.json)

对相同的 933 帧已存 NPU 结果比较两种跟踪方法。65 对相邻帧中都只检出一只瓶子，原 IoU 跟踪保持相同 ID 的有 14 对，加入旋转补偿后为 57 对。这个指标度量 ID 连续性，现场缺少逐实例身份真值。[跟踪对照](../tracking-replay.json)

## 停车与覆盖

前两段停车后均收到保护零速度和新鲜的零速里程计。12 月 3 日 22:21，第三段相机、时钟、激光和里程计同时中断，节点发零速度并退出，当时未收到停车回执。[第三段的结束事件](../../../runs/patrol/20261203T220946+0800-7cfc66f8/mission.json)

12 月 4 日的静止复测处理 212 帧、8.421 FPS，该视角检出 0 框。独立的 4 秒采样中，79 条保护输出和 122 条里程计反馈均为零速度，/cmd_vel 没有发布者。仿真器当时的位姿与当天原自主探索程序保存的故障现场一致，复测只订阅数据。[复测报告](../../../runs/patrol/20261204T164555+0800-11d49f98/report.md) · [停车读数](../parked-20261204.json) · [查看器收到的画面](../recheck-20261204-annotated.jpg)

覆盖面积以轮式 odom 栅格计。278.144 m² 已观察自由地面投影及 57.114 m² 已知自由未观察投影均受漂移影响。已关联的 15 组纸箱激光表面也可能含重复观测。全房覆盖比例、房间物体唯一总数及全局地图坐标保留为 null。

巡检结束后另行清点了 12 月 4 日 Fortress 世界归档。该版本配置了 2 张桌、2 把椅、3 个纸箱、1 个柜和 2 个瓶。12 月 3 日的在线记录缺少可比对的 world 文件哈希，两天的数据未按实例配对。归档只用于此次离线场景核查。[场景文件和摘要](../offline-scene-audit.json)

三段共保存 130 组巡检截图。各段目录有逐帧 JSONL、CSV、日志、独立报告和性能图。运行中未开启连续录像。正式独立 test 集的图像与标签尚未在板端找到；本次目视复核的逐类指标列在汇总报告中。[中文部署与启动](../../../docs/patrol.md) · [31 项测试](../unit-tests.txt) · [ROS 接口测试](../interfaces.json)
