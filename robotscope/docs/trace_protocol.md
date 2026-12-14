# Trace 协议、存储和 HTTP 查询

入口代码在 [Python 探针](../tracing.py)、[C++ 探针](../include/robotscope/trace.hpp)、[转发线程](../src/transport/trace.cpp)、[接收端](../src/transport/receiver.cpp)、[重建器](../server/traces.py) 和 [路由](../server/app.py)。

## 兼容和背压

- RSCP 帧头仍为网络字节序 20 字节，依次为魔数 `RSCP`、版本 1 和类型各 16 位、32 位长度、64 位序号。旧类型 Hello、Sample、Ping、Pong、Bye 取 1 到 5。类型 6 是 Trace。帧体最大 512 KiB。
- Trace 连接单独 Hello，声明 `channel=trace`，与该 Agent 共用设备和启动实例。普通采样序号、心跳和连接事件不会被探针批次占用。旧接收器无法识别类型 6，滚动升级中需暂时关闭逐帧采集。
- Hello 声明 `codec=zlib-1` 且 Pong 回显才允许压缩。达到 compress_min（默认 1024 字节，Lite 为 4096）且压缩后更小才发送零字节前缀和压缩体。上限在解压后再次检查。接收端可从 Hello 恢复会话内不变的元数据。无协商时继续使用普通 JSON。
- 探针使用进程内 2048 项队列，后台线程通常每 50 ms 排空一批，C++ 最多 48 项、Python 64 项。非阻塞 Linux 抽象域数据报最大 48 KiB，Agent 通过 SCM_CREDENTIALS 校验发送者 UID，按 poll 等待，默认 100 ms、65536 字节或 16 帧任一满足就用 sendmsg 发送。每批末尾附加标准 20 字节 Ping，未确认时重连沿用原帧序号和 Span ID。batch_bytes 包含数据帧头，不含末尾的 Ping。保留一批和一个跨批帧。默认超过 5 秒的积压批丢弃。内核支持 SO_TIMESTAMPNS 时额外剔除陈旧本机数据报，墙钟跳变可能影响此项限龄，不参与业务耗时。发送失败、超长、队列饱和时可能丢失。下一次成功上报才可观察到之前的探针丢弃。
- 服务端普通写队列上限 256 项及 12 MiB，追踪队列 64 批及 4 MiB。单项过大拒收。普通队列优先淘汰非关键条目，Trace 在独立队列内按容量淘汰。队列丢弃、探针丢弃、主动抽样和缺失父段有各自口径。服务端不会给每个 Span 发 SSE。

- 传输层 TCP 校验、魔数、版本、类型、长度、可选 zlib 校验和应用字段校验共同限制误帧。它们没有提供身份鉴别和加密。心跳回显确认前序数据被协议解析，Receiver 输出队列和 PC 存储仍可独立丢弃。
- /api/profile 的 integrity 分别返回筛选窗口内的 traces、complete、incomplete、unknown，以及最近快照中的 losses。producer_spans、agent_frames、transport_frames、receiver_frames、storage_batches 单位不同，累计计数可能有重叠。最近 512 个序号用于重发去重和迟到修正，不能据此保证首尾无丢失。旧记录缺少计数时显示未知。

## 数据字段

|对象|字段与限制|
|---|---|
|批次|`schema_version=1`，`process_instance_id`，累计 `dropped`，`depth`、`capacity`，`spans` 含 1 至 128 个区间|
|紧凑回调批次|`schema_version=2`，同一组元数据，32 字符进程 ID。`callbacks` 非空，与常规 `spans` 合计最多 128 项。RSCP 帧头版本仍为 1|
|身份|`trace_id` 标记一帧或任务，`span_id` 标记其中一次操作，`parent_span_id` 可为空。`sequence` 是业务序号，`thread_id` 是线程号|
|分类|`pipeline`、`stage`、`status`。标识和状态为非空可打印字符串，最长 160 字符|
|时间|`clock_domain=monotonic`，`start_ns`、`end_ns`、`duration_ns` 为非负整数，时长必须等于结束减开始。跨机规则见[时钟处理](clock_sync.md)|
|属性|`attributes` 最多 64 个标量，允许有限数字、布尔、文本和 null。模型、后端、话题和运行批次在此记录|
|入库身份|服务端补充 `session_id`、`device_id`、`agent_instance`、`process_instance_id` 和 `received_ms`。从接收时间筛选，阶段耗时用源单调时间计算|

视觉结果在启用追踪时增加 `trace_id`、`parent_span_id` 和 `trace_clock`，原话题类型和业务字段保留。重建先按 ID 找父子，再检查缺父、声明的预期阶段、重复 ID 和环。`complete` 表示已声明的关系足够，不保证已观测所有硬件环节。不同设备分别对齐起点。没有因果 ID 时禁止按相近时间拼接任务。

### 紧凑传感器回调

先更新服务端，再为 ROS 观察器启用 `--compact-callbacks`。配套的 `scripts/trace record` 已启用该参数。直接运行 `scripts/run ros` 默认继续发送第 1 版批次。旧服务端不能解析第 2 版批次，升级期间应保留原格式。

每条 `callbacks` 记录依次包含 `serial, topic, sequence, thread_id, start_ns, end_ns, interval_ms, jitter_ms, data_age_ms, header_clock`。只有独立传感器回调能进入此格式。服务端校验字段、恢复原始测量，以进程标识的前后半段分别加上 16 位十六进制序号生成 Trace ID 和 Span ID。相同批次重发保持相同标识。业务关联、父子关系、错误段使用原有完整字段。入库明细和查询 API 沿用原有结构。

## SQLite

同一 Writer 批事务写入，WAL 与 FULL 同步。现有 `sessions/devices/records/events/incidents/incident_records` 保留。按会话外键联动回收。

|新表|用途|
|---|---|
|`profile_settings`|每个配置过的会话一份 JSON，保留采样与告警配置|
|`spans`|会话、设备、启动实例、进程实例、Trace、Span 联合唯一。按实例时间窗和同会话 Trace 建索引，重复插入忽略|
|`trace_minutes`|按接收分钟、工作负载及阶段聚合条数、总纳秒、峰值。保留最新 24000 个分组行，不能反推精确分位数|
|`trace_guards`|已有故障窗口的证据保护区间，裁剪时跳过|

普通追踪入队前先按分钟和工作负载合并统计。写线程在同一事务内先建立故障保护区，再批量插入明细、合并统计和按需清理。采集过程中按实际插入和删除行数维护计数，打开或重开连接时从库中恢复。WAL 保持 `synchronous=FULL`，自动检查点目标为配额的 1/16，最大 8 MiB。异常前明细使用独立的有界队列，每批最多 512 条，最多 128 批。补写沿用原始接收时间，不重复更新分钟统计。

单条查询可见的数据取决于落库、采样和留存。明细按条数周期回收，告警保护区、当前批和长读事务可使瞬时占用超过目标。去重缓存只覆盖最近 16384 个事件身份，极晚的跨窗口重发可能影响聚合。原事件告警仍由故障记录器合并。[升级与回滚](v3_architecture.md#升级与回滚)

## 只读 API

旧接口及英文字段保留，`/api/status` 报告版本 `3.0`。使用 `GET`，查询参数需 URL 编码。时延接口必须指定 `session`、`device`、`instance`，可用 `from`、`to` 指定接收时间毫秒的闭区间。无追踪表时返回空列表或无分组，不写历史库。

|路径|作用与返回|
|---|---|
|`/api/status`、`/api/sessions`、`/api/devices?session=…`|运行状态、会话列表、设备与启动实例。实时 `storage` 含写入时间、追踪来源和丢批计数|
|`/api/metrics`|`metrics` 字典和 `aliases`，单位、中文名、公式、来源和检查建议|
|`/api/profile`|可选 `view` 为逗号分隔的 pipeline，`group` 为返回的组 ID，`metric` 为注册 ID。`groups` 包含统计和比例，`points` 为趋势，`tail` 为异常候选，`normal` 为中位参考，`lines` 为同单位对照。`context` 支持 ros、resource、control、monitor|
|`/api/traces`|可选 `process`、`pipeline`、`trace`、`limit`，默认 2000、最多 20000 段。指定 Trace 时返回重建对象。`linked=1` 在确认所选实例具有该 Trace 后查同会话关联端。`evidence=1` 和 `span` 请求资源证据|
|`/api/trace-minutes`|最多 1000 个分钟分组，首尾按所在完整分钟读取。监控页取最近 64 个|
|`/api/events`、`/api/incidents`、`/api/incident`|沿用原事件和窗口，触发引用含实际 Trace、Span 或空值。详情传入 `id`|
|`/api/lab`|列出指定目录的实验，传列表中的 `id` 读取原始值与统计。目录之外的路径被拒绝|
|`/api/distribution`|旧快照统计仍保留 P50、P95、P99、样本均值和连续区间加权均值。支持原短名|

在已有回放服务上查询第一条有数据的记录及其关联阶段。会话和设备标识来自该库，不需要手填。

```bash
python3 - <<'PY'
import json, sqlite3, urllib.parse, urllib.request
from contextlib import closing
db = "robotscope/data/v3-acceptance-20261213/vision.sqlite"
with closing(sqlite3.connect("file:" + db + "?mode=ro", uri=True)) as conn:
    sid, dev, inst = conn.execute("SELECT session,device,instance FROM spans LIMIT 1").fetchone()
def get(endpoint, **extra):
    args = dict(session=sid, device=dev, instance=inst, **extra)
    url = "http://127.0.0.1:9410/api/" + endpoint + "?" + urllib.parse.urlencode(args)
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)
result = get("profile", view="vision")
if result.get("tail"):
    hit = result["tail"][0]
    chain = get("traces", trace=hit["trace"], linked=1, evidence=1, span=hit["span"])
    print(hit["trace"], chain["complete"], len(chain["spans"]))
PY
```
