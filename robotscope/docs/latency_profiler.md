# 用全链路时延分析定位瓶颈

[启动服务](v3_architecture.md) · [指标源码](../server/metrics.py) · [中文说明](../server/metric_zh.py) · [真实截图](screenshots/stats.png)

## 从异常到复测

1. 在“性能分析 → 全链路时延分析”选会话、设备实例、时间范围。先看时延总览的分析对象和预算。未配置时不判断超限。
2. 查看均值、P50、P95、P99、最大观测值、超限率和有效样本数。P95 表示按值升序排列后至少覆盖 95% 样本的边界。点击问号看公式、来源、窗口、样本量、预算、异常原因及检查建议。
3. 在趋势图叠加同单位指标，缩放可疑区间。实时分析按约 2 秒的时间桶去重查询，暂停冻结展示。历史模式支持单步、调速和定位。总览的健康表可切换对象。
4. 点击尾部标记或慢帧列表的 Trace ID。尾部包含 P95 及以上和预算超限的候选，最多 50 条。尾部最高的观测不一定发生了故障。
5. 在[逐帧瀑布](screenshots/waterfall.png)核对序号、父子段、线程和区间。可按完整 Trace ID 搜索。每个设备实例单独对齐，父段包含子段，重叠时间不能相加。
6. 对照同组 P50 所在任务，逐阶段检查绝对变化和相对变化。参考任务也可能超预算。缺失阶段不能当作零耗时。
7. 查看[系统调度](screenshots/correlation.png)和[控制实时性](screenshots/control.png)。时间线的线程区间包括等待，资源曲线只是采样快照。相近时间且同实例的 CPU、NPU、网络、队列及同号线程供关联检查。
8. [诊断面板](screenshots/diagnosis.png)区分事实、疑似原因、已验证根因。当前没有自动认定根因的路径。先提出可检验的解释，再控制输入复测。
9. 点击“查看故障黑匣子”打开相应窗口。没有命中时检查同一时刻的事件。故障记录中有标识时可以反向展开关联链路。
10. 跳转“实验与性能对比”，选择同输入、同模型和同采样条件的归档，查看原始观测、丢帧、占用和统计，再[导出中文实验报告](screenshots/lab.png)。

**本机示例**。本次短回放中，第 30 帧从图像回调到发布返回约 231.0001 ms，其中排队 120.7246 ms，参考第 13 帧排队 5.279 ms。推理调用在这组比较中变短。先查图像输入节奏、限速、覆盖和工作线程等待，再用同输入的受控实验检查。仅凭这两帧不能确定 CPU 争用或 NPU 性能问题。

## 指标边界

|页签|解释|
|---|---|
|时延总览|按实际工作负载独立统计。没有共同 Trace ID 的视觉、规划和控制任务不能串成一个虚构的端到端数字|
|视觉推理时延|本机端到端为回调到达至发布返回，包含排队、解码、前处理、推理、后处理和实际记录的其他阶段。RKNN 或 ONNX 同步调用包括接口开销。JPEG 预览独立统计|
|ROS 2 通信时延|接收间隔、抖动、回调、序号缺口与匹配消息的发布至回调。数据龄期、网络传输和回调等待分开解释，见[时钟](clock_sync.md)|
|运动规划时延|地图更新、足迹膨胀、目标选择、距离场、A*、路径生成和工作线程按实际执行分支采集。膨胀包含证据应用，不能解释为纯膨胀内核耗时|
|控制实时性|周期为相邻开始时刻差，误差为实际周期减目标周期。执行超周期、周期超目标和完成晚于绝对截止时间分别统计。无预期释放时刻时调度延迟未知。与规划重叠只说明同时发生|
|系统调度分析|CPU 为中央处理器，GPU 为图形处理器，NPU 为神经网络处理器。占用、温度、频率、压力、队列与线程区间用于查找相关性|
|链路追踪|Trace ID 为一次业务操作的标识，Span 为实际记录的阶段区间。原始记录保留设备和 API 的英文字段|
|监控自身开销|采集时间、心跳、队列、Trace 字节和丢弃、服务端处理及写入耗时。历史仅展示已存字段，分钟聚合不参与明细分位数计算|

有效数值排除空值和非有限值，不补零。近秩分位数取第 ⌈n × p⌉ 项，标准差采用总体方差。少于 100 条显示“样本量不足，分位数可信度有限”，P99.9 至少需要 1000 条。直方图用 16 个等宽区间，累积分布按实际条数归一化。每次分析最多 6000 个最近阶段和 48 个工作负载分组。超出时提示截取，趋势最多约 320 点，保留桶首尾和极值。分位数采用截取后、绘制前的有效值。

## 配置预算、采样与告警

用 `--latency-config` 指向 JSON。默认无通用时延限值。控制执行和周期在窗口内仅有一种实际目标周期时可沿用该值。配置预算优先。回放指定预算只改变分析口径，保留其他历史预算与原采样元数据，不回写告警。

以下配置使用本机实验临时目录，按 Trace ID 约保留十分之一的明细并在异常时加采。生产预算由业务配置提供。设置环境变量 `VISION_E2E_BUDGET_MS` 后可一并写入实际预算，省略则保持未配置。

```bash
config_dir=$(mktemp -d)
python3 - "$config_dir/latency.json" <<'PY'
import json, os, sys
from pathlib import Path
settings = dict(detail_every=10, burst_ms=10000, budgets_ms={}, rules={})
if os.environ.get("VISION_E2E_BUDGET_MS"):
    settings["budgets_ms"]["vision.local_e2e_ms"] = float(os.environ["VISION_E2E_BUDGET_MS"])
    settings["rules"]["vision_latency_spike"] = dict(mode="p99", window=100, consecutive=2, recovery=3)
Path(sys.argv[1]).write_text(json.dumps(settings))
PY
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v3" ROBOTSCOPE_TRACE="rs-$UID-v3"
robotscope/scripts/run local --db "$config_dir/session.sqlite" --latency-config "$config_dir/latency.json"
```

- `budgets_ms` 使用毫秒类型的注册 ID 和正有限数。超限为严格大于，控制周期误差用绝对值。视觉相对截止预算由 `vision.local_e2e_ms` 提供，精确控制截止期只统计携带判定依据的周期。
- `detail_every` 为 1 至 10000，默认 1。`burst_ms` 为 0 至 600000，默认 10000。临时缓冲最多 64 条链路，每条最多 32 段。抽样和异常加采会改变明细分布，不能用它推断全量分位数。`max_spans` 可配置 256 至 500000，默认按库配额估算，上限 80000。
- `rules` 的键见下表。`mode` 可选 threshold、p99、baseline。数值阈值来自 `threshold` 或业务预算。P99 需至少 100 项窗口。基线用前窗均值乘 `factor`，倍数须大于 1，偏离期间不加入高值。条件型规则默认按非零判断。
- 规则可指定 `enabled`、`level`（WARN 或 ERROR）、`window`（1 至 2048，默认 100）、`consecutive` 和 `recovery`（1 至 10000，默认 1）、`cooldown_ms`（0 至 86400000，默认 30000）。仅状态切换产生事件，恢复使用 `latency_recovered`。最近 512 组规则状态有界保存。
- 触发时保存已收到的快照和关联 Trace 引用。缺失原始日志、探针尚未启用、记录已淘汰或队列满时，证据可能不完整。

|规则|判据|
|---|---|
|`vision_latency_spike`、`inference_latency_high`、`queue_wait_high`|本机视觉端到端、模型调用、图像排队|
|`control_deadline_miss`、`control_jitter_high`|可判定的控制超期、周期误差绝对值|
|`planning_timeout`、`sensor_stale`|规划执行耗时、实际观测的传感器过期标记|
|`dds_latency_high`、`clock_sync_invalid`|有匹配发布段的本实例回调时延、观察器报告的失同步|
|`trace_buffer_overflow`、`agent_overhead_high`|生产端累计丢失增量、Agent 采集耗时|

## 排查没有数据的情况

- “暂无有效样本”时，核对设备、会话时间、业务输入、探针与 Agent 的启动环境和本机通道。旧库可查快照。
- “跨设备时延不可用”时，检查双端时钟源和误差。不得用接收墙钟代替。
- “链路不完整”时，检查根段、父段、预期阶段、抽样和丢失计数。切换完整会话后再查 Trace ID。
- 若存储进入降级状态，先看容量和历史写入者，再查 `/api/status` 的待写队列和丢批。实时画面有数据并不能保证所有记录都已持久化。
