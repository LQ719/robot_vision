# V3 改造前审查

审查点 optimization / 432ddbf，2026-12-13。路径相对 robotscope，业务目录相对仓库根。板上 Ubuntu 22.04 aarch64，Linux 6.1.99-rk3576，8 核，ROS Humble、Python 3.10、GCC 11。采用临时 Release 构建和独立 DB，不使用工作中的机器人。旧部署记录仅作参考。

## 依赖、复用与问题

|入口与下游|已核对的行为|风险和改动方向|
|---|---|---|
|scripts/run → src/core/agent.cpp → collectors/system、process、network 和 adapters/rk3576/hardware.cpp|单采集循环，1 秒默认周期，告警或积压进入自适应降频。进程名每 10 周期发现，FD 每 5 周期更新，PID 配合 start_ticks。记录 collect、jitter、队列、RTT|每轮枚举 thermal、devfreq，读 governor 和设备名，主线程 stat 重读。静态路径可缓存，动态负载保持逐次更新。元数据既在 Hello 又在每个 sample，保留历史 API 解码|
|include/robotscope/queue.hpp → src/transport/client.cpp、wire.cpp、receiver.cpp|采集和发送两线程，队列 16 满丢旧，RSCP v1，心跳同步等 Pong，退避重连。回环接收器最多 16 客户端，64 条共用输出队列再写 stdout|在同一 FIFO 堆高频事件会挤出资源样本。独立批通道进同一 Server，禁止在控制线程序列化、写库或操作网络|
|server/app.py → hub.py → history.py / recorder.py|按实例查序号、ROS 事件号，SSE 近 256 条和 8 MiB，Hub 条件锁内编码和通知。故障环 600 条，64 活跃窗口。Writer 独占写锁、WAL FULL、16 条事务、256 条和 12 MiB 限额，按会话回收|高频明细应避开 SSE 和故障环，故障只保存触发引用和窗口，限制独立 trace 队列、查询和保留量|
|server/query.py、observations.py、distributions.py → dashboard/core/metrics.js、components/distribution.js|按接收时间查窗口、分桶极值、生命周期和分布。两处重复 Welford，分布临时 SQLite 排序，断序不插值|复用流式口径和近秩分位，区分快照与事件。保留旧键，按进程、模型、话题分区|
|dashboard/app.js、pages/workbench.js、overview.js、network.js、robot.js、missions.js、experiments.js|6 组 19 项。硬件展开重复创建总览，网络与机器人重复话题。地图/探索/规划共用 missionView 和 spatial。报告、训练、性能、巡检重复拉实验目录。切页重复 refreshSupport，集合进入重复刷新|5 组 10 个入口，旧 hash 作为相应页内视图，保留旧 API 和导出。共用上下文、单 SSE、按需展开，取消过时请求并释放图表|
|vision/rosio.py Latest → vision/live.py DetectionService → vision/detector.py|单槽覆盖、限速 worker、解码、letterbox、同步 RKNN/ONNX、NMS、跟踪、JSON、ROS、JPEG，已有 perf_counter、到达年龄和 FPS。上一帧 publish/encode 在下一帧快照|保留兼容字段，按实际起止点另送同帧 Span。API 包括驱动开销，不推算纯硬件耗时。预览分开|
|adapters/ros2/adapter.py、business_rules.py、preview.py|被动发现、QoS、32 次到达、120 次结果分位、DDS lost、clock 回拨、业务阈值、JPEG 按需。原子快照由 Agent 读取，超过 4 秒拒绝|快照丢失中间帧，不能直接统计帧分布。加回调计时和独立时钟质量。Header 只用于数据龄期|
|ros2_ws/src/autonomous_exploration/src 下 ros_node、ros_control、ros_scan、explorer、decision_tap、ros_output|多回调组、传感器/命令/管理锁、wall timer 和管理任务。已有 ControlTiming、规划总时间、128 条规划历史和停车观测。exploration.yaml 默认 20 Hz|读取实际配置，分开周期偏差和释放延迟。无可靠发布关联时保留不可测。只加旁路探针|
|capture/session、record、bags、spool、dataset、replay 和 server/collection_view、experiments、missions|off/monitor/navigation/full/diagnostic，按会话导出，回放隔离。只读归档按白名单取文件|不改变录制协议、运动安全守护或回放授权。实验单独记录输入、环境和可重复性|

## 基线方法

使用仓库 CMake 和 CTest。Dashboard 采用 tests/dashboard_cost.py 的浏览器窗口，另外统计窗口内 fetch、Writer 提交增量和 samples 的 wire_bytes。视觉采用 scripts/benchmark.py，回环域 162 发布 meeting.jpg，目标输入 15 Hz，输出上限 8 Hz，丢弃热身帧。没有启动底盘或 Gazebo，控制周期只有配置值 50 ms，实际带载周期、跨机单向时延及物理反馈无本次基线。

可参考仓库已有 validation/robotscope/collection-rk3576.json。四档定时周期 P99 分别为 59.6795、57.2105、56.095、57.1095 ms。该记录把工作时间超过 50 ms 视作超预算，并单列整周期跳过。它不能提供释放到完成的精确调度时延。

Release CTest 14/14（78.30 s）。原 field.sqlite 临时副本 quick_check 为 ok，18,954 条记录，单会话单实例。Chromium 159 总览 12.052 s，5 次 HTTP 请求（3 status、events、incidents），12 次 SQLite 提交。Agent 单核 3.07%、RSS 3.46 MiB，Python Server 1.58%、22.48 MiB，Receiver 0.58%、1.63 MiB，渲染任务 1078.2 ms。采集均值 29.647 ms。按去首样本后字节和/剩余样本跨度估计 6169.83 B/s，短窗口首间隔有偏，非网口流量。精确相邻样本字节率另见视觉基线。

RK3576 真实 NPU、回环 ROS 图像回放各 10 s。关闭/开启监控各收 79 帧，7.973/7.965 Hz，推理调用中位 47.63/48.18 ms，到结果 P95 173.755/170.754 ms（旧字段未含发布）。监控组 Agent 2.429%、峰值 RSS 3.801 MiB、遥测 15891.9 B/s，队列丢失 0。运行库 2.1.0 对 2.4.2 编译模型发出版本警告，本次成功推理。短样本不证明性能改善。原始输出见 [evidence](evidence/)。
