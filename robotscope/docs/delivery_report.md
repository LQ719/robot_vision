# RobotScope 分布式低开销改造交付报告

2026-12-14，optimization，基线 `c6c4c1a`。交付为当前工作区源码、配置、脚本、证据和文档。未提交、推送或改动系统配置。请直接跳转到[两端首次操作步骤](#修改完成后我应该怎么操作)。

**结论**　推荐日常先用 Remote Lite。三轮板上固定图像对照中，板端监控进程组的单核 CPU 中位数从旧 Remote 的 9.20% 降到 6.80%，低于旧版但仍超出 5% 目标。峰值 RSS 中位数增加 11.59 MiB。Lite 业务 FPS、P99 均在本轮建议范围内。录制组的一轮 P99 增幅超标且有 DDS 报失。尚不能签署现场无干扰、完整无损录制、双机部署或 24 小时稳定性验收。

## 1. 原有架构与问题

审查覆盖 Linux/RK3576 采集器、C++ Agent、探针、TCP、Observer、预览、录制、Server、故障和历史引擎、Dashboard、既有部署与性能记录。原系统已经具备 Agent/Receiver 分离、分支采样、异步探针、WAL、压缩协商、心跳、重连和有界队列，可以直接复用。主要成本出现在同机运行整套服务、较频繁的任务与网络扫描、端点发现、订阅回调、每包写入和重复排序上。普通数据和故障的淘汰优先级不够明确，完整远端部署需手工组合多个脚本。

Git 初查时 robotscope 干净。原有两份最新轨迹/房间图片修改及一处未跟踪的失败任务目录都在 ros2_ws/exploration_runs，已原样保留。没有改动 vision、导航、定位、控制算法或其调度参数。

## 2. 交付架构、选型和实际功能

```mermaid
flowchart LR
  A[板端业务] -->|同机单调时钟 / 原探针| B[有界队列及非阻塞 UDS]
  A -->|已有消息| C[可选白名单 Observer]
  C --> D[板端 Edge Agent]
  B --> D
  K[proc / sysfs] --> D
  D -->|独立遥测与 Trace 流| E[PC Receiver]
  E --> F[Hub 去重、故障关联]
  F --> G[(SQLite WAL)]
  G --> H[Profiler / 聚合 / 导出]
  F --> I[HTTP / SSE / 原 Dashboard]
  H --> I
  A -.独立 DDS.-> J[PC 预览与 Recording]
  J --> I
```

- **板端**　采用可配置基础周期和独立倍率，缓存 PID 实例、任务与硬件信息。Lite 正常时每秒读 CPU、内存和关键进程状态，进程 CPU/RSS 和网络 2 秒，GPU/NPU 3 秒，热区 5 秒，FD 与全局发现 30 秒。线程、socket 详情关闭。默认关闭原始相机、雷达、IMU、TF、里程计和指令订阅。Observer 可按策略和压力改变订阅，保留必要事件、计数、状态和真实时间戳。
- **PC**　Server 管理 Receiver、Hub、SQLite、预览租约及 API。现有 Trace 重建、分位数、分布、预算、异常、故障窗口、历史和导出随部署移至 PC。新增远端推理窗口分位计算、事件时间索引和完整性字段。原界面导航保持，补充有效样本、链路缺失、丢弃及降级信息。没有自动将旧任务归档跨机同步。
- **传输**　复用 RSCP v1 双 TCP，网络字节序 20 字节头，长度、类型、版本、序号和身份校验，最大 512 KiB。Trace 连接合批使用 sendmsg，循环处理部分写入，默认 100 ms、64 KiB、16 帧择先，附带 Ping 确认。断线指数退避，带限龄和追赶间隔。重复批次保持 ID，最近序号可去重并修正迟到缺口。压缩必须协商成功且实际变小，Lite 默认门槛 4096 字节。
- **边界**　源探针每进程上限 2048 项，板端 Lite 普通与告警各 8 帧，加一个发送中帧。本机故障摘要最多 8 条。Trace 在内核有界数据报外保留一批加一帧。PC 分队列写入，原 WAL、FULL、分段、故障恢复和留存机制保留。故障优先重试到 Pong，但协议应答和数据库持久化是两个阶段。长时间失联、进程崩溃或队列耗尽可丢，指标分层披露。Standalone 不建 TCP 或 Trace 通道，不承诺补历史。
- **压力保护**　NORMAL、CAUTION、THROTTLED、MINIMAL 四级，连续触发、阈值滞回和最短驻留。低优先级监控、可选小核亲和及 systemd 用户级预算。Diagnostic 受管入口限时并设置 CPU 秒数上限。原始录制由 PC 单独进程处理，具有分段、配额、磁盘预留和校验。只在受控环境手工开启侵入式工具。
- **时间与可信度**　业务耗时按同源 monotonic 计算。PC 到达时间用于回放、故障定位和通道健康。跨设备需显式 ID、校时和误差界。没有源字段时保留未知。保留旧有全链路均值、分位、最大值、超期、趋势、直方图、累计分布、异常、阶段、ROS 消息、瓶颈、Trace ID、历史及筛选功能。
- **驱动**　本机 eth0 报告 st_gmac、512 项 RX/TX 环、SG、checksum、TSO、GSO、GRO，NAPI 有活动记录。[网卡证据](evidence/edge/nic.txt)说明能力。物理 TCP 可以利用 Linux 驱动 DMA，本机回环没有验证物理 DMA。未开发新驱动或修改 IRQ。共享内存、无锁队列、二进制改版、增量和零拷贝没有明确净收益证据，保留原架构。

更多依赖、数据流、线程及失败边界见[架构审查](distributed_architecture.md)、[协议](trace_protocol.md)与[性能说明](performance_optimization.md)。

## 3. 文件清单

路径均相对 robotscope。没有删除文件。原生构建、临时库及交付压缩包均不进入源码清单。板端 build-edge 中另有 robotscope-edge-src.tar.gz、robotscope-edge.patch、两份 edge-*-demo.sqlite 和 edge-measurements.tar.gz。最后一个文件保留测量窗口的逐帧耗时、低频进程采样和原始摘要，不包含相机图像或模型。

### 修改的 36 个文件

|文件|变更|
|---|---|
|CMakeLists.txt|将 edge 集成回归纳入 CTest|
|README.md|增加分布式入口、选型与实测链接，澄清旧部署示例|
|adapters/rk3576/hardware.cpp|分开热区和加速器刷新，重新发现调试接口|
|adapters/ros2/adapter.py|话题策略、订阅管理、图预热与缓存、负载统计、远端分位窗口|
|adapters/ros2/preview.py|压缩图像在尺寸允许时直接复用，避免重复编码|
|capture/record.py|录制写者与 ROS 节点就绪后回传启动确认|
|dashboard/app.js|页面可见性与刷新调度|
|dashboard/pages/latency.js|显示样本可信度、完整性和各级丢失|
|dashboard/pages/process.js|区分关闭线程详情与缓存年龄|
|dashboard/pages/workbench.js|展示保护级别、队列、Trace 批次及 Observer 负载|
|docs/performance_optimization.md|新旧对照、局限、驱动证据与压力策略|
|docs/trace_protocol.md|更新组批、确认、完整性与限龄说明|
|include/robotscope/collectors.hpp|声明分项采集接口及缓存状态|
|include/robotscope/common.hpp|调度、阈值、保护、队列和事件唤醒配置|
|include/robotscope/queue.hpp|独立告警容量、优先出队、接收端保护淘汰|
|include/robotscope/wire.hpp|扩展帧属性、批量传输与通道统计接口|
|scripts/benchmark.py|复用固定图检测服务、预热与采样钩子，保留旧入口|
|scripts/collection.py|向录制器传递内部就绪描述符|
|scripts/diagnose.py|为侵入式采样增加安全停止确认|
|scripts/run|档位、部署、后台、检查、benchmark、兼容入口|
|server/app.py|配置文件、私网白名单、预览保护与参数校验|
|server/history.py|有界写队列优先保留关键记录并统计丢弃|
|server/hub.py|接收序号窗口、重复与乱序、远端分位、故障优先及预览门控|
|server/profiler.py|按筛选窗口计算关系完整性，分开显示累计丢失|
|server/traces.py|增加会话、设备、实例、事件起点联合索引|
|src/collectors/network.cpp|分离接口和 socket 扫描，记录时间|
|src/collectors/process.cpp|轻量存活检查、PID 重用、CPU 与任务明细分频、限时深采|
|src/collectors/system.cpp|拆分 CPU/PSI、内存和磁盘采样，读取可用降频计数|
|src/core/agent.cpp|多周期循环、硬件时效、故障摘要、降级和离线模式|
|src/core/common.cpp|严格配置校验、eventfd 信号唤醒|
|src/transport/client.cpp|条件等待、限龄与追赶控制、告警确认重试|
|src/transport/receiver.cpp|源地址约束、优先保留故障，保持原帧边界|
|src/transport/trace.cpp|同 UID 数据报校验、poll、限龄、合批和重连确认|
|src/transport/wire.cpp|sendmsg 向量部分写、超时与绑定地址支持|
|tests/core.cpp|短写、队列、PID 生命周期、多周期和保护滞回测试|
|tracing.py|Python 探针空闲阻塞等待及关闭唤醒|

### 新增的 35 个文件

|文件|作用|
|---|---|
|adapters/ros2/subscriptions.py|话题允许、拒绝、优先级、QoS、图周期和压力判定|
|config/lite.json|低成本日常采集参数|
|config/standard.json|常规调试参数|
|config/diagnostic.json|受限高频采集参数|
|config/ros-lite.json|五个关键摘要及结果话题的白名单|
|config/ros-standard.json|常规 ROS 诊断和 QoS 示例|
|config/server.json|PC 回环监听、超时、留存和故障窗口|
|config/robotscope.slice|CPU、内存、IO 与任务数预算示例|
|config/robotscope.service|板端用户级 Remote 服务示例|
|include/robotscope/protection.hpp|四级状态机、压力汇总、滞回与驻留|
|scripts/check.py|只读网卡、拓扑检查与 RSCP 回显|
|scripts/edge_bench.py|七组试验、进程树采样和离线链路报告|
|scripts/manage.py|受管生命周期、就绪、锁、私有日志、pidfd 和资源隔离|
|tests/test_edge.py|十一项联测，覆盖断线、过期、重发、重复、乱序、角色与兼容|
|tests/compare_profiles.py|只读比较旧库两个时间轴的统计结果|
|docs/distributed_architecture.md|迁移决策、Mermaid 数据流和线程|
|docs/deployment_guide.md|首次安装、SSH、直连、配置和预算|
|docs/user_guide.md|主业务、看板、模式、预览、录制、导出和退出|
|docs/benchmark_guide.md|对照命令、统计口径和 24 小时验证方法|
|docs/troubleshooting.md|十三类故障与恢复|
|docs/migration_guide.md|旧库一致性备份、旧协议和 Local 回滚|
|docs/delivery_report.md|本报告和从零启动章节|
|docs/evidence/edge/trial.json|较早构建的 15 秒七组试跑|
|docs/evidence/edge/final.json|主测七组 20 秒实测摘要|
|docs/evidence/edge/repeat.json|A/C/D 两轮 20 秒复测|
|docs/evidence/edge/smoke.json|采样器退出管理调整后 A/D/G 各 8 秒复核|
|docs/evidence/edge/control.json|隔离控制周期与执行时间|
|docs/evidence/edge/motion.json|控制和规划历史的离线重建报告|
|docs/evidence/edge/ros-150hz.json|高频模拟话题端到端计数|
|docs/evidence/edge/soak.json|短时加速压力与保留回归|
|docs/evidence/edge/verify.json|独立后台录制和校验结果|
|docs/evidence/edge/nic.txt|物理网卡与内核能力节选|
|docs/evidence/edge/profiles.txt|六个相同历史响应的 SHA-256|
|docs/evidence/edge/browser.txt|真实 Chromium 功能断言输出|
|docs/evidence/edge/tests.txt|最终 CTest 和 edge 子测试结果|
## 4. 编译、回归和真实性边界

实际平台为 LubanCat 3、RK3576、Linux 6.1.99-rk3576、aarch64、Ubuntu 22.04.5、ROS 2 Humble。新旧分别从源码独立 CMake Release 构建，使用本机已有 nlohmann_json 前缀。没有在 PC 上安装软件或调整现场网络。以源码包另解压到新目录，使用板上已编译二进制模拟接收端，验证 Server、端口回显、带 --small-cores 的 Lite、设备元数据、受管停止和四种导出。

|测试|结果与范围|
|---|---|
|[CTest](evidence/edge/tests.txt)|27 个套件通过。包含原有功能、低层部分写、队列溢出、PID 重用、滞回、故障隔离、重连、协议、录制、回放和新 edge 套件|
|edge 子测试|确认失联时告警保留、陈旧普通数据和 Trace 计数、丢 Pong 重发、乱序修正、受管 Local、Standalone、拒绝伪造 PID。十次强制重连后未见该 Agent 的 FD 或线程数持续增长。SIGINT/SIGTERM 正常退出|
|ROS 摘要|用真实 rclpy 在隔离域发布模拟 /exploration/semantic_detections。Lite 只建立该订阅，PC 收到推理 P99 和检测数，无原始检测数组。切换任务会重置推理窗口。另有[双话题 150 Hz 联测](evidence/edge/ros-150hz.json)|
|[旧库哈希](evidence/edge/profiles.txt)|motion、vision、vision-long 三份已关闭库副本各按事件及接收时间计算。仅剔除新增 integrity，旧版与新版剩余响应 SHA-256 六组完全一致|
|[Chromium](evidence/edge/browser.txt)|五组导航、十个入口和旧书签重复切换，统计、直方图、累计分布、趋势、瀑布图、故障、关联、预算、控制页、实时暂停与恢复，断言通过。重复切换后活动观察器和定时器计数未增加|
|录制及存储|受管后台录制，模拟话题在建立订阅后收到并写入 19 条，独立 [verify](evidence/edge/verify.json) 通过。G 有单独 DDS 报失。短时 [Trace 压力回归](evidence/edge/soak.json) 共 13472 段，明细限额 2048，累计数保留，停止时无积压|
|网络|默认回环和通过 eth0 私网地址绑定、来源限制、Pong 与设备标识验证。实际走同机路由，未测物理以太网、真实 PC、SSH 或 WSL2|
|控制与规划|原有已安装 exploration_node 配原 test_ros_safety，隔离 DDS 并由测试夹具提供传感器和对端，无实车运动。依据实际回调校验源时间及周期关系|

最初一次 ROS 图测试中早期端点尚无节点名，增加有限的启动预热扫描后重测通过。早期试跑发现本内核缺少 /proc/PID/task/TID/children，导致子进程漏计。已改为所有组在窗口开始时扫描一次 PPID，并检查 Agent 和 ROS 数据实际存在。该无效试跑未用于性能结论。保留[前期有效试跑](evidence/edge/trial.json)。主测后改善了测量子进程退出清理、报告错误提示，另做 [A/D/G 短复核](evidence/edge/smoke.json)。最后补充语义检测结果订阅和分任务窗口，固定图基准没有这个发布者。未把这次订阅变更描述成真实自主探索负载实测。

## 5. 性能对照与验收

同一块板运行检测服务、监控和模拟 PC 角色。输入固定，目标 15 Hz，输出上限 8 Hz，保留原始输入和模型 SHA-256。先预热 48 个结果，再测 20 秒。进程 CPU 按单核 100% 统计。B 计入同机服务，C–G 计板端监控角色，PC 角色仍在同一硬件上运行。业务 P99 取检测服务本地到达至结果的原始耗时。

|实验|Agent CPU 均 / 峰 %|板端监控均 %|业务 FPS|业务 P99 ms|观察到的完整 Trace|
|---|---:|---:|---:|---:|---:|
|A 关闭|0 / 0|0|7.938|178.424|未开启|
|B 旧 Local|4.05 / 5.01|20.30|7.959|177.866|214 / 214|
|C 旧 Remote|3.75 / 5.00|9.04|7.935|183.491|213 / 213|
|D Remote Lite|1.90 / 3.99|6.85|7.966|174.630|209 / 209|
|E Remote Standard|2.35 / 3.99|7.80|7.961|176.129|213 / 213|
|F Remote Diagnostic|6.40 / 9.03|11.50|7.953|183.323|210 / 210|
|G Lite 加 Recording|1.90 / 3.00|6.90|7.786|197.109|205 / 205|

[全部七组](evidence/edge/final.json)与[两轮复测](evidence/edge/repeat.json)支持以下判断。

|指标|本次结论|
|---|---|
|Lite 监控总 CPU|三轮中位数 C 9.198%，D 6.799%，相对下降 26.08%。其中 Agent 3.999% → 1.900%，Observer 5.297% → 4.899%。整组 3%–5% 目标未达标|
|Lite 业务干扰|A 与 D 三轮 FPS 中位数 7.938 → 7.950，P99 中位数 178.972 → 174.630 ms。D 对 C 的 P99 中位数下降 7.25%。样本不足以证明因果或长期改善|
|内存|C 与 D 峰值 RSS 中位数 58.164 → 69.758 MiB，增幅 19.93%。进程组新增监督进程。队列有上限，RSS 硬限取决于可用 cgroup|
|发送与丢失|首轮 D 末个遥测快照为 397 个 Trace 帧、187 个已确认批次，普通队列观测峰值 0。没有观察到源丢弃或序号缺口。确认批数不等于系统调用数，已收到的关系完整率不覆盖完全丢失的任务|
|Recording|G 对同轮 A，FPS 下降 1.91%，P99 增长 10.47%，时延未达标。收到 327 帧全部写入，DDS 报失 61。8 秒复核另有 28 条 DDS 报失。未达到无损验证条件|
|控制与规划|[530 个周期](evidence/edge/control.json) P95 50.289 ms、P99 51.281 ms。[7 条规划执行](evidence/edge/motion.json)均值 0.044 ms，场景很小。控制超期未提供源字段，不能填 0|
|稳定性与隔离|业务探针没有新增等待网络或 SQLite 的调用。已测短时故障、收尾和压力，没有开展长时间真实负载断电、实车或 24 小时测试|

**待验证项**　实际双机、WSL2、物理网卡 DMA 路径和 SSH 加密开销，真实地图、导航与视觉并行时的业务 P99、控制超期及可归因的 DDS 成本，长时间 RSS、FD、线程、掉线与断电恢复，实际 PC 磁盘和可靠录制。当前内核缺少部分 PSI、进程 IO、唤醒统计，未取得可信的 NPU 分核负载。未修改用户级控制器委派，CPU/IO 配额是否生效应现场读回。未测数据保留未知。后续优先定位 Observer 与录制 DDS 成本。

## 6. 日常管理、故障与回滚

- 推荐日常先启动 PC、SSH、板端 Lite，再启动启用同名 Trace 的业务。切到 Standard 查看常规详情，短时间受控测试用 Diagnostic。PC 离线而无需补传时可选 Standalone。预览和录制在 PC 分开按需启动。完整命令见下章与[日常手册](user_guide.md)。
- 网络故障从 PC 回环、SSH 监听、板端 Pong、心跳和设备身份依次排查。查看 `run status` 输出的日志，定位角色、启动时间和子进程。核对 DDS 域、QoS、白名单、设备和任务 ID。SQLite 先检查空间和只读 quick_check，保留 WAL。高负载时先停预览和录制。详见[十三类排障](troubleshooting.md)。
- 兼容旧 Local、旧记录和主要 API。Server 先升级。未支持类型 6 和紧凑回调的旧接收端暂时关闭相关探针，或运行完整旧版。新旧数据库分开，先做一致性备份。需要恢复原行为时停止当前监控，在板端从原工程根目录执行下列命令。若连程序也要回退，按[迁移和回滚](migration_guide.md)从归档原生编译旧版本，无需覆盖当前工作区。

```bash
cd ~/robot_vision
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run local --config robotscope/config/agent.json --device rk3576 --db "$PWD/robotscope/data/local-fallback.sqlite"
```

PC 直连替代 SSH 的完整命令、白名单和端口要求见[部署指南](deployment_guide.md)。实测脚本、旧库等价性和 24 小时采样见[对照指南](benchmark_guide.md)。
# 修改完成后，我应该怎么操作？

示例使用本次板端账号 cat 和已有 `~/robot_vision`，PC 用全新的 `~/robotscope-pc`。PC 可以是 Ubuntu 或 Windows 的同一个 WSL2 Ubuntu 发行版。所有命令均在 Bash 中执行。每次只执行对应终端的代码块，遇到错误先停在该步排查。两个设备最初均没有运行 RobotScope。不要同时启动旧的 trace record。首次才需要第 1–3 步，日常从第 4 步开始。

## 第 1 步　板端 B1，工程根目录，准备 Release 与分发包

已有依赖和构建的这块板可以跳过 apt。若没有系统 nlohmann_json，本工作区提供离线 CMake 前缀。确认 ip 输出中连接 PC 的板端 IPv4，并记下 SHA-256。若通过现有 SSH 登录，保留该会话。

```bash
cd ~/robot_vision
uname -m
ip -br -4 addr
sudo apt update
sudo apt install -y build-essential cmake git nlohmann-json3-dev zlib1g-dev python3 python3-pil python3-yaml python3-numpy iproute2 ethtool util-linux openssh-server
cmake -S robotscope -B robotscope/build-edge -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr"
cmake --build robotscope/build-edge -j2
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run remote --help
robotscope/scripts/run check --nic eth0
git ls-files -z --cached --others --exclude-standard -- robotscope | tar --null -T - -czf robotscope/build-edge/robotscope-edge-src.tar.gz
sha256sum robotscope/build-edge/robotscope-edge-src.tar.gz
```

这里打包的是工作区中 Git 已跟踪和新增未忽略的模块文件。交付时已生成同名包。不要从公开分支单独 clone 后假定它已经包含本地改动，也不要将板端 ARM64 可执行文件直接复制给 x86_64 PC。

## 第 2 步　PC P1，从主目录获取同版源码

请先确认 `~/robotscope-pc` 未被占用。已有相同版本源码时直接进入对应的项目根目录，跳过拷贝。第一次 SSH 登录按板端主机指纹确认目标。

```bash
cd ~
sudo apt update
sudo apt install -y build-essential cmake git nlohmann-json3-dev zlib1g-dev python3 python3-yaml python3-pil sqlite3 openssh-client curl iproute2
read -rp '输入第 1 步的板端 IPv4 ' BOARD
mkdir ~/robotscope-pc && cd ~/robotscope-pc
scp "cat@$BOARD:robot_vision/robotscope/build-edge/robotscope-edge-src.tar.gz" .
sha256sum robotscope-edge-src.tar.gz
```

校验值一致后在 P1 继续，原生构建 PC 版程序。PC 的基础监控与历史查询不依赖 ROS。

```bash
cd ~/robotscope-pc
tar -xzf robotscope-edge-src.tar.gz
uname -m
cmake -S robotscope -B robotscope/build-edge -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build robotscope/build-edge -j2
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run server --help
```

## 第 3 步　需要 ROS 功能的设备，补齐依赖

板端 B1 的 Observer 和 PC 的预览、录制才需要本段。项目已有 Humble 时先验证。Ubuntu 22.04 已配置 ROS 2 软件源而缺少模块时，再在对应设备的当前终端执行安装。仅做遥测的 PC 跳过。要运行仿真和原始识别，仍需工程原有的仿真工作区、RKNN 驱动、模型及 .venv。

```bash
sudo apt install -y ros-humble-ros-base ros-humble-common-interfaces ros-humble-rosidl-runtime-py ros-humble-rmw-fastrtps-cpp ros-humble-rosgraph-msgs ros-humble-tf2-msgs ros-humble-action-msgs ros-humble-rosbag2 ros-humble-rosbag2-py python3-numpy python3-yaml python3-pil
source /opt/ros/humble/setup.bash
python3 -c 'import rclpy, rosidl_runtime_py, sensor_msgs, rosbag2_py, yaml, PIL'
```

## 可选捷径　PC P1，先查看本次已生成的实测回放

无需启动仿真、Agent 或重新跑实验。当前板端本地交付目录已保留两份独立 SQLite 一致性备份，视觉为固定图 NPU 实测，控制为隔离测试夹具。它们含本机运行元数据，未打进源码包。已在 PC 执行第 2 步后，按需复制到新目录。

```bash
cd ~/robotscope-pc
read -rp '板端 IPv4 ' BOARD
demo="$(mktemp -d "$PWD/replay-XXXXXXXX")"
scp "cat@$BOARD:robot_vision/robotscope/build-edge/edge-vision-demo.sqlite" "$demo/"
scp "cat@$BOARD:robot_vision/robotscope/build-edge/edge-motion-demo.sqlite" "$demo/"
robotscope/scripts/run history --db "$demo/edge-vision-demo.sqlite" --port 9410
```

打开 [全链路时延](http://127.0.0.1:9410/#latency)，选择 bench。查看结束按 Ctrl+C。在同一个 P1 切换控制库，选择 local-ros-fixture，进入控制分析。再次按 Ctrl+C 释放端口，再做实时部署。

```bash
robotscope/scripts/run history --db "$demo/edge-motion-demo.sqlite" --port 9410
```

## 第 4 步　PC P1，启动 Server 并检查本机端口

```bash
cd ~/robotscope-pc
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
mkdir -p robotscope/data/preview
robotscope/scripts/run start server --server-config robotscope/config/server.json --db "$PWD/robotscope/data/edge.sqlite" --preview-root "$PWD/robotscope/data/preview"
robotscope/scripts/run status server
robotscope/scripts/run check --port 9411
curl -fsS http://127.0.0.1:9410/api/devices
```

应看到 RSCP v1 Pong。此时设备列表允许为空。PC 不用启动 agent。

## 第 5 步　PC P2，新终端，建立 SSH 隧道并保持运行

```bash
cd ~/robotscope-pc
read -rp '板端 IPv4 ' BOARD
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -R 127.0.0.1:19411:127.0.0.1:9411 "cat@$BOARD"
```

正常时终端可能没有输出。板端需要允许该账号 SSH 端口转发。PC 发起到板端的 SSH，板端连接本机 19411，接收器在 PC 本机 9411，浏览器在 PC 本机 9410。只需允许板端 SSH 服务可达。WSL2 用户在同一个发行版中运行 P1 和 P2。不要向公网开放这三个应用端口。

## 第 6 步　板端 B1，启动 Remote Lite

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-$ROS_DOMAIN_ID"
robotscope/scripts/run check --port 19411
robotscope/scripts/run start remote --profile lite --ros --npu --port 19411 --device rk3576
sleep 3
robotscope/scripts/run status remote
cat /proc/sys/kernel/random/boot_id
```

检查 state、level、heartbeats、samples_sent 和 trace_bound。state 正常时为 RUNNING，trace_bound 应为 true。只测系统时可移除 --ros。示例中的 --npu 需要已有 NPU 分核只读授权。没有授权时省略该选项，负载保留未知。若首次回显失败，先检查 P1、P2 与板端 `ss -ltnp | grep 19411`。

## 第 7 步　原业务终端 P3、B2，按需启动原仿真和探索

原业务已在运行时不要再开第二份。需要业务逐帧 Trace 时，应在业务启动前设置与 B1 相同的环境和 UID。已启动且未开探针时，先使用系统与话题摘要，等允许重启业务的窗口再按原流程操作。没有仿真工程也可使用第 11 步的独立固定图测试和历史库查看 Trace。

PC P3 在原有仿真目录执行，保持运行。

```bash
cd ~/rk3576_robot/simulation_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 launch robot_bringup simulation.launch.py
```

板端 B2 在现有工程执行。本板已有已安装的探索包。若缺少安装，先按[业务构建步骤](user_guide.md#2-启动原有业务)建立独立 install-scope，再使用该环境。不要同时启动原来的整套监控。

```bash
cd ~/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
if test -f install-scope/setup.bash; then
  source install-scope/setup.bash
elif test -f ../robotscope/build-v31/ros-install/share/autonomous_exploration/local_setup.bash; then
  source ../robotscope/build-v31/ros-install/share/autonomous_exploration/local_setup.bash
  export PYTHONPATH="$HOME/robot_vision/robotscope/build-v31/ros-install/lib/autonomous_exploration:${PYTHONPATH:-}"
else
  source install/setup.bash
fi
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-$ROS_DOMAIN_ID"
ros2 launch autonomous_exploration exploration.launch.py
```

以上启动服务。运动任务仍由操作者在确认仿真或现场安全条件后按原业务流程发起。监控不会调用运动服务。相机、规划和控制是否产生明细取决于对应业务是否执行。PC、板端的 DDS 必须另行可达，SSH 隧道只带 RSCP。

## 第 8 步　PC P1，核对来源并打开全链路分析

```bash
cd ~/robotscope-pc
curl -fsS http://127.0.0.1:9410/api/devices | python3 -m json.tool
curl -fsS 'http://127.0.0.1:9410/api/records?device=rk3576&kind=sample&limit=1' | python3 -m json.tool
robotscope/scripts/run bench report --db robotscope/data/edge.sqlite
```

PC 浏览器打开 [http://127.0.0.1:9410/#latency](http://127.0.0.1:9410/#latency)。选当前会话、rk3576 和最新实例，核对 aarch64、板型和 boot_id 与 B1 一致。看任务筛选和时间范围，先读有效样本、丢失与完整性，再看均值、P50/P95/P99、超时、趋势和分布。点击异常点查看 Trace ID、阶段瀑布图、瓶颈和故障窗口。缺 Trace 时查 B1 的 trace_bound、trace_frames、trace_discarded 和两端会话，未插桩或未执行的业务不会有样本。

## 第 9 步　可选操作，切换档位、预览和录制

板端 B1 延续第 6 步的环境。切换后需要在看板重新选择实例。使用 Standard 时执行下段。普通日常不必切换。

```bash
cd ~/robot_vision
robotscope/scripts/run stop remote
robotscope/scripts/run start remote --profile standard --device rk3576 --ros --npu --port 19411
robotscope/scripts/run status remote
```

需要短时诊断时在 B1 受控环境执行下段。30 秒后自动退出，再恢复 Lite。

```bash
cd ~/robot_vision
robotscope/scripts/run stop remote
robotscope/scripts/run diagnostic --ros --port 19411 --device rk3576 --seconds 30
robotscope/scripts/run start remote --profile lite --device rk3576 --ros --npu --port 19411
```

PC P4 预览原始相机，在该终端保持运行。确认 ros2 topic list 能显示 /camera/image_raw。切换实例后重新启动预览。网页视觉页选择原图，关闭时在 P4 按 Ctrl+C。

```bash
cd ~/robotscope-pc
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic list -t
read -r sid inst < <(sqlite3 -readonly -separator ' ' robotscope/data/edge.sqlite "SELECT session,instance FROM records WHERE session=(SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1) AND device='rk3576' AND kind='sample' ORDER BY id DESC LIMIT 1")
test -n "$inst" && robotscope/scripts/run preview --session "$sid" --device rk3576 --instance "$inst" --output "$PWD/robotscope/data/preview" --raw-topic /camera/image_raw --raw-type image --width 640 --hz 1
```

PC P5 在仿真时才用下列录制示例。先核对磁盘与话题映射。真实环境需核对 real_robot 配置。若出现业务延迟升高应先停止录制。

```bash
cd ~/robotscope-pc
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
df -h robotscope/data
ros2 topic list -t
sid="$(sqlite3 -readonly robotscope/data/edge.sqlite 'SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1')"
run_id="rec-$(date +%Y%m%d-%H%M%S)"
folder="$PWD/robotscope/data/sessions/rk3576/$run_id"
test -n "$sid" && robotscope/scripts/run start recording --robot rk3576 --session "$run_id" --mode full --environment simulation --free-mib 2048 --quota-mib 4096 --telemetry-db "$PWD/robotscope/data/edge.sqlite" --telemetry-session "$sid"
robotscope/scripts/run status recording
```

录够后在同一 P5 终端停止并校验，检查每个话题的 written、dropped、budget_dropped、dds_reported_lost。需要专家数据集时按[录制手册](user_guide.md#6-pc-录制验证及导出)准备决策话题和导出目录。

```bash
robotscope/scripts/run stop recording
robotscope/scripts/run collection verify "$folder"
python3 -m json.tool "$folder/recording.json" | head -100
```

## 第 10 步　按顺序停止监控并导出

先在 P5 停录制、P4 按 Ctrl+C 停预览。板端 B1 停监控，不会向原业务发停止指令。

```bash
cd ~/robot_vision
robotscope/scripts/run stop remote
robotscope/scripts/run stop standalone
robotscope/scripts/run status
```

PC P2 按 Ctrl+C 结束 SSH。PC P1 停 Server，再导出当前会话并打开历史。旧库和导出文件保留在 PC。

```bash
cd ~/robotscope-pc
robotscope/scripts/run stop server
robotscope/scripts/run status
db="$PWD/robotscope/data/edge.sqlite"
dir="$(mktemp -d "$PWD/robotscope/data/export-XXXXXXXX")"
robotscope/scripts/run export --db "$db" --format report --output "$dir/report.txt"
robotscope/scripts/run export --db "$db" --format csv --output "$dir/records.csv"
robotscope/scripts/run export --db "$db" --format json --output "$dir/records.json"
robotscope/scripts/run bench report --db "$db" > "$dir/trace.json"
echo "$dir"
robotscope/scripts/run history --db "$db" --port 9410
```

在原 URL 选日期与设备，回放历史和故障窗口。浏览结束在 P1 按 Ctrl+C。主业务生命周期独立，若要做下步性能测试，先由原业务操作者按既有流程安全停机。若只为本次启动了仿真，确认任务安全结束后在 B2 与 P3 分别按 Ctrl+C 退出。

## 第 11 步　板端 T1，独立复测性能并退出

这是可选的受控实验。使用当前完整仓库、现有模型和 NPU，不能在实车任务运行时并行压测。确认第 10 步已结束其他监控，209 是空闲 DDS 域。没有 B/C 基线时可用 `--groups ADE` 并移除 --old-root。不要用这些组推算旧版收益。

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge" SCOPE_BIN="$PWD/robotscope/build-edge"
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=209 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
.venv/bin/python -c 'import cv2,numpy,rclpy,rosbag2_py,rknnlite'
ctest --test-dir "$ROBOTSCOPE_BIN" --output-on-failure
exp="$(mktemp -d "$HOME/robotscope-bench-XXXXXXXX")"
git archive c6c4c1a robotscope | tar -xf - -C "$exp"
cmake -S "$exp/robotscope" -B "$exp/robotscope/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr"
cmake --build "$exp/robotscope/build" -j2
df -h "$exp"
robotscope/scripts/run bench vision --domain 209 --backend npu --groups ABCDEFG --seconds 20 --rounds 1 --seed 123 --old-root "$exp/robotscope" --out "$exp/final"
robotscope/scripts/run bench vision --domain 209 --backend npu --groups ACD --seconds 20 --rounds 2 --seed 319 --old-root "$exp/robotscope" --out "$exp/repeat"
python3 - "$exp/final/summary.json" "$exp/repeat/summary.json" <<'PY'
import json,statistics,sys
rows=[r for f in sys.argv[1:] for r in json.load(open(f))["trials"]]
print("组  板端CPU%  峰值RSS_MiB  FPS  业务P99_ms")
for group in sorted({r["group"] for r in rows}):
    print(group,*(round(statistics.median(r[k] for r in rows if r["group"]==group),3)
                  for k in ("board_monitor_cpu_pct","peak_rss_mib","received_hz","local_latency_p99")))
PY
robotscope/scripts/run bench report --db "$exp/final/1-D/history.sqlite"
echo "$exp"
robotscope/scripts/run status
```

每组由脚本启动并关闭独立进程。比较 D 与 A 的 FPS 及 P99，再比较 D 与 C 的监控 CPU 和 RSS。另查 G 的 camera_recording，不能只看写入数。需要在电脑查看本轮固定图 Trace 时，记下 T1 打印的 exp 绝对路径。PC P1 在停掉原历史服务后执行下段。

```bash
cd ~/robotscope-pc
read -rp '板端 IPv4 ' BOARD
read -rp '输入 T1 打印的 exp 绝对路径 ' EXP
dest="$(mktemp -d "$PWD/robotscope/data/bench-XXXXXXXX")"
scp "cat@$BOARD:$EXP/final/1-D/history.sqlite" "$dest/history.sqlite"
robotscope/scripts/run history --db "$dest/history.sqlite" --port 9410
```

打开 [全链路时延分析](http://127.0.0.1:9410/#latency)，这次选择测试设备 bench。查看结束后在 P1 按 Ctrl+C 正常退出。
