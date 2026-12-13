# RobotScope V3.0 开发进度

起点为 optimization 分支 432ddbf，工作树干净。工作目录 /home/cat/robot_vision。禁止向运行中的机器人注入运动、时延或故障。回环测试使用隔离 ROS 域和独立临时数据库。

当前阶段 13。阶段 0 至 13 的已执行软件验收 PASS，保留历次 IN_PROGRESS、发现、修复与重测记录。双设备实测、真实执行反馈、准确释放时刻及部分内核专项 BLOCKED。长时生产负载 PENDING。

[最终验收与边界](v3_acceptance_report.md) · [完整文件清单](v3_files.md) · [运行及回滚](v3_architecture.md) · [全部复测命令](v3_tests.md) · [截图](screenshots/)

## 0 审查与基线

已核对 README、V2 架构、构建和测试入口、开发板和 Agent。创建本记录。待完成依赖图、重复点、测试及负载基线，验收以审查文档和实际运行输出为准。

阶段 0 已新增 v3_architecture_audit.md，完成依赖、重复点与计时清单。初次配置缺少系统 nlohmann_json，复用 robotscope/build-tools/packages/prefix/usr 和 build-browser 的本地 Playwright、Chromium 159。独立 Release 构建成功，CTest 与板端基线进行中。

阶段 0 运行 cmake -S robotscope -B /tmp/rs3/build -DCMAKE_BUILD_TYPE=Release、cmake --build /tmp/rs3/build -j3、ctest --test-dir /tmp/rs3/build --output-on-failure，14/14 通过（78.30 秒，无跳过）。新增 evidence/baseline-ctest.txt。复测独立域，原归档仅复制到临时目录做浏览器校验。

## 0 审查与基线 · PASS

运行 tests/dashboard_cost.py 的附加计数版本 --seconds 12，.venv/bin/python robotscope/scripts/benchmark.py --domain 162 --out /tmp/rs3/npu0 --seconds 10。新增 evidence/baseline-{ui,npu}.json。实测见审查文档。无源码删除。物理链路、底盘、带载控制基线 BLOCKED，缺少隔离的整机测试环境。软件基线齐备，进入 1。

## 1 导航与生命周期 · IN_PROGRESS

目标为五组十入口、保留 19 个原路由的业务视图、刷新去重和生命周期验证。修改 Dashboard、HTTP 版本及浏览器导航测试。

已完成 app.js、index.html、workbench.css、core/api.js 和 pages 下工作台、业务、事件页改造。server/app.py 声明 V3。五个浏览器脚本改为验证主入口和页内按钮，并新增 dashboard_v3.py。重复哈希切换两轮，回到总览均为 2 个 ResizeObserver 和 1 个 interval。dashboard_context.py 的旧库、空库、PID 复用、跳转、SSE 重试和降级通过。旧报告入口归入会话导出，原文件白名单继续使用。

阶段 1 PASS。node --check 全量 JS，python3 robotscope/tests/dashboard_v3.py /tmp/rs3/field.sqlite、dashboard_context.py、dashboard_smoke.py 通过。故障窗口 36 条，前 5.055 s 后 29.004 s。进入阶段 2，时延入口暂复用真实分布查询，逐帧界面在阶段 8 验收。

## 2 指标与统计 · IN_PROGRESS

目标为共享指标和统计内核，支持有界乱序窗口、重复身份、缺失值和预算，不改变旧接口。复查 distributions/observations、Observer 及现有断言。

阶段 2 PASS。新增 server/metrics.py、tests/test_metrics.py。修改 CMakeLists、server/{app,distributions,observations}.py 和 adapters/ros2/adapter.py，复用近秩和 Welford，旧分布仍返回 50/95/99，新增 /api/metrics。CTest -R '^(metrics|observations|ros|storage)$' 4/4，ruff check --select F 通过。无删除。逐帧只能用后续事件通道。允许进入 3。

## 3 Trace · 基础设施

目标为独立有界传输、Python 与 C++ 单调探针、幂等持久化和缺失重建。核查 RSCP 帧、Sender、Receiver、Hub、Writer 及关闭顺序。沿用同一回环 TCP 端口，独立连接，按 UID 保护本机数据报。

已添加 tracing.py、include/robotscope/trace.hpp、src/transport/trace.cpp、server/traces.py 和 probe.cpp、test_trace.py。修改 wire、agent、receiver、CMake、app/hub/history。Trace 为同 UID Linux 抽象数据报到同身份独立 RSCP 连接，独立低优先级队列与 SQLite 表，退出等待消费者。默认环境变量未设置时关闭。验证实际 Agent 双通道与重启中。

阶段 3 PASS。cmake --build /tmp/rs3/build -j3 通过，ctest -R '^(core|trace|probe|storage|integration)$' 5/5（25.66 s），补充循环父链检查后 trace 复测通过。四生产线程共 40000 次写入，有界丢弃与读取守恒。未保证断网可靠交付，状态报告队列和批丢失。可进入 4。

## 4 同帧时延 · IN_PROGRESS

目标为视觉逐帧起止、预览独立、已知延时与真实板上回放，核对 detector、live、rosio、语义入口。

阶段 4 PASS。新增 vision/frame_trace.py、tests/test_frame.py、evidence/{vision-replay.json,frame.txt}。修改 vision/{live,detector}.py、semantic_camera/map、两处 CMake 和 benchmark.py。启用 ROBOTSCOPE_TRACE=rs3-bench-$$ 复跑阶段 0 板端命令，10 秒 78 帧，含热身与收尾的完整 Trace 89 条，P50/95/99 为 126.39/171.75/184.74 ms。第一次读取时回放尚未完成，待进程结束后 python3 robotscope/tests/test_frame.py /tmp/rs3/npu4/on/history.sqlite 验证通过。相同输入 90 对帧各 18 个检测框、类别和置信度一致。 .venv/bin/python -m unittest tests.test_vision tests.test_patrol tests.test_semantic_camera 36 项通过，CTest frame/trace 2/2。Ruff F 通过。预览测本机 JPEG 和发布返回，物理传输需同消息接收端。进入 5。

## 5 ROS · 与时钟

目标为逐消息间隔、回调、时钟异常和可信度保护，现有 QoS、丢包、端点保留。核对本机 Humble rclpy 版本实际回调签名和同步能力。

阶段 5 PASS（软件和板内 DDS）。新增 clock_quality.py、tests/test_clock.py，修改 Observer、vision/live、frame_trace、semantic_camera、CMake、server/traces、Dashboard business/workbench。修正 Ruff 检出的 stamp 重名。ctest -R '^(clock|ros|ros_loop|preview_loop)$' 4/4，test_clock.py 复测通过。NTP 现场 offset +0.593477 ms、根距离估算 18.775 ms；5 秒开启 Trace 回放匹配 43 条发布至回调，中位 1.40993 ms。Humble 不提供接收时间和队列深度，保留未知。物理双端 BLOCKED，部署命令见时钟文档。进入 6。

## 6 规划与控制 · IN_PROGRESS

读取控制周期、管理锁、传感器与实际路径搜索。目标为只加观测，验证定时器实际周期、可判定 deadline、规划关联及安全回归。

用户补充的中文交互验收纳入阶段 8，依次验证全站中文与共享指标帮助、八页签和预算分布、趋势联动与异常钻取、瀑布与帧对照、线程资源关联、诊断与跨页跳转。每项实际浏览器和 API 验证后再进下一项。其后新增告警、实验与导出均沿用此要求。须保留实际截图。

阶段 6 实现 include/robotscope/realtime.hpp、feedback.py、server/motion.py、探针 profile.cpp/hpp 和 motion_trace 等测试。改动 exploration 的 main、grid、navigation、explorer、ros_control、构建配置。JSON include 变量在本机无效，改用导入目标 INTERFACE_INCLUDE_DIRECTORIES；新增 CMake 目标前重新配置。执行 ctest -R '^(realtime|feedback)$' 2/2，15 ms 注入、周期误差、精确释放时间、连续超期、停车阈值及保持时间验证通过；test_motion.py 验证同进程规划重叠及跨实例负例。真实 Twist 不含关联号，物理执行反馈保持未知。

ROS Release 核心库已编译。语义、参考场景、两次房间回放和历史制动回归 7/7（17.02 秒），保留 evidence/ros-maps.txt。提前调用 test_scenes 时可执行文件正在链接，CTest 报 Not Run，待构建完成复测。

test_scenes 完成链接后，用 ctest --test-dir /tmp/rs3/ros -R '^test_(core|footprint|scenes)$' --output-on-failure 再验收，3/3（15.41 秒），含实际安全制动与障碍回归。等待 ROS 节点链接与受控 DDS 测试。

临时独立 Agent 与相同 ROBOTSCOPE_TRACE 下运行 /tmp/rs3/ros/test_core。32/32，数据库采到 6 条 A*（展开节点字段非空）、8 条距离场、302 条地图与膨胀、5 条路径生成。按 stage 查询 count/min/max(duration_ns) 见 evidence/plan-core.txt。膨胀指标包含增量证据应用及足迹更新，非纯核函数。任务内仿真时间和单调时间分开。

阶段 6 PASS（软件与隔离 ROS）。cmake -S ros2_ws/src/autonomous_exploration -B /tmp/rs3/ros -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/tmp/rs3/install，构建 -j2 和安装通过。系统 Python 缺 cv2，使用项目 .venv 在 /tmp 导入安装后的语义相机与地图成功。python3 robotscope/tests/motion_trace.py --ros-build /tmp/rs3/ros --db /tmp/rs3/motion.sqlite 启动隔离安全夹具，test_ros_safety 通过。3 个进程合计 546 周期，按进程校验周期和误差。夹具汇总周期 P99 50.654 ms、执行 P99 0.990 ms，60 次与规划工作线程重叠。见 evidence/ros-motion.txt。无真实底盘外推，精确 deadline 仅在有释放/截止时戳的注入测试中判定。允许进入 7。

## 7 Linux · 调度

复查已有进程、线程、压力与硬件计数。目标为常驻低开销、按需深度、能力缺失安全降级和资源消耗实测。

阶段 7 PASS。修改 collectors/process.cpp、system.cpp、tests/core.cpp、pages/process.js 和 workbench.js，新增 tests/scheduling.py、evidence/scheduling.txt。Release 编译及 ctest -R '^(core|probe|trace|integration)$' 4/4，node --check 通过。python3 robotscope/tests/scheduling.py 实际 7 s 窗口、深度 3 s 后自动关闭，CPU 单核约 2%、采集均值 17.07 ms（短窗并发测试）。当前板内核 sched_schedstats=0、无 /proc/pressure，真实排队和 PSI 为 BLOCKED，测试文件验证开关，不调整内核。进入 8。

## 8 中文全链路时延分析 · IN_PROGRESS

8.1 全站本地化、共享指标说明和中文导出。验收要求为真实 Chromium 导航、API、错误和中文布局检查，保留英文协议字段。

## 8.1 中文与共享说明 · PASS

修改 dashboard 公共组件、导航、业务/事件/归档/采集页面及 scripts/export.py，新增 server/metric_zh.py、tests/dashboard_latency.py。bash /tmp/rs3/ui zh（全 JS node --check、Ruff F、实际浏览器与 /api/metrics），scripts/run export --format report 和 dashboard_v3.py /tmp/rs3/field.sqlite 通过。修复帮助与卡片无障碍名称重叠。截图 screenshots/zh.png 人工检查中文和宽屏。2 轮全部路由回到 2 个观察器与 1 个定时器。原始日志、设备名和技术字段保留，后续新指标继续验收。

## 8.2 链路统计与分布 · IN_PROGRESS

目标为按实例分组的八个页签、预算、近秩、健康表、直方图、累积分布、尾部列表及缺失处理。

## 8.2 分组、预算与分布 · PASS

新增 server/profiler.py、pages/latency.js、components/profileCharts.js、tests/test_profile.py。修改 server/{history,app}.py、scripts/run、workbench 和测试。bash /tmp/rs3/ui stats 和 bash /tmp/rs3/ui empty /tmp/rs3/field.sqlite 通过，全量 JS 语法和 Ruff F 通过，截图 stats、empty。检查近秩、16 箱总数和累计 100%，50 帧、43 条结果回调及独立日志话题，未配置预算留空。python3 robotscope/tests/test_profile.py 验证配置、持久化、重复和隔离。图表与导航在 1600px 无横溢。八页签外壳已验，追踪/调度/开销专项待下项。

## 8.3 趋势与联动 · IN_PROGRESS

目标为时间坐标、同帧多指标对照、悬浮、筛选、预算线、缩放、异常点击验证 Trace ID，复用主界面暂停和回放。

## 8.3 趋势与联动 · PASS

复用 components/charts.js 增加预算线、异常圆点、定位、滚轮缩放与游标更新，扩展 latency.js、app.js、profiler.py。bash /tmp/rs3/ui trend、bash /tmp/rs3/ui budget /tmp/rs3/motion.sqlite 通过，截图 trend、budget。实际点击序号 30，返回 Trace ID 一致、链路完整，缩放后直方图同步，目标周期来自业务属性。python3 robotscope/tests/dashboard_profile_live.py 实测隔离哈希探针 5→暂停→13，暂停 2.4 s 无查询，一条 SSE。无 JS 异常。

## 8.4 瀑布与同类帧对照 · IN_PROGRESS

按单调时钟、同设备实例展示相对起止和持续时间、父子关系、重叠与阶段详情，验证选帧及参考帧严格同组。

## 8.4 逐帧瀑布与对照 · PASS

新增 components/waterfall.js，扩展 traces.reconstruct 同设备实例相对时间、app 资源、样式与交互。bash /tmp/rs3/ui waterfall、ctest -R '^(clock|trace)$' 2/2 通过。逐项比较起止差与浏览器数值，查缺失 ID、详情原始 JSON 和同组参考，修复滚动后固定栏遮挡截图和对象文本化，复测通过。screenshots/waterfall.png。帧 30，端到端 231.0001 ms、排队 120.7246 ms，参考帧 13 排队 5.279 ms。

## 8.5 调度、控制与监控开销 · IN_PROGRESS

验收多线程对齐、控制周期和误差、同时间窗口资源、时钟质量、监控开销、无数据与历史边界。

## 8.5 控制、资源、开销 · PASS

新增 server/correlation.py 和 components/correlation.js，修改 hub、profiler、app、latency、charts 及浏览器测试。bash /tmp/rs3/ui correlation、bash /tmp/rs3/ui control /tmp/rs3/motion.sqlite 两轮通过。截图同名，图例帮助移至指标旁。核对线程条数和共享悬浮、负周期误差、重叠、未同步提示和实时丢失/提交来源。dashboard_profile_live.py 通过，CTest trace/integration/storage 3/3（25.44 s）。旧库未留存服务端开销时显示空值。

## 8.6 诊断与跳转 · IN_PROGRESS

目标为同帧事实、疑似原因、已验证根因边界，关联最近资源，校验故障和实验跳转。

## 8.6 诊断与跳转 · PASS

修改 waterfall、latency、通用图例和表格帮助、metrics/metric_zh、correlation 和 app。/api/traces?evidence=1 在一个采样周期内选择单调时间最近的同实例快照，线程仅作同号关联。bash /tmp/rs3/ui diagnosis，dashboard_v3.py /tmp/rs3/npu5/on/history.sqlite、test_metrics.py 及 zh/stats/diagnosis 复测通过。截图 diagnosis。检查第 30 帧排队增量与推理下降、故障与实验跳转。已验证根因须有复现实证，当前无自动断言。两轮切换仍为 2 个观察器、1 个定时器。
阶段 8 PASS（软件），截图见 screenshots。未删除功能。物理双机、真实闭环及内核等待专项仍 BLOCKED。进入 9。

## 9 异常与黑匣子 · IN_PROGRESS

验收事件配置、阈值与滚动分位、连续条件、基线、冷却、恢复、黑匣子归档及双向关联。

## 9 异常与黑匣子 · PASS

新增 server/alerts.py、tests/test_alerts.py、dashboard_alert.py。修改 hub/recorder/query/app、CMake、事件/故障/链路页及中文类型。共 11 类，配置阈值、P99、滑动基线、连续、冷却、恢复，按实例、模型、批次、话题分开，原故障窗口存配置及触发引用。python3 robotscope/tests/test_alerts.py 3/3；dashboard_alert.py 隔离进程实测连续超限 4 次后恢复，只建 1 个窗口及 1 次恢复，API 与 Chromium 两次跳转 ID 一致，CTest trace/storage 2/2（6.48 s），node --check、Ruff F 通过。无额外故障库。证据仅覆盖实际已采的数据，外部日志和丢失事件不可补全。可进入 10。

## 10 自身开销与留存 · IN_PROGRESS

核对系统文件读取、采样与批处理、保留上限、短时稳定性、掉线与开销对照。以阶段 0 相同工具和工作负载复测。

10.1 第一轮保留全部线程信息，优化硬件名称缓存、协议元数据、唤醒和副本。tests/dashboard_cost.py --module robotscope --seconds 12 与 scripts/benchmark.py --domain 162 --seconds 10 --out /tmp/rs3/npu10。总览 Agent 2.82%，采集 25.472 ms，视觉遥测 18921.9 B/s 超过基线 15891.9。对照同一 27 线程样本，进程段 6512→9876 字节。继续优化，新增可选协商 zlib。无压缩测量留在 evidence/pre-compression-*.json。

10.2 新增 server/retention.py、tests/trace_soak.py、compression.hpp；修改 Agent、设备适配器、系统和进程采集、配置、发送、Receiver、Hub、Writer、历史查询和开销页。python3 robotscope/tests/trace_soak.py --seconds 120，合成加速输入 136192 条有效阶段，保留 2048 条，重复输入不重复汇总，故障保护通过。SQLite quick_check 正常，最后主库与 WAL 合计 2093056 B，最后 20 s RSS 27096 KiB。见 evidence/trace-soak.json。Release build -j3 及 ctest -R '^(trace|storage|core|profile|alerts|integration)$' 6/6，含不完整压缩帧限长、回环、排队和重连。待第二轮负载和浏览器。

10.3 双端声明 zlib-1 后才解压，原版与未安装 zlib 时保持 JSON。新增 core.cpp 压缩与越界校验。第二轮 V3 总览 12.05 s，HTTP 5 次、提交 12 次，渲染任务 1116.86 ms；Agent / Server / Receiver 单核 3.65 / 2.07 / 0.66%，RSS 3.49 / 24.48 / 2.13 MiB，遥测估计 2012.14 B/s。与阶段 0 相比增加调度和时钟字段，压缩增加开销，内存和短窗 CPU 未全面下降。RK3576 NPU 同负载普通监控 4474.6 B/s、Agent 2.357%、4.047 MiB，开关的 P95 为 162.421 / 167.988 ms，不外推优化率。无删除。

阶段 10 PASS（软件）。ROBOTSCOPE_TRACE=detail-$$ .venv/bin/python robotscope/scripts/benchmark.py --domain 162 --out /tmp/rs3/npu10zd --seconds 10。开监控 7.935 Hz，Agent 2.928%，普通遥测 4595.7 B/s，另有追踪累计 165300 字节（取状态时 886 个阶段），最终 896 条明细和 896 条聚合计数一致，生产和接收丢弃 0。dashboard_profile_live.py、dashboard_alert.py、test_frame.py 和 ui correlation 通过。90 帧含热身收尾 P50/95/99 为 125.091/168.400/197.448 ms。见 evidence/after-*.json。持续运行和物理专项单列。进入 11。

## 11 时延实验室 · IN_PROGRESS

验收可重放参数、实验环境、原始值、比较统计、导出、至少三组实测或明确隔离仿真，禁止真实机器人压力或故障操作。

11.1 实现 scripts/latency_lab.py 和 scripts/run lab。benchmark.py 另存测量窗口原始序列。依次用 .venv/bin/python robotscope/scripts/benchmark.py --backend cpu 或 npu --seconds 6 --domain 163 --out /tmp/rs3/lab-对应后端。11 个用例分别 scripts/run lab 用例名 --out docs/evidence/lab --npu-run /tmp/rs3/lab-npu --cpu-run /tmp/rs3/lab-cpu，首次输出另在 /tmp。全部生成两组有效值。真实 CPU 推理 9 条，NPU 47 条，输入哈希一致，模型执行格式不同，样本少，不能直接用作选型结论。未向机器人发送命令，网络延迟仅本地数据报接收前，规划为独立网格负载，停车为带令牌的一维仿真。

## 11 时延实验室 · PASS

11.2 复用 server/experiments.py 只读归档器，新增 /api/lab、实验选择与中文报告，修改 app、experiments.js、ui、workbench.css、dashboard_archive，新增 dashboard_lab.py。首次测试归档尚未写完只有 8 个，等待 11 项后复测通过。调整表格高度使丢帧和内存可见，复测通过。python3 robotscope/tests/dashboard_lab.py /tmp/rs3/npu10zd/on/history.sqlite robotscope/docs/evidence/lab，11 项原始数、近秩 P95、API、隔离路径与真实 Chromium 中文报告逐项验证。证据在 screenshots/lab.png 和 evidence/lab/。Ruff F、node --check 通过。可进入 12。

## 12 全面回归 · IN_PROGRESS

验收源码静态检查、Release 与安全隔离的 ROS 回归、浏览器生命周期、原业务与旧数据库、并发、断连、采样与长窗稳定性。保持现有测试标准。

12.1 Release CTest 两轮 24/24（85.12 和 81.92 s），ROS 隔离测试 11/11（64.43 s），原业务单测 36/36。ASan 含泄漏检查 core/probe/realtime 3/3（7.66 s）。修正 3.0 版本标识、预算覆盖下的会话采样元数据、视觉相对截止期违约率、输入框焦点与筛选状态。dashboard_context、smoke（38 条，前 6.051 s 后 30.000 s）、smoke --archive、v3 均通过，观察器和定时器两轮为 2/1。trace_soak.py --seconds 360，428032 条唯一输入，2048 明细，完整汇总和故障保护、quick_check、队列退出均通过。见 evidence/trace-soak-360s.json。

12.2 原 dashboard_workbench 测试依次暴露 192 MiB 旧库进程历史 5.53 s、收起的遥测地图抢占归档地图、全会话分布 7.958 s。优化 observations.py 的有界分组和 JSON 字段投影、process.js 查询反馈、workbench.js 地图按展开生命周期创建释放和 distributions.py JSON1 投影。原超时限制保持不变。历史查询 3.83 s，分布 2.363 s，旧版和新版 CPU 18952 个有效值完整结果相同，另比较内存、NPU、RTT、推理、温度和注册指标别名。

## 12 全面回归 · PASS

12.3 工作台按原断言以 --db 和 --incident-db 指向 field.sqlite 副本，19 页 × 4 种分辨率、任务与故障导出、13 种诊断验证通过。修改 metrics/profiler、latency.js、test_profile 使控制周期误差保留符号并按绝对值判断预算，告警与图表一致。修正回放预算覆盖丢失未覆盖项目。最新 Release 24/24（81.04 s）。新增 test_trace 中的同名双连接与重启测试，8 个并发客户端对 3 个实例发 96 次查询。trace/metrics/profile/alerts/observations 复测 5/5（4.88 s）。

12.4 全 JS node --check、改动 Python 的 Ruff F、git diff --check 通过。复跑 dashboard_latency.py 的 zh/stats/trend/waterfall/diagnosis/correlation/control/budget/empty，dashboard_profile_live.py、dashboard_alert.py 和 dashboard_lab.py 全部通过。新增 dashboard_jitter.py 和 dashboard_archive.py 测试参数。首轮把抽稀点当成全量，改用同实例 /api/traces 独立重算并验证图上限和双端极值。只读测试配置下绝对误差超限 390/409，双预算线及负向异常点均通过，不用该配置判断业务。见 evidence/browser.txt、*-ctest.txt、vision-tests.txt、distribution.txt 和 screenshots。将测量文件以 SQLite backup 保存到本机忽略目录 robotscope/data/v3-acceptance-20261213，三个 quick_check 均 ok。

本阶段未删除功能。软件与板内回环 PASS，长达数小时的生产负载、双设备物理链路、真实反馈、内核等待及 PSI 仍待专项验收。进入 13。

## 13 文档部署与交付 · IN_PROGRESS

核对实际启动与导出参数、使用手册、协议、迁移与回滚、测试证据、交付清单和未验范围。实际启动归档并验证链接。

13.1 修改两级 README、docs/learning/RobotScope 的导读和架构章，新增 v3_architecture.md 与 trace_protocol.md。以 sqlite3.backup 一致复制旧库，在副本运行 server --max-mib 512，新增一会话，原 18954 条记录、6 个故障和 25 个事件未变，quick_check 正常。见 evidence/migration.txt。按文档构建 robotscope/build-v3 并运行 CTest 24/24（84.16 s），见 evidence/deployment-ctest.txt。以最小环境运行 history --db robotscope/data/v3-acceptance-20261213/vision.sqlite --lab-root robotscope/docs/evidence/lab 和 Chromium，50 帧、诊断、11 个实验及中文运行报告通过。新二进制 local 回环运行，协议文档样例查到 10 段完整链路，见 evidence/deployment.txt。

## 12.5 交付核对发现的回归 · IN_PROGRESS

趋势超限和告警已按控制误差绝对值处理，帧对比文案仍只看正向。另核对双端同步时的估计时延展示。暂缓交付，统一判据，增加负向异常点钻取检查。

## 12.5 预算与时钟复测 · PASS

改动 dashboard/core/metrics.js、pages/latency.js、components/waterfall.js，统一 exceeds，按双端误差的有效性区分 NTP 估计和跨设备不可用。dashboard_jitter.py 在条件超限负向点点击后断言所选序号显示超限。dashboard_latency.py 的 waterfall 以实际链路做页面验收，并在脱离页面的测试组件里单独注入时钟元数据验证两个分支，未改变实际截图。diagnosis、dashboard_alert.py、clock/profile、全 JS 语法和 Ruff F 通过。见 evidence/browser.txt。恢复阶段 13。

13.2 新增 clock_sync.md、latency_profiler.md、latency_benchmark.md。按手册生成的配置不预设业务预算，使用实际二进制启动成功。归档脚本逐组核对 11 种实验 P95。用交付构建复跑全量界面时，趋势点击断言遇到并发响应先后次序变化。测试原来只取第一个返回的 Trace，现按所选帧与 P50 参考帧分别断言 ID、完整性和请求次数，连续复测中。

13.3 新增 performance_optimization.md、v3_tests.md。加强的并发查询断言连续 3 次通过。使用 robotscope/build-v3 整套时延 9 个浏览器场景、实时、告警、实验及导航检查全部复测通过，详见 evidence/browser-final.txt。python3 robotscope/tests/test_frame.py robotscope/data/v3-acceptance-20261213/vision-long.sqlite 确认 90 条完整视觉链路，原始统计见 evidence/frame-final.txt。基于 git diff 与 git ls-files 实际文件集合的 Ruff F 通过。

## 13 文档部署与交付 · PASS

本阶段目标为按现有仓库结构交付部署、配置、接口、时钟、实验、实测、问题和回滚文档。已更新根 README、robotscope/README、架构学习文档及 CHANGELOG，新增本目录中的 V3 架构、时延手册、协议、时钟、实验、性能、测试、验收报告与清单。无文件删除，原业务书签仍可用。

实际运行 cmake 构建与 ctest、run local、run history、run export --format report、手册示例 HTTP 查询、预算配置脚本及 Chromium 回归。Release 24/24，ROS 2 11/11，视觉等 36/36，ASan 3/3，最后的浏览器并发断言、九项时延界面、实时、联动、实验与生命周期通过。核对所有本地文档链接、13 段新文档 Bash 语法、10 张实际截图、11 个实验共 22 组原始数据的 P50/P95/P99 和 3 个本机数据库的 quick_check 与外键。见 [文档校验结果](evidence/document-check.txt)、[最终浏览器验证](evidence/browser-final.txt) 和 [部署日志](evidence/deployment.txt)。

验收结论为本地可执行软件项 PASS。实机专项及复核条件见 [报告的未完成验收章节](v3_acceptance_report.md#1314-限制和未完成验收)，未宣称长时间生产运行、底盘或物理双机通过。暂无后续开发阶段。分支未切换，未提交、未推送，用户原始数据库未用作写入目标。

## 补充交付 · 2026-12-13 GitHub Pages 公开回放 · PASS

按用户新增的面试演示需求发布[通信历史](https://lq719.github.io/robot_vision/#network)，在根 README 和 RobotScope README 添加直达链接。[使用说明、构建步骤与线上实拍](../showcase/README.md)列出公开范围及重测命令。原有实时 Dashboard、后端与采集流程保持不变。

### 公开内容与只读封装 · PASS

新增 showcase/build.py、load.js、replay.js、guide.js 和 guide.css。只读查询指定的 RK3576 视觉验收库，SQLite quick_check 返回 ok。包含 10 个采样、50 帧视觉数据、53 条链路和 496 个阶段。补充仓库内一份独立探索任务的地图、照片与检测摘要及 11 组实验归档。检查内嵌数据和附件，去除本机路径、命令行、网络地址和 ROS 2 日志正文。未上传 SQLite、原始日志目录或本机凭据。仅上传已审查的网页到 gh-pages，不向本机开启公网连接。

### 回放功能与查询一致性 · PASS

新增 showcase/check.py。播放、暂停、单步、定位第 30 帧、与第 13 帧对比、缩放、点选、地图及同帧照片、逐帧检测和中文实验报告导出均在 Chromium 通过。曾发现缩放后 ROS 2 发布和回调分处窗口内外时多计一个样本，已按服务端配对规则修正。线上回放与原库逐一核对全部 55 个连续采样窗口、完整会话和一段非对齐区间，两种视图共 114 项均通过。无业务预算及故障实录时保留缺失状态。

### 访问、布局与发布 · PASS

通信提示的长话题名称现可折行，320、360、375、390、412 像素宽度复测通过。桌面 20 个路由、手机 390 像素的通信、时延及实验页通过。静态文件与公网地址均可在加载完成后断网操作，无运行时接口请求、控制台报错或页面报错。Ruff F、JS 语法检查通过。人工核对[通信页](../showcase/screenshots/network.png)和[逐帧瀑布](../showcase/screenshots/trace.png)。

独立 gh-pages 分支的 c8df9fb 仅含 index.html 和 .nojekyll。[构建与部署](https://github.com/LQ719/robot_vision/actions/runs/49068606404)成功，未登录浏览器直接打开根路径、通信、时延、探索和实验链接均收到 HTTP 200。公网 HTML 与离线包内文件均与本地交付的 1,553,850 字节完全一致。线上内容固定为这一版历史快照，未开放实时采集与设备控制。阶段 13 记录的实机专项边界不变。

## 数据准确性复查 · 2026-12-13

本轮为独立审计，基线 `optimization@1fcf564`。[阶段清单](audit/TASKS.md) 和 [主报告](DATA_ACCURACY_AUDIT.md) 记录各页面、历史 13 条线索、发现、复现实验和待补证据。历史验收通过仅代表当时所测范围。

- 源码与指标入口已建索引，硬件、协议、统计、界面、档案、板测和回归均已执行。五份原库摘要未改变。两轮板测均复现 NPU 100% 与分核负载脱节。
- [软件回归](audit/tests.txt) 的 24 项 CTest、36 项业务、11 项 ROS 2 和浏览器脚本通过。独立误差及故障注入检查发现 16 个确认错误，另有 2 个可疑问题和 6 项能力或统计限制。
- [反向检查](audit/reverse.json) 覆盖 20 个路由。631 个实际展示项中 273 项有相应范围正确性证据，20 项受确认错误影响，2 项可疑，124 项有限制，212 项缺独立证据。未满足全指标通过条件。本轮未修复生产代码，未提交、推送或部署。

## 监控自身开销优化 · 2026-12-13

基线为 `bd6d732`。[测试方法与复测命令](monitor_overhead.md) · [实测记录](evidence/overhead-20261213.json) · [历史回放截图](screenshots/monitor-overhead.png)

|子任务|验收结果|
|---|---|
|高频回调传输与 DDS 提示|通过。紧凑回调与普通 Trace 混合传输，异常格式拒收。500 次丢失通知合成一条提示，任务错误事件保留。|
|话题聚合与真实记录复算|通过。历史输入 32452 段的 65 个分组逐项核对数量、累计耗时和峰值。ROS 明细减少 89.4%，业务阶段数量一致。|
|批量写库与清理|通过。实际历史重放提交次数从 119 降至 60。验证事务回滚、保护区、行数和分钟分组清理。60 秒压力测试汇总 63936 段，零丢批。|
|监控与业务竞争|通过板上隔离测试。三轮各 10 秒的监控进程组 CPU 时间中位数下降 21.5%。原探索节点隔离场景完成，控制和规划探针有效，11 个 NPU 快照全部有效。|
|异常前后 Trace|通过。104 秒测试包含完整的前 60 秒和后 30 秒。每个话题窗口内 13502 条明细序号连续，窗口外恢复抽样。验证补写、合并触发、去重和跨设备隔离。|
|回放与界面|通过。26 项 CTest 和三项 Chromium 测试通过。监控页显示缓存、补写、队列与分钟分组。ROS 2 时延页显示实际的明细保留间隔。|

本轮未改变探索算法、里程计超时或急停参数，未开展实际小车行驶验证。整车超时根因仍需在同等业务负载下单独复测。
