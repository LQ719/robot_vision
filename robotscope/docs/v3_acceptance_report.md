# RobotScope V3.0 验收报告

2026-12-13 · RK3576 · optimization 工作树，基线 `432ddbf`。**本地软件、实际板端推理和隔离 ROS 回归 PASS。物理双端、底盘反馈及部分内核能力 BLOCKED。** 未操作实车，未提交或推送 Git。证据按测试对象分开记录。

[打开操作手册](latency_profiler.md) · [分阶段原始记录](v3_development_progress.md) · [运行与回滚](v3_architecture.md) · [全部复测命令](v3_tests.md)

## 1–5 架构与功能变更

1. [改造前](v3_architecture_audit.md)和[改造后](v3_architecture.md)仍采用 C++17 采集、RSCP、Python 服务、SQLite 和原生 Dashboard。新增异步阶段记录并共用原控制面、故障窗口、设备选择与时间范围。
2. 六组 19 项整理为五组十入口。系统与进程、通信与 ROS、探索与地图和规划、故障与事件、会话与导出、实验与训练分别合并到父入口。移除重复主入口，复用共享统计，收起的地图释放资源。未删除原有业务文件或路由。
3. 保留系统与进程采集、网络、ROS 观察、任务地图、检测记录、导航安全逻辑、数据录制、补传、训练、历史回放、故障窗口及导出。
4. 新增 12 类 107 个注册指标、Python 与 C++ 探针、八个时延分析页签、11 种异常及恢复、故障关联、受控开销测量、11 种实验和中文报告。原始 API、日志、设备与模型标识保留原文。
5. [完整新增与修改清单](v3_files.md)按 Git 工作树列出。业务改动主要在 `vision` 和 `ros2_ws/src/autonomous_exploration`。本机数据库、依赖与编译目录在 Git 忽略范围内。

## 6–8 协议、存储与兼容

6. [RSCP 和 Trace](trace_protocol.md)保留 20 字节 v1 帧头，增加类型 6 和独立连接。压缩仅双方协商成功后使用。生产端队列默认 2048 项，服务端校验时间、标识、载荷、时钟域及属性类型。逐事件开关默认关闭。
7. 实时服务在原数据库追加 `spans`、`trace_minutes`、`profile_settings`、`trace_guards`。历史回放不写迁移。原库副本 1 个会话升级后增加 1 个会话，18954 条记录、25 个事件和 6 个故障数量一致，[quick_check 正常](evidence/migration.txt)。
8. 原有 HTTP 路径、SSE、英文 API 键和快照分位数口径保留。状态版本 3.0。新增 `/api/metrics`、`/api/profile`、`/api/traces`、`/api/trace-minutes`、`/api/lab`。旧归档缺失 Trace 时只展示已有观测。升级期间先更新接收端。

## 9 性能结果

- 固定图片、同一模型、10 秒板内回放的普通遥测估计从 15891.9 降至 4474.6 B/s，约下降 71.8%。额外打开追踪时另计 165300 字节，计数时收到 886 段。详见[含负结果的开销表](performance_optimization.md)。
- 总览 12 秒窗口中 Agent CPU 从 3.07% 到 3.65%，Server RSS 从 22.48 到 24.48 MiB。没有证据证明全部资源消耗下降。
- [视觉板端最终归档](evidence/frame-final.txt)包含 90 个完整帧，回调到发布返回 P50 / P95 / P99 为 125.091 / 168.400 / 197.448 ms。含热身和收尾，样本少于 100。另一个 50 帧窗口用于界面截图，可见一次明显的排队增加。没有凭这两次运行认定优化收益。
- [隔离控制夹具](evidence/ros-motion.txt)记录 546 个执行周期，543 个相邻间隔。周期 P99 为 50.654 ms，执行 P99 为 0.990 ms，60 个周期与规划线程重叠。当前释放与截止时刻未知，不能据此断言硬实时达标。
- [11 组实验](latency_benchmark.md)逐项列出测量边界、样本量和 P95，并将仿真、微基准和板端推理分开。不同试次监控开关的差异方向不一致。

## 10–11 命令与实测结果

[可执行命令、环境与用例名](v3_tests.md) · [历次修复及重跑记录](v3_development_progress.md)

|验收对象|结果|可追溯证据|
|---|---|---|
|源码审查、基线、旧视图整合|PASS|[原始审查](v3_architecture_audit.md)、[14/14](evidence/baseline-ctest.txt)、19 个旧页面 × 4 个分辨率与 13 个诊断场景|
|注册表、统计、低开销探针、去重与重建|PASS|[Release 24/24，84.16 秒](evidence/deployment-ctest.txt)，含 4 线程共 40000 次投递、时钟跳变、采样与有界队列|
|视觉逐帧、瀑布与业务兼容|PASS|[业务单测 36/36](evidence/vision-tests.txt)、[90 帧校验](evidence/frame-final.txt)、阶段 4 同图 90 对帧结果一致|
|板内 ROS 2 回调、规划、控制与安全|PASS|[ROS 11/11](evidence/ros-ctest.txt)、[实际 A* 与地图更新](evidence/plan-core.txt)、[控制周期](evidence/ros-motion.txt)|
|误差、精确截止期与反馈算法|PASS 限软件|受控释放与截止时间注入，关联令牌及持续低速条件，双边误差 409 项原值逐项复核。实车单列|
|调度与资源关联|PASS 限可读项|[实际调度采集](evidence/scheduling.txt)、[线程时间线](screenshots/correlation.png)|
|中文八页签、异常筛选、悬浮、缩放、暂停、回放|PASS|[浏览器验证](evidence/browser.txt)、[末轮复跑](evidence/browser-final.txt)，两轮切换后观察器和定时器均为 2 和 1|
|异常与黑匣子、恢复、实验报告|PASS|隔离触发一次窗口和一次恢复，Trace ID 双向一致，11 项实验原始值重算及中文下载|
|Agent、Receiver、SQLite、服务端与 Dashboard|PASS 限实测范围|[开销表](performance_optimization.md)、[分布查询](evidence/distribution.txt)、[ASan 3/3](evidence/asan-ctest.txt)|
|重启、重连、乱序、并发与留存|PASS 限测试窗口|[重启及 8 客户端回归](evidence/trace-ctest.txt)、[360 秒加速写入](evidence/trace-soak-360s.json)，428032 条有效输入，2048 条明细，退出队列空|
|部署、旧库和文档|PASS|[实际启动、配置与 API 输出](evidence/deployment.txt)、[迁移](evidence/migration.txt)、[文档校验](evidence/document-check.txt)|

### 实际 Chromium 截图

[运行总览](screenshots/zh.png) · [时延总览与直方图](screenshots/stats.png) · [趋势](screenshots/trend.png) · [瀑布与对比](screenshots/waterfall.png) · [瓶颈诊断](screenshots/diagnosis.png) · [线程关联](screenshots/correlation.png) · [控制](screenshots/control.png) · [业务周期预算线](screenshots/budget.png) · [无样本旧库](screenshots/empty.png) · [实验对比](screenshots/lab.png)

## 12 已解决的问题

- 复用工作区的 CMake 依赖和浏览器，修正 ROS 安装路径与构建顺序。既有系统 Python 缺少 cv2 时用项目虚拟环境验证业务导入。
- 保留调度字段后普通遥测量上升，通过拓扑缓存、元数据复用和协商压缩降低字节率。
- 控制误差负向超限的趋势、对比和告警统一。跨设备估计明确显示来源及误差。回放单项预算覆盖保留原采样标记。
- 优化旧库进程历史和分布查询，分别降到 3.83 和 2.363 秒，保持原浏览器超时断言。按展开状态创建与释放地图。
- 测试区分图表抽稀与全样本统计，按两个独立 ID 验证并发的异常、参考查询。连续三次复测通过，另跑全部时延用例。

## 13–14 限制和未完成验收

|状态|限制、替代验证与后续条件|
|---|---|
|BLOCKED 双端实机|暂无第二台已隔离且同步的设备。已做本机 DDS、显式时钟偏移与失同步注入。[双机复核命令](clock_sync.md#复核)。尚无 PTP 专用质量读取器|
|BLOCKED 物理执行反馈|现有 Twist 缺少可遍历到底盘反馈的因果编号。`feedback.Stop` 只消费同令牌的反馈，仿真测试已覆盖。实际接入需驱动回传同一命令 ID、速度、制动状态和同域时戳，再以 `python3 robotscope/tests/test_feedback.py` 和只读日志比对。没有实车停车距离或停车时延结论|
|BLOCKED 精确释放时刻|现场 Humble 定时器当前没有上报预期释放、绝对截止及底层消息接收时刻。可测周期、运行时间和误差。需在有这些时间来源的执行器上复跑 `motion_trace.py` 并独立核对截止事件。未验证 Gazebo 带载完整航程|
|BLOCKED 内核专项|本机 `sched_schedstats=0`，没有 `/proc/pressure`。已验证能力缺失与定时降级。具备支持的内核上检查 `cat /proc/sys/kernel/sched_schedstats`、`ls /proc/pressure` 并复跑 `scheduling.py`。未修改内核配置|
|PENDING 长时运行|最长连续加速写入 360 秒，未完成数小时生产负载或真实物理断网。后续在独立台架运行两小时压力测试和实测任务，监视 RSS、WAL、丢失及业务截止期|
|持续风险|RKNN 运行库 2.1.0 对 2.4.2 编译模型存在版本提示，本次实际推理成功。采样和丢失会影响链路完整性。外部插件文本、原始日志和协议值保留原文，未穷举所有厂商异常消息|

## 15–17 启动、回滚和下一轮优化

在本次工作区从仓库根执行，历史回放使用本机实测库。其他设备按[实验步骤](latency_benchmark.md)重新采集。

```bash
robotscope/scripts/run history --db robotscope/data/v3-acceptance-20261213/vision.sqlite --lab-root robotscope/docs/evidence/lab
```

访问 [http://127.0.0.1:9410/#latency](http://127.0.0.1:9410/#latency)。[构建与实时采集](v3_architecture.md#本机安装)提供独立部署命令。[回滚](v3_architecture.md#升级与回滚)使用停服前保存的旧二进制和一致数据库备份，V3 归档单独保留。下一轮优先补齐跨设备和闭环反馈证据，再比较压缩 CPU 成本、写入批次、丢弃和长尾分布，匹配温度与负载后做多轮对照。
