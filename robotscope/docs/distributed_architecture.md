# RobotScope 分布式架构与源码审查

审查基线为 optimization 的 `c6c4c1a`。原有 Local 已经是多进程系统。此次把服务进程的运行位置、采集成本、断线语义和部署入口明确下来。没有重写导航、定位、控制或识别算法。

## 迁移决策

|路径|原有实现与成本|现行 Remote 默认行为|
|---|---|---|
|scripts/run、server/app.py|Local 组合 Agent、Receiver、Python Server，板端同时承担 Python、写库和 HTTP。可手工搭 Remote|PC 只启动 Server，板只启动 Agent 和选配的 Observer。管理器独立检查就绪、记录子 PID，二者不互相启动|
|src/collectors、adapters/rk3576|已有 /proc 增量、进程发现和硬件间隔，线程、socket 表和热区等扫描仍有重复工作|分项时钟，按 PID 和 start_ticks 校验，缓存附采样时间或年龄。关键 PID 每个基础周期检查。Lite 不扫任务明细和 socket 表|
|adapters/ros2|原生已支持识别话题、事件、紧凑回调和显式相机，仍有图遍历、反序列化和窗口排序成本|按白名单和 QoS 建订阅，图缓存，过载取消非关键订阅。远端上送至多 120 个推理耗时，Hub 完成分位计算。保留产生速率、掉线判断及输入校验所需的小窗口|
|tracing.py、trace.hpp|已有原始单调时间、因果 ID、有界探针和独立 Trace 通道，每次转发还要逐包写入和固定休眠|Python 无事件阻塞等待。源格式不变，Agent 原样成批转发，控制类只读选定标记，PC 解码并去重、重建|
|client、wire、receiver|已有 TCP 长连接、心跳、压缩协商和重连，普通 FIFO 满时告警也可能被冲掉|普通快照限龄，故障独立配额。Trace 按时间、字节、帧数合批。分层记录溢出、过期、重试、序列缺口|
|server/history、traces、profiler|原有集中重建、WAL、故障窗口、保留和多维筛选可复用|这些计算随 Server 放在 PC，增加事件时间索引、写队列保护和链路质量明细，不另建第二套统计|
|dashboard、preview、capture|已有历史、增量推送、可见性控制、预览租约与独立录制|保留导航和统计定义，减少后台页查询，显示丢弃及降级。预览和录制由 PC 按需加入 DDS。同尺寸 JPEG 可直通。录制不走普通遥测|

## 架构

```mermaid
flowchart LR
  subgraph RK3576
    Biz[YOLO / 定位 / 导航 / 控制] -->|已有状态| ROS[ROS 2 DDS]
    ROS -->|可选白名单| Observer[Observer]
    Observer -->|原子替换快照| Agent
    Kernel[proc / sysfs / 可选 NPU 快照] --> Agent[Edge Agent]
    Biz -->|有界探针| UDS[本机抽象域数据报]
    Observer --> UDS
    UDS --> Agent
  end
  subgraph PC
    RX[Receiver] --> Hub[校验、关联、去重]
    Hub --> DB[(SQLite WAL)]
    DB --> API[历史 / Profiler / 故障查询]
    Hub --> API
    API --> UI[浏览器]
    PV[预览] --> API
    REC[录制] --> Files[rosbag2 / 清单 / 导出]
  end
  Agent -->|RSCP 普通与 Trace 双 TCP 可走 SSH| RX
  ROS -.独立 DDS 网络.-> PV
  ROS -.独立 DDS 网络.-> REC
```

## 一帧的数据流

```mermaid
sequenceDiagram
  participant B as 业务线程
  participant P as 探针工作线程
  participant A as 板端 Agent
  participant R as PC Receiver
  participant W as Hub / Writer
  participant H as Dashboard
  B->>B: 单调时间与 trace_id / span_id
  B-)P: 尝试入队 满则计数
  P-)A: 非阻塞同 UID 数据报
  A->>R: 多个原有帧加一个 Ping
  R-->>A: Pong 表示前序帧已解析
  R-)W: 有界传递
  W->>W: 分会话校验父子关系、批量提交
  H->>W: 查询设备、实例、任务及时间窗口
  W-->>H: 耗时分布、有效数、异常与不完整链路
```

一次连接独占一个序列空间。重连沿用同一 Agent 实例和原序号。业务进程重启使用新进程实例。按设备和实例维护最近 512 个传输序号，近期迟到可修正缺口，重复重发再由 Span 唯一身份兜底。Receiver 重启、首尾整批消失、首包之前和超出窗口的乱序可能没有精确计数。告警与 Trace 的 Pong 仅确认协议处理，不能证明 SQLite 已提交。详见[协议](trace_protocol.md)。

## 线程与故障边界

```mermaid
flowchart TB
  subgraph 业务进程
    M[原控制或推理线程] --> Q[原有有界事件队列]
    Q --> P[探针发送线程]
  end
  subgraph 独立板端进程
    S[监督进程等待子进程及信号] -.-> T[Agent 主采样线程]
    S -.-> O[Observer 的 ROS 执行器]
    O -->|运行目录| T
    T --> F[告警队列和普通队列]
    F --> C[发送线程 条件变量和心跳]
    P -->|UDS| E[Trace 线程 poll / sendmsg]
    T -->|原子压力级别| E
  end
  subgraph PC进程
    C --> RX[Receiver 连接处理与输出线程]
    E --> RX
    RX --> H[Server 读入和 Hub]
    H --> W[独立 SQLite Writer]
    H --> R[HTTP 查询及 SSE]
  end
```

- 业务路径只保持原探针的轻量计时和尝试入队。锁、计时、Python 调度和 DDS 仍有成本。没有增加网络、落盘或等待确认的业务调用。进程之间没有共同的业务锁。
- Agent 用稳态时钟定期采集，错过周期后跳过追赶。信号用 eventfd 唤醒，普通空队列等到下一次心跳或新数据。监护进程通过信号管道等待，不扫描系统进程树。多生产者场景继续使用受互斥锁保护的队列。
- PC 不可用时连接尝试从 100 ms 退避到 3 s。一般数据旧值可淘汰。故障留在独立有界队列和本机最新故障摘要，仍可能在长时间掉线或进程崩溃时丢失。Standalone 只保留本机最新快照和故障摘要，停机后不承诺持久化或自动补历史。
- 探针每进程最多 2048 项。内核数据报容量由系统限制，用户态 Trace 留一批和一个跨批帧。Lite 普通 8 帧、告警 8 帧、发送中最多另 1 帧，体积各不超过 512 KiB。摘要最多 8 条，每条事件文本截到 2048 字节。Receiver 与 Writer 的上限另计。队列容量不能当作进程 RSS 的硬上限，硬限需启用可用的 cgroup。
- 老库和老客户端的缺失字段保持未知。单设备耗时一律采用源端同一单调时钟。跨设备可凭显式因果 ID 关联，不能相减两个单调时间。仅在有校时、偏移和误差界时解释跨机单向时延，详见[时钟规则](clock_sync.md)。接收时间用于定位回放和网络健康。
- 历史链路的完整性根据预期阶段及父子关系判定。缺根、缺父、重复冲突或缺必需阶段应查具体任务。完全消失的任务无法通过剩余 Span 逐个还原。探针丢事件、通道缺帧、写库丢批及窗口中不完整 Trace 的单位不同，不能累加为丢包率。

## 为什么保留原协议

固定四字段结构不能无损表示多实例、父子关系、阶段属性、时钟来源和错误状态。既有 schema 2 能压缩高频无关联的回调，完整业务段保留 schema 1 JSON。复用已有协商、最大长度和校验，避免双协议维护。没有测得足以引入共享内存、无锁队列、增量快照、MessagePack、CBOR、Protobuf 或新内核通道的收益。内核卸载边界及实测见[性能说明](performance_optimization.md)。
