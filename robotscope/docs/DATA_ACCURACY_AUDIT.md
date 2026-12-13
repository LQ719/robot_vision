# RobotScope 数据准确性审计

2026-12-13 · 本地 `optimization` 分支 `1fcf564` · RK3576 鲁班猫 3 · 审计与复现，未改生产代码或部署

**结论为有条件可用。** 当前板上的 **NPU 100% 不能作为满载、单核满载或算力不足的证据**。驱动负载统计的分子和分母初始化为 1，设备状态回调未提供新的忙闲计数，通用接口持续给出 100。当前频率节点确实读到 950 MHz。历史归档可以重算一次已记录任务的时延，无法单独证明真实故障的根因，也无法据此评估整机长期可靠性。

本次执行了八个阶段。**未达到每项指标都有独立真值的验收条件**。已识别各页面和展示项，未获证据的项目保留阻塞状态。特别是物理双端、独立底盘反馈、部分异常分支和条件控件仍需验证。下列数字不按测试通过率估计。

## 1　审计总结

|计数口径|总计|已核实正确 PASS|确认错误 CONFIRMED_BUG|可疑 SUSPICIOUS|有局限 LIMITATION|未验证 BLOCKED|不适用 NOT_APPLICABLE|
|---|---:|---:|---:|---:|---:|---:|---:|
|实际公开界面展示项|631|273|20|2|124|212|0|
|扩展审计行，含注册、原始详情和专项|945|323|34|5|307|276|0|

- 浏览器在公开版抽到 2,329 处控件，含 333 个面板标题、339 个帮助入口和 1,657 处卡片、键值、表头、图形、图例与状态。按主路由和规范化名称合并得到 631 项，包含状态和标识类字段。同名不同页分开，同页重复控件保留原始位置。**293 个展示项有明确对错裁定**。判定只覆盖证据指定的实例、窗口、字段或复现条件。同名位置未自动继承通过。
- 扩展表另含 107 个注册定义、192 个末样本数值、布尔或空值路径和 15 个专项条件，合计 945 行，357 行有明确对错裁定。这里存在同一指标在不同层的多次验证，不能说成 945 个互不相同的物理指标。
- 静态扫描了 199 份受版本管理的非图片文件、37 处路由分支、788 处采集与统计代码、8,419 个 JS 表达式位置及 428 个运算或默认值模式。另有 281 个未在相应来源隔离验证的条件候选，含菜单、同名列、动态标题及部分未触发指标，全部保留 BLOCKED，未凭推断加入可见数量。跨所有配置的业务指标总数尚未证实。
- **24 个问题或限制**，按严重度为 P0 1 个、P1 8 个、P2 13 个、P3 2 个。**16 个确认错误**，分布为 P0 1 个、P1 8 个、P2 5 个、P3 2 个。另有 2 个可疑问题和 6 项能力或统计限制。一个问题可以影响多项指标。历史复查 H01–H13 独立于问题编号。
- 真机做了两次五阶段文件输入推理和一次单独连续推理，均在本机。ROS 2 运动库是安全夹具，未驱动实体机器人。5 份历史库共 20,156 个遥测样本，3 份含 3,788 条跨度。当前受审版本与历史二进制并非全部相同。公开设备 metadata 标为 2.1、Git `432ddbfbeccc-dirty`，展示服务标为 3.0。历史值的可追溯性到所存记录和文件为止。

[持续清单](audit/TASKS.md) · [机器可读汇总](audit/reverse.json) · [按页面计数](audit/coverage.tsv) · [完整血缘](audit/metrics.tsv) · [缺证项目和复核方法](audit/pending.tsv) · [问题与回归](audit/issues.tsv) · [运行方法](../audit/README.md)

## 2　全量指标审计表与反向覆盖

文末按行列出原始值、库值、接口、前端、独立对照、状态、级别和源码。推荐同时打开 [可筛选的完整表](audit/metrics.tsv)。其中还有原始单位、显示单位、字段、采集文件、协议、数据库、服务端、采样窗口、时钟、缺失处理、有效性和证据。未能定位唯一表达式时列出入口，未确认的字段和量纲不自动填入推测值。代码路径以 `robotscope/` 为基准。

|查询对象|入口|读法|
|---|---|---|
|已渲染位置|[DOM 原始记录](audit/render.tsv)、[逐位置反查](audit/reverse.tsv)|用渲染行号找页面、控件和证据。表格记录首行，动态名称归一，值以证据所指窗口为准|
|未触发路径|[静态候选](audit/conditional.tsv)、[源码位置](audit/sites.tsv)、[反查索引](audit/source-index.tsv)|源行序号连接两个文件，保留文件、行列、表达式和状态。仅同名的候选关联不能证明正确|
|定义与入口|[注册表](audit/registry.tsv)、[采集位置](audit/drivers.tsv)、[链路](audit/flows.tsv)、[高风险模式](audit/patterns.tsv)|对照单位与业务，区分直接读数、累计计数、推导和仅注册能力|
|存储与服务|[库结构](audit/schema.json)、[路由](audit/routes.tsv)、[只读检查](audit/integrity.json)、[HTTP 对照](audit/http.json)|服务起在副本，归档使用只读 SQL，原库哈希另核|
|证据边界|[源码清单](audit/sources.tsv)、[原库哈希](audit/database-sha256.json)、[页面状态](audit/views.tsv)|记录到的页面及代码位置反查均无漏行，未证明任意插件、任意动态字段、每个像素或所有未来状态|

反向检查对每个渲染控件和静态位置逐一索引，验证 20 个页面、107 个注册 ID 以及问题编号均有去向。帮助文本、标题和重复控件只保留关联，不能由代表行推定其计算正确。不同来源的原始数字未保存时写明“未取得”。用户界面中的未测、过期、未公开、不可用、真实零不可互换。

## 3　已确认问题及建议顺序

1. **P0 A01**。先阻止无效 NPU 比值参与诊断和告警。保留原始证据，分核字段、窗口、采集权限和有效性分开。禁止给旧库填入估算负载。
2. **P1 A04、A07、A22、A10**。分开事件时间与接收时间，统一当前值过期规则，里程计按话题判新鲜度，重复耗时阶段采用同一套配对逻辑。这些直接影响现场对时和诊断。
3. **P1 A05、A06、A11、A02**。统一在线和离线超限、筛选及身份检查，避免多驱动节点互相覆盖。前两项用受控边界输入复现，不能声称当前未设预算的公开页已经报错。
4. **P2 A08、A09、A12、A14、A15 和 P3 A13、A24**。修正图例与计量单位、任务证据入口、资产缺失处理和失败时的结果状态。

文末问题卡按严重度列出每项原始证据、复现条件、最小变更和回归。问题卡中的“当前”包括明确标记的隔离夹具。**本轮未应用修复**。

## 4　NPU 专项

### 4.1　来源与证据

设备为 EmbedFire LubanCat-3，内核 `6.1.99-rk3576`，RKNPU 驱动 0.9.8，运行库 2.1.0。测试进程另报告 toolkit-lite2 2.3.2、模型工具链 2.4.2 和静态形状查询警告。推理正常返回，不据此断言所有版本组合都等价。

- 本机 `/sys/class/devfreq/27700000.npu/load` 为 `100@950000000Hz`。当前及最大频率均为 950000000 Hz，支持 300、400、500、600、700、800、900、950 MHz，策略 `rknpu_ondemand`。未用频率比推算忙碌。GPU 的 `27800000.gpu` 为 `0@300000000Hz`，最大 900 MHz，策略 `simple_ondemand`。各只有一个匹配节点。见 [驱动快照及镜像摘要](audit/driver.json)。
- 本机已安装镜像的反汇编显示状态回调返回 0，不写忙闲值。初始化向偏移 968 与 976 各写 1。通用读取路径载入这两项并作 ×100 后相除。这里的零返回码是调用成功，未表示 0% 利用率。比照 Rockchip 的 [状态回调](https://github.com/rockchip-linux/kernel/blob/develop-6.1/drivers/rknpu/rknpu_devfreq.c#L29-L33)、[初始计数](https://github.com/rockchip-linux/kernel/blob/develop-6.1/drivers/rknpu/rknpu_devfreq.c#L424-L425)、[devfreq 读取](https://github.com/rockchip-linux/kernel/blob/develop-6.1/drivers/devfreq/devfreq.c#L1690-L1717) 和 [厂商逐核统计](https://github.com/rockchip-linux/kernel/blob/develop-6.1/drivers/rknpu/rknpu_debugger.c#L35-L66)。外部开发分支仅辅证，实机读数与本地镜像为主要依据。未宣称每块 RK 板均有该问题。
- `hardware.cpp:53–82` 解析首整数 100，本板文本格式本身没有把核心号或频率当百分比。但该结果不具备所需物理含义。`/sys/kernel/debug/rknpu/load` 在获准只读探针下返回 `NPU load: Core0: 0%, Core1: 0%,` 等分核文本，普通 Agent 读取受限。即使读到也只存为 `vendor_core_load`，没有均值、最大值、时间权重或逐核序列。CPU/GPU/NPU 共用的显示比例不得替代芯片定义。未将 100 改成 50。
- 硬件目录和设备名缓存 30 秒，正常硬件读取先置空值。非默认 `hardware_every` 下 Agent 另存缓存、年龄，界面未对每个子源独立做有效期核验。见 `src/core/agent.cpp:87–93`。无读权限、字段不存在和无法解析当前可能共用原因。没有证据说明 100 来自读失败回填、前端乘百、限幅或一张静态截图。

### 4.2　真机实验

隔离 ROS 域 184，只用项目图片，控制发布目标为 0、2、8、20、0 Hz。下表频率是目标，实际发布数另外计数。每个百分数是厂商读数的样本统计，非统一硬件时间窗的利用率。空闲和停止指输入源。进程及 Linux 监控仍在运行。

|阶段|秒|实际输入 / 独立结果|逐核有效读数|Core0 均值 / 峰值|Core1 峰值|devfreq 为 100 的次数|
|---|---:|---:|---:|---:|---:|---:|
|空闲|8.001|0 / 0|28|0 / 0%|0%|28|
|低频|8.001|16 / 14|26|2.654 / 4%|0%|26|
|正常|9.007|70 / 67|30|9.6 / 12%|0%|30|
|提高输入|10.003|182 / 151|34|16.824 / 20%|0%|34|
|停止|8.001|0 / 1|27|2.222 / 15%|0%|27|

停止后仍收到一个在途结果，末段两核恢复零，未把切换瞬间当作立即归零。整个第一轮含阶段外探针共 163 条 devfreq 原文，全部 100。44 条 RSCP Sample 的 NPU 值与 SQLite 和 HTTP 逐序号一致，42 条取得卡片均为 100，另两条无 DOM 证据。温度和吞吐在停采后仍显示 5 次，NPU 卡片已清空。采集与 UI 事件异步，不能用未对齐的上一渲染帧判定短时 CPU 错绑。

第二轮 44 条入库值与 API 全对象相符，164 条 devfreq 均为 100，42 条可见卡片为 100。220 条独立结果、220 个根段、220 个观察器结果回调。按序号重算的 220 条推理耗时、排队时间及累计丢帧比例逐条相符。独立连续推理 10.026 秒共 316 次调用，约 31.52 次/秒。循环内 36 次读取 Core0 均值 33.19%、峰值 39%，Core1 峰值 0%，devfreq 仍为 100。未证明双核饱和。驱动项无法从业务负载变化中识别满载。

[第一轮原始采样](audit/board-raw.tsv) · [阶段](audit/board-phases.tsv) · [跨层对照](audit/board-chain.tsv) · [独立结果](audit/board-output.tsv) · [停采](audit/board-ui.tsv) · [第二轮](audit/repetition.json) · [第二轮阶段](audit/repeat-board-phases.tsv) · [连续读数](audit/continuous.tsv) · [调用时长](audit/continuous.json)

## 5　协议、存储和统计

|库|遥测样本|Trace 阶段|故障窗口|用途|
|---|---:|---:|---:|---|
|vision|10|496|0|与公网页面完全同源的短窗口|
|vision-long|15|896|0|独立较长视觉会话|
|motion|34|2396|0|局部控制和规划夹具|
|field|18,953|旧表无该能力|6|历史资源及事件窗口|
|selfcheck|1,144|旧表无该能力|1|历史自检，不当作真机事故率|

- 各库 `quick_check` 正常，外键检查无返回，未见同会话设备实例内重复样本序号、跨度负时长、已查时间倒退或故障成员串实例。核对了记录外层键与 JSON、跨度起止与时长、整数安全范围。不能据此证明探针启动前、过滤后或未发出的事件没有丢失。原库以 `mode=ro&immutable=1` 读取，拒绝未合并 WAL，服务仅打开副本。原始文件 [SHA-256](audit/database-sha256.json) 结束时五份不变。
- RSCP v1 的帧头解析与解压来自旁路自建回环记录，未修改 Agent。第二轮 44 个 Sample 与完整入库 data 直接比较都多出 metadata，仅此一处。`src/transport/receiver.cpp:82–83` 从 Hello 补入。独立短测 7 条，Sample 都不直接含 metadata，合并握手后 7/7 完整等值，含设备和实例，见 [握手](audit/handshake.json)。没有将该差异算成传输损坏。未测所有旧协议或实际断电恢复。
- 历史本地 API 五库精确比对 251 条完整 payload，每库对设备、实例、会话分别注入无匹配条件，7 个端点共 105 次无意外返回。另以 [独立 SQL](audit/incidents.tsv) 重算全部 7 个窗口成员、触发顺序和前后覆盖时间。未取得所有故障的物理恢复真值。JSON 重读 3 库全部样本，CSV 对应 36、17、12 条含连接与停止记录，逐列与 payload 一致，中文报告 CPU 均值另算。[导出与空窗](audit/closures.json)
- 服务端采用最近秩 `ceil(p × n)`，n 为有效样本，零值有效，标准差为总体标准差，分母 n。P99.9 有样本门槛。直方图用 16 个等宽桶，最大值落最后一桶，常量入首桶。范围趋势为 40 个接收时间桶的逐桶最大值。按原始记录先算统计再做图形抽稀。时间加权分子为前值乘相邻单调时间增量之和，只有相邻序号、时间正增、不超过三周期且双方有值时才累计。没有拿 P95 均值当总体 P95。
- [192 组独立统计](audit/statistics.tsv) 包括 22 组实验、36 组分布、134 组 Trace 统计。均值、极值、缺失、总体标准差、分桶、提供的 P50/P90/P95/P99 和适用的预算判定一致。分布 API 不提供 P90。36 项 [时间加权](audit/weighted.tsv) 一致。公开 55 个非空连续窗口的 [1,376 组摘要或分布](audit/ranges.tsv) 一致。另有 [比例、最大值和超期标记核算](audit/derived.tsv)。未将这些通过外推到任意无样本分支、滚动算法或每条原始传感器的真实性。
- 同页不同口径有意分离。视觉埋点是当前帧，观察器推理分位为最近最多 120 次收到的结果，perf 归档可能用线性插值，现场聚合使用最近秩。实验组必须用各自原始序列，未跨实验拼接。`server/retention.py:28–48` 可配置明细采样和事件回补，详情留存有容量约束，缺失证据不能视为执行成功。写库耗时为最近事务，不代表每条记录的独立入库延迟，见 `server/history.py:299` 与 `server/hub.py:85`。

## 6　硬件、系统与异常模式

|范围|独立核对与判断|限制或后续|
|---|---|---|
|CPU 总/分核|`system.cpp:28–58` 取 /proc/stat 前 8 项增量，idle 加 iowait，guest 未重复。首样本空，按 cpuN 重新建图。43 对总 CPU 近邻绝对误差中位 0.615 个百分点、最大 3.848|探针时间偏移绝对值最大 150.487 ms，变化快的项不能逐点证明等值。未热插拔。用户态、内核态、steal、iowait 未拆成独立展示|
|频率和平均负载|scaling_cur_freq 为 kHz，界面除 1000。0–3 和 4–7 共享策略，各组有完全相同的动态频率序列。loadavg 为 1、5、15 分钟负载，不是使用百分比|CPU 最大能力、热节流和精细调度依赖设备节点，缺项保持不可用。PSI 是 avg10 压力，不能替代实际磁盘等待|
|进程/线程|`process.cpp:219–251,296–325` 按 PID/TID 和 start_ticks，Δ(utime+stime)/CLK_TCK/实际秒数 ×100。进程按单核计，实测有 118%，正常。43 对进程 CPU 绝对误差中位 1.633 个百分点|任务调度等待按线程累计，开关关闭时缺失。/proc/PID/schedstat 代表相应任务，不能假定为所有线程总和。上下文切换、迁移、深度调度未全获独立基准|
|内存|MemTotal 4,084,219,904 B，44/44 相符。使用率按 1−MemAvailable/MemTotal，全库无公式不符。MemAvailable 与近邻中位差 880,640 B。Cached、Buffers、Swap 按 KiB ×1024，RSS 为页数乘页大小，VmSize 为字节|RSS 可共享，不等于 PSS 或独占。短期增长不能证明泄漏。field 序号 4805 与 6405 约 1 秒内分别从 82.736% 降至 42.645%、82.786% 降至 42.567%，公式一致，释放来源未证，保留异常筛查|
|存储|statvfs 配置路径可用量使用 f_bavail，容量 30,805,270,528 B，44/44 相符。/proc/diskstats 完成次数与扇区分开，扇区乘 512。界面标累计 MiB|整盘、分区、zram 可同时列出，不宜求和。配置路径可能是 tmpfs。独立 IOPS、await、忙碌比例及设备移除重建未全验证|
|网络|161,208 次单接口 RX/TX 差分与实际单调间隔复核无不符。B/s、KiB/s 与 bit/s 区别明确。非回环排 lo，所有接口可显式选 lo。RTT 为 Agent 心跳往返，整数毫秒可能为 0|非回环可含虚拟网卡和网桥。链路协商速率、利用率、物理带宽、TCP 重传率、DDS 网络丢包率没有相应真值。socket 十六进制状态计数不能推断丢包|
|温度和电源|thermal_zone 按 type 识别，毫摄氏除 1000。大小核、SoC、NPU、GPU、DDR 六区分开，最高温不是处理器专属。NPU 温区配对最大差 0.924 °C|只读 hwmon 列出 tcpm_source_psy 的电流及电压输入，现场均读 0，未见可证实整机功率的测量链，不推定整机 0 W。独立 GPU 显存、W、mW、µW 和电压换算未获硬件证据|
|异常零值与满值|五库 NPU 均 100、950 MHz，GPU 均 0、300 MHz。GPU 仅观察到低负载状态。CPU 频率同簇重复、初值 CPU 为空、无回环流量或计数为零均需按字段区分|首个时间轴位置比第一采样早 440 ms，空卡是正常现象。时钟处在起点时单步后有实际样本。停采后温度和吞吐过期属 A07|

[独立探针 2,630 对](audit/board-check.tsv) · [配对误差](audit/neighbors.tsv) · [异常与缺测](audit/anomaly.tsv) · [60 个卡片值](audit/cards.tsv) · [154 个代表值](audit/display.tsv)。CPU 与内存语义参照 [Linux proc 文档](https://docs.kernel.org/filesystems/proc.html)，磁盘字段参照 [Linux I/O 统计](https://docs.kernel.org/admin-guide/iostats.html)。

另核对了 [60 项文本和组合值](audit/bindings.tsv)，包括硬件身份、同一进程的 RSS 变化、接收速率、端点数量、任务状态和发布耗时标准差。总览的八个核心分别核对使用率及频率。点击最慢帧后，视觉页以接收光标前第 8 条遥测为准，变化量与前两条同源有效快照的中位数相比。该时刻的槽位和累计丢弃不能解释为末样本。

对 [44 条实际 SVG 曲线](audit/plots.tsv) 做了逐点复算，含总览六组选项、进程、网络、视觉、时延趋势、资源关联、排队与监控开销。508 个点的横轴与纵轴最大坐标差 0.04975 px，符合一位小数绘制精度。[直方图与 CDF](audit/histogram.tsv) 的 16 个桶、累积高度和悬浮百分比相符。只证明选定数据如何画出，不能使来源有误的 NPU 指标有效。未复核每个历史空洞、每种抽稀模式和每个动态标签。

## 7　ROS 2、视觉、规划与业务证据

### 7.1　测到的事件

- `adapters/ros2/adapter.py:92–174,399–468` 的 Hz 表示观察器最近最多 32 次连续接收节奏，间隔为相邻到达差，抖动为最近间隔减窗口平均。源戳 Hz 使用头时间，不能替代发布端频率。两份视觉库 13 个可配对快照，用 Trace 回调开始时刻重算，最大差约 0.0000122 Hz。传感器断流重置时间队列，超时状态另存。里程计 `/odom` 取 pose 和 twist，没有从 `/cmd_vel` 冒充实测。当前导航卡未失效的旧速度见 A22。
- `ros.publish_to_receive_ms` 以同父发布起点至观察器回调起点计，包含中间排队和调度。`prepare_to_callback_ms` 又包括前置处理。`callback_ms` 是观察器自身执行。43 对已归档本机起点差可独算，不能外推 DDS 纯链路。仿真时钟、源 stamp、单调时钟和接收墙钟分别保留。跨设备只有在同步条件满足时才可报告带误差估计。未取得真实双端的延迟分解、独立丢包确认、Executor 排队、Service 响应时长、Action 完成真值与独立 Deadline 事件。QoS、拓扑、端点数是发现或配置。序列缺口、DDS 报告、主动覆盖和探针未收到均非同一事件。
- `../vision/live.py:83–146` 的 FPS 由连续处理完成时刻计算，时间点在最终序列化、发布之前。Trace 中的输出 FPS 更准确地代表处理完成节奏，不能直接解释为下游收到的帧率。预处理、推理调用、后处理、跟踪、编码与发布单独看，上一帧发布字段必须连同序号解读。`local_arrival_to_result_ms` 到结果就绪，`vision.local_e2e_ms` 到 publish 返回，两个终点不同。JPEG 未订阅时无样本。解码失败可能直接跳过，根跨度不构成所有输入的总账。
- `../vision/frame_trace.py:37–57` 的丢帧比例使用累计本地丢弃与已处理帧。两份库用覆盖数代入均相符，限本次没有额外差异的样本。检测置信度无法验证准确率。检测框、融合实例和待定位轨迹分别计数。任务页的 NPU 统计来自另外的视觉采集路径，`../vision/patrol_log.py:56–98` 可在有权限时计算分核均值，读取不到时存在 devfreq 回退，不能与本次遥测直接拼接。
- 成功规划与到达分离。motion 中规划工作线程 272 段，规划执行 7 段，不能把工作线程调用总数作为规划次数。3 个进程的 546 个控制回调分为 410、53、83。首周期每进程均无相邻差，543 个有效周期，268 次负误差，范围 −3.928356 到 +3.9495 ms。60 个周期与规划工作线程重叠。按配置周期核算执行超期 0 次，不能报告绝对截止违约率为 0%。服务端在仅有一个正目标周期时把它用于周期或执行预算，不能将“周期变长”解释为截止违约。累计最大值是同进程运行最大，选区极值要对原始执行时长取 max。运动数据不证明物理安全或到达。

[ROS 频率对照](audit/ros.tsv) · [发布与回调](audit/receipt.tsv) · [窗口时序](audit/timing.json) · [控制页面](audit/control.png) · [超时夹具](audit/odom.json) · [真实 Trace 的诊断配对](audit/duplicate.json)

### 7.2　公开最慢帧和同组 P50 参考

时间单位为 ms。以同一 Trace 和父阶段归组，逐段用 `(end_ns − start_ns)/1e6`。本机父段仅计算一次。回调可能落在发布返回之后，不加入视觉根段。未覆盖为父段减去视觉子区间并集，未强行分摊。

|阶段|序号 13|序号 30|
|---|---:|---:|
|本机进入至发布返回|127.194343|231.000104|
|图像排队|5.279002|120.724555|
|解码|0.594289|0.629907|
|预处理|13.857254|12.796353|
|推理调用|55.880912|47.834832|
|后处理|27.191202|21.933700|
|跟踪|21.871877|18.577547|
|结果序列化|0.388529|0.358157|
|发布调用|0.346017|0.284591|
|父段内未覆盖|1.785261|7.860462|
|独立观察器回调|0.929177|0.899139|

所选帧总增量 +103.805761，排队 +115.445553，推理 −8.046080。**优先核查输入节奏、最新帧覆盖、工作线程唤醒、限速与调度。** 没有证据表明 NPU 算力不足。参考帧为分布 P50，未证实业务正常或异常。公开窗口本机时延均值 134.500868，P50 127.194343，P90 164.816215，P95 178.958276，P99 与最大同为 231.000104。预算未配置，超限率不可计算。[每段起止和差值](audit/frames.tsv) · [页面诊断事实、推断和根因](audit/browser-public.json) · [瀑布截图](audit/trace.png)

**同帧时钟反例。** [50 帧接收与执行对照](audit/arrivals.tsv) 中，有 49 帧推理与端到端段同毫秒接收。第 45 帧推理提前 30.943798 ms 结束，却晚 56 ms 才被服务端记录。按各自接收时间绘制的两条线都能复算，横向间距仍不能用来推断阶段先后。执行顺序应在同一时钟域按原始单调时间重建。参见 A04、H04 和 H05。

### 7.3　归档代表性和业务关联

[公开历史页](https://lq719.github.io/robot_vision/#network) 的 HTML 为 1,553,850 字节，SHA-256 为 `7e5614fbe3cbc24dca2985f8db6eaacb1fef7e9231db1ef3f326726da6bd539c`，与本地 gh-pages 的 index.html 逐字节相同。浏览器从本地副本打开相同字节，保持原页面和回放适配器。没有运行生产重部署。

- 只有一个公开实例。10 个遥测样本，从 11:09:30.172 到 11:09:38.490。会话还含启动和结束，轴起点早 440 ms。40 个事件的序号、类别、级别和时间可追溯。10 条过滤后没有数值字段偏差，有隐私删除和自由文本替换。496 条阶段的 12,180 个原始叶值与源库相符，43 个附加接收差值单独独算相符，不含显示偏移。旧库和本次测试库均未公开。
- 50 个视觉根段，序号 1–50，按声明子阶段核验 50/50 完整，共 450 段视觉。另有 46 段回调，其中 43 个与视觉帧关联，3 个无该视觉根段。这里只能称 43/50 能配到这个观察器，不能算成 14% 物理丢包。总计 53 个 Trace ID。较长会话 90 帧另算，P50 为序号 17，最慢为 39。样本构建条件不保证覆盖失败帧、尾部罕见故障或长期波动。
- 独立任务 `completed-1796965368311312355-2418` 无遥测关联锚点。2,786 个轨迹坐标，折线路程与分段和均约 118.728752 m，返航位姿差 0.0309768 m，仿真耗时 1563.469298 s。拓扑 15 个节点、24 条路径，摘要 73 次规划、5 次失败。未取得独立可达区域真值，拓扑处理比例不能替代地图覆盖率。另查本地 25 份摘要中的 23 份有可复核轨迹，2 份缺所需键。位姿坐标系和仿真轨迹均未作实体底盘里程真值。
- 独立任务 7,025 个唯一递增曝光戳。逐帧映射、坐标系、框、置信度范围、追踪和物体编号对照未发现差异，共 4,343 个框，11 个已确认实例、5 类。归档确认数量不是检测准确率。性能表按原值和线性插值验证 7 个指标的中位、P95、最大和处理墙钟 FPS 共 22 项。处理 FPS 4.57，推理 P95 118.12 ms。该任务和 50 帧视觉、11 项性能实验彼此独立。入口 A14 有误导，目标页已注明独立。
- 11 组实验的两侧原始时延、分位差值与归档对照未发现数值替换。另查训练、巡检、基准、算法共 11 个 CSV/JSON 报告的投影。只证实文件来源与指定聚合，训练测试集 mAP、定位、覆盖、实验收益未用独立真值重评。不得把模拟对照、压测和真实环境当同一工况。离线数据目录存在配置默认值，见 A23。

[公开包检查](audit/archive.json) · [逐来源叶值](audit/archive.tsv) · [多任务复算](audit/missions.tsv) · [语义统计](audit/semantic.tsv) · [在线与离线范围差异](audit/negative.json)

## 8　历史已知问题强制复查

|线索|当前结论|源码位置|测试与证据|
|---|---|---|---|
|H01 首整数解析|本机两种整数@Hz 文本可正确取首值，NPU 物理含义错误，GPU 忙碌分支未证。其他文本有误读风险 A01、A03、A17|adapters/rk3576/hardware.cpp:53–72|原始 100 与 0，编号和小数夹具 [解析结果](audit/parser.txt)、[驱动](audit/driver.json)|
|H02 厂商逐核|仍只传原文及原因，没有参与总负载和分核统计 A01|adapters/rk3576/hardware.cpp:74–83，dashboard/pages/robot.js:578–600|普通 Agent 无权，独立探针能读，[两次测试](audit/repetition.json)|
|H03 多节点|同类覆盖在夹具证实，本板单节点没有触发 A02|adapters/rk3576/hardware.cpp:56–72|互换后 4 和 75，末项空值会覆盖 [复现](audit/parser.txt)|
|H04 业务时钟|仍以 received_ms 组织曲线、筛选和部分关联，页面明确标接收时刻。业务节奏失真 A04|server/profiler.py:130–142,191,218,256，server/correlation.py:106–145|单段耗时正常，近邻证据另比较单调时间 [时序](audit/timing.json)|
|H05 批次重叠|同批次共享入站时间。视觉 50 个根段没有两个同毫秒，控制同进程有 7 个额外周期共享毫秒 A04|src/transport/receiver.cpp:24,65–73，server/traces.py:63–75|同一毫秒内起点跨度最大 1089.917 ms，worker 同阶段 1080.553 ms [分组](audit/batch.tsv)。反例为第 45 帧父子段异批接收 [逐帧](audit/arrivals.tsv)|
|H06 负抖动|服务统计、告警和界面绝对值，离线重算按原值，夹具确认 A05|server/metrics.py:205，server/alerts.py:111，showcase/replay.js:118,233|−9、1、2 配 5，应 1/3，离线 0 [夹具](audit/fixture.json)|
|H07 缩放 rates|组复制保留旧比例，已复现 A06|showcase/replay.js:166–200，dashboard/pages/latency.js:536–546|单点应为 0%，组为 50%。实际公开包未配预算 [对照](audit/fixture.json)|
|H08 故障空数组|incidents 与 artifacts 固定为空。页面只称暂无记录或未登记，未解释未公开，未看到宣称无故障 A16|showcase/replay.js:310–312，server/query.py:251–257|公开空页和本地 7 个窗口 [文本](audit/browser-public.json)、[实录](audit/incidents.tsv)|
|H09 打包白名单|限定会话、单一指定设备、10 样本、零事件窗口、496 段且未截断。没有单独强制恰好 50 个视觉根段的条件。隐私保护有效，同时有选择偏差 A18|showcase/build.py:115–128,177–184,218–258|源码条件和归档比对 [摘要](audit/archive.json)|
|H10 完整性与代表性|10 点、50 帧、496 段与指定库一致，不能证明任务全程和稀有故障|showcase/build.py:140–155,177–216，server/metrics.py:161–168|55 个非空窗、114 项回放比对 [测试](audit/tests.txt)、[范围](audit/ranges.tsv)|
|H11 不同任务|三类真实独立来源，尚未发现数值错误合并。按钮承诺同帧却无锚点 A14|dashboard/pages/robot.js:369–375，dashboard/pages/missions.js:624–632，showcase/build.py:218–254|点击进入独立任务，link 为空 [浏览器](audit/negative.json)|
|H12 最慢与参考|可独立重算，视觉对应正确。同名取锁另有 A10|../vision/frame_trace.py:37–59，server/profiler.py:229–235，dashboard/components/waterfall.js:108–120,295|序号 30 与 13，逐项对照见 7.2 [完整明细](audit/frames.tsv)|
|H13 缺证据诊断|被测页注明预算未配置、截止期不可测、停车未接入及根因未验证。旧里程计和差值错误仍会污染已观测事实，A10、A16、A19、A21、A22|dashboard/pages/latency.js:145–155，dashboard/components/correlation.js:315，dashboard/pages/robot.js:464–518，dashboard/components/waterfall.js:397–403|[截止期](audit/browser-motion.json)、[诊断](audit/browser-public.json)、[断流](audit/odom.json)、[重复锁](audit/duplicate.json)|

## 9　验收、可信度与最终答复

**回归结果。** RobotScope CTest 24/24，视觉、巡检及相机 36/36，隔离 ROS 2 11/11。9 个时延页面场景、抖动、上下文切换、实时刷新、告警、V3、帧检查、公开回放均退出 0。回放与 SQLite 比较 114 项，含全窗、55 个非空区间和非对齐区间，两种视图，未比较泳道浮点起点。Chromium 另遍历公开 56 个界面状态、vision 37、motion 26、field 27。未捕获未处理 JS 错误，已捕获页面文本中的异常以及有意注入的 503。报告和设置的问题不会令通用烟测失败。没有据此保证不存在重复请求、内存泄漏或所有竞态。[测试摘要](audit/tests.txt) · [界面状态](audit/views.tsv) · [浏览器错误](audit/browser-errors.json) · [负例](audit/negative.json)

执行期间板端曾重启，原因未查明，临时编译与测试目录丢失。已保留第一次衍生证据，五库哈希一致。重新串行构建 ROS、复跑回归与第二轮隔离实测，采用完成的测试记录。第一次临时实时库未恢复。未调节时钟、频率、调度器或内核，未启动真实底盘。测试夹具只运行在本地或临时服务，没有注入正式数据库和公开包。

### 八项答复

1. **NPU 之外确定错误**包括过期温度、吞吐与里程计，取锁变化方向，历史计数单位，离线负误差、缩放率、错范围返回、缺失权重和附件错误。多节点覆盖及部分离线错误只在边界条件证实。
2. **名称与语义**需要区分处理完成 FPS 和下游接收率、结果就绪和发布返回、接收时刻和事件时刻、累计调度等待和单次时延、取帧后槽位和等待过程、合计吞吐和单向 RX、同帧和独立任务。
3. **采集和统计**首先处理不代表忙碌的驱动来源、多节点覆盖、共享入站时间和重复阶段配对。已核的时长、分位与分布可在指定窗口复算。离线专项边界不能由 114 项正常归档对照代替。
4. **前端**有单位、帮助和微图绑定、过期值、任务入口、范围及资产错误。显示器保留的 100 不是浏览器自行放大。故障页未明确区分未公开。
5. **陈旧、缺失和默认值**涉及停采两卡、断流里程计、503 后旧表、空权重、缺失路径以及临时采集配置。真实首读空、驱动不支持和未配置预算应保持不同语义。
6. **不能当真实机器人状态依据**的有当前 NPU 使用率、没有 GPU 忙碌参照的长期零、无反馈的命令或停车、无同步的跨设备时延、无独立真值的覆盖率、测试夹具与模拟实验结论。
7. **诊断能力**足以在已记录区间复核本机耗时、定位排队增量、查看事件证据和重算趋势摘要。缺少同步、稳定负载证据、因果反馈、完整输入账本或同任务锚点时只能提出待验证假设，不能单独支撑可靠根因、长期 SLA 或实车安全结论。
8. **下一轮**先处理 A01，随后处理 A04、A07、A22、A10，再统一回放和多节点规则。修复后重新采集可信 NPU 逐核读数、真实双端、业务预算、绝对截止、独立底盘反馈以及时间锚点。已有原始单调时间可在相同实例内重算，单位、下载、取锁和显示问题可直接回归原档。

**仍缺证据。** [逐项缺证清单](audit/pending.tsv) 包含全部 276 行 BLOCKED，其中 212 个可见项内有 74 项无首行或图形未核、138 项有显示但缺少同口径判断，另有 64 行为原始详情和注册等。未触发的静态候选另表保留。 GPU 受控负载与独立计数，独立功率仪、实际物理网卡双端和时钟误差，业务截止配置、实车位置与停止确认，完整输入/失败帧账本、训练标签和真值复评，多节点实物、热插拔、存储丢失与重启场景，全部条件控件和未验证字段。复测环境和命令见 [审计工具手册](../audit/README.md)。没有尝试以模拟替代这些结论。

**实际界面。** [总览驱动曲线](audit/overview.png) · [时延总览](audit/latency.png) · [逐帧瀑布](audit/trace.png) · [控制实时性](audit/control.png)

<!-- 由 audit/appendix.py 自此重建 -->

## 附表一　逐问题复现、证据和回归

### A01　P0　总览、资源、ROS、Trace · NPU 负载　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|100%，950 MHz|
|原始输入|devfreq 始终 100@950000000Hz，debugfs 空闲两核均 0|
|独立结论|分核随工作量变化，不能由 devfreq 得到设备忙碌率|
|源码|adapters/rk3576/hardware.cpp:53–82，dashboard/pages/overview.js:312–320|
|具体逻辑|驱动统计槽初值均 1，状态回调无更新，Agent 直接把比值当负载。vendor_core_load 仅文字|
|复现|板测五段，按序号比对，再连续推理|
|影响范围|该内核所有利用率、告警和资源关联，未否定频率|
|最小修复建议|分核读取需授权与完整语法，分别显示源和窗口。无权限返回不可用，旧字段保留并标记质量|
|修复后验证|空闲、单核、双核、无权、停采对照，不从旧值回填|
|证据|[driver.json](audit/driver.json) · [board-chain.tsv](audit/board-chain.tsv) · [continuous.tsv](audit/continuous.tsv)|

### A02　P1　硬件适配 · 同类加速器　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|4% 或 75%，末节点不可读时 null|
|原始输入|两个同类节点分别为 75% 和 4%|
|独立结论|应可同时保留或由明确标识选择|
|源码|adapters/rk3576/hardware.cpp:56–72|
|具体逻辑|循环重复赋值 result[kind]|
|复现|执行 parser.cpp 并交换节点次序|
|影响范围|只在多匹配节点复现，本板各一个|
|最小修复建议|按设备名存数组，保留兼容主节点和质量|
|修复后验证|交换顺序、末项无权、热插拔应不改主节点|
|证据|[parser.txt](audit/parser.txt)|

### A04　P1　时延趋势、关联、追踪 · 业务事件横轴　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|546 周期仅 539 时刻，272 个 worker 仅 256 时刻|
|原始输入|同进程同毫秒折叠最大 50.196 和 1080.553 ms|
|独立结论|546 和 272 个原始起点可排序，绝对跨设备时间缺锚点|
|源码|src/transport/receiver.cpp:24,65–73，server/traces.py:63–75,200–208，server/profiler.py:130–142,191,218,256|
|具体逻辑|批次共用入站墙钟。作为接收时间正确，作为业务趋势、时间筛选会重叠|
|复现|运行 cross.py 按进程和阶段对 start_ns 分组，bindings.py 对照第 45 帧推理与根段的起止时间和接收时间|
|影响范围|趋势、缩放、故障时间及关联图，单段耗时不受此差错影响|
|最小修复建议|保留接收轴，另传同实例单调时间及可靠映射和误差，未同步时分泳道|
|修复后验证|注入批量迟到及跨设备时钟偏差，保持段序和时差|
|证据|[batch.tsv](audit/batch.tsv) · [timing.json](audit/timing.json) · [arrivals.tsv](audit/arrivals.tsv)|

### A05　P1　离线缩放 · 控制周期误差超限与尾部　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|0%，尾部只有 +2|
|原始输入|夹具 −9、1、2 ms，预算 5|
|独立结论|严格按绝对值超限 1/3，−9 应入尾|
|源码|server/metrics.py:205–209，server/profiler.py:101,235–248，showcase/replay.js:118,229–236|
|具体逻辑|离线重算和尾部只有正向比较，排序也按带符号值|
|复现|运行 node audit/fixtures.mjs|
|影响范围|可复用离线控制路径，当前公开包只有视觉和 ROS|
|最小修复建议|抽出与服务端一致的超限和严重度函数|
|修复后验证|正负边界、等于阈值、缺测和无预算对照|
|证据|[fixture.json](audit/fixture.json)|

### A06　P1　离线视觉时延 · 缩放后组违约率　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|stats 为 0，rates 为 50%|
|原始输入|夹具 1、9、1、9 ms，预算 5，缩至首点|
|独立结论|0/1，两个视图均应为 0%|
|源码|showcase/replay.js:166–200，dashboard/pages/latency.js:536–546|
|具体逻辑|只替换 stats，保留组原 rates|
|复现|运行 fixtures.mjs|
|影响范围|有预算的离线子窗，公开视觉无预算未触发|
|最小修复建议|根据筛后分母重建 rates，分母空时 null|
|修复后验证|全窗、单点、零样本、跨批缩放与 Python 比对|
|证据|[fixture.json](audit/fixture.json)|

### A07　P1　实时总览 · 最高温度与非回环吞吐　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|40.7 °C、14 KiB/s|
|原始输入|第 44 点停止，年龄 3463 到 5376 ms，周期 1000 ms|
|独立结论|越过三周期应清空或标明末次值|
|源码|dashboard/core/store.js:124–151，dashboard/pages/overview.js:296–298,322–339|
|具体逻辑|其他卡读已清空的 data，两卡直接读 last|
|复现|停止试验 Agent 后再轮询五次|
|影响范围|实时卡片。设备栏已提示停止，历史光标仍可看末次值|
|最小修复建议|统一当前值空态，保留末值时间及历史曲线|
|修复后验证|断流、恢复、暂停和回放分别验|
|证据|[board-ui.tsv](audit/board-ui.tsv) · [board-chain.tsv](audit/board-chain.tsv)|

### A10　P1　瀑布图和诊断 · 同名取锁变化量　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|周期 154 诊断 +0.0002 ms，表格 −0.0001 ms|
|原始输入|参考 146 第一次 216 ns、第三次 513 ns，当前第三次 443 ns|
|独立结论|同序配对 −70 ns，错误对照 +227 ns|
|源码|dashboard/components/waterfall.js:108–120,289–324|
|具体逻辑|比较表按次数，诊断 find 首个|
|复现|运行 deltas.py 和 probe_trace.py，对照周期 97、154|
|影响范围|同一 Trace 有同名阶段，42 个候选，实际组件验证两例|
|最小修复建议|共用按父阶段、调用次序配对，缺基线显示不可比|
|修复后验证|三次锁、次数不齐及变化方向测试|
|证据|[duplicate.json](audit/duplicate.json) · [same-stage.tsv](audit/same-stage.tsv)|

### A11　P1　离线 API · 设备、实例与会话范围　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|不存在的三元组仍得 10 样本、50 帧|
|原始输入|公开包只有唯一三元组|
|独立结论|不匹配应空或显式拒绝|
|源码|showcase/replay.js:3–4,156,298–313|
|具体逻辑|过滤时间但不检查请求范围|
|复现|浏览器直接向 window、profile 传 other|
|影响范围|单设备 UI 正常路径未见跨库混合，复用适配器有错选风险|
|最小修复建议|统一入口按存在的条件过滤，未提供时走默认范围|
|修复后验证|逐个改会话、实例、设备及组合|
|证据|[browser-public.json](audit/browser-public.json) · [http.json](audit/http.json)|

### A22　P1　ROS 2 导航 · 超时后里程计位姿和速度　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|1 / 2 m，0.125 m/s，−0.25 rad/s|
|原始输入|夹具 timeout=true、age_s=5、门限 2 秒|
|独立结论|不应呈现为有效瞬时值|
|源码|adapters/ros2/adapter.py:399–436,461–468，dashboard/pages/robot.js:464–468,497–501|
|具体逻辑|观察器保留 values，导航未像传感器页检查 timeout|
|复现|运行 odom.py，注入隔离 HTTP 响应，无 ROS 发车|
|影响范围|观察器在线但里程计断流|
|最小修复建议|按话题质量和新鲜度统一门控，保留最后时间|
|修复后验证|超时、恢复、静止 0 与无反馈应分开|
|证据|[odom.json](audit/odom.json)|

### A08　P2　总览和网络 · 吞吐微图、接口说明　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|总览 4.8，微图仅 RX。lo 73.3 的帮助称非回环|
|原始输入|RX 3.7401，TX 1.0323 KiB/s|
|独立结论|合计 4.7724，lo 帮助应按接口|
|源码|dashboard/pages/overview.js:332–338，dashboard/components/ui.js:207–228，dashboard/pages/network.js:169–185|
|具体逻辑|合计卡绑定 RX 序列和 RX 帮助，单接口复用非回环定义|
|复现|打开总览吞吐问号，再选 lo 点 RX、TX|
|影响范围|说明和小图，主值换算正常|
|最小修复建议|微图取同口径 RX+TX，按选择器动态生成提示|
|修复后验证|单向流量、lo、全部、缺测比较|
|证据|[cross.json](audit/cross.json) · [browser-public.json](audit/browser-public.json)|

### A09　P2　历史统计 · 队列长度、本地累计丢弃　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|0 ms，16.2 / 27 ms|
|原始输入|队列 5 次为 0，累计 5、11、17、21、27|
|独立结论|单位帧，后者均值 16.2、最大 27|
|源码|server/observations.py:370–386，dashboard/pages/history.js:186–209|
|具体逻辑|未注册项除 _fps 一律标 ms|
|复现|历史页计算统计，翻到第 2 页|
|影响范围|本地及公开展示，非底层数值错误|
|最小修复建议|按指标注册类型和量纲格式化，累计值注明快照均值|
|修复后验证|校验计数、时长和帧率三类列名|
|证据|[browser-public.json](audit/browser-public.json) · [browser-vision.json](audit/browser-vision.json) · [cross.json](audit/cross.json)|

### A12　P2　离线报告 · 任务附件　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|undefined is not iterable|
|原始输入|6 个文件描述，4 个对象未公开|
|独立结论|只渲染已授权文件并注明其他未公开|
|源码|showcase/build.py:236–248，showcase/replay.js:8–17，dashboard/pages/experiments.js:167–177|
|具体逻辑|目录列出 objects、metrics、track、parameters，解构缺失资产|
|复现|公开回放选任务后进报告页|
|影响范围|任务下载受阻，实验报告导出可用|
|最小修复建议|构建时过滤目录，下载前检查键且保留隐私边界|
|修复后验证|遍历每一条公开链接并测缺项|
|证据|[archive.json](audit/archive.json) · [browser-public.json](audit/browser-public.json)|

### A14　P2　ROS 2 视觉入口 · 查看同帧图像与空间证据　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|点后进入独立任务归档|
|原始输入|任务 link 为空，另一套 7025 帧|
|独立结论|缺同任务、同源戳或 Trace 锚点，不具备同帧证据|
|源码|dashboard/pages/robot.js:369–375，dashboard/pages/missions.js:624–632|
|具体逻辑|按钮直接跳转，未传帧或核对任务|
|复现|点击 ROS 2 视觉按钮核对目标提示|
|影响范围|入口文案误导，未发现 SQL 拼接不同任务|
|最小修复建议|有锚点才提供同帧跳转，否则写查看独立任务|
|修复后验证|独立任务和真关联任务各测一次|
|证据|[negative.json](audit/negative.json) · [archive.json](audit/archive.json)|

### A15　P2　历史查询 · 失败后的旧表　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|提示 HTTP 503 后仍留 16 行|
|原始输入|先成功再拦截第二次请求，失败没有新结果|
|独立结论|清空或显式标为上次成功及查询时间|
|源码|dashboard/pages/history.js:154–163,233–247|
|具体逻辑|catch 更新文字未失效 results|
|复现|运行 extra.py，浏览器仅拦截第二次 summary|
|影响范围|同条件重试，有错误提示，不能当最新计算|
|最小修复建议|挂起和失败状态给上次结果加时间与标识|
|修复后验证|成功到失败、重试、乱序切换范围|
|证据|[negative.json](audit/negative.json)|

### A03　P2　驱动适配 · load 首整数　SUSPICIOUS

|检查项|记录|
|---|---|
|当前显示|夹具显示 1 或 30|
|原始输入|1: 93%、30.8%|
|独立结论|实际本板整数@Hz 能解，其他格式无语义保证|
|源码|adapters/rk3576/hardware.cpp:57–64|
|具体逻辑|%d 只识别前缀，无法区别编号和小数|
|复现|执行 parser.cpp 对照实际两节点|
|影响范围|其他驱动格式，未在本板证实误读|
|最小修复建议|按已知 ABI 全串匹配，保留原文和解析错误|
|修复后验证|整数、百分号、小数、编号、溢出文本逐个测|
|证据|[parser.txt](audit/parser.txt) · [driver.json](audit/driver.json)|

### A16　P2　黑匣子与产物 · 故障公开范围　LIMITATION

|检查项|记录|
|---|---|
|当前显示|当前范围暂无记录|
|原始输入|导出前拒绝事故库，适配器固定空|
|独立结论|仅能说明当前包不含故障证据|
|源码|showcase/build.py:115–128，showcase/replay.js:310–312|
|具体逻辑|未区分未公开、未采集和零命中|
|复现|打开 incidents，再对照 field 和 selfcheck|
|影响范围|公开演示，页面未明确宣称健康|
|最小修复建议|加入归档能力和脱敏声明|
|修复后验证|区分未授权、无记录和真实窗口|
|证据|[browser-public.json](audit/browser-public.json) · [http.json](audit/http.json)|

### A17　P2　GPU · 负载稳定为 0　SUSPICIOUS

|检查项|记录|
|---|---|
|当前显示|0%，300 MHz|
|原始输入|本机该节点 0@300000000Hz|
|独立结论|空闲相符，缺已知 GPU 忙碌时的独立计数|
|源码|adapters/rk3576/hardware.cpp:53–72|
|具体逻辑|共享解析器但 GPU 驱动不同，不能套用 NPU 结论|
|复现|检查五库及板端 raw|
|影响范围|GPU 利用率，未证实错误|
|最小修复建议|保留原文、驱动质量和繁忙窗口|
|修复后验证|授权测试机运行图形任务对照 GPU 工具|
|证据|[anomaly.tsv](audit/anomaly.tsv) · [board-raw.tsv](audit/board-raw.tsv) · [driver.json](audit/driver.json)|

### A18　P2　历史展示 · 尾部、真值与选择偏差　LIMITATION

|检查项|记录|
|---|---|
|当前显示|10 点、50 帧、496 段|
|原始输入|8.318 秒遥测跨度，50 帧 P99 为最大|
|独立结论|只代表当前归档，覆盖率缺独立真值|
|源码|showcase/build.py:115–128,177–184，server/metrics.py:161–168|
|具体逻辑|白名单、短窗、成功埋点条件限制外推|
|复现|重算样本、根段及任务真值|
|影响范围|容量、稳定性、长期 SLA 和实车效果|
|最小修复建议|突出样本与覆盖，按工况重复独立采集|
|修复后验证|扩大样本后按实验分组报告分布|
|证据|[archive.json](audit/archive.json) · [frames.tsv](audit/frames.tsv) · [statistics.tsv](audit/statistics.tsv)|

### A19　P2　控制和故障 · 精确截止、绝对调度和真实停车　LIMITATION

|检查项|记录|
|---|---|
|当前显示|不可测、未配置|
|原始输入|546 个回调无 deadline，未提供底盘独立反馈|
|独立结论|543 个相邻周期可算，不能报 0% 精确违约|
|源码|include/robotscope/realtime.hpp:11–34，dashboard/components/correlation.js:315，dashboard/pages/robot.js:518|
|具体逻辑|目标周期兼作执行预算，不能替代真实截止|
|复现|检查 motion 的执行和期望时刻|
|影响范围|安全、停车和精确控制结论|
|最小修复建议|缺数据继续不可用，补同因果标识的独立测量|
|修复后验证|有无 deadline、反馈丢失分别复验|
|证据|[timing.json](audit/timing.json) · [browser-motion.json](audit/browser-motion.json) · [odom.json](audit/odom.json)|

### A20　P2　视觉 · 等待槽位、FPS 和覆盖　LIMITATION

|检查项|记录|
|---|---|
|当前显示|队列 140 帧均 0，慢帧仍等 120.7246 ms|
|原始输入|取出当前帧后才读取槽位，等待含限速|
|独立结论|只能表明当时剩余槽位，不能倒推等待过程|
|源码|../vision/rosio.py:85–115，../vision/live.py:83–101,224–253|
|具体逻辑|最新帧覆盖，队列读取时点不同，FPS 取处理完成节奏|
|复现|查 queue_length 和 queue_wait_ms|
|影响范围|不能把覆盖当网络丢包或据此判断推理饱和|
|最小修复建议|说明取样时点，按需补入队、出队和失败计数|
|修复后验证|分别验证限速、覆盖、超时及解码失败|
|证据|[statistics.tsv](audit/statistics.tsv) · [frames.tsv](audit/frames.tsv) · [derived.tsv](audit/derived.tsv)|

### A21　P2　ROS 2 · 物理跨机单向时延　LIMITATION

|检查项|记录|
|---|---|
|当前显示|本机有 43 对可重算|
|原始输入|发布调用开始至观察器回调开始|
|独立结论|不含可独立验证的双端时间和同步误差|
|源码|server/traces.py:137–156，adapters/ros2/adapter.py:92–165|
|具体逻辑|同机计时混合调度，NTP 路径是估计|
|复现|运行 archive.py，查 delay_method|
|影响范围|网络归因及物理链路|
|最小修复建议|明确端点与不确定度，未同步继续不可用|
|修复后验证|双端同一消息 ID 与外部时钟对照|
|证据|[receipt.tsv](audit/receipt.tsv) · [ros.tsv](audit/ros.tsv)|

### A23　P2　采集配置 · 环境和模式　LIMITATION

|检查项|记录|
|---|---|
|当前显示|simulation / navigation|
|原始输入|构建器以临时空目录和 simulation 初始化|
|独立结论|只能代表展示配置，不能证明该次采集环境|
|源码|showcase/build.py:158–164，dashboard/collection.js:1|
|具体逻辑|默认配置独立于实测 session|
|复现|打开公开采集配置对照构建器|
|影响范围|采集角色与无数据录制页|
|最小修复建议|标明展示默认项和未收录录制|
|修复后验证|空目录、带真实元数据会话分别核对|
|证据|[render.tsv](audit/render.tsv)|

### A13　P3　公开设置 · 任务和录制根目录　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|undefined · undefined|
|原始输入|状态响应不含两个主机路径|
|独立结论|应为未公开|
|源码|showcase/replay.js:262–274，dashboard/pages/workbench.js:310|
|具体逻辑|拼接缺失字段|
|复现|公开设置页查看观测服务|
|影响范围|只影响设置说明|
|最小修复建议|空值用未公开，禁止加入本机路径|
|修复后验证|验证无 undefined 且无私有路径|
|证据|[browser-public.json](audit/browser-public.json)|

### A24　P3　离线分布 API · 空窗口权重字段　CONFIRMED_BUG

|检查项|记录|
|---|---|
|当前显示|未返回 weight_ms|
|原始输入|两采样点间 1 ms 空区间|
|独立结论|本地约定 weight_ms=0，time_mean=null|
|源码|showcase/replay.js:333–356，server/distributions.py:62,115–116|
|具体逻辑|空数据回退对象遗漏权重|
|复现|运行 browser.py 的空区间查询|
|影响范围|消费 API 或导出字段，不改已有均值|
|最小修复建议|沿用服务空对象结构|
|修复后验证|对照零样本、单样本的完整键集合|
|证据|[browser-public.json](audit/browser-public.json) · [weighted.tsv](audit/weighted.tsv)|

## 附表二　各页面展示项覆盖

|路由|出现数|展示项|PASS|确认错误|可疑|限制|未核|不适用|直接关联问题|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
|overview|392|76|47|4|2|0|23|0|A01,A07,A08,A17|
|hardware|19|19|14|2|0|0|3|0|A01|
|process|39|35|26|0|0|0|9|0|—|
|network|54|54|32|2|0|0|20|0|A08|
|robot|111|87|25|5|0|1|56|0|A01,A22|
|latency|228|61|33|3|0|4|21|0|A01,A04,A10,A19|
|exploration|23|22|18|0|0|1|3|0|A18|
|map|23|22|18|0|0|1|3|0|A18|
|plans|27|27|19|0|0|1|7|0|A18|
|vision|62|30|23|0|0|1|6|0|A18|
|patrol|18|18|0|0|0|18|0|0|—|
|experiments|456|54|0|0|0|53|1|0|—|
|training|11|11|0|0|0|11|0|0|—|
|performance|32|30|0|0|0|30|0|0|—|
|history|102|25|9|2|0|0|14|0|A09,A15|
|collection|10|10|0|0|0|1|9|0|A23|
|reports|6|6|0|1|0|0|5|0|A12|
|incidents|15|15|0|0|0|2|13|0|A16|
|events|9|9|0|0|0|0|9|0|—|
|settings|20|20|9|1|0|0|10|0|A13|

## 附表三　逐项指标审计

前端位置是表达式、控件声明或动态模块入口。证据对应的选区、精度、计算式和字段链路请按 ID 查询 [完整表](audit/metrics.tsv)。动态重复行、标题和帮助的单独状态见 [反向索引](audit/reverse.tsv)。尚未触发的 [条件候选](audit/conditional.tsv) 单列。没有可比原始输入的值不作物理真值证明。

表中 UI 指实际控件，raw 为末样本公开详情，其他 ID 见注册和专项。对同一渲染项，列出首个具备内容的样例。问题复现可来自不同时间或夹具，需按问题编号核对具体条件。

### 公开展示 · ROS2与机器人

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.robot.21a3f74e2|ROS2与机器人|业务话题更新情况|ROS 2 订阅、图端点、回调|未取得|未核|未核|未见已订阅业务话题超时 · 0 个话题存在端点策略冲突|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:483|
|ui.robot.0d1744236|ROS2与机器人|当前任务进展|ROS 2 订阅、图端点、回调|未取得|未核|未核|未取得新鲜的任务状态|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:484|
|ui.robot.1121471a0|ROS2与机器人|方向|ROS 2 订阅、图端点、回调|未取得|未核|未核|发布|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:62|
|ui.robot.e93372533|ROS2与机器人|Node|ROS 2 订阅、图端点、回调|vision 库末样本|/robotscope_benchmark_camera|/robotscope_benchmark_camera|/robotscope_benchmark_camera|/robotscope_benchmark_camera|PASS|—|dashboard/pages/robot.js:62|
|ui.robot.7e61847d6|ROS2与机器人|Topic|ROS 2 订阅、图端点、回调|vision 库末样本|/parameter_events|/parameter_events|/parameter_events|/parameter_events|PASS|—|dashboard/pages/robot.js:62|
|ui.robot.0d12cbd65|ROS2与机器人|类别|ROS 2 订阅、图端点、回调|未取得|未核|未核|Service|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:67|
|ui.robot.d44e9b3d3|ROS2与机器人|名称|ROS 2 订阅、图端点、回调|vision 库末样本|/robot_vision_detector/describe_parameters|/robot_vision_detector/describe_parameters|/robot_vision_detector/describe_parameters|/robot_vision_detector/describe_parameters|PASS|—|dashboard/pages/robot.js:67|
|ui.robot.ba40014ff|ROS2与机器人|类型|ROS 2 订阅、图端点、回调|vision 库末样本|rcl_interfaces/srv/DescribeParameters|rcl_interfaces/srv/DescribeParameters|rcl_interfaces/srv/DescribeParameters|rcl_interfaces/srv/DescribeParameters|PASS|—|dashboard/pages/robot.js:67|
|ui.robot.2815754bc|ROS2与机器人|所选拓扑实体的实际端点|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:58|
|ui.robot.a2c81c5a9|ROS2与机器人|话题|ROS 2 订阅、图端点、回调|未取得|未核|未核|/robot_vision/results|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:218|
|ui.robot.db5c4891c|ROS2与机器人|接收 Hz|ROS 2 订阅、图端点、回调|归档文件或记录字段|7.896039939385099|7.896039939385099|7.9|7.8960399|PASS|—|dashboard/pages/robot.js:220|
|ui.robot.f0aca1e0e|ROS2与机器人|最近间隔 ms|ROS 2 订阅、图端点、回调|归档文件或记录字段|138.31943900004262|138.31943900004262|138.3|138.319439|PASS|—|dashboard/pages/robot.js:221|
|ui.robot.98a3a3a54|ROS2与机器人|距接收 s|ROS 2 订阅、图端点、回调|归档文件或记录字段|0.002|0.002|0|0.002|PASS|—|dashboard/pages/robot.js:222|
|ui.robot.04db1da26|ROS2与机器人|接收端单调时间 ms|ROS 2 订阅、图端点、回调|归档文件或记录字段|4557050|4557050|4,557,050|4557050.0|PASS|—|dashboard/pages/robot.js:223|
|ui.robot.440712bdc|ROS2与机器人|发布者|ROS 2 订阅、图端点、回调|未取得|未核|未核|1|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:224|
|ui.robot.e761cb546|ROS2与机器人|QoS|ROS 2 订阅、图端点、回调|未取得|未核|未核|RELIABLE · VOLATILE|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:225|
|ui.robot.958ee138b|ROS2与机器人|DDS 丢失|ROS 2 订阅、图端点、回调|归档文件或记录字段|0|0|0|0.0|PASS|—|dashboard/pages/robot.js:226|
|ui.robot.6320b4a87|ROS2与机器人|状态|ROS 2 订阅、图端点、回调|未取得|未核|未核|收到数据|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:227|
|ui.robot.630e5531e|ROS2与机器人|关节|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:252|
|ui.robot.1fb4d574d|ROS2与机器人|位置|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:252|
|ui.robot.0e14d148b|ROS2与机器人|速度|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:252|
|ui.robot.7300ccce5|ROS2与机器人|X · m/s²|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.212030f9a|ROS2与机器人|Y · m/s²|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.7d1da0524|ROS2与机器人|Z · m/s²|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.eb0007480|ROS2与机器人|X · rad/s|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.9c3e5a864|ROS2与机器人|Y · rad/s|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.132194e05|ROS2与机器人|Z · rad/s|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.398487c21|ROS2与机器人|雷达平面采样|采集循环、发送队列、心跳和自进程|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/charts.js:335|
|ui.robot.165546215|ROS2与机器人|平面里程计轨迹|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/charts.js:335|
|ui.robot.3b75dc49d|ROS2与机器人|IMU 加速度与角速度 · m/s²|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.19a0051c2|ROS2与机器人|IMU 加速度与角速度 · rad/s|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:239|
|ui.robot.8f0ef3b2b|ROS2与机器人|最近结果|ROS 2 订阅、图端点、回调|vision 库末样本|/robot_vision/results|/robot_vision/results|/robot_vision/results|/robot_vision/results|PASS|—|dashboard/pages/robot.js:411|
|ui.robot.a5b7b6717|ROS2与机器人|结果采样新鲜度|采集循环、发送队列、心跳和自进程|未取得|未核|未核|0 秒前收到|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:412|
|ui.robot.bbc7f847b|ROS2与机器人|滚动分位数观测数|ROS 2 订阅、图端点、回调|归档文件或记录字段|34 / 120|34 / 120|34 / 120|34.0 / 120.0|PASS|—|dashboard/pages/robot.js:420|
|ui.robot.1009c2f34|ROS2与机器人|待处理帧 / 本地丢弃|ROS 2 订阅、图端点、回调|归档文件或记录字段|0 / 27|0 / 27|0 / 27|0.0 / 27.0|PASS|—|dashboard/pages/robot.js:421|
|ui.robot.d89d6588f|ROS2与机器人|本帧检测数量|ROS 2 订阅、图端点、回调|归档文件或记录字段|18|18|18|18.0|PASS|—|dashboard/pages/robot.js:425|
|ui.robot.9c2d17f2e|ROS2与机器人|已载推理错误事件|ROS 2 订阅、图端点、回调|未取得|未核|未核|0|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:426|
|ui.robot.948e2b310|ROS2与机器人|图像来源|ROS 2 订阅、图端点、回调|未取得|未核|未核|可在视觉与语义感知查看归档证据|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:430|
|ui.robot.9e79982d8|ROS2与机器人|上一输出序号|ROS 2 订阅、图端点、回调|归档文件或记录字段|40|40|40|40.0|PASS|—|dashboard/pages/robot.js:448|
|ui.robot.001cdeb17|ROS2与机器人|发布耗时|ROS 2 订阅、图端点、回调|归档文件或记录字段|0.204084|0.204084|0.2 ms|0.204084|PASS|—|dashboard/pages/robot.js:449|
|ui.robot.aed5a680a|ROS2与机器人|预览编码耗时|ROS 2 订阅、图端点、回调|未取得|未核|未核|— ms|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:450|
|ui.robot.513411c62|ROS2与机器人|输入 · FPS|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|5 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/pages/robot.js:378|
|ui.robot.45c7d7bc9|ROS2与机器人|输出 · FPS|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|5 个坐标点|最大坐标误差 0.04789 px|PASS|—|dashboard/pages/robot.js:378|
|ui.robot.52e7a6cf6|ROS2与机器人|本帧 · ms|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|5 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/pages/robot.js:379|
|ui.robot.7b4222319|ROS2与机器人|P50 · ms|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|5 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/pages/robot.js:379|
|ui.robot.da71146a5|ROS2与机器人|P95 · ms|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|5 个坐标点|最大坐标误差 0.04792 px|PASS|—|dashboard/pages/robot.js:379|
|ui.robot.afc0646d9|ROS2与机器人|P99 · ms|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|5 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/pages/robot.js:379|
|ui.robot.ad0c2de5b|ROS2与机器人|输入与检测输出 · FPS|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04789 px|PASS|—|dashboard/pages/robot.js:378|
|ui.robot.b18a57089|ROS2与机器人|推理延迟 · ms|ROS 2 订阅、图端点、回调|未取得|vision 库原始跨度或遥测序列|公开样本|20 个坐标点|最大坐标误差 0.04792 px|PASS|—|dashboard/pages/robot.js:379|
|ui.robot.8f81181ad|ROS2与机器人|探索任务 / Episode|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:469|
|ui.robot.bdb9a9b92|ROS2与机器人|当前 / 前一状态|ROS 2 订阅、图端点、回调|未取得|未核|未核|— / —|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:470|
|ui.robot.569967171|ROS2与机器人|当前拓扑节点 / 路径|ROS 2 订阅、图端点、回调|未取得|未核|未核|— / —|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:474|
|ui.robot.c5a1b4970|ROS2与机器人|目标坐标|ROS 2 订阅、图端点、回调|未取得|未核|未核|状态快照未提供目标坐标|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:478|
|ui.robot.6031f8253|ROS2与机器人|规划尝试 / 成功|ROS 2 订阅、图端点、回调|未取得|未核|未核|— / —|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:479|
|ui.robot.c42607190|ROS2与机器人|最近规划耗时|ROS 2 订阅、图端点、回调|未取得|未核|未核|— ms|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:483|
|ui.robot.7c642b7d5|ROS2与机器人|任务状态原因|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:484|
|ui.robot.1c6c23d43|ROS2与机器人|最近错误|ROS 2 订阅、图端点、回调|未取得|未核|未核|无已报告错误|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:485|
|ui.robot.a6728e2f5|ROS2与机器人|巡检状态|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:486|
|ui.robot.8ded21852|ROS2与机器人|传感器有效性|ROS 2 订阅、图端点、回调|未取得|未核|未核|未知|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:487|
|ui.robot.974e93b83|ROS2与机器人|位置 x / y|ROS 2 订阅、图端点、回调|未取得|未核|未核|— / — m|话题超时 5 秒应失效|CONFIRMED_BUG|P1 / A22|dashboard/pages/robot.js:497|
|ui.robot.3ef59632f|ROS2与机器人|线速度|ROS 2 订阅、图端点、回调|未取得|未核|未核|— m/s|话题超时 5 秒应失效|CONFIRMED_BUG|P1 / A22|dashboard/pages/robot.js:498|
|ui.robot.6d6c08422|ROS2与机器人|角速度|ROS 2 订阅、图端点、回调|未取得|未核|未核|— rad/s|话题超时 5 秒应失效|CONFIRMED_BUG|P1 / A22|dashboard/pages/robot.js:499|
|ui.robot.accdd1d37|ROS2与机器人|零速请求|ROS 2 订阅、图端点、回调|未取得|未核|未核|未采集|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:500|
|ui.robot.6efa46ef7|ROS2与机器人|保护输出|ROS 2 订阅、图端点、回调|未取得|未核|未核|未采集|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:508|
|ui.robot.74fb26211|ROS2与机器人|停车反馈|ROS 2 订阅、图端点、回调|未取得|未核|未核|未收到反馈|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:509|
|ui.robot.14c85c874|ROS2与机器人|里程计静止核验|ROS 2 订阅、图端点、回调|未取得|未核|未核|未知|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:510|
|ui.robot.2c9ea1099|ROS2与机器人|物理停车反馈|ROS 2 订阅、图端点、回调|未取得|未核|未核|未接入独立反馈|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:518|
|ui.robot.3d05ce660|ROS2与机器人|接收时间|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:460|
|ui.robot.f33daaf6d|ROS2与机器人|状态与原始线索|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:460|
|ui.robot.a488e93d6|ROS2与机器人|来源|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:535|
|ui.robot.6f0afac1c|ROS2与机器人|父帧|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:535|
|ui.robot.846394037|ROS2与机器人|子帧|ROS 2 订阅、图端点、回调|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:535|
|ui.robot.c47b54e84|ROS2与机器人|角色|ROS 2 订阅、图端点、回调|未取得|未核|未核|publishers|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:538|
|ui.robot.b260b013c|ROS2与机器人|可靠性|ROS 2 订阅、图端点、回调|未取得|未核|未核|RELIABLE|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:538|
|ui.robot.1b14f92d8|ROS2与机器人|持久性|ROS 2 订阅、图端点、回调|未取得|未核|未核|VOLATILE|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:538|
|ui.robot.0e7696009|ROS2与机器人|History|ROS 2 订阅、图端点、回调|未取得|未核|未核|UNKNOWN|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:538|
|ui.robot.f1dbc3397|ROS2与机器人|Depth|ROS 2 订阅、图端点、回调|未取得|未核|未核|0|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:538|
|ui.robot.3f947abcf|ROS2与机器人|NPU 厂商逐核原始读数|devfreq、thermal、debugfs|未取得|未核|未核|debugfs rknpu/load missing or unreadable|仅字符串或无权读取|LIMITATION|P0 / A01|dashboard/pages/robot.js:593|
|ui.robot.bc0c17c31|ROS2与机器人|驱动日志|devfreq、thermal、debugfs|未取得|未核|未核|kernel log requires on-demand access|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:597|
|ui.robot.e1506406a|ROS2与机器人|设备|ROS 2 订阅、图端点、回调|未取得|未核|未核|NPU|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:567|
|ui.robot.6396a6747|ROS2与机器人|驱动负载 %|devfreq、thermal、debugfs|未取得|未核|未核|100|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/pages/robot.js:569|
|ui.robot.02cb8b11f|ROS2与机器人|当前 MHz|ROS 2 订阅、图端点、回调|归档文件或记录字段|950000000|950000000|950|950.0|PASS|—|dashboard/pages/robot.js:570|
|ui.robot.6e89737a0|ROS2与机器人|数据来源|devfreq、thermal、debugfs|vision 库末样本|/sys/class/devfreq/27700000.npu|/sys/class/devfreq/27700000.npu|/sys/class/devfreq/27700000.npu|/sys/class/devfreq/27700000.npu|PASS|—|dashboard/pages/robot.js:571|
|ui.robot.75c71a9a9|ROS2与机器人|状态 / 原因|ROS 2 订阅、图端点、回调|未取得|未核|未核|已读取|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:572|
|ui.robot.106884b4c|ROS2与机器人|NPU · %|devfreq、thermal、debugfs|未取得|未核|未核|无首行或图形|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/pages/robot.js:575|
|ui.robot.64332679d|ROS2与机器人|GPU · %|devfreq、thermal、debugfs|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:575|
|ui.robot.90e5cbd26|ROS2与机器人|驱动负载趋势 · %|devfreq、thermal、debugfs|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/robot.js:575|

### 公开展示 · 事件

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.events.3d05ce660|事件|接收时间|设备和观察器事件、服务告警|未取得|未核|未核|2026/12/13 11:09:34|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:77|
|ui.events.9451c50e0|事件|设备 / 实例|设备和观察器事件、服务告警|未取得|未核|未核|RK3576-benchmark / a9132124|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:78|
|ui.events.337717173|事件|等级|设备和观察器事件、服务告警|未取得|未核|未核|信息|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:79|
|ui.events.89d302165|事件|中文名称|设备和观察器事件、服务告警|未取得|未核|未核|ROS 端点变化|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:80|
|ui.events.412004dc0|事件|原始事件类型|设备和观察器事件、服务告警|未取得|未核|未核|endpoints_changed|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:81|
|ui.events.3f302a2a7|事件|PID|设备和观察器事件、服务告警|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:82|
|ui.events.05c518eb9|事件|次数|设备和观察器事件、服务告警|未取得|未核|未核|1|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:83|
|ui.events.969980161|事件|观测详情|设备和观察器事件、服务告警|未取得|未核|未核|/rosout|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:84|
|ui.events.2b42a96ed|事件|各等级事件时间分布|设备和观察器事件、服务告警|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/events.js:25|

### 公开展示 · 全链路时延

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.latency.023f408c2|全链路时延|接收时刻|阶段、事件、预算和资源|未取得|未核|未核|11:09:36|接收时刻本身准确，不能替代业务时间|LIMITATION|P1 / A04|dashboard/pages/latency.js:185|
|ui.latency.1fc12f2e4|全链路时延|序号|阶段、事件、预算和资源|frames.tsv|50 个根段|30|30|30|PASS|—|dashboard/pages/latency.js:185|
|ui.latency.c4cbbc62b|全链路时延|Trace ID|图像进入本机至发布返回|vision 库全部视觉根段|a8272ba7f3da4d61b4dfb7ef2465ba2f|a8272ba7f3da4d61b4dfb7ef2465ba2f|dfb7ef2465ba2f|dfb7ef2465ba2f|PASS|—|dashboard/pages/latency.js:185|
|ui.latency.0b052b070|全链路时延|观测值 · ms|阶段、事件、预算和资源|frames.tsv|50 个根段|231|231|231.000104|PASS|—|dashboard/pages/latency.js:179|
|ui.latency.851d2e436|全链路时延|判据|阶段、事件、预算和资源|未取得|未核|未核|分布尾部|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:185|
|ui.latency.cdc9b3a86|全链路时延|链路 / 实例|阶段、事件、预算和资源|未取得|未核|未核|视觉 · /robotscope_bench/camera · NPU · dcd13f14 · d7c14e411 · 1/1|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:162|
|ui.latency.008417fdd|全链路时延|核心指标 · ms|阶段、事件、预算和资源|未取得|未核|未核|视觉端到端时延?|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:163|
|ui.latency.6661c42b5|全链路时延|样本|阶段、事件、预算和资源|frames.tsv|50 个根段|50|50|50.0|PASS|—|dashboard/pages/latency.js:164|
|ui.latency.fa4cedf31|全链路时延|P50|阶段、事件、预算和资源|frames.tsv|50 个根段|127.194|127.194|127.194343|PASS|—|dashboard/pages/latency.js:165|
|ui.latency.aebf8ec13|全链路时延|P95|阶段、事件、预算和资源|frames.tsv|50 个根段|178.958|178.958|178.958276|PASS|—|dashboard/pages/latency.js:166|
|ui.latency.0a2efb1ea|全链路时延|P99|阶段、事件、预算和资源|frames.tsv|50 个根段|231|231|231.000104|PASS|—|dashboard/pages/latency.js:167|
|ui.latency.4b5d2d13e|全链路时延|最大观测值|阶段、事件、预算和资源|frames.tsv|50 个根段|231|231|231.000104|PASS|—|dashboard/pages/latency.js:168|
|ui.latency.bd8dbd572|全链路时延|预算|阶段、事件、预算和资源|未取得|未核|未核|—|本次未配置视觉预算|LIMITATION|P2 / A19|dashboard/pages/latency.js:169|
|ui.latency.4b476bd22|全链路时延|超限率|阶段、事件、预算和资源|未取得|未核|未核|—|本次未配置视觉预算|LIMITATION|P2 / A19|dashboard/pages/latency.js:170|
|ui.latency.6320b4a87|全链路时延|状态|阶段、事件、预算和资源|未取得|未核|未核|预算未配置|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:171|
|ui.latency.711116397|全链路时延|均值|阶段、事件、预算和资源|frames.tsv|50 个根段|134.501|134.501|134.50086810000002|PASS|—|dashboard/pages/latency.js:211|
|ui.latency.02a63f9fb|全链路时延|时延预算|阶段、事件、预算和资源|未取得|未核|未核|未配置|本次未配置视觉预算|LIMITATION|P2 / A19|dashboard/pages/latency.js:103|
|ui.latency.148b57d90|全链路时延|有效样本|阶段、事件、预算和资源|归档文件或记录字段|50|50|50|50.0|PASS|—|dashboard/pages/latency.js:209|
|ui.latency.3c23646fb|全链路时延|视觉端到端时延 · ms|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|50 个坐标点|最大坐标误差 0.04975 px|PASS|—|dashboard/pages/latency.js:312|
|ui.latency.9e66adb05|全链路时延|模型推理调用 · ms|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|50 个坐标点|最大坐标误差 0.04975 px|PASS|—|dashboard/pages/latency.js:312|
|ui.latency.30608728c|全链路时延|时延趋势 · ms|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|100 个坐标点|最大坐标误差 0.04975 px|PASS|—|dashboard/pages/latency.js:312|
|ui.latency.9e7d29223|全链路时延|时延直方图及累积分布图|阶段、事件、预算和资源|未取得|50 个视觉根段|16 个桶|16 桶及累计曲线|合计 50，末点 100%|PASS|—|dashboard/components/profileCharts.js:14|
|ui.latency.59eb8d03e|全链路时延|阶段|阶段、事件、预算和资源|未取得|未核|未核|视觉端到端时延|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:252|
|ui.latency.546f6cb94|全链路时延|参考耗时|阶段、事件、预算和资源|归档文件或记录字段|127.194343|127.194343|127.1943|127.194343|PASS|—|dashboard/components/waterfall.js:105|
|ui.latency.2ce9479ad|全链路时延|所选耗时|阶段、事件、预算和资源|归档文件或记录字段|231.000104|231.000104|231.0001|231.000104|PASS|—|dashboard/components/waterfall.js:105|
|ui.latency.6f503b761|全链路时延|变化量|阶段、事件、预算和资源|未取得|未核|未核|103.8058|同名阶段诊断配对与表格不同|CONFIRMED_BUG|P1 / A10|dashboard/components/waterfall.js:105|
|ui.latency.43df478b1|全链路时延|变化比例|阶段、事件、预算和资源|归档文件或记录字段|81.61193222248883|81.61193222248883|81.61%|81.6119322|PASS|—|dashboard/components/waterfall.js:105|
|ui.latency.b87e67c7d|全链路时延|指标|阶段、事件、预算和资源|未取得|未核|未核|发布调用?|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:207|
|ui.latency.80b19d68b|全链路时延|单位|阶段、事件、预算和资源|未取得|未核|未核|ms|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:208|
|ui.latency.65364e6fd|全链路时延|缺失|图像进入本机至发布返回|vision 库全部视觉根段|原始各行见证据|派生字段，见证据|0|0|PASS|—|dashboard/pages/latency.js:210|
|ui.latency.35372df61|全链路时延|标准差|图像进入本机至发布返回|vision 库视觉发布阶段|原始各行见证据|派生字段，见证据|0.06|0.06|PASS|—|dashboard/pages/latency.js:212|
|ui.latency.7e434810f|全链路时延|观察器回调耗时 · ms|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:312|
|ui.latency.7b1a20a3e|全链路时延|CPU 使用率 · %|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|16 个坐标点|最大坐标误差 0.04948 px|PASS|—|dashboard/components/correlation.js:319|
|ui.latency.3e59fffec|全链路时延|NPU 负载 · %|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|7 个坐标点|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/components/correlation.js:319|
|ui.latency.330da7881|全链路时延|非回环接收速率 · KiB/s|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|7 个坐标点|最大坐标误差 0.04572 px|PASS|—|dashboard/components/correlation.js:323|
|ui.latency.385355127|全链路时延|非回环发送速率 · KiB/s|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|7 个坐标点|最大坐标误差 0.04745 px|PASS|—|dashboard/components/correlation.js:323|
|ui.latency.88d410d99|全链路时延|等待队列长度 · 帧|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|50 个坐标点|最大坐标误差 0.04975 px|PASS|—|dashboard/components/correlation.js:329|
|ui.latency.57c89f99e|全链路时延|CPU、NPU 与时延关联 · %|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|14 个坐标点|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/components/correlation.js:319|
|ui.latency.30692681b|全链路时延|网络吞吐与时延关联 · KiB/s|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|14 个坐标点|最大坐标误差 0.04745 px|PASS|—|dashboard/components/correlation.js:323|
|ui.latency.dcbff02a6|全链路时延|同帧队列长度 · 帧|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|50 个坐标点|最大坐标误差 0.04975 px|PASS|—|dashboard/components/correlation.js:329|
|ui.latency.25c730d04|全链路时延|线程活动与重叠|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:47|
|ui.latency.3144d167b|全链路时延|进程实例|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:209|
|ui.latency.92f20b9fa|全链路时延|已接收|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:210|
|ui.latency.9c59d7b04|全链路时延|缓冲区占用 / 容量|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:211|
|ui.latency.0286dc4eb|全链路时延|生产端丢失|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:212|
|ui.latency.7985b80bf|全链路时延|丢失率|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:213|
|ui.latency.21ef30c41|全链路时延|接收端丢弃|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:214|
|ui.latency.a92031cbe|全链路时延|服务端处理 ms|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:215|
|ui.latency.3a3a1b927|全链路时延|分钟起点|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:251|
|ui.latency.75da75f48|全链路时延|进程 / 话题 / 模型 / 批次|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:253|
|ui.latency.5f8ba36fd|全链路时延|均值 ms|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:255|
|ui.latency.2b0e4b4dd|全链路时延|最大观测值 ms|阶段、事件、预算和资源|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:256|
|ui.latency.1c82e5547|全链路时延|CPU 使用率|阶段、事件、预算和资源|归档文件或记录字段|3.0030030030030033|3.0030030030030033|3.003 %|3.003003|PASS|—|dashboard/pages/latency.js:28|
|ui.latency.92d13afee|全链路时延|常驻内存|阶段、事件、预算和资源|归档文件或记录字段|3809280|3809280|3,809,280 B|3809280.0|PASS|—|dashboard/pages/latency.js:28|
|ui.latency.db08006da|全链路时延|采集耗时|阶段、事件、预算和资源|归档文件或记录字段|19.18334|19.18334|19.183 ms|19.18334|PASS|—|dashboard/pages/history.js:196|
|ui.latency.57f17399f|全链路时延|遥测心跳往返时间|阶段、事件、预算和资源|归档文件或记录字段|0|0|0 ms|0.0|PASS|—|dashboard/pages/latency.js:28|
|ui.latency.199a452cd|全链路时延|数据库事务耗时|阶段、事件、预算和资源|未取得|未核|未核|暂无有效样本|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:28|
|ui.latency.8b7b0b24f|全链路时延|采集耗时 · ms|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04712 px|PASS|—|dashboard/components/correlation.js:237|
|ui.latency.deb88908c|全链路时延|遥测心跳往返时间 · ms|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/components/correlation.js:237|
|ui.latency.964cff028|全链路时延|采集与遥测往返 · ms|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|19 个坐标点|最大坐标误差 0.04712 px|PASS|—|dashboard/components/correlation.js:237|
|ui.latency.749557220|全链路时延|采集端 CPU · %|阶段、事件、预算和资源|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/components/correlation.js:241|

### 公开展示 · 历史

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.history.a63280253|历史|会话|同会话记录和窗口|未取得|未核|未核|40abd67214374c36993065b7ced37d2d|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:22|
|ui.history.7a6c415b9|历史|开始 / 结束|同会话记录和窗口|未取得|未核|未核|2026/12/13 11:09:29 / 2026/12/13 11:09:39|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:23|
|ui.history.04a95e065|历史|时长|同会话记录和窗口|归档文件或记录字段|9.526|9.526|9.5 秒|9.526|PASS|—|dashboard/pages/history.js:24|
|ui.history.077e4f50a|历史|设备数|同会话记录和窗口|归档文件或记录字段|1|1|1|1.0|PASS|—|dashboard/pages/history.js:25|
|ui.history.6ba51a529|历史|样本数|同会话记录和窗口|归档文件或记录字段|10|10|10|10.0|PASS|—|dashboard/pages/history.js:26|
|ui.history.6320b4a87|历史|状态|同会话记录和窗口|未取得|未核|未核|已停止|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:27|
|ui.history.cdf04d177|历史|结束原因|同会话记录和窗口|未取得|未核|未核|SIGTERM|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:28|
|ui.history.ba254420e|历史|警告 / 故障|同会话记录和窗口|未取得|未核|未核|0 / 0|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:29|
|ui.history.9d262d59c|历史|采样覆盖|同会话记录和窗口|未取得|未核|未核|2026/12/13 11:09:30 – 2026/12/13 11:09:38|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:30|
|ui.history.9451c50e0|历史|设备 / 实例|同会话记录和窗口|未取得|未核|未核|RK3576-benchmark / a9132124-a46a-4539-9e20-6c23c3650d4f|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:66|
|ui.history.4aff6dd33|历史|观测起止|同会话记录和窗口|未取得|未核|未核|2026/12/13 11:09:30 – 2026/12/13 11:09:38|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:67|
|ui.history.b87e67c7d|历史|指标|同会话记录和窗口|未取得|未核|未核|内存使用率 (%)|两个视觉计数显示 ms|CONFIRMED_BUG|P2 / A09|dashboard/pages/history.js:69|
|ui.history.711116397|历史|均值|同会话记录和窗口|未取得|未核|未核|41.94|请求失败保留旧统计|CONFIRMED_BUG|P2 / A15|dashboard/pages/history.js:70|
|ui.history.5fa34377d|历史|峰值|同会话记录和窗口|未取得|未核|未核|43.32|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:71|
|ui.history.d2b3a9087|历史|有效读数|同会话记录和窗口|未取得|未核|未核|10|缺少独立参照|BLOCKED|—|dashboard/pages/history.js:72|
|ui.history.cc43dc69a|历史|实例|同会话记录和窗口|未取得|未核|未核|A · RK3576-benchmark / a9132124-a|缺少独立参照|BLOCKED|—|dashboard/components/distribution.js:98|
|ui.history.a10e8a885|历史|有效 / 缺失|同会话记录和窗口|归档文件或记录字段|9 / 1|9 / 1|9 / 1|9.0 / 1.0|PASS|—|dashboard/components/distribution.js:99|
|ui.history.316dd3a6b|历史|最小 / 最大|同会话记录和窗口|归档文件或记录字段|14.178168130489333 / 41.22807017543859|14.178168130489333 / 41.22807017543859|14.2 / 41.2|14.1781681 / 41.2280702|PASS|—|dashboard/components/distribution.js:100|
|ui.history.fc3759652|历史|样本均值|同会话记录和窗口|归档文件或记录字段|21.598752871940217|21.598752871940217|21.6|21.5987529|PASS|—|dashboard/components/distribution.js:101|
|ui.history.609d69102|历史|时间加权均值|同会话记录和窗口|归档文件或记录字段|21.923106662967356|21.923106662967356|21.9|21.9231067|PASS|—|dashboard/components/distribution.js:102|
|ui.history.35372df61|历史|标准差|同会话记录和窗口|归档文件或记录字段|7.344214091234274|7.344214091234274|7.3|7.3442141|PASS|—|dashboard/components/distribution.js:103|
|ui.history.bc960f7ca|历史|P50 / P95 / P99|同会话记录和窗口|归档文件或记录字段|19.647355163727966 / 41.22807017543859 / 41.22807017543859|19.647355163727966 / 41.22807017543859 / 41.22807017543859|19.6 / 41.2 / 41.2|19.6473552 / 41.2280702 / 41.2280702|PASS|—|dashboard/components/distribution.js:104|
|ui.history.263480c0d|历史|接收范围|同会话记录和窗口|未取得|未核|未核|2026/12/13 11:09:30 – 2026/12/13 11:09:38|缺少独立参照|BLOCKED|—|dashboard/components/distribution.js:105|
|ui.history.233909e6d|历史|各自接收时间范围 0–100% · 每桶实测最大值 · 归档数据趋势|同会话记录和窗口|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/distribution.js:11|
|ui.history.84753a158|历史|16 个等宽数值区间 · 14.2 至 41.2 · 归档数据趋势|同会话记录和窗口|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/distribution.js:11|

### 公开展示 · 地图

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.map.0570f8e65|地图|状态 / 阶段|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|COMPLETED · NONE|COMPLETED · NONE|COMPLETED · NONE|PASS|—|dashboard/pages/missions.js:658|
|ui.map.cdf04d177|地图|结束原因|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|PASS|—|dashboard/pages/missions.js:662|
|ui.map.bcfe153b4|地图|探索距离 / 仿真耗时|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|118.7287521250412 / 1563.469298|118.73 m / 1,563.5 s|118.7287521 / 1563.469298|PASS|—|dashboard/pages/missions.js:663|
|ui.map.1d05dc9fe|地图|返航误差|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.030976783246909622|0.031 m|0.0309768|PASS|—|dashboard/pages/missions.js:667|
|ui.map.af8013a56|地图|可达自由覆盖率|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|null|缺少独立真值|任务无独立可达区域真值|LIMITATION|P2 / A18|dashboard/pages/missions.js:671|
|ui.map.8eb95da50|地图|定位实例 / 类别|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|11 / 5|11 / 5|11.0 / 5.0|PASS|—|dashboard/pages/missions.js:677|
|ui.map.00c875e60|地图|二维框 / 待定位轨迹|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|4343 / 111|4343 / 111|4343.0 / 111.0|PASS|—|dashboard/pages/missions.js:681|
|ui.map.bd996259d|地图|相机处理帧 / 推理 P95|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|7025 / 118.12|7,025 / 118.1 ms|7025.0 / 118.12|PASS|—|dashboard/pages/missions.js:692|
|ui.map.bf700d566|地图|DFS 节点 / 路径|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|15 / 24|15 / 24|15.0 / 24.0|PASS|—|dashboard/pages/missions.js:699|
|ui.map.a8b1c04a8|地图|规划次数 / 失败|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|73 / 5|73 / 5|73.0 / 5.0|PASS|—|dashboard/pages/missions.js:703|
|ui.map.fc1477214|地图|编号|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|OBJ-0003|OBJ-0003|OBJ-0003|PASS|—|dashboard/pages/missions.js:267|
|ui.map.0d12cbd65|地图|类别|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|cardboard_box|纸箱|纸箱|PASS|—|dashboard/pages/missions.js:272|
|ui.map.4a63add07|地图|位置 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|6.22 / -0.64|6.22, -0.64|6.22 / -0.64|PASS|—|dashboard/pages/missions.js:267|
|ui.map.b4f01cf83|地图|置信度|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.99037|0.99|0.99037|PASS|—|dashboard/pages/missions.js:341|
|ui.map.cc7028f12|地图|观测数|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|517|517|517.0|PASS|—|dashboard/pages/missions.js:267|
|ui.map.4f86a35f0|地图|定位方式|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|multiview_bearings|multiview_bearings|multiview_bearings|PASS|—|dashboard/pages/missions.js:267|
|ui.map.e0c64ca51|地图|识别证据|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|查看同帧照片|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:267|
|ui.map.4cfdb06c6|地图|二维检测框|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|1217|1217|1217.0|PASS|—|dashboard/pages/missions.js:272|
|ui.map.e0fa441fa|地图|定位实例|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|2|2|2.0|PASS|—|dashboard/pages/missions.js:272|
|ui.map.59eb8d03e|地图|阶段|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|探索|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:275|
|ui.map.3f0b10d62|地图|距离 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|17.715716237333364|17.72|17.7157162|PASS|—|dashboard/pages/missions.js:276|
|ui.map.98535abe8|地图|米制坐标地图，可拖动平移、滚轮缩放或点击查看实测要素|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/spatial.js:32|

### 公开展示 · 实验对比

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.experiments.5253040db|实验对比|任务|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|1796552079800043595-22312|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:336|
|ui.experiments.7ac76ffbb|实验对比|坐标配准 x/y/yaw|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|-3.849720487754931, -2.8097685340250154, 0.005954116831409597|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:337|
|ui.experiments.4973a12e6|实验对比|匹配门限 m|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0.65|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:338|
|ui.experiments.1a82b0afd|实验对比|逐件匹配|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|10|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:339|
|ui.experiments.45284efc0|实验对比|漏报 / 误报|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0 / 0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:340|
|ui.experiments.c6f305e9b|实验对比|参考|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|同一 Fortress 房间，独立逐件匹配。仿真提供实际 RGB、激光和里程计，真实 RK3576 执行导航、NPU 推理和报告导出。|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:341|
|ui.experiments.b87e67c7d|实验对比|指标|docs/evidence/lab/*.json|未取得|未核|未核|有效样本?|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:328|
|ui.experiments.80b19d68b|实验对比|单位|docs/evidence/lab/*.json|未取得|未核|未核|个|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:713|
|ui.experiments.db9a4c7d4|实验对比|CPU|docs/evidence/lab/*.json|未取得|未核|未核|9|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.e7e436371|实验对比|NPU|docs/evidence/lab/*.json|未取得|未核|未核|47|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.fe5b7f465|实验对比|变化量（后组 − 前组）|docs/evidence/lab/*.json|未取得|未核|未核|38|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:713|
|ui.experiments.559aead08|实验对比|A|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|90.676|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:328|
|ui.experiments.df7e70e50|实验对比|B|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|54.817|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:328|
|ui.experiments.0861c57e9|实验对比|B − A|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|条件不同|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:328|
|ui.experiments.d26b480dd|实验对比|相对变化|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|—|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:328|
|ui.experiments.fc1477214|实验对比|编号|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|OBJ-0006|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:344|
|ui.experiments.0d12cbd65|实验对比|类别|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|bottle|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:243|
|ui.experiments.9991e7d27|实验对比|误差 m|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0.051|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:344|
|ui.experiments.6bd27345e|实验对比|观测帧|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|427|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:344|
|ui.experiments.7f72f06a8|实验对比|场景|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|room|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:416|
|ui.experiments.5f76b2bf8|实验对比|版本|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|Baseline|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:417|
|ui.experiments.70fd1f2de|实验对比|终态|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|COMPLETED|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:418|
|ui.experiments.fbcd82986|实验对比|规划轮数|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|1|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:419|
|ui.experiments.8a9fb5d58|实验对比|障碍停车|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:420|
|ui.experiments.344908201|实验对比|实走 m|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:421|
|ui.experiments.65d40e03a|实验对比|已测 / 可观测自由格|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|5120 / 5120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:422|
|ui.experiments.f17b1bf69|实验对比|覆盖 %|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|100|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:423|
|ui.experiments.6315ca38e|实验对比|地图龄期 s|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0.05|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:451|
|ui.experiments.136de7a8c|实验对比|拒绝|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|1|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:451|
|ui.experiments.a25cc3e06|实验对比|限速步数|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:451|
|ui.experiments.844d86bff|实验对比|父节点误差 m|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0.094951|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:451|
|ui.experiments.9634fb083|实验对比|参数|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|map_resolution|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:464|
|ui.experiments.a7ac587ab|实验对比|基线|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0.05|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:464|
|ui.experiments.3c2e8a4c0|实验对比|修订|ros2_ws/src/autonomous_exploration/docs/validation|未取得|未核|未核|0.05|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:464|
|ui.experiments.150727bc1|实验对比|耗时 · ms · 归档数据趋势|docs/evidence/lab/*.json|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/experiments.js:642|
|ui.experiments.86814b1e0|实验对比|关闭监控|docs/evidence/lab/*.json|未取得|未核|未核|47|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.f75e51006|实验对比|开启监控|docs/evidence/lab/*.json|未取得|未核|未核|47|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.5748f1036|实验对比|常规周期|docs/evidence/lab/*.json|未取得|未核|未核|12|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.3c8c74dc2|实验对比|短周期|docs/evidence/lab/*.json|未取得|未核|未核|23|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.87a46a030|实验对比|空载|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.a513cf5c2|实验对比|同进程网格搜索|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.a5384201c|实验对比|同核计算竞争|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.923d37497|实验对比|基准减速度|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.9c3eb0f1f|实验对比|对照减速度|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.930806859|实验对比|继承亲和性|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.68575611f|实验对比|单核绑定|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.45ba92385|实验对比|直接收发|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.a9330b93d|实验对比|接收前延迟|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.63d90d977|实验对比|复制|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/components/tables.js:185|
|ui.experiments.7a4597ca2|实验对比|共享只读视图|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.dcfe516d1|实验对比|同步|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.5e02c445e|实验对比|单工作线程|docs/evidence/lab/*.json|未取得|未核|未核|120|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.2783fae76|实验对比|有界 FIFO|docs/evidence/lab/*.json|未取得|未核|未核|82|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|
|ui.experiments.0c888b455|实验对比|仅最新帧|docs/evidence/lab/*.json|未取得|未核|未核|78|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:642|

### 公开展示 · 巡检

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.patrol.75790dc89|巡检|有效区段|validation/patrol/mission|未取得|未核|未核|3|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:289|
|ui.patrol.7b279b87a|巡检|实测距离 m|validation/patrol/mission|未取得|未核|未核|74.178|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:290|
|ui.patrol.9819e622d|巡检|处理帧|validation/patrol/mission|未取得|未核|未核|10195|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:291|
|ui.patrol.4cfdb06c6|巡检|二维检测框|validation/patrol/mission|未取得|未核|未核|9017|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:292|
|ui.patrol.9e4f02f18|巡检|有效 FPS|validation/patrol/mission|未取得|未核|未核|7.141|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:293|
|ui.patrol.68d5fd70f|巡检|参考坐标系|validation/patrol/mission|未取得|未核|未核|odom|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:294|
|ui.patrol.d2b6985d9|巡检|grid_m|validation/patrol/mission|未取得|未核|未核|0.16|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.eeaa60299|巡检|laser_known_free_m2|validation/patrol/mission|未取得|未核|未核|335.258|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.0ad86edfd|巡检|camera_seen_free_m2|validation/patrol/mission|未取得|未核|未核|278.144|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.ebb64e972|巡检|known_free_not_seen_m2|validation/patrol/mission|未取得|未核|未核|57.114|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.0c5918854|巡检|unknown_in_sampled_rectangle_m2|validation/patrol/mission|未取得|未核|未核|344.371|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.71d86f959|巡检|visited_center_cells|validation/patrol/mission|未取得|未核|未核|459|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.bb739a6ae|巡检|laser_projected_camera_frames|validation/patrol/mission|未取得|未核|未核|1310|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:305|
|ui.patrol.a19358aa5|巡检|运行号|validation/patrol/mission|未取得|未核|未核|20261203T215425+0800-450ce839|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:278|
|ui.patrol.56b06a031|巡检|停止原因|validation/patrol/mission|未取得|未核|未核|guard_or_odometry_no_motion_feedback|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:278|
|ui.patrol.befb47dac|巡检|仿真外墙钟 s|validation/patrol/mission|未取得|未核|未核|125.3|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:278|
|ui.patrol.3f0b10d62|巡检|距离 m|validation/patrol/mission|未取得|未核|未核|5.9|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:278|
|ui.patrol.8fca52572|巡检|确认静止|validation/patrol/mission|未取得|未核|未核|有反馈|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:278|

### 公开展示 · 性能基准

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.performance.e1506406a|性能基准|设备|validation/robotscope|未取得|未核|未核|EmbedFire LubanCat-3|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:484|
|ui.performance.5b50d7c4b|性能基准|系统|validation/robotscope|未取得|未核|未核|Ubuntu 22.04.5 LTS|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:485|
|ui.performance.b949c922b|性能基准|Git|validation/robotscope|未取得|未核|未核|ad1777b80253813ce78b1261aee7a596aae35e34|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:486|
|ui.performance.f4f27591c|性能基准|预热输出数|validation/robotscope|未取得|未核|未核|10|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:487|
|ui.performance.e100c3427|性能基准|遥测周期 ms|validation/robotscope|未取得|未核|未核|1000|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:488|
|ui.performance.620226469|性能基准|批次|validation/robotscope|未取得|未核|未核|first|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:491|
|ui.performance.fdc390061|性能基准|监控|validation/robotscope|未取得|未核|未核|off|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:492|
|ui.performance.7b25dc62e|性能基准|输入 Hz|validation/robotscope|未取得|未核|未核|15|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:493|
|ui.performance.0ca712eb0|性能基准|输出 Hz|validation/robotscope|未取得|未核|未核|7.945|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:494|
|ui.performance.66a75687a|性能基准|推理 P50/P95/P99 ms|validation/robotscope|未取得|未核|未核|46.32 / 57.304 / 60.982|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:495|
|ui.performance.2274cae12|性能基准|遥测 B/s|validation/robotscope|未取得|未核|未核|—|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:496|
|ui.performance.6ba51a529|性能基准|样本数|validation/robotscope|未取得|未核|未核|158|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:497|
|ui.performance.47a270081|性能基准|模式|validation/robotscope|未取得|未核|未核|off|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:537|
|ui.performance.5266546dc|性能基准|窗口 s|validation/robotscope|未取得|未核|未核|15|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:538|
|ui.performance.60c5822a6|性能基准|实收数 / Hz|validation/robotscope|未取得|未核|未核|119 / 7.963|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:539|
|ui.performance.c4d633012|性能基准|推理 P50 / P95 / P99 ms|validation/robotscope|未取得|未核|未核|29.15 / 45.157 / 53.667|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:540|
|ui.performance.7f1f33c35|性能基准|本机响应 P95 ms|validation/robotscope|未取得|未核|未核|151.3|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:541|
|ui.performance.b87509caf|性能基准|Agent 单核 %|validation/robotscope|未取得|未核|未核|—|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:543|
|ui.performance.1887f38db|性能基准|轮次 / 监控|validation/robotscope|未取得|未核|未核|1 / off|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:564|
|ui.performance.a36fb4dd8|性能基准|耗墙钟 s|validation/robotscope|未取得|未核|未核|5.005|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:565|
|ui.performance.89158f043|性能基准|进程 CPU s|validation/robotscope|未取得|未核|未核|4.9959|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:566|
|ui.performance.abd098eaf|性能基准|峰值 RSS KiB|validation/robotscope|未取得|未核|未核|18132|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:567|
|ui.performance.3e07d26fb|性能基准|规划 / 失败|validation/robotscope|未取得|未核|未核|25 / 0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:568|
|ui.performance.3f0b10d62|性能基准|距离 m|validation/robotscope|未取得|未核|未核|56.19|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:278|
|ui.performance.70fd1f2de|性能基准|终态|validation/robotscope|未取得|未核|未核|COMPLETED|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:418|
|ui.performance.c3e860113|性能基准|轮数|validation/robotscope|未取得|未核|未核|2|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:591|
|ui.performance.5178f59d3|性能基准|板端采集单核 %|validation/robotscope|未取得|未核|未核|0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:592|
|ui.performance.70d3d820b|性能基准|PC 采集单核 %|validation/robotscope|未取得|未核|未核|0|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:593|
|ui.performance.282e82a1f|性能基准|视觉 Hz|validation/robotscope|未取得|未核|未核|8|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:594|
|ui.performance.1a5a28031|性能基准|控制回调工作 P99 ms|validation/robotscope|未取得|未核|未核|2.6|仅核归档来源，未证明实验外推性或物理真值|LIMITATION|—|dashboard/pages/experiments.js:595|

### 公开展示 · 报告

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.reports.a488e93d6|报告|来源|只读文件清单与下载|未取得|未核|未核|模型训练与评估|缺少独立参照|BLOCKED|—|dashboard/pages/experiments.js:133|
|ui.reports.ba40014ff|报告|类型|只读文件清单与下载|未取得|未核|未核|csv|缺少独立参照|BLOCKED|—|dashboard/pages/experiments.js:133|
|ui.reports.39932f24f|报告|文件|只读文件清单与下载|未取得|未核|未核|validation/public-train/train/results.csv|缺少独立参照|BLOCKED|—|dashboard/pages/experiments.js:133|
|ui.reports.6ba2da34b|报告|大小 KiB|只读文件清单与下载|未取得|未核|未核|0.3|缺少独立参照|BLOCKED|—|dashboard/pages/experiments.js:133|
|ui.reports.0a5f9a892|报告|更新时间|只读文件清单与下载|未取得|未核|未核|2026/12/3 12:19:59|缺少独立参照|BLOCKED|—|dashboard/pages/experiments.js:133|
|ui.reports.4673a2306|报告|下载|只读文件清单与下载|未取得|未核|未核|下载公开版|任务文件链接生成失败，实验区另核|CONFIRMED_BUG|P2 / A12|dashboard/pages/experiments.js:133|

### 公开展示 · 探索

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.exploration.0570f8e65|探索|状态 / 阶段|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|COMPLETED · NONE|COMPLETED · NONE|COMPLETED · NONE|PASS|—|dashboard/pages/missions.js:658|
|ui.exploration.cdf04d177|探索|结束原因|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|PASS|—|dashboard/pages/missions.js:662|
|ui.exploration.bcfe153b4|探索|探索距离 / 仿真耗时|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|118.7287521250412 / 1563.469298|118.73 m / 1,563.5 s|118.7287521 / 1563.469298|PASS|—|dashboard/pages/missions.js:663|
|ui.exploration.1d05dc9fe|探索|返航误差|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.030976783246909622|0.031 m|0.0309768|PASS|—|dashboard/pages/missions.js:667|
|ui.exploration.af8013a56|探索|可达自由覆盖率|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|null|缺少独立真值|任务无独立可达区域真值|LIMITATION|P2 / A18|dashboard/pages/missions.js:671|
|ui.exploration.8eb95da50|探索|定位实例 / 类别|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|11 / 5|11 / 5|11.0 / 5.0|PASS|—|dashboard/pages/missions.js:677|
|ui.exploration.00c875e60|探索|二维框 / 待定位轨迹|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|4343 / 111|4343 / 111|4343.0 / 111.0|PASS|—|dashboard/pages/missions.js:681|
|ui.exploration.bd996259d|探索|相机处理帧 / 推理 P95|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|7025 / 118.12|7,025 / 118.1 ms|7025.0 / 118.12|PASS|—|dashboard/pages/missions.js:692|
|ui.exploration.bf700d566|探索|DFS 节点 / 路径|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|15 / 24|15 / 24|15.0 / 24.0|PASS|—|dashboard/pages/missions.js:699|
|ui.exploration.a8b1c04a8|探索|规划次数 / 失败|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|73 / 5|73 / 5|73.0 / 5.0|PASS|—|dashboard/pages/missions.js:703|
|ui.exploration.fc1477214|探索|编号|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|OBJ-0003|OBJ-0003|OBJ-0003|PASS|—|dashboard/pages/missions.js:267|
|ui.exploration.0d12cbd65|探索|类别|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|cardboard_box|纸箱|纸箱|PASS|—|dashboard/pages/missions.js:272|
|ui.exploration.4a63add07|探索|位置 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|6.22 / -0.64|6.22, -0.64|6.22 / -0.64|PASS|—|dashboard/pages/missions.js:267|
|ui.exploration.b4f01cf83|探索|置信度|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.99037|0.99|0.99037|PASS|—|dashboard/pages/missions.js:341|
|ui.exploration.cc7028f12|探索|观测数|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|517|517|517.0|PASS|—|dashboard/pages/missions.js:267|
|ui.exploration.4f86a35f0|探索|定位方式|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|multiview_bearings|multiview_bearings|multiview_bearings|PASS|—|dashboard/pages/missions.js:267|
|ui.exploration.e0c64ca51|探索|识别证据|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|查看同帧照片|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:267|
|ui.exploration.4cfdb06c6|探索|二维检测框|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|1217|1217|1217.0|PASS|—|dashboard/pages/missions.js:272|
|ui.exploration.e0fa441fa|探索|定位实例|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|2|2|2.0|PASS|—|dashboard/pages/missions.js:272|
|ui.exploration.59eb8d03e|探索|阶段|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|探索|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:275|
|ui.exploration.3f0b10d62|探索|距离 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|17.715716237333364|17.72|17.7157162|PASS|—|dashboard/pages/missions.js:276|
|ui.exploration.98535abe8|探索|米制坐标地图，可拖动平移、滚轮缩放或点击查看实测要素|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/spatial.js:32|

### 公开展示 · 故障

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.incidents.9db448c7a|故障|光标处的资源证据|事件、前后录制、登记产物|未取得|未核|未核|python (PID 10190) · 90% 单核，当前匹配进程中最高|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:492|
|ui.incidents.fb55090c2|故障|光标处的通信证据|事件、前后录制、登记产物|未取得|未核|未核|未见已订阅业务话题超时 · 0 个话题存在端点策略冲突|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:493|
|ui.incidents.dfcc95a18|故障|触发时间|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:53|
|ui.incidents.367839ef9|故障|严重度|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:54|
|ui.incidents.0f2614846|故障|触发事件|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:55|
|ui.incidents.9451c50e0|故障|设备 / 实例|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:56|
|ui.incidents.1c28566e1|故障|关联 PID|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:57|
|ui.incidents.356d09ae3|故障|窗口状态|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|无公开故障证据|LIMITATION|P2 / A16|dashboard/pages/incidents.js:58|
|ui.incidents.28902f3f1|故障|前 / 后覆盖|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:59|
|ui.incidents.5292ab1a3|故障|归档|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:60|
|ui.incidents.478e880b9|故障|事件编号|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:61|
|ui.incidents.631e70296|故障|记录时间|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:69|
|ui.incidents.e1506406a|故障|设备|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:69|
|ui.incidents.5ca6730d4|故障|工具|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/incidents.js:69|
|ui.incidents.84997ceb0|故障|归档路径|事件、前后录制、登记产物|未取得|未核|未核|无首行或图形|无公开故障证据|LIMITATION|P2 / A16|dashboard/pages/incidents.js:69|

### 公开展示 · 系统资源

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.hardware.6bf04e2b5|系统资源|哪个匹配进程占用单核最多|/proc/PID/{stat,io,fd,status,schedstat}|vision 库末样本|['python', 10190, 92.09209209209207]|['python', 10190, 92.09209209209207]|python (PID 10190) · 92.1% 单核，当前匹配进程中最高|python (PID 10190) · 92.1% 单核，当前匹配进程中最高|PASS|—|dashboard/pages/workbench.js:474|
|ui.hardware.aead0e047|系统资源|内存是否在增长|/proc/PID/{stat,io,fd,status,schedstat}|vision 库连续 10 条|[512000, 185442304, 2315177984]|[512000, 185442304, 2315177984]|python · 10 次观测 RSS +176.36 MiB，系统可用 2,207.9 MiB|python · 10 次观测 RSS +176.36 MiB，系统可用 2,207.9 MiB|PASS|—|dashboard/pages/workbench.js:475|
|ui.hardware.f70133543|系统资源|NPU 是否伴随推理变慢|devfreq、thermal、debugfs|未取得|未核|未核|100% 驱动负载 · 同源推理 P95 62.8 ms，排队 57.5 ms|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/pages/workbench.js:476|
|ui.hardware.363539e52|系统资源|系统内存可用 / 总量|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|2315177984 / 4084219904|2315177984 / 4084219904|2.16 / 3.8 GiB|2.1561775 / 3.8037262|PASS|—|dashboard/pages/workbench.js:244|
|ui.hardware.9334891ab|系统资源|缓存 / 缓冲|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|1221840896 / 124137472|1221840896 / 124137472|1,165.2 / 118.4 MiB|1165.2382812 / 118.3867188|PASS|—|dashboard/pages/workbench.js:248|
|ui.hardware.d29a9b883|系统资源|NPU / GPU|devfreq、thermal、debugfs|未取得|未核|未核|100 / 0%|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/pages/workbench.js:249|
|ui.hardware.41ed138cc|系统资源|采样开销|采集循环、发送队列、心跳和自进程|归档文件或记录字段|19.18334|19.18334|19.2 ms|19.18334|PASS|—|dashboard/pages/workbench.js:253|
|ui.hardware.115a917be|系统资源|CPU / 内存 / I/O 压力（10 秒）|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|未提供 / 未提供 / 未提供|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:254|
|ui.hardware.6bd8f0f47|系统资源|热节流计数|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|驱动未提供|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:264|
|ui.hardware.2e95493ae|系统资源|受监控进程|/proc/PID/{stat,io,fd,status,schedstat}|vision 库末样本|python|python|python|python|PASS|—|dashboard/pages/workbench.js:206|
|ui.hardware.50431de14|系统资源|CPU 单核 %|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|92.09209209209207|92.09209209209207|92.1|92.0920921|PASS|—|dashboard/pages/workbench.js:206|
|ui.hardware.a3702ae29|系统资源|RSS MiB|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|185442304|185442304|176.9|176.8515625|PASS|—|dashboard/pages/incidents.js:222|
|ui.hardware.606f00b16|系统资源|线程|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|29|29|29|29.0|PASS|—|dashboard/pages/incidents.js:224|
|ui.hardware.00c2d91b6|系统资源|启动标识|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|454848|454848|454848|454848.0|PASS|—|dashboard/pages/workbench.js:206|
|ui.hardware.a8a88ddbe|系统资源|核心|/proc/stat、meminfo、pressure、loadavg、uptime|vision 库末样本|cpu0|cpu0|cpu0|cpu0|PASS|—|dashboard/pages/workbench.js:212|
|ui.hardware.975637078|系统资源|负载 %|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|21.649484536082475|21.649484536082475|21.6|21.6494845|PASS|—|dashboard/pages/workbench.js:212|
|ui.hardware.d8f9ada89|系统资源|频率 MHz|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|1416000|1416000|1,416|1416.0|PASS|—|dashboard/pages/workbench.js:212|
|ui.hardware.dd9c55a54|系统资源|调频策略|/proc/stat、meminfo、pressure、loadavg、uptime|vision 库末样本|schedutil|schedutil|schedutil|schedutil|PASS|—|dashboard/pages/workbench.js:212|
|ui.hardware.cd60b30f1|系统资源|在线观测|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|本次在线|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:212|

### 公开展示 · 网络通信

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.network.303c5789a|网络通信|接口 RX|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|3.7 KiB/s|选中 lo 后仍说明非回环，数值本身单独核对|CONFIRMED_BUG|P2 / A08|dashboard/pages/network.js:103|
|ui.network.605894f30|网络通信|接口 TX|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|1 KiB/s|选中 lo 后仍说明非回环，数值本身单独核对|CONFIRMED_BUG|P2 / A08|dashboard/pages/network.js:104|
|ui.network.4fe9ffd9a|网络通信|遥测 RTT|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|0|0|0 ms|0.0|PASS|—|dashboard/pages/network.js:105|
|ui.network.e9fe43b71|网络通信|采样抖动|采集循环、发送队列、心跳和自进程|归档文件或记录字段|1.018767|1.018767|1 ms|1.018767|PASS|—|dashboard/pages/network.js:106|
|ui.network.724368274|网络通信|重连 / 发送错误|采集循环、发送队列、心跳和自进程|归档文件或记录字段|0 / 3|0 / 3|0 / 3|0.0 / 3.0|PASS|—|dashboard/pages/network.js:107|
|ui.network.125201e2b|网络通信|队列 / 丢弃|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|0 / 0|0 / 0|0 / 0|0.0 / 0.0|PASS|—|dashboard/pages/network.js:108|
|ui.network.0e00f4946|网络通信|结果话题|ROS 2 订阅、图端点、回调|vision 库末样本|/robot_vision/results|/robot_vision/results|/robot_vision/results|/robot_vision/results|PASS|—|dashboard/components/business.js:474|
|ui.network.b8d399929|网络通信|输入至结果就绪|ROS 2 订阅、图端点、回调|归档文件或记录字段|172.68|172.68|172.68 ms|172.68|PASS|—|dashboard/components/business.js:475|
|ui.network.726a4e3ae|网络通信|队列等待 / 模型推理|ROS 2 订阅、图端点、回调|归档文件或记录字段|57.54253 / 52.3|57.54253 / 52.3|57.54 ms / 52.3 ms|57.54253 / 52.3|PASS|—|dashboard/components/business.js:476|
|ui.network.d600d10c3|网络通信|时钟质量|ROS 2 订阅、图端点、回调|vision 库末样本|ntpq root distance|ntpq root distance|ntpq root distance|ntpq root distance|PASS|—|dashboard/components/business.js:480|
|ui.network.5c36be6fd|网络通信|执行器响应|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|需请求与独立反馈的同一因果标识|缺少独立参照|BLOCKED|—|dashboard/components/business.js:481|
|ui.network.e739ea0be|网络通信|遥测负载接收率|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 末两样本|原始各行见证据|派生字段，见证据|18.5 KiB/s|18.5 KiB/s|PASS|—|dashboard/pages/network.js:241|
|ui.network.0026c1d8a|网络通信|采样间隔 / 抖动|采集循环、发送队列、心跳和自进程|归档文件或记录字段|1000 / 1.018767|1000 / 1.018767|1,000 / 1 ms|1000.0 / 1.018767|PASS|—|dashboard/pages/network.js:242|
|ui.network.6809752fe|网络通信|最后恢复耗时|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|— ms|缺少独立参照|BLOCKED|—|dashboard/pages/network.js:246|
|ui.network.3d05ce660|网络通信|接收时间|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 库末样本|1797131378490|1797131378490|2026/12/13 11:09:38|2026/12/13 11:09:38|PASS|—|dashboard/pages/network.js:247|
|ui.network.dc2b32310|网络通信|逐跳单向延迟|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|未采集|缺少独立参照|BLOCKED|—|dashboard/pages/network.js:248|
|ui.network.a3434acdd|网络通信|存储|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|归档读取|缺少独立参照|BLOCKED|—|dashboard/pages/network.js:249|
|ui.network.408869ee9|网络通信|超大样本丢弃|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|0|0|0|0.0|PASS|—|dashboard/pages/network.js:250|
|ui.network.9bd023a61|网络通信|业务|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|相机|缺少独立参照|BLOCKED|—|dashboard/components/business.js:313|
|ui.network.7e61847d6|网络通信|Topic|ROS 2 订阅、图端点、回调|vision 库末样本|/robot_vision/preview/compressed|/robot_vision/preview/compressed|/robot_vision/preview/compressed|/robot_vision/preview/compressed|PASS|—|dashboard/components/business.js:314|
|ui.network.6320b4a87|网络通信|状态|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|仅发现端点|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|
|ui.network.a0f6cd31f|网络通信|发布 / 订阅端点|ROS 2 订阅、图端点、回调|vision 库末样本|[1, 0]|[1, 0]|1 / 0|1 / 0|PASS|—|dashboard/components/business.js:316|
|ui.network.803cdbda8|网络通信|观察接收 Hz|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/components/business.js:317|
|ui.network.7ed993046|网络通信|业务端埋点 Hz|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/components/business.js:318|
|ui.network.58cc384a6|网络通信|源戳节奏 Hz|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/components/business.js:319|
|ui.network.98a3a3a54|网络通信|距接收 s|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/components/business.js:320|
|ui.network.d883c636d|网络通信|证据|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|查看|缺少独立参照|BLOCKED|—|dashboard/components/business.js:321|
|ui.network.8b6ff4985|网络通信|时间|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|11:09:37|缺少独立参照|BLOCKED|—|dashboard/components/business.js:328|
|ui.network.c560201b3|网络通信|事件|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|endpoints_changed|缺少独立参照|BLOCKED|—|dashboard/components/business.js:328|
|ui.network.49726f09c|网络通信|定位|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|/robot_vision/results|缺少独立参照|BLOCKED|—|dashboard/components/business.js:328|
|ui.network.bce7ac503|网络通信|关联故障窗口|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/business.js:329|
|ui.network.97577ce7f|网络通信|触发类型|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/business.js:329|
|ui.network.c031ba6c2|网络通信|查看证据|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/business.js:329|
|ui.network.c80d51924|网络通信|接口|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 库末样本|lo|lo|lo|lo|PASS|—|dashboard/pages/network.js:126|
|ui.network.ba40014ff|网络通信|类型|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 库末样本|loopback|loopback|回环|回环|PASS|—|dashboard/pages/network.js:127|
|ui.network.572c01ee2|网络通信|IP 地址|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|无已报告地址|缺少独立参照|BLOCKED|—|dashboard/pages/network.js:128|
|ui.network.c00455239|网络通信|链路|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 库末样本|unknown|unknown|unknown|unknown|PASS|—|dashboard/pages/network.js:129|
|ui.network.c9b76919a|网络通信|RX 速率|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|75037.03703703704|75037.03703703704|73.3 KiB/s|73.2783565|PASS|—|dashboard/pages/network.js:130|
|ui.network.d678cb684|网络通信|TX 速率|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|75037.03703703704|75037.03703703704|73.3 KiB/s|73.2783565|PASS|—|dashboard/pages/network.js:131|
|ui.network.581d6b4df|网络通信|累计 RX / TX MiB|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|925579016 / 925579016|925579016 / 925579016|882.7 / 882.7|882.7009354 / 882.7009354|PASS|—|dashboard/pages/network.js:132|
|ui.network.0172cba7f|网络通信|收 / 发包|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|97879 / 97879|97879 / 97879|97,879 / 97,879|97879.0 / 97879.0|PASS|—|dashboard/pages/network.js:133|
|ui.network.fea54b61d|网络通信|RX / TX 错误|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|0 / 0|0 / 0|0 / 0|0.0 / 0.0|PASS|—|dashboard/pages/network.js:134|
|ui.network.22adcd905|网络通信|RX / TX 丢弃|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|0 / 0|0 / 0|0 / 0|0.0 / 0.0|PASS|—|dashboard/pages/network.js:135|
|ui.network.ab2f31f30|网络通信|协议|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 库末样本|tcp|tcp|tcp|tcp|PASS|—|dashboard/pages/network.js:152|
|ui.network.972b218e5|网络通信|原始状态|/proc/net/dev、链路元数据和 RSCP Ping/Pong|vision 库末样本|01|01|01|01|PASS|—|dashboard/pages/network.js:153|
|ui.network.6b2c5ab8e|网络通信|状态解释|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|ESTABLISHED|缺少独立参照|BLOCKED|—|dashboard/pages/network.js:154|
|ui.network.5e29d121d|网络通信|数量|/proc/net/dev、链路元数据和 RSCP Ping/Pong|归档文件或记录字段|14|14|14|14.0|PASS|—|dashboard/pages/network.js:155|
|ui.network.ef8386084|网络通信|扫描状态|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|已扫描|缺少独立参照|BLOCKED|—|dashboard/pages/network.js:156|
|ui.network.e0593e329|网络通信|RX · KiB/s|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.04651 px|PASS|—|dashboard/pages/network.js:110|
|ui.network.1e456eef3|网络通信|TX · KiB/s|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.04745 px|PASS|—|dashboard/pages/network.js:110|
|ui.network.3e58da430|网络通信|RTT · ms|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.04708 px|PASS|—|dashboard/pages/network.js:117|
|ui.network.a8f57e45d|网络通信|调度抖动 · ms|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04708 px|PASS|—|dashboard/pages/network.js:117|
|ui.network.6eb7a374d|网络通信|网络接口吞吐 · KiB/s|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|vision 库原始跨度或遥测序列|公开样本|18 个坐标点|最大坐标误差 0.04745 px|PASS|—|dashboard/pages/network.js:110|
|ui.network.6d5c42e38|网络通信|遥测心跳与采样抖动 · ms|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|vision 库原始跨度或遥测序列|公开样本|19 个坐标点|最大坐标误差 0.04708 px|PASS|—|dashboard/pages/network.js:117|

### 公开展示 · 规划

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.plans.0570f8e65|规划|状态 / 阶段|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|COMPLETED · NONE|COMPLETED · NONE|COMPLETED · NONE|PASS|—|dashboard/pages/missions.js:658|
|ui.plans.cdf04d177|规划|结束原因|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|PASS|—|dashboard/pages/missions.js:662|
|ui.plans.bcfe153b4|规划|探索距离 / 仿真耗时|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|118.7287521250412 / 1563.469298|118.73 m / 1,563.5 s|118.7287521 / 1563.469298|PASS|—|dashboard/pages/missions.js:663|
|ui.plans.1d05dc9fe|规划|返航误差|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.030976783246909622|0.031 m|0.0309768|PASS|—|dashboard/pages/missions.js:667|
|ui.plans.af8013a56|规划|可达自由覆盖率|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|null|缺少独立真值|任务无独立可达区域真值|LIMITATION|P2 / A18|dashboard/pages/missions.js:671|
|ui.plans.8eb95da50|规划|定位实例 / 类别|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|11 / 5|11 / 5|11.0 / 5.0|PASS|—|dashboard/pages/missions.js:677|
|ui.plans.00c875e60|规划|二维框 / 待定位轨迹|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|4343 / 111|4343 / 111|4343.0 / 111.0|PASS|—|dashboard/pages/missions.js:681|
|ui.plans.bd996259d|规划|相机处理帧 / 推理 P95|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|7025 / 118.12|7,025 / 118.1 ms|7025.0 / 118.12|PASS|—|dashboard/pages/missions.js:692|
|ui.plans.bf700d566|规划|DFS 节点 / 路径|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|15 / 24|15 / 24|15.0 / 24.0|PASS|—|dashboard/pages/missions.js:699|
|ui.plans.a8b1c04a8|规划|规划次数 / 失败|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|73 / 5|73 / 5|73.0 / 5.0|PASS|—|dashboard/pages/missions.js:703|
|ui.plans.2d7fd01d3|规划|源时间 s|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|349.079802|349.079802|349.079802|PASS|—|dashboard/pages/missions.js:266|
|ui.plans.a9d130d79|规划|运动|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|BRANCH|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:266|
|ui.plans.1a358e1e8|规划|目标 x / y|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.22518953010610246 / 2.4898372789261956|0.2 / 2.5|0.2251895 / 2.4898373|PASS|—|dashboard/pages/missions.js:266|
|ui.plans.bb7ef7349|规划|结果|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|规划通过|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:266|
|ui.plans.f029d9cb4|规划|原因|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:266|
|ui.plans.0d12cbd65|规划|类别|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|桌子|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:272|
|ui.plans.4cfdb06c6|规划|二维检测框|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|1217|1217|1217.0|PASS|—|dashboard/pages/missions.js:272|
|ui.plans.e0fa441fa|规划|定位实例|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|2|2|2.0|PASS|—|dashboard/pages/missions.js:272|
|ui.plans.59eb8d03e|规划|阶段|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|探索|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:275|
|ui.plans.3f0b10d62|规划|距离 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|17.715716237333364|17.72|17.7157162|PASS|—|dashboard/pages/missions.js:276|
|ui.plans.2b581a9c3|规划|路径编号|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0|0|0.0|PASS|—|dashboard/pages/missions.js:281|
|ui.plans.c9a7f31f5|规划|起点 → 终点|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0 / 1|0 → 1|0.0 / 1.0|PASS|—|dashboard/pages/missions.js:282|
|ui.plans.6d97ff6ee|规划|实际长度 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|2.4341869598960932|2.43|2.434187|PASS|—|dashboard/pages/missions.js:283|
|ui.plans.6320b4a87|规划|状态|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 topology.yaml|文件归档|EXPLORED|EXPLORED|EXPLORED|PASS|—|dashboard/pages/missions.js:284|
|ui.plans.7187eab19|规划|尝试 / 遍历|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 topology.yaml|文件归档|[1, True]|1 / true|1 / true|PASS|—|dashboard/pages/missions.js:285|
|ui.plans.979a33295|规划|详情|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|查看路径|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:286|
|ui.plans.98535abe8|规划|米制坐标地图，可拖动平移、滚轮缩放或点击查看实测要素|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/spatial.js:32|

### 公开展示 · 视觉与感知

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.vision.0570f8e65|视觉与感知|状态 / 阶段|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|COMPLETED · NONE|COMPLETED · NONE|COMPLETED · NONE|PASS|—|dashboard/pages/missions.js:658|
|ui.vision.cdf04d177|视觉与感知|结束原因|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 summary.yaml|文件归档|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|所有可达分支和有效前沿已处理，已到达返航位姿|PASS|—|dashboard/pages/missions.js:662|
|ui.vision.bcfe153b4|视觉与感知|探索距离 / 仿真耗时|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|118.7287521250412 / 1563.469298|118.73 m / 1,563.5 s|118.7287521 / 1563.469298|PASS|—|dashboard/pages/missions.js:663|
|ui.vision.1d05dc9fe|视觉与感知|返航误差|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.030976783246909622|0.031 m|0.0309768|PASS|—|dashboard/pages/missions.js:667|
|ui.vision.af8013a56|视觉与感知|可达自由覆盖率|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|null|缺少独立真值|任务无独立可达区域真值|LIMITATION|P2 / A18|dashboard/pages/missions.js:671|
|ui.vision.8eb95da50|视觉与感知|定位实例 / 类别|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|11 / 5|11 / 5|11.0 / 5.0|PASS|—|dashboard/pages/missions.js:677|
|ui.vision.00c875e60|视觉与感知|二维框 / 待定位轨迹|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|4343 / 111|4343 / 111|4343.0 / 111.0|PASS|—|dashboard/pages/missions.js:681|
|ui.vision.bd996259d|视觉与感知|相机处理帧 / 推理 P95|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|7025 / 118.12|7,025 / 118.1 ms|7025.0 / 118.12|PASS|—|dashboard/pages/missions.js:692|
|ui.vision.bf700d566|视觉与感知|DFS 节点 / 路径|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|15 / 24|15 / 24|15.0 / 24.0|PASS|—|dashboard/pages/missions.js:699|
|ui.vision.a8b1c04a8|视觉与感知|规划次数 / 失败|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|73 / 5|73 / 5|73.0 / 5.0|PASS|—|dashboard/pages/missions.js:703|
|ui.vision.8c131083f|视觉与感知|当前视觉输出|ROS 2 订阅、图端点、回调|未取得|未核|未核|/robot_vision/results · 输入 / 输出 13.8 / 8 FPS，推理 56.3 ms|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:487|
|ui.vision.a547f3a57|视觉与感知|同源阶段耗时变化|ROS 2 订阅、图端点、回调|序号 30 接收点之前第 8 条遥测|原始各行见证据|派生字段，见证据|与此前 2 次遥测快照中位数比较 · 输出 -0.17 FPS，推理 +10.61 ms，排队 -16.54 ms|与此前 2 次遥测快照中位数比较 · 输出 -0.17 FPS，推理 +10.61 ms，排队 -16.54 ms|PASS|—|dashboard/pages/workbench.js:488|
|ui.vision.07ae2c46b|视觉与感知|推理队列|ROS 2 订阅、图端点、回调|序号 30 接收点之前第 8 条遥测|[0, 8.199536, 17]|[0, 8.199536, 17]|视觉槽 0 帧 · 等待 8.2 ms · 累计业务跳帧 17|视觉槽 0 帧 · 等待 8.2 ms · 累计业务跳帧 17|PASS|—|dashboard/pages/workbench.js:489|
|ui.vision.fc1477214|视觉与感知|编号|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|OBJ-0003|OBJ-0003|OBJ-0003|PASS|—|dashboard/pages/missions.js:267|
|ui.vision.0d12cbd65|视觉与感知|类别|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|cardboard_box|纸箱|纸箱|PASS|—|dashboard/pages/missions.js:272|
|ui.vision.4a63add07|视觉与感知|位置 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|6.22 / -0.64|6.22, -0.64|6.22 / -0.64|PASS|—|dashboard/pages/missions.js:267|
|ui.vision.b4f01cf83|视觉与感知|置信度|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|0.99037|0.99|0.99037|PASS|—|dashboard/pages/missions.js:341|
|ui.vision.cc7028f12|视觉与感知|观测数|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|517|517|517.0|PASS|—|dashboard/pages/missions.js:267|
|ui.vision.4f86a35f0|视觉与感知|定位方式|任务目录 summary、topology、地图、轨迹、objects、detections|独立任务 objects.json|文件归档|multiview_bearings|multiview_bearings|multiview_bearings|PASS|—|dashboard/pages/missions.js:267|
|ui.vision.e0c64ca51|视觉与感知|识别证据|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|查看同帧照片|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:267|
|ui.vision.4cfdb06c6|视觉与感知|二维检测框|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|1217|1217|1217.0|PASS|—|dashboard/pages/missions.js:272|
|ui.vision.e0fa441fa|视觉与感知|定位实例|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|2|2|2.0|PASS|—|dashboard/pages/missions.js:272|
|ui.vision.59eb8d03e|视觉与感知|阶段|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|探索|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:275|
|ui.vision.3f0b10d62|视觉与感知|距离 m|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|17.715716237333364|17.72|17.7157162|PASS|—|dashboard/pages/missions.js:276|
|ui.vision.5ced37f93|视觉与感知|曝光时间 ns|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|348202960000|348202960000|348202960000.0|PASS|—|dashboard/pages/missions.js:377|
|ui.vision.0abc50d2c|视觉与感知|光学坐标系|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|camera_optical_frame|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:377|
|ui.vision.61f1ddfd8|视觉与感知|图像像素|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|640 / 480|640 × 480|640.0 / 480.0|PASS|—|dashboard/pages/missions.js:377|
|ui.vision.d2430a81b|视觉与感知|二维框数|任务目录 summary、topology、地图、轨迹、objects、detections|归档文件或记录字段|文件归档|2|2|2.0|PASS|—|dashboard/pages/missions.js:377|
|ui.vision.d883c636d|视觉与感知|证据|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|查看检测框|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:377|
|ui.vision.98535abe8|视觉与感知|米制坐标地图，可拖动平移、滚轮缩放或点击查看实测要素|任务目录 summary、topology、地图、轨迹、objects、detections|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/spatial.js:32|

### 公开展示 · 训练

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.training.83e7a3000|训练|Epoch 数|validation/public-train/train|未取得|未核|未核|1|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:230|
|ui.training.c9545315d|训练|数据划分|validation/public-train/train|未取得|未核|未核|test|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:231|
|ui.training.dfdbebb15|训练|mAP50|validation/public-train/train|归档文件或记录字段|文件归档|0.06065140730929375|0.0607|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:232|
|ui.training.4223024f0|训练|mAP50–95|validation/public-train/train|归档文件或记录字段|文件归档|0.028503139838116493|0.0285|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:233|
|ui.training.db18831a0|训练|权重|validation/public-train/train|未取得|未核|未核|〔已隐去〕|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:234|
|ui.training.0d12cbd65|训练|类别|validation/public-train/train|未取得|未核|未核|bottle|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:243|
|ui.training.d63586a16|训练|精确率 Precision|validation/public-train/train|归档文件或记录字段|文件归档|0.0030211480362537764|0.003|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:244|
|ui.training.95e5a7170|训练|召回率 Recall|validation/public-train/train|归档文件或记录字段|文件归档|1.0|1|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:245|
|ui.training.2ff1a3e25|训练|AP50|validation/public-train/train|归档文件或记录字段|文件归档|0.016048387096774187|0.016|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:246|
|ui.training.99c35470d|训练|AP50–95|validation/public-train/train|未取得|未核|未核|0.0144|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:247|
|ui.training.23ee58fd9|训练|Epoch 1 – 1 · 归档数据趋势|validation/public-train/train|未取得|未核|未核|无首行或图形|报告字段已比对，缺少独立测试标注与预测重评|LIMITATION|—|dashboard/pages/experiments.js:185|

### 公开展示 · 设置

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.settings.e1506406a|设置|设备|设备 metadata 及当前服务配置|vision 库末样本|RK3576-benchmark|RK3576-benchmark|RK3576-benchmark|RK3576-benchmark|PASS|—|dashboard/pages/workbench.js:298|
|ui.settings.559e41bb8|设置|Agent 实例|设备 metadata 及当前服务配置|vision 库末样本|a9132124-a46a-4539-9e20-6c23c3650d4f|a9132124-a46a-4539-9e20-6c23c3650d4f|a9132124-a46a-4539-9e20-6c23c3650d4f|a9132124-a46a-4539-9e20-6c23c3650d4f|PASS|—|dashboard/pages/workbench.js:299|
|ui.settings.50826be5c|设置|遥测会话|设备 metadata 及当前服务配置|vision 库末样本|40abd67214374c36993065b7ced37d2d|40abd67214374c36993065b7ced37d2d|40abd67214374c36993065b7ced37d2d|40abd67214374c36993065b7ced37d2d|PASS|—|dashboard/pages/workbench.js:300|
|ui.settings.41763b189|设置|版本 / Git|设备 metadata 及当前服务配置|vision 库末样本|2.1 / 432ddbfbeccc-dirty|2.1 / 432ddbfbeccc-dirty|2.1 / 432ddbfbeccc-dirty|2.1 / 432ddbfbeccc-dirty|PASS|—|dashboard/pages/workbench.js:301|
|ui.settings.a1af93a4d|设置|操作系统 / 内核|设备 metadata 及当前服务配置|vision 库末样本|Ubuntu 22.04.5 LTS / 6.1.99-rk3576|Ubuntu 22.04.5 LTS / 6.1.99-rk3576|Ubuntu 22.04.5 LTS / 6.1.99-rk3576|Ubuntu 22.04.5 LTS / 6.1.99-rk3576|PASS|—|dashboard/pages/workbench.js:302|
|ui.settings.5d7faea50|设置|当前服务版本|设备 metadata 及当前服务配置|未取得|未核|未核|3.0|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:305|
|ui.settings.6cd1f0613|设置|数据库 / 当前服务状态|设备 metadata 及当前服务配置|未取得|未核|未核|vision.sqlite · 只读|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:306|
|ui.settings.88a68995c|设置|任务 / 录制根目录|设备 metadata 及当前服务配置|未取得|未核|未核|undefined · undefined|路径未公开|CONFIRMED_BUG|P3 / A13|dashboard/pages/workbench.js:310|
|ui.settings.35423ac8f|设置|当前服务录制 / 回放权限|设备 metadata 及当前服务配置|未取得|未核|未核|关闭 / 关闭|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:311|
|ui.settings.f225dc3da|设置|预览服务配置|设备 metadata 及当前服务配置|未取得|未核|未核|关闭|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:317|
|ui.settings.699c050fb|设置|当前服务窗口 前 / 后|设备 metadata 及当前服务配置|未取得|未核|未核|— / — s|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:318|
|ui.settings.50d57f0f0|设置|当前服务数据库配额|设备 metadata 及当前服务配置|未取得|未核|未核|— MiB|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:319|
|ui.settings.2e92ff692|设置|采样周期|设备 metadata 及当前服务配置|归档文件或记录字段|1000|1000|1,000 ms|1000.0|PASS|—|dashboard/pages/workbench.js:322|
|ui.settings.1f56278f2|设置|匹配进程名|设备 metadata 及当前服务配置|未取得|未核|未核|未记录名称|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:323|
|ui.settings.2c55f7886|设置|显式 PID|设备 metadata 及当前服务配置|归档文件或记录字段|10190|10190|10190|10190.0|PASS|—|dashboard/pages/workbench.js:324|
|ui.settings.39b3a0e0d|设置|常驻进程策略|设备 metadata 及当前服务配置|未取得|未核|未核|{"names":[],"pids":[]}|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:325|
|ui.settings.b3f2c131a|设置|遥测协议版本|设备 metadata 及当前服务配置|归档文件或记录字段|1|1|1|1.0|PASS|—|dashboard/pages/workbench.js:332|
|ui.settings.b7f3012da|设置|观察器业务告警配置|设备 metadata 及当前服务配置|未取得|未核|未核|本快照未启用业务数值规则|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:333|
|ui.settings.e26660a60|设置|观察器 / DDS 域|设备 metadata 及当前服务配置|vision 库末样本|[True, '162']|[True, '162']|快照可用 / 162|快照可用 / 162|PASS|—|dashboard/pages/workbench.js:359|
|ui.settings.3bc9d5172|设置|采样内阈值|设备 metadata 及当前服务配置|未取得|未核|未核|未登记阈值|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:365|

### 公开展示 · 运行总览

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.overview.3a6895e62|运行总览|系统 CPU|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|19.01140684410646|19.01140684410646|19 %|19.0114068|PASS|—|dashboard/pages/overview.js:181|
|ui.overview.96b2b4aa0|运行总览|内存使用|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|43.314071268969556|43.314071268969556|43.3 %|43.3140713|PASS|—|dashboard/pages/overview.js:199|
|ui.overview.ca9a99230|运行总览|NPU 负载|devfreq、thermal、debugfs|未取得|未核|未核|100 %|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/pages/overview.js:208|
|ui.overview.e6ac73fcc|运行总览|最高温度|devfreq、thermal、debugfs|未取得|未核|未核|37.9 °C|过期应清空|CONFIRMED_BUG|P1 / A07|dashboard/pages/overview.js:217|
|ui.overview.44ae8f175|运行总览|非回环吞吐|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|未核|未核|4.8 KiB/s|卡片 RX+TX，火花图只含 RX，另见 A07|CONFIRMED_BUG|P2 / A08|dashboard/pages/overview.js:228|
|ui.overview.0d5206f1d|运行总览|心跳 RTT|采集循环、发送队列、心跳和自进程|归档文件或记录字段|0|0|0 ms|0.0|PASS|—|dashboard/pages/overview.js:229|
|ui.overview.75db758de|运行总览|当前任务|ROS 2 订阅、图端点、回调|未取得|未核|未核|缺少当前任务状态|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:167|
|ui.overview.3a9e40129|运行总览|运动阶段|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:168|
|ui.overview.6be6c8248|运行总览|当前位置|ROS 2 订阅、图端点、回调|未取得|未核|未核|缺少同帧位姿|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:169|
|ui.overview.b571c54d8|运行总览|探索距离|ROS 2 订阅、图端点、回调|未取得|未核|未核|—|缺少独立参照|BLOCKED|—|dashboard/pages/missions.js:175|
|ui.overview.c9e13e718|运行总览|视觉输入 / 输出|ROS 2 订阅、图端点、回调|归档文件或记录字段|13.048173718468142 / 7.92|13.048173718468142 / 7.92|13 / 7.9 FPS|13.0481737 / 7.92|PASS|—|dashboard/pages/missions.js:179|
|ui.overview.4e78411dc|运行总览|推理 / 本地输入至结果|ROS 2 订阅、图端点、回调|归档文件或记录字段|52.3 / 172.68|52.3 / 172.68|52.3 / 172.7 ms|52.3 / 172.68|PASS|—|dashboard/pages/missions.js:183|
|ui.overview.53599e9d9|运行总览|机器人正在做什么|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|未取得新鲜的任务状态|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:470|
|ui.overview.c3d367287|运行总览|感知是否更新|ROS 2 订阅、图端点、回调|未取得|未核|未核|/robot_vision/results · 输入 / 输出 13 / 7.9 FPS，推理 52.3 ms|缺少独立参照|BLOCKED|—|dashboard/pages/workbench.js:471|
|ui.overview.2518e593f|运行总览|设备 / 型号|设备 metadata 及当前服务配置|vision 库末样本|EmbedFire LubanCat-3|EmbedFire LubanCat-3|EmbedFire LubanCat-3|EmbedFire LubanCat-3|PASS|—|dashboard/pages/overview.js:454|
|ui.overview.caea742a7|运行总览|系统 / 架构|设备 metadata 及当前服务配置|vision 库末样本|Ubuntu 22.04.5 LTS · aarch64|Ubuntu 22.04.5 LTS · aarch64|Ubuntu 22.04.5 LTS · aarch64|Ubuntu 22.04.5 LTS · aarch64|PASS|—|dashboard/pages/overview.js:455|
|ui.overview.a0706542a|运行总览|监控进程 / 已知故障窗口|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|2 / 0|2 / 0|2 / 0|2.0 / 0.0|PASS|—|dashboard/pages/overview.js:456|
|ui.overview.319a9351d|运行总览|GPU 驱动负载 / 频率|devfreq、thermal、debugfs|未取得|未核|未核|0% / 300 MHz|空闲可对照，缺少受控 GPU 负载|SUSPICIOUS|P2 / A17|dashboard/pages/overview.js:460|
|ui.overview.b7462b273|运行总览|磁盘可用 / 总量|/proc/diskstats、statvfs(配置路径)|归档文件或记录字段|14063263744 / 30805270528|14063263744 / 30805270528|13.1 / 28.69 GiB|13.097435 / 28.6896439|PASS|—|dashboard/pages/overview.js:464|
|ui.overview.5becd31c1|运行总览|Swap 可用 / 总量|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|0 / 0|0 / 0|0 / 0 MiB|0.0 / 0.0|PASS|—|dashboard/pages/overview.js:471|
|ui.overview.e5cf97c44|运行总览|采集耗时 / 采样周期|采集循环、发送队列、心跳和自进程|归档文件或记录字段|19.18334 / 1000|19.18334 / 1000|19.2 / 1,000 ms|19.18334 / 1000.0|PASS|—|dashboard/pages/overview.js:475|
|ui.overview.2c6622a4e|运行总览|队列积压 / 累计丢弃|采集循环、发送队列、心跳和自进程|归档文件或记录字段|0 / 0|0 / 0|0 / 0|0.0 / 0.0|PASS|—|dashboard/pages/overview.js:479|
|ui.overview.33869a6e8|运行总览|冷却设备|devfreq、thermal、debugfs|未取得|未核|未核|cpufreq-cpu4 0/9 · devfreq-27700000.npu 0/7 · devfreq-27800000.gpu 0/6 · cpufreq-cpu0 0/8 · devfreq-dmc 0/3|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:483|
|ui.overview.3d05ce660|运行总览|接收时间|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:265|
|ui.overview.337717173|运行总览|等级|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:265|
|ui.overview.8cf35d9f0|运行总览|观测事件|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:265|
|ui.overview.3f302a2a7|运行总览|PID|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:265|
|ui.overview.dcfdbe8c6|运行总览|块设备|/proc/diskstats、statvfs(配置路径)|vision 库末样本|zram0|zram0|zram0|zram0|PASS|—|dashboard/pages/overview.js:272|
|ui.overview.bd4a7fc9a|运行总览|累计读取 MiB|/proc/diskstats、statvfs(配置路径)|归档文件或记录字段|0|0|0|0.0|PASS|—|dashboard/pages/overview.js:272|
|ui.overview.94e1928c4|运行总览|累计写入 MiB|/proc/diskstats、statvfs(配置路径)|归档文件或记录字段|0|0|0|0.0|PASS|—|dashboard/pages/overview.js:272|
|ui.overview.a33dd2f91|运行总览|温区|devfreq、thermal、debugfs|vision 库末样本|little-core-thermal|little-core-thermal|little-core-thermal|little-core-thermal|PASS|—|dashboard/pages/overview.js:275|
|ui.overview.1bbeeeb49|运行总览|温度 °C|devfreq、thermal、debugfs|归档文件或记录字段|37.922|37.922|37.9|37.922|PASS|—|dashboard/pages/overview.js:275|
|ui.overview.d9e783a3e|运行总览|系统 CPU · %|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.4253413e2|运行总览|内存使用率 · %|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.b309ea44c|运行总览|cpu0 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|21.649484536082475 / 1416000|21.649484536082475 / 1416000|21.6 % / 1,416 MHz|21.6494845 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.a42a9aac7|运行总览|cpu1 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|30.927835051546392 / 1416000|30.927835051546392 / 1416000|30.9 % / 1,416 MHz|30.9278351 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.5579b036c|运行总览|cpu2 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|27.55102040816326 / 1416000|27.55102040816326 / 1416000|27.6 % / 1,416 MHz|27.5510204 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.448afa2f4|运行总览|cpu3 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|20.2020202020202 / 1416000|20.2020202020202 / 1416000|20.2 % / 1,416 MHz|20.2020202 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.37d13d2d6|运行总览|cpu4 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|23.0 / 1416000|23.0 / 1416000|23 % / 1,416 MHz|23.0 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.c0ebd973f|运行总览|cpu5 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|3.0000000000000027 / 1416000|3.0000000000000027 / 1416000|3 % / 1,416 MHz|3.0 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.565b86a3b|运行总览|cpu6 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|13.265306122448983 / 1416000|13.265306122448983 / 1416000|13.3 % / 1,416 MHz|13.2653061 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.50efccab0|运行总览|cpu7 使用率与频率|/proc/stat、meminfo、pressure、loadavg、uptime|归档文件或记录字段|13.0 / 1416000|13.0 / 1416000|13 % / 1,416 MHz|13.0 / 1416.0|PASS|—|dashboard/pages/overview.js:255|
|ui.overview.ccc3f4eb2|运行总览|Linux Agent|采集循环、发送队列、心跳和自进程|未取得|未核|未核|已记录样本|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:258|
|ui.overview.2bf273f78|运行总览|遥测连接|采集循环、发送队列、心跳和自进程|未取得|未核|未核|归档记录|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:88|
|ui.overview.5ee1089a0|运行总览|SQLite 存储|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|读取历史|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:97|
|ui.overview.b0876052e|运行总览|ROS 2 观察器|ROS 2 订阅、图端点、回调|未取得|未核|未核|快照可用|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:55|
|ui.overview.30b4d3b87|运行总览|相机输入|ROS 2 订阅、图端点、回调|未取得|未核|未核|图像发布者已发现|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:109|
|ui.overview.4df91b0ad|运行总览|视觉推理|ROS 2 订阅、图端点、回调|未取得|未核|未核|已有结果|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:114|
|ui.overview.2054efadd|运行总览|激光雷达|ROS 2 订阅、图端点、回调|未取得|未核|未核|未发现发布者|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:118|
|ui.overview.c74b0a481|运行总览|IMU|ROS 2 订阅、图端点、回调|未取得|未核|未核|未发现发布者|缺少独立参照|BLOCKED|—|dashboard/components/business.js:286|
|ui.overview.0b3f5bee4|运行总览|里程计|ROS 2 订阅、图端点、回调|未取得|未核|未核|未发现发布者|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:120|
|ui.overview.de2246e5c|运行总览|自主探索|ROS 2 订阅、图端点、回调|未取得|未核|未核|未收到任务状态|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:122|
|ui.overview.84ff32a27|运行总览|传感器录制|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|请查关联采集会话|缺少独立参照|BLOCKED|—|dashboard/pages/overview.js:127|
|ui.overview.98535abe8|运行总览|米制坐标地图，可拖动平移、滚轮缩放或点击查看实测要素|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/components/spatial.js:32|
|ui.overview.4b2731b3b|运行总览|资源趋势 · %|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|39 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.bb80fd201|运行总览|NPU 驱动 · %|devfreq、thermal、debugfs|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|devfreq 不代表忙碌率|CONFIRMED_BUG|P0 / A01|dashboard/pages/overview.js:231|
|ui.overview.9d132ad97|运行总览|GPU 驱动 · %|devfreq、thermal、debugfs|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|SUSPICIOUS|P2 / A17|dashboard/pages/overview.js:231|
|ui.overview.7d6564335|运行总览|cpu0 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.f2fa6bcdc|运行总览|cpu1 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.47db7146c|运行总览|cpu2 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.e20126fcb|运行总览|cpu3 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.503923e20|运行总览|cpu4 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.28016a774|运行总览|cpu5 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.2aa0d16df|运行总览|cpu6 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.68cc55b8f|运行总览|cpu7 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.5de85a0a2|运行总览|资源趋势 · MHz|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|80 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.4b563c4d6|运行总览|已用 · GiB|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.a8b1f8dec|运行总览|可用 · GiB|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.f453dca5e|运行总览|资源趋势 · GiB|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|20 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.705927173|运行总览|1 分钟 · 负载|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.dc60fb20e|运行总览|5 分钟 · 负载|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.0334659cf|运行总览|15 分钟 · 负载|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.bb0dedfa7|运行总览|资源趋势 · 负载|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|30 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.565d565f3|运行总览|读取 · MiB/s|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.34b8c33fd|运行总览|写入 · MiB/s|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|9 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|
|ui.overview.4430d3fc6|运行总览|资源趋势 · MiB/s|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|vision 库原始跨度或遥测序列|公开样本|18 个坐标点|最大坐标误差 0.04931 px|PASS|—|dashboard/pages/overview.js:231|

### 公开展示 · 进程与线程

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.process.606c5fea6|进程与线程|监控进程|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|2|2|2 个|2.0|PASS|—|dashboard/pages/process.js:60|
|ui.process.f514b3877|进程与线程|线程总数|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|32|32|32 个|32.0|PASS|—|dashboard/pages/process.js:61|
|ui.process.cb52a8893|进程与线程|CPU 最高|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|92.09209209209207|92.09209209209207|92.1 %|92.0920921|PASS|—|dashboard/pages/process.js:62|
|ui.process.45adee757|进程与线程|RSS 最大|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|176.8515625|176.8515625|176.9 MiB|176.8515625|PASS|—|dashboard/pages/process.js:63|
|ui.process.dde04755b|进程与线程|FD 总数|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|38|38|38 个|38.0|PASS|—|dashboard/pages/process.js:64|
|ui.process.80f6948c0|进程与线程|当前匹配进程的主要负载|/proc/PID/{stat,io,fd,status,schedstat}|vision 库末样本|['python', 10190, 92.09209209209207]|['python', 10190, 92.09209209209207]|python (PID 10190) · 92.1% 单核，当前匹配进程中最高|python (PID 10190) · 92.1% 单核，当前匹配进程中最高|PASS|—|dashboard/pages/workbench.js:479|
|ui.process.33caab932|进程与线程|同启动实例的 RSS 变化|/proc/PID/{stat,io,fd,status,schedstat}|vision 库连续 10 条|[512000, 185442304, 2315177984]|[512000, 185442304, 2315177984]|python · 10 次观测 RSS +176.36 MiB，系统可用 2,207.9 MiB|python · 10 次观测 RSS +176.36 MiB，系统可用 2,207.9 MiB|PASS|—|dashboard/pages/workbench.js:480|
|ui.process.867a236f8|进程与线程|PID / 启动标识|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:83|
|ui.process.9bfb43ada|进程与线程|进程|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:84|
|ui.process.ce2da970f|进程与线程|首末观测|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:85|
|ui.process.c0b62ecc5|进程与线程|采样数|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:86|
|ui.process.5266a8fcb|进程与线程|峰值 CPU|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:87|
|ui.process.41089b8ea|进程与线程|峰值 RSS|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:88|
|ui.process.afd0b9482|进程与线程|跳转|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:89|
|ui.process.9a18f476a|进程与线程|PID / PPID|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|10190 / 10106|10190 / 10106|10190 / 10106|10190.0 / 10106.0|PASS|—|dashboard/pages/process.js:146|
|ui.process.d44e9b3d3|进程与线程|名称|/proc/PID/{stat,io,fd,status,schedstat}|vision 库末样本|python|python|python|python|PASS|—|dashboard/pages/process.js:147|
|ui.process.6320b4a87|进程与线程|状态|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|S · 可中断睡眠|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:148|
|ui.process.487e07eca|进程与线程|CPU %|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|92.09209209209207|92.09209209209207|92.1|92.0920921|PASS|—|dashboard/pages/process.js:149|
|ui.process.a3702ae29|进程与线程|RSS MiB|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|185442304|185442304|176.9|176.8515625|PASS|—|dashboard/pages/process.js:150|
|ui.process.be55d2f60|进程与线程|VmSize MiB|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|1837240320|1837240320|1,752.1|1752.1289062|PASS|—|dashboard/pages/process.js:151|
|ui.process.606f00b16|进程与线程|线程|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|29|29|29|29.0|PASS|—|dashboard/pages/process.js:152|
|ui.process.3928d6049|进程与线程|FD|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|32|32|32|32.0|PASS|—|dashboard/pages/process.js:153|
|ui.process.40b54dbf7|进程与线程|读取 / 写入 MiB|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|— / —|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:154|
|ui.process.e8bc2bde6|进程与线程|小 / 大缺页|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|48549 / 0|48549 / 0|48,549 / 0|48549.0 / 0.0|PASS|—|dashboard/pages/process.js:155|
|ui.process.3f302a2a7|进程与线程|PID|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|10190|10190|10190|10190.0|PASS|—|dashboard/pages/process.js:176|
|ui.process.86aae7d2a|进程与线程|TID|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|10190|10190|10190|10190.0|PASS|—|dashboard/pages/process.js:177|
|ui.process.745f9706a|进程与线程|线程名|/proc/PID/task/TID/{stat,status,schedstat,sched}|vision 库末样本|python|python|python|python|PASS|—|dashboard/pages/process.js:178|
|ui.process.57e510223|进程与线程|调度策略 / 优先级|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|0 / 1|0 / 1|0 / 1|0.0 / 1.0|PASS|—|dashboard/pages/process.js:181|
|ui.process.b9395cfd7|进程与线程|主动 / 被动切换|/proc/PID/{stat,io,fd,status,schedstat}|归档文件或记录字段|382 / 68|382 / 68|382 / 68|382.0 / 68.0|PASS|—|dashboard/pages/process.js:182|
|ui.process.00bf6ab16|进程与线程|所选进程 · %|/proc/PID/{stat,io,fd,status,schedstat}|未取得|vision 库原始跨度或遥测序列|公开样本|18 个坐标点|最大坐标误差 0.04902 px|PASS|—|dashboard/pages/process.js:140|
|ui.process.fca2bdbf3|进程与线程|所选进程 · MiB|/proc/PID/{stat,io,fd,status,schedstat}|未取得|vision 库原始跨度或遥测序列|公开样本|20 个坐标点|最大坐标误差 0.04621 px|PASS|—|dashboard/pages/process.js:141|
|ui.process.98192205b|进程与线程|监控进程 FD · 个|/proc/PID/{stat,io,fd,status,schedstat}|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/pages/process.js:197|
|ui.process.58e9f847c|进程与线程|进程 CPU 趋势 · %|/proc/PID/{stat,io,fd,status,schedstat}|未取得|vision 库原始跨度或遥测序列|公开样本|18 个坐标点|最大坐标误差 0.04902 px|PASS|—|dashboard/pages/process.js:140|
|ui.process.218798f0d|进程与线程|进程 RSS 趋势 · MiB|/proc/PID/{stat,io,fd,status,schedstat}|未取得|vision 库原始跨度或遥测序列|公开样本|20 个坐标点|最大坐标误差 0.04621 px|PASS|—|dashboard/pages/process.js:141|
|ui.process.55dc8126e|进程与线程|FD 总量趋势 · 个|/proc/PID/{stat,io,fd,status,schedstat}|未取得|vision 库原始跨度或遥测序列|公开样本|10 个坐标点|最大坐标误差 0.0452 px|PASS|—|dashboard/pages/process.js:197|

### 公开展示 · 采集

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ui.collection.becda2aad|采集|环境 / 模式|配置文件及采集目录|未取得|未核|未核|simulation / navigation|来自临时目录配置，非采集会话|LIMITATION|P2 / A23|dashboard/collection.js:242|
|ui.collection.b9b451658|采集|配置的采集角色|配置文件及采集目录|未取得|未核|未核|clock, status, vision_status, scan, wheel, fused, imu, joints, tf, tf_static, description, goal, decision, decision|缺少独立参照|BLOCKED|—|dashboard/collection.js:417|
|ui.collection.808c8b9e5|采集|配置入口|配置文件及采集目录|未取得|未核|未核|robotscope/config/collection.json|缺少独立参照|BLOCKED|—|dashboard/collection.js:418|
|ui.collection.719483297|采集|本次录制开销|配置文件及采集目录|未取得|未核|未核|未选择录制记录|缺少独立参照|BLOCKED|—|dashboard/collection.js:419|
|ui.collection.a4d144148|采集|机器人|配置文件及采集目录|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|
|ui.collection.a63280253|采集|会话|配置文件及采集目录|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|
|ui.collection.904dd029c|采集|环境|配置文件及采集目录|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|
|ui.collection.47a270081|采集|模式|配置文件及采集目录|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|
|ui.collection.6e89737a0|采集|数据来源|配置文件及采集目录|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|
|ui.collection.6320b4a87|采集|状态|配置文件及采集目录|未取得|未核|未核|无首行或图形|缺少独立参照|BLOCKED|—|dashboard/collection.js:57|

### 包中原始详情 · agent

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.agent.collect_ms|原始详情|agent.collect_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|19.18334|19.18334|公开数据包 19.18334|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.heartbeats|原始详情|agent.heartbeats|采集循环、发送队列、心跳和自进程|未保留采集前读数|8|8|公开数据包 8|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.interval_ms|原始详情|agent.interval_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|1000|1000|公开数据包 1000|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.jitter_ms|原始详情|agent.jitter_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|1.018767|1.018767|公开数据包 1.018767|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.oversize_dropped|原始详情|agent.oversize_dropped|采集循环、发送队列、心跳和自进程|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.queue_depth|原始详情|agent.queue_depth|采集循环、发送队列、心跳和自进程|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.queue_dropped|原始详情|agent.queue_dropped|采集循环、发送队列、心跳和自进程|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.reconnects|原始详情|agent.reconnects|采集循环、发送队列、心跳和自进程|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.recovery_ms|原始详情|agent.recovery_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.agent.rtt_ms|原始详情|agent.rtt_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.agent.send_errors|原始详情|agent.send_errors|采集循环、发送队列、心跳和自进程|未保留采集前读数|3|3|公开数据包 3|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.mono_ms|原始详情|mono_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|4557501|4557501|公开数据包 4557501|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].context.nonvoluntary_ctxt_switches|原始详情|processes[].context.nonvoluntary_ctxt_switches|采集循环、发送队列、心跳和自进程|未保留采集前读数|68|68|公开数据包 68|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].context.voluntary_ctxt_switches|原始详情|processes[].context.voluntary_ctxt_switches|采集循环、发送队列、心跳和自进程|未保留采集前读数|382|382|公开数据包 382|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].cpu_pct|原始详情|processes[].cpu_pct|采集循环、发送队列、心跳和自进程|未保留采集前读数|92.09209209209207|92.09209209209207|公开数据包 92.09209209209207|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].critical|原始详情|processes[].critical|采集循环、发送队列、心跳和自进程|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].fd.age_ms|原始详情|processes[].fd.age_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|4000|4000|公开数据包 4000|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].fd.count|原始详情|processes[].fd.count|采集循环、发送队列、心跳和自进程|未保留采集前读数|32|32|公开数据包 32|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].fd.types.anon_inode|原始详情|processes[].fd.types.anon_inode|采集循环、发送队列、心跳和自进程|未保留采集前读数|3|3|公开数据包 3|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].fd.types.device|原始详情|processes[].fd.types.device|采集循环、发送队列、心跳和自进程|未保留采集前读数|4|4|公开数据包 4|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].fd.types.file|原始详情|processes[].fd.types.file|采集循环、发送队列、心跳和自进程|未保留采集前读数|17|17|公开数据包 17|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].fd.types.socket|原始详情|processes[].fd.types.socket|采集循环、发送队列、心跳和自进程|未保留采集前读数|8|8|公开数据包 8|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].io.read_bytes|原始详情|processes[].io.read_bytes|采集循环、发送队列、心跳和自进程|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.processes[].io.write_bytes|原始详情|processes[].io.write_bytes|采集循环、发送队列、心跳和自进程|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.processes[].major_faults|原始详情|processes[].major_faults|采集循环、发送队列、心跳和自进程|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].minor_faults|原始详情|processes[].minor_faults|采集循环、发送队列、心跳和自进程|未保留采集前读数|48549|48549|公开数据包 48549|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].pid|原始详情|processes[].pid|采集循环、发送队列、心跳和自进程|未保留采集前读数|10190|10190|公开数据包 10190|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].ppid|原始详情|processes[].ppid|采集循环、发送队列、心跳和自进程|未保留采集前读数|10106|10106|公开数据包 10106|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].rss|原始详情|processes[].rss|采集循环、发送队列、心跳和自进程|未保留采集前读数|185442304|185442304|公开数据包 185442304|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].start_epoch_ms|原始详情|processes[].start_epoch_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|1797131368480|1797131368480|公开数据包 1797131368480|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].start_since_boot_s|原始详情|processes[].start_since_boot_s|采集循环、发送队列、心跳和自进程|未保留采集前读数|4548.48|4548.48|公开数据包 4548.48|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].start_ticks|原始详情|processes[].start_ticks|采集循环、发送队列、心跳和自进程|未保留采集前读数|454848|454848|公开数据包 454848|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks_partial|原始详情|processes[].tasks_partial|采集循环、发送队列、心跳和自进程|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].threads|原始详情|processes[].threads|采集循环、发送队列、心跳和自进程|未保留采集前读数|29|29|公开数据包 29|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].vsize|原始详情|processes[].vsize|采集循环、发送队列、心跳和自进程|未保留采集前读数|1837240320|1837240320|公开数据包 1837240320|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.wall_ms|原始详情|wall_ms|采集循环、发送队列、心跳和自进程|未保留采集前读数|1797131378425|1797131378425|公开数据包 1797131378425|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 包中原始详情 · disk

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.system.disks[].read_bytes|原始详情|system.disks[].read_bytes|/proc/diskstats、statvfs(配置路径)|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.disks[].reads|原始详情|system.disks[].reads|/proc/diskstats、statvfs(配置路径)|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.disks[].write_bytes|原始详情|system.disks[].write_bytes|/proc/diskstats、statvfs(配置路径)|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.disks[].writes|原始详情|system.disks[].writes|/proc/diskstats、statvfs(配置路径)|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.filesystem.available|原始详情|system.filesystem.available|/proc/diskstats、statvfs(配置路径)|未保留采集前读数|14063263744|14063263744|公开数据包 14063263744|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.filesystem.total|原始详情|system.filesystem.total|/proc/diskstats、statvfs(配置路径)|30805270528.0|30805270528|30805270528|公开数据包 30805270528|30805270528.0|PASS|—|dashboard/components/ui.js:1|

### 包中原始详情 · hardware

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.hardware.cooling[].max|原始详情|hardware.cooling[].max|devfreq、thermal、debugfs|未保留采集前读数|9|9|公开数据包 9|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.hardware.cooling[].state|原始详情|hardware.cooling[].state|devfreq、thermal、debugfs|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.hardware.driver_faults|原始详情|hardware.driver_faults|devfreq、thermal、debugfs|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.hardware.gpu.hz|原始详情|hardware.gpu.hz|devfreq、thermal、debugfs|300000000|300000000|300000000|公开数据包 300000000|本机 cur_freq 同值，非忙碌率|PASS|—|dashboard/components/ui.js:1|
|raw.hardware.gpu.load_pct|原始详情|hardware.gpu.load_pct|devfreq、thermal、debugfs|0@300000000Hz|0|0|公开数据包 0|参见分阶段驱动对照|SUSPICIOUS|P2 / A17|dashboard/components/ui.js:1|
|raw.hardware.gpu.reason|原始详情|hardware.gpu.reason|devfreq、thermal、debugfs|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.hardware.npu.hz|原始详情|hardware.npu.hz|devfreq、thermal、debugfs|950000000|950000000|950000000|公开数据包 950000000|本机 cur_freq 同值，非忙碌率|PASS|—|dashboard/components/ui.js:1|
|raw.hardware.npu.load_pct|原始详情|hardware.npu.load_pct|devfreq、thermal、debugfs|100@950000000Hz|100|100|公开数据包 100|参见分阶段驱动对照|CONFIRMED_BUG|P0 / A01|dashboard/components/ui.js:1|
|raw.hardware.npu.reason|原始详情|hardware.npu.reason|devfreq、thermal、debugfs|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.hardware.npu.vendor_core_load|原始详情|hardware.npu.vendor_core_load|devfreq、thermal、debugfs|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.hardware.temperatures[].celsius|原始详情|hardware.temperatures[].celsius|devfreq、thermal、debugfs|未保留采集前读数|37.922|37.922|公开数据包 37.922|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 包中原始详情 · observer

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.ros.age_ms|原始详情|ros.age_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|450|450|公开数据包 450|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.available|原始详情|ros.available|ROS 2 订阅、图端点、回调|未保留采集前读数|True|True|公开数据包 True|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.clock_quality.error_ms|原始详情|ros.clock_quality.error_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|18.97|18.97|公开数据包 18.97|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.clock_quality.offset_ms|原始详情|ros.clock_quality.offset_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|0.593477|0.593477|公开数据包 0.593477|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.clock_quality.synced|原始详情|ros.clock_quality.synced|ROS 2 订阅、图端点、回调|未保留采集前读数|True|True|公开数据包 True|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./parameter_events.publisher_count|原始详情|ros.graph.topics./parameter_events.publisher_count|ROS 2 订阅、图端点、回调|未保留采集前读数|3|3|公开数据包 3|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./parameter_events.publishers[].depth|原始详情|ros.graph.topics./parameter_events.publishers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./parameter_events.subscriber_count|原始详情|ros.graph.topics./parameter_events.subscriber_count|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/preview/compressed.publisher_count|原始详情|ros.graph.topics./robot_vision/preview/compressed.publisher_count|ROS 2 订阅、图端点、回调|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/preview/compressed.publishers[].depth|原始详情|ros.graph.topics./robot_vision/preview/compressed.publishers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/preview/compressed.subscriber_count|原始详情|ros.graph.topics./robot_vision/preview/compressed.subscriber_count|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/results.publisher_count|原始详情|ros.graph.topics./robot_vision/results.publisher_count|ROS 2 订阅、图端点、回调|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/results.publishers[].depth|原始详情|ros.graph.topics./robot_vision/results.publishers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/results.subscriber_count|原始详情|ros.graph.topics./robot_vision/results.subscriber_count|ROS 2 订阅、图端点、回调|未保留采集前读数|2|2|公开数据包 2|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/results.subscribers[].depth|原始详情|ros.graph.topics./robot_vision/results.subscribers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/scene.publisher_count|原始详情|ros.graph.topics./robot_vision/scene.publisher_count|ROS 2 订阅、图端点、回调|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/scene.publishers[].depth|原始详情|ros.graph.topics./robot_vision/scene.publishers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robot_vision/scene.subscriber_count|原始详情|ros.graph.topics./robot_vision/scene.subscriber_count|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robotscope_bench/camera.publisher_count|原始详情|ros.graph.topics./robotscope_bench/camera.publisher_count|ROS 2 订阅、图端点、回调|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robotscope_bench/camera.publishers[].depth|原始详情|ros.graph.topics./robotscope_bench/camera.publishers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robotscope_bench/camera.subscriber_count|原始详情|ros.graph.topics./robotscope_bench/camera.subscriber_count|ROS 2 订阅、图端点、回调|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./robotscope_bench/camera.subscribers[].depth|原始详情|ros.graph.topics./robotscope_bench/camera.subscribers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./rosout.publisher_count|原始详情|ros.graph.topics./rosout.publisher_count|ROS 2 订阅、图端点、回调|未保留采集前读数|2|2|公开数据包 2|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./rosout.publishers[].depth|原始详情|ros.graph.topics./rosout.publishers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./rosout.subscriber_count|原始详情|ros.graph.topics./rosout.subscriber_count|ROS 2 订阅、图端点、回调|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.graph.topics./rosout.subscribers[].depth|原始详情|ros.graph.topics./rosout.subscribers[].depth|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.mono_ms|原始详情|ros.mono_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|4557051|4557051|公开数据包 4557051|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.age_s|原始详情|ros.rates./robot_vision/results.age_s|ROS 2 订阅、图端点、回调|未保留采集前读数|0.002|0.002|公开数据包 0.002|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.backlog|原始详情|ros.rates./robot_vision/results.backlog|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.callback_ms|原始详情|ros.rates./robot_vision/results.callback_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|0.947633|0.947633|公开数据包 0.947633|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.callback_wait_ms|原始详情|ros.rates./robot_vision/results.callback_wait_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.continuous|原始详情|ros.rates./robot_vision/results.continuous|ROS 2 订阅、图端点、回调|未保留采集前读数|True|True|公开数据包 True|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.data_age_ms|原始详情|ros.rates./robot_vision/results.data_age_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.dds_reported_lost|原始详情|ros.rates./robot_vision/results.dds_reported_lost|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.decode_error|原始详情|ros.rates./robot_vision/results.decode_error|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.error_ms|原始详情|ros.rates./robot_vision/results.error_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.header_hz|原始详情|ros.rates./robot_vision/results.header_hz|ROS 2 订阅、图端点、回调|未保留采集前读数|7.988600541217069|7.988600541217069|公开数据包 7.988600541217069|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.hz|原始详情|ros.rates./robot_vision/results.hz|ROS 2 订阅、图端点、回调|未保留采集前读数|7.896039939385099|7.896039939385099|公开数据包 7.896039939385099|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.interval_ms|原始详情|ros.rates./robot_vision/results.interval_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|138.31943900004262|138.31943900004262|公开数据包 138.31943900004262|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.jitter_ms|原始详情|ros.rates./robot_vision/results.jitter_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|11.673676354891342|11.673676354891342|公开数据包 11.673676354891342|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.last_rx_mono_ms|原始详情|ros.rates./robot_vision/results.last_rx_mono_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|4557050|4557050|公开数据包 4557050|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.prepare_to_callback_ms|原始详情|ros.rates./robot_vision/results.prepare_to_callback_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|2.188066|2.188066|公开数据包 2.188066|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.received|原始详情|ros.rates./robot_vision/results.received|ROS 2 订阅、图端点、回调|未保留采集前读数|34|34|公开数据包 34|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.sequence_gap|原始详情|ros.rates./robot_vision/results.sequence_gap|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./robot_vision/results.timeout|原始详情|ros.rates./robot_vision/results.timeout|ROS 2 订阅、图端点、回调|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.age_s|原始详情|ros.rates./rosout.age_s|ROS 2 订阅、图端点、回调|未保留采集前读数|5.006|5.006|公开数据包 5.006|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.backlog|原始详情|ros.rates./rosout.backlog|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.callback_ms|原始详情|ros.rates./rosout.callback_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|0.142672|0.142672|公开数据包 0.142672|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.callback_wait_ms|原始详情|ros.rates./rosout.callback_wait_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.continuous|原始详情|ros.rates./rosout.continuous|ROS 2 订阅、图端点、回调|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.data_age_ms|原始详情|ros.rates./rosout.data_age_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.dds_reported_lost|原始详情|ros.rates./rosout.dds_reported_lost|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.decode_error|原始详情|ros.rates./rosout.decode_error|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.error_ms|原始详情|ros.rates./rosout.error_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.frame|原始详情|ros.rates./rosout.frame|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.header_hz|原始详情|ros.rates./rosout.header_hz|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.hz|原始详情|ros.rates./rosout.hz|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.interval_ms|原始详情|ros.rates./rosout.interval_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|244.16051099979086|244.16051099979086|公开数据包 244.16051099979086|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.jitter_ms|原始详情|ros.rates./rosout.jitter_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|-382.1847815002002|-382.1847815002002|公开数据包 -382.1847815002002|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.last_rx_mono_ms|原始详情|ros.rates./rosout.last_rx_mono_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|4552045|4552045|公开数据包 4552045|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.prepare_to_callback_ms|原始详情|ros.rates./rosout.prepare_to_callback_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.received|原始详情|ros.rates./rosout.received|ROS 2 订阅、图端点、回调|未保留采集前读数|3|3|公开数据包 3|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.sequence_gap|原始详情|ros.rates./rosout.sequence_gap|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.source_stamp_ns|原始详情|ros.rates./rosout.source_stamp_ns|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.rates./rosout.timeout|原始详情|ros.rates./rosout.timeout|ROS 2 订阅、图端点、回调|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.scan|原始详情|ros.scan|ROS 2 订阅、图端点、回调|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.ros.timeout_s|原始详情|ros.timeout_s|ROS 2 订阅、图端点、回调|未保留采集前读数|2|2|公开数据包 2|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.decode_ms|原始详情|ros.vision./robot_vision/results.decode_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|0.647222|0.647222|公开数据包 0.647222|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.detection_count|原始详情|ros.vision./robot_vision/results.detection_count|ROS 2 订阅、图端点、回调|未保留采集前读数|18|18|公开数据包 18|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.detection_fps|原始详情|ros.vision./robot_vision/results.detection_fps|ROS 2 订阅、图端点、回调|未保留采集前读数|7.92|7.92|公开数据包 7.92|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.detection_ms|原始详情|ros.vision./robot_vision/results.detection_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|89.29|89.29|公开数据包 89.29|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.image_size[]|原始详情|ros.vision./robot_vision/results.image_size[]|ROS 2 订阅、图端点、回调|未保留采集前读数|500|500|公开数据包 500|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.inference_ms|原始详情|ros.vision./robot_vision/results.inference_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|52.3|52.3|公开数据包 52.3|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.inference_p50_ms|原始详情|ros.vision./robot_vision/results.inference_p50_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|46.18|46.18|公开数据包 46.18|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.inference_p90_ms|原始详情|ros.vision./robot_vision/results.inference_p90_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|56.57|56.57|公开数据包 56.57|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.inference_p95_ms|原始详情|ros.vision./robot_vision/results.inference_p95_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|62.79|62.79|公开数据包 62.79|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.inference_p99_ms|原始详情|ros.vision./robot_vision/results.inference_p99_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|62.88|62.88|公开数据包 62.88|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.inference_samples|原始详情|ros.vision./robot_vision/results.inference_samples|ROS 2 订阅、图端点、回调|未保留采集前读数|34|34|公开数据包 34|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.input_fps|原始详情|ros.vision./robot_vision/results.input_fps|ROS 2 订阅、图端点、回调|未保留采集前读数|13.048173718468142|13.048173718468142|公开数据包 13.048173718468142|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.local_arrival_to_result_ms|原始详情|ros.vision./robot_vision/results.local_arrival_to_result_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|172.68|172.68|公开数据包 172.68|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.local_dropped|原始详情|ros.vision./robot_vision/results.local_dropped|ROS 2 订阅、图端点、回调|未保留采集前读数|27|27|公开数据包 27|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.postprocess_ms|原始详情|ros.vision./robot_vision/results.postprocess_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|23.98|23.98|公开数据包 23.98|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.preprocess_ms|原始详情|ros.vision./robot_vision/results.preprocess_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|13.01|13.01|公开数据包 13.01|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.previous_output_sequence|原始详情|ros.vision./robot_vision/results.previous_output_sequence|ROS 2 订阅、图端点、回调|未保留采集前读数|40|40|公开数据包 40|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.previous_result_publish_ms|原始详情|ros.vision./robot_vision/results.previous_result_publish_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|0.204084|0.204084|公开数据包 0.204084|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.process_cpu_percent|原始详情|ros.vision./robot_vision/results.process_cpu_percent|ROS 2 订阅、图端点、回调|未保留采集前读数|87.1|87.1|公开数据包 87.1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.process_rss_mib|原始详情|ros.vision./robot_vision/results.process_rss_mib|ROS 2 订阅、图端点、回调|未保留采集前读数|176.85|176.85|公开数据包 176.85|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.queue_length|原始详情|ros.vision./robot_vision/results.queue_length|ROS 2 订阅、图端点、回调|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.ros.vision./robot_vision/results.queue_wait_ms|原始详情|ros.vision./robot_vision/results.queue_wait_ms|ROS 2 订阅、图端点、回调|未保留采集前读数|57.54253|57.54253|公开数据包 57.54253|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 包中原始详情 · settings

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.metadata.fd_every|原始详情|metadata.fd_every|设备 metadata 及当前服务配置|未保留采集前读数|5|5|公开数据包 5|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.metadata.interval_ms|原始详情|metadata.interval_ms|设备 metadata 及当前服务配置|未保留采集前读数|1000|1000|公开数据包 1000|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.metadata.parameters.pids[]|原始详情|metadata.parameters.pids[]|设备 metadata 及当前服务配置|未保留采集前读数|10190|10190|公开数据包 10190|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.metadata.pids[]|原始详情|metadata.pids[]|设备 metadata 及当前服务配置|未保留采集前读数|10190|10190|公开数据包 10190|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.metadata.queue_capacity|原始详情|metadata.queue_capacity|设备 metadata 及当前服务配置|未保留采集前读数|16|16|公开数据包 16|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.metadata.self|原始详情|metadata.self|设备 metadata 及当前服务配置|未保留采集前读数|True|True|公开数据包 True|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.metadata.wire_version|原始详情|metadata.wire_version|设备 metadata 及当前服务配置|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 包中原始详情 · system

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.system.buffers|原始详情|system.buffers|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|124137472|124137472|公开数据包 124137472|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.cached|原始详情|system.cached|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|1221840896|1221840896|公开数据包 1221840896|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.cores[].khz|原始详情|system.cores[].khz|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|1416000|1416000|公开数据包 1416000|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.cores[].online|原始详情|system.cores[].online|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|True|True|公开数据包 True|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.cores[].pct|原始详情|system.cores[].pct|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|21.649484536082475|21.649484536082475|公开数据包 21.649484536082475|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.cores[].throttle_count|原始详情|system.cores[].throttle_count|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|null|null|公开数据包 null|公开叶值逐项对库，不推断物理含义|BLOCKED|—|dashboard/components/ui.js:1|
|raw.system.cpu_pct|原始详情|system.cpu_pct|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|19.01140684410646|19.01140684410646|公开数据包 19.01140684410646|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.load[]|原始详情|system.load[]|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|1.11|1.11|公开数据包 1.11|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.mem_available|原始详情|system.mem_available|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|2315177984|2315177984|公开数据包 2315177984|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.mem_pct|原始详情|system.mem_pct|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|43.314071268969556|43.314071268969556|公开数据包 43.314071268969556|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.mem_total|原始详情|system.mem_total|/proc/stat、meminfo、pressure、loadavg、uptime|4084219904.0|4084219904|4084219904|公开数据包 4084219904|4084219904.0|PASS|—|dashboard/components/ui.js:1|
|raw.system.swap_free|原始详情|system.swap_free|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.system.swap_total|原始详情|system.swap_total|/proc/stat、meminfo、pressure、loadavg、uptime|0.0|0|0|公开数据包 0|0.0|PASS|—|dashboard/components/ui.js:1|
|raw.system.uptime_s|原始详情|system.uptime_s|/proc/stat、meminfo、pressure、loadavg、uptime|未保留采集前读数|4557.5|4557.5|公开数据包 4557.5|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 包中原始详情 · thread

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.processes[].tasks[].context.nonvoluntary_ctxt_switches|原始详情|processes[].tasks[].context.nonvoluntary_ctxt_switches|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|68|68|公开数据包 68|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].context.voluntary_ctxt_switches|原始详情|processes[].tasks[].context.voluntary_ctxt_switches|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|382|382|公开数据包 382|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].cpu_pct|原始详情|processes[].tasks[].cpu_pct|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|8.008008008008009|8.008008008008009|公开数据包 8.008008008008009|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].policy|原始详情|processes[].tasks[].policy|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].priority|原始详情|processes[].tasks[].priority|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].rt_priority|原始详情|processes[].tasks[].rt_priority|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].start_ticks|原始详情|processes[].tasks[].start_ticks|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|454848|454848|公开数据包 454848|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.processes[].tasks[].tid|原始详情|processes[].tasks[].tid|/proc/PID/task/TID/{stat,status,schedstat,sched}|未保留采集前读数|10190|10190|公开数据包 10190|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 包中原始详情 · transport

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|raw.network.interfaces[].rx_Bps|原始详情|network.interfaces[].rx_Bps|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|75037.03703703704|75037.03703703704|公开数据包 75037.03703703704|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].rx_bytes|原始详情|network.interfaces[].rx_bytes|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|925579016|925579016|公开数据包 925579016|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].rx_drops|原始详情|network.interfaces[].rx_drops|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].rx_errors|原始详情|network.interfaces[].rx_errors|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].rx_packets|原始详情|network.interfaces[].rx_packets|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|97879|97879|公开数据包 97879|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].tx_Bps|原始详情|network.interfaces[].tx_Bps|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|75037.03703703704|75037.03703703704|公开数据包 75037.03703703704|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].tx_bytes|原始详情|network.interfaces[].tx_bytes|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|925579016|925579016|公开数据包 925579016|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].tx_drops|原始详情|network.interfaces[].tx_drops|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].tx_errors|原始详情|network.interfaces[].tx_errors|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|0|0|公开数据包 0|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.interfaces[].tx_packets|原始详情|network.interfaces[].tx_packets|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|97879|97879|公开数据包 97879|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.tcp.states_hex.01|原始详情|network.sockets.tcp.states_hex.01|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|14|14|公开数据包 14|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.tcp.states_hex.06|原始详情|network.sockets.tcp.states_hex.06|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|44|44|公开数据包 44|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.tcp.states_hex.0A|原始详情|network.sockets.tcp.states_hex.0A|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|8|8|公开数据包 8|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.tcp.truncated|原始详情|network.sockets.tcp.truncated|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.tcp6.states_hex.0A|原始详情|network.sockets.tcp6.states_hex.0A|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|2|2|公开数据包 2|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.tcp6.truncated|原始详情|network.sockets.tcp6.truncated|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.udp.states_hex.01|原始详情|network.sockets.udp.states_hex.01|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|1|1|公开数据包 1|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.udp.states_hex.07|原始详情|network.sockets.udp.states_hex.07|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|19|19|公开数据包 19|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.udp.truncated|原始详情|network.sockets.udp.truncated|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.udp6.states_hex.07|原始详情|network.sockets.udp6.states_hex.07|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|3|3|公开数据包 3|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|
|raw.network.sockets.udp6.truncated|原始详情|network.sockets.udp6.truncated|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未保留采集前读数|False|False|公开数据包 False|公开叶值逐项对库，不推断物理含义|LIMITATION|—|dashboard/components/ui.js:1|

### 注册与专项 · ROS2与机器人

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|service.clock|ROS2与机器人|跨设备单向时延|Observer.accept 与发布跨度|43 对同机起点|未核|未核|本机发布至回调|未测物理双端|BLOCKED|P2 / A21|server/traces.py:137|

### 注册与专项 · actuation

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|actuation.command_to_feedback_ms|actuation|命令至首次反馈|命令与独立底盘反馈|未取得|未核|未核|物理停车反馈未接入|缺少独立参照|BLOCKED|P2 / A19|dashboard/pages/robot.js:518|
|actuation.obstacle_to_stop_ms|actuation|障碍事件至确认停车|命令与独立底盘反馈|未取得|未核|未核|物理停车反馈未接入|缺少独立参照|BLOCKED|P2 / A19|dashboard/pages/robot.js:518|
|actuation.brake_decision_to_command_ms|actuation|制动决策至发布返回|命令与独立底盘反馈|未取得|未核|未核|物理停车反馈未接入|缺少独立参照|BLOCKED|P2 / A19|dashboard/pages/robot.js:518|
|actuation.command_to_zero_velocity_ms|actuation|命令至持续零速确认|命令与独立底盘反馈|未取得|未核|未核|物理停车反馈未接入|缺少独立参照|BLOCKED|P2 / A19|dashboard/pages/robot.js:518|

### 注册与专项 · agent

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|agent.collect_ms|agent|采集耗时|采集循环、发送队列、心跳和自进程|未取得|19.18334|19.18334|未见有效值|缺少独立参照|LIMITATION|—|dashboard/components/correlation.js:182|
|agent.jitter_ms|agent|采样唤醒偏差|采集循环、发送队列、心跳和自进程|未取得|1.018767|1.018767|未见有效值|缺少独立参照|LIMITATION|—|dashboard/components/correlation.js:182|
|agent.queue_dropped|agent|队列丢弃|采集循环、发送队列、心跳和自进程|未取得|0|0|未见有效值|缺少独立参照|LIMITATION|—|dashboard/components/correlation.js:182|
|agent.reconnects|agent|遥测重连次数|采集循环、发送队列、心跳和自进程|未取得|0|0|未见有效值|缺少独立参照|LIMITATION|—|dashboard/components/correlation.js:182|
|agent.cpu_pct|agent|CPU 使用率|采集循环、发送队列、心跳和自进程|未取得|3.0030030030030033|3.0030030030030033|3.003 %|3.003003|PASS|—|dashboard/components/correlation.js:182|
|agent.rss|agent|常驻内存|采集循环、发送队列、心跳和自进程|未取得|3809280|3809280|3,809,280 B|3809280.0|PASS|—|dashboard/components/correlation.js:182|

### 注册与专项 · control

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|control.target_period_ms|control|目标周期|回调和周期相邻起点|未取得|motion#3 n=410|P95 50.0|未见有效值|P95 50.0|LIMITATION|—|dashboard/pages/latency.js:468|
|control.period_ms|control|实际控制周期|回调和周期相邻起点|未取得|motion#3 n=409|P95 50.253309|未见有效值|P95 50.253309|PASS|—|dashboard/pages/latency.js:468|
|control.execution_ms|control|控制执行耗时|回调和周期相邻起点|单调起止 ns 见 spans.payload|motion#3 n=410|P95 0.72072|未见有效值|P95 0.72072|PASS|—|dashboard/pages/latency.js:468|
|control.scheduling_delay_ms|control|调度延迟|回调和周期相邻起点|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|
|control.jitter_ms|control|周期误差|回调和周期相邻起点|未取得|motion#3 n=409|P95 0.253309|未见有效值|P95 0.253309|PASS|—|dashboard/pages/latency.js:468|
|control.lock_wait_ms|control|获取锁耗时|回调和周期相邻起点|单调起止 ns 见 spans.payload|motion#3 n=662|P95 0.001383|未见有效值|P95 0.001383|PASS|—|dashboard/pages/latency.js:468|
|control.sensor_age_ms|control|扫描数据龄期|回调和周期相邻起点|未取得|motion#3 n=409|P95 93.794714|未见有效值|P95 93.794714|LIMITATION|—|dashboard/pages/latency.js:468|
|control.response_ms|control|响应时间|回调和周期相邻起点|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|
|control.max_observed_ms|control|最大观测执行时间|回调和周期相邻起点|未取得|motion#3 n=410|P95 2.70425|未见有效值|P95 2.70425|PASS|—|dashboard/pages/latency.js:468|
|control.period_overrun|control|周期拉长|回调和周期相邻起点|未取得|motion#3 n=409|P95 1.0|未见有效值|P95 1.0|PASS|—|dashboard/pages/latency.js:468|
|control.execution_overrun|control|执行超过周期预算|回调和周期相邻起点|未取得|motion#3 n=410|P95 0.0|未见有效值|P95 0.0|PASS|—|dashboard/pages/latency.js:468|
|control.lock_busy|control|规划锁竞争|回调和周期相邻起点|未取得|motion#3 n=126|P95 0.0|未见有效值|P95 0.0|LIMITATION|—|dashboard/pages/latency.js:468|
|control.sensor_stale|control|传感器过期|回调和周期相邻起点|未取得|motion#3 n=409|P95 0.0|未见有效值|P95 0.0|LIMITATION|—|dashboard/pages/latency.js:468|
|control.deadline_miss|control|截止期违约|回调和周期相邻起点|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|
|control.deadline_miss_count|control|超期次数|回调和周期相邻起点|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|
|control.consecutive_misses|control|连续超期次数|回调和周期相邻起点|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|
|control.deadline_miss_rate|control|截止期违约率|回调和周期相邻起点|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|

### 注册与专项 · hardware

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|hardware.gpu_pct|hardware|GPU 负载|devfreq、thermal、debugfs|0@300000000Hz|0|0|0|空闲相符，未压测|SUSPICIOUS|P2 / A17|dashboard/pages/overview.js:296|
|hardware.npu_pct|hardware|NPU 负载|devfreq、thermal、debugfs|100@950000000Hz|100|100|100|空闲 0/0，连续推理逐核峰值 39/0%|CONFIRMED_BUG|P0 / A01|dashboard/pages/overview.js:296|
|hardware.temperature|hardware|最高温度|devfreq、thermal、debugfs|未取得|37.922|37.922|37.9|37.922|CONFIRMED_BUG|P1 / A07|dashboard/pages/overview.js:296|

### 注册与专项 · observer

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ros.hz|observer|接收频率|ROS 2 订阅、图端点、回调|未取得|7.896039939385099|7.896039939385099|未见有效值|7.896037051290903|PASS|—|dashboard/pages/latency.js:468|

### 注册与专项 · planning

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|planning.worker_ms|planning|规划工作线程|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#0 n=204|P95 4.547823|未见有效值|P95 4.547823|PASS|—|dashboard/pages/latency.js:468|
|planning.distance_field_ms|planning|距离场搜索|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#2 n=7|P95 0.511458|未见有效值|P95 0.511458|PASS|—|dashboard/pages/latency.js:468|
|planning.execution_ms|planning|规划执行耗时|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#0 n=5|P95 0.059663|未见有效值|P95 0.059663|PASS|—|dashboard/pages/latency.js:468|
|planning.map_update_ms|planning|地图更新|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#0 n=109|P95 0.855043|未见有效值|P95 0.855043|PASS|—|dashboard/pages/latency.js:468|
|planning.inflation_ms|planning|栅格证据与足迹膨胀更新|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#0 n=109|P95 0.174992|未见有效值|P95 0.174992|PASS|—|dashboard/pages/latency.js:468|
|planning.goal_selection_ms|planning|目标选择|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#0 n=1|P95 0.00572|未见有效值|P95 0.00572|PASS|—|dashboard/pages/latency.js:468|
|planning.astar_ms|planning|A* 搜索|探索工作线程与规划执行埋点|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|planning.path_generation_ms|planning|路径生成与简化|探索工作线程与规划执行埋点|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|planning.replan_wait_ms|planning|重新规划等待|探索工作线程与规划执行埋点|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|planning.lock_wait_ms|planning|获取锁耗时|探索工作线程与规划执行埋点|单调起止 ns 见 spans.payload|motion#0 n=203|P95 0.00371|未见有效值|P95 0.00371|PASS|—|dashboard/pages/latency.js:468|
|planning.success|planning|规划成功率|探索工作线程与规划执行埋点|未取得|motion#0 n=5|P95 1.0|未见有效值|P95 1.0|LIMITATION|—|dashboard/pages/latency.js:468|
|planning.nodes|planning|搜索展开节点|探索工作线程与规划执行埋点|未取得|motion#2 n=7|P95 354.0|未见有效值|P95 354.0|LIMITATION|—|dashboard/pages/latency.js:468|
|planning.retries|planning|重试次数|探索工作线程与规划执行埋点|未取得|motion#0 n=5|P95 0.0|未见有效值|P95 0.0|LIMITATION|—|dashboard/pages/latency.js:468|
|planning.path_length|planning|路径长度|探索工作线程与规划执行埋点|未取得|motion#0 n=5|P95 1.5301143748099357|未见有效值|P95 1.5301143748099357|LIMITATION|—|dashboard/pages/latency.js:468|

### 注册与专项 · process

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|process.cpu_pct|process|CPU 使用率|/proc/PID/{stat,io,fd,status,schedstat}|未取得|92.09209209209207|92.09209209209207|92.1|92.0920921|PASS|—|dashboard/pages/process.js:1|
|process.runqueue_ms|process|累计运行队列等待|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|process.runtime_ms|process|累计线程执行时间|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|process.context_switches|process|上下文切换|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|process.migrations|process|CPU 迁移|/proc/PID/{stat,io,fd,status,schedstat}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|process.faults|process|缺页|/proc/PID/{stat,io,fd,status,schedstat}|未取得|48549 / 0|48549 / 0|48,549 / 0|48549.0 / 0.0|PASS|—|dashboard/pages/process.js:1|
|process.threads|process|线程总数|/proc/PID/{stat,io,fd,status,schedstat}|未取得|32|32|32 个|32.0|PASS|—|dashboard/pages/process.js:1|
|process.fd|process|文件描述符总数|/proc/PID/{stat,io,fd,status,schedstat}|未取得|38|38|38 个|38.0|PASS|—|dashboard/pages/process.js:1|
|process.processes|process|监控进程数|/proc/PID/{stat,io,fd,status,schedstat}|未取得|2|2|2 个|2.0|PASS|—|dashboard/pages/process.js:1|
|process.rss|process|常驻内存|/proc/PID/{stat,io,fd,status,schedstat}|未取得|185442304|185442304|176.9|176.8515625|PASS|—|dashboard/pages/process.js:1|

### 注册与专项 · ros

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|ros.prepare_to_callback_ms|ros|序列化前至回调|Observer.accept 与发布跨度|未取得|vision#1 n=43|P95 2.404592|未见有效值|P95 2.404592|LIMITATION|—|dashboard/pages/latency.js:468|
|ros.callback_ms|ros|观察器回调耗时|Observer.accept 与发布跨度|单调起止 ns 见 frames.tsv|vision#1 n=43|P95 1.10857|未见有效值|P95 1.10857|PASS|—|dashboard/pages/latency.js:468|
|ros.interval_ms|ros|消息到达间隔|Observer.accept 与发布跨度|未取得|vision#1 n=42|P95 155.33476099972177|未见有效值|P95 155.33476099972177|LIMITATION|—|dashboard/pages/latency.js:468|
|ros.jitter_ms|ros|消息间隔抖动|Observer.accept 与发布跨度|未取得|vision#1 n=41|P95 27.12189673121219|未见有效值|P95 27.12189673121219|LIMITATION|—|dashboard/pages/latency.js:468|
|ros.data_age_ms|ros|消息数据龄期|Observer.accept 与发布跨度|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|ros.callback_wait_ms|ros|回调等待|Observer.accept 与发布跨度|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|ros.publish_to_receive_ms|ros|发布至回调|Observer.accept 与发布跨度|未取得|vision#1 n=43|P95 1.927006|未见有效值|P95 1.927006|PASS|—|dashboard/pages/latency.js:468|
|ros.sequence_gap|ros|业务序列缺口|Observer.accept 与发布跨度|未取得|vision#1 n=42|P95 0|未见有效值|P95 0|LIMITATION|—|dashboard/pages/latency.js:468|
|ros.backlog|ros|队列积压|Observer.accept 与发布跨度|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|

### 注册与专项 · system

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|system.cpu_pct|system|CPU 使用率|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|19.01140684410646|19.01140684410646|19|19.01140684410646|PASS|—|dashboard/core/metrics.js:71|
|system.mem_pct|system|内存使用率|/proc/stat、meminfo、pressure、loadavg、uptime|MemAvailable=2315177984 B|43.314071268969556|43.314071268969556|43.3|43.314071268969556|PASS|—|dashboard/core/metrics.js:71|
|system.mem_available|system|可用内存|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|2315177984|2315177984|未见有效值|缺少独立参照|LIMITATION|—|dashboard/core/metrics.js:71|
|system.mem_used|system|已用内存|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|1769041920|1769041920|未见有效值|缺少独立参照|LIMITATION|—|dashboard/core/metrics.js:71|
|system.cpu_psi|system|CPU 压力|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/core/metrics.js:71|
|system.memory_psi|system|内存压力|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/core/metrics.js:71|
|system.io_psi|system|I/O 压力|/proc/stat、meminfo、pressure、loadavg、uptime|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/core/metrics.js:71|

### 注册与专项 · thread

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|thread.cpu_pct|thread|CPU 使用率|/proc/PID/task/TID/{stat,status,schedstat,sched}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|thread.runqueue_ms|thread|累计运行队列等待|/proc/PID/task/TID/{stat,status,schedstat,sched}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|thread.runtime_ms|thread|累计线程执行时间|/proc/PID/task/TID/{stat,status,schedstat,sched}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|thread.context_switches|thread|上下文切换|/proc/PID/task/TID/{stat,status,schedstat,sched}|未取得|382 / 68|382 / 68|382 / 68|382.0 / 68.0|PASS|—|dashboard/pages/process.js:1|
|thread.migrations|thread|CPU 迁移|/proc/PID/task/TID/{stat,status,schedstat,sched}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|
|thread.faults|thread|缺页|/proc/PID/task/TID/{stat,status,schedstat,sched}|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/process.js:1|

### 注册与专项 · tracing

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|tracing.processing_ms|tracing|服务端处理耗时|接收批次、服务处理及事务|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:199|
|tracing.write_ms|tracing|数据库事务耗时|接收批次、服务处理及事务|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:199|
|tracing.dropped|tracing|追踪事件丢失|接收批次、服务处理及事务|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:199|
|tracing.depth|tracing|追踪缓冲区占用|接收批次、服务处理及事务|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:199|
|tracing.drop_rate|tracing|追踪事件丢失率|接收批次、服务处理及事务|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/components/correlation.js:199|

### 注册与专项 · transport

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|transport.rtt_ms|transport|遥测心跳往返时间|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|0|0|0|0|PASS|—|dashboard/pages/network.js:169|
|transport.rx_Bps|transport|非回环接收速率|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|3829.82982982983|3829.82982982983|3.7|非回环求和见 cross.json|PASS|—|dashboard/pages/network.js:169|
|transport.tx_Bps|transport|非回环发送速率|/proc/net/dev、链路元数据和 RSCP Ping/Pong|未取得|1057.0570570570571|1057.0570570570571|1|非回环求和见 cross.json|PASS|—|dashboard/pages/network.js:169|

### 注册与专项 · vision

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|vision.sensor_wait_ms|vision|传感器对齐等待|图像进入本机至发布返回|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|vision.queue_wait_ms|vision|图像排队等待|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 63.618435|未见有效值|P95 63.618435|PASS|—|dashboard/pages/latency.js:468|
|vision.decode_ms|vision|图像解码|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 1.359085|未见有效值|P95 1.359085|PASS|—|dashboard/pages/latency.js:468|
|vision.preprocess_ms|vision|预处理|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 19.611838|未见有效值|P95 19.611838|PASS|—|dashboard/pages/latency.js:468|
|vision.inference_ms|vision|模型推理调用|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 62.790121|帧 30 为 47.8348 ms|P95 62.790121|PASS|—|dashboard/pages/latency.js:468|
|vision.postprocess_ms|vision|后处理与非极大值抑制|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 23.919907|未见有效值|P95 23.919907|PASS|—|dashboard/pages/latency.js:468|
|vision.tracking_ms|vision|目标跟踪|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 25.616186|未见有效值|P95 25.616186|PASS|—|dashboard/pages/latency.js:468|
|vision.fusion_ms|vision|多帧语义融合|图像进入本机至发布返回|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|vision.serialization_ms|vision|结果序列化|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 0.520282|未见有效值|P95 0.520282|PASS|—|dashboard/pages/latency.js:468|
|vision.publish_ms|vision|发布调用|图像进入本机至发布返回|单调起止 ns 见 frames.tsv|vision#0 n=50|P95 0.346017|未见有效值|P95 0.346017|PASS|—|dashboard/pages/latency.js:468|
|vision.local_e2e_ms|vision|视觉端到端时延|图像进入本机至发布返回|帧 30 为 231000104 ns|vision#0 n=50|P95 178.958276|P95 178.958|P95 178.958276|PASS|—|dashboard/pages/latency.js:468|
|vision.jpeg_ms|vision|JPEG 编码|图像进入本机至发布返回|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|vision.preview_publish_ms|vision|预览消息发布|图像进入本机至发布返回|未取得|未核|未核|未见有效值|缺少独立参照|BLOCKED|—|dashboard/pages/latency.js:468|
|vision.latest_age_ms|vision|发布完成时帧龄|图像进入本机至发布返回|未取得|vision#0 n=50|P95 178.958276|未见有效值|P95 178.958276|PASS|—|dashboard/pages/latency.js:468|
|vision.frame_drop_rate|vision|本地丢帧率|图像进入本机至发布返回|未取得|vision#0 n=50|P95 0.41379310344827586|未见有效值|P95 0.41379310344827586|PASS|—|dashboard/pages/latency.js:468|
|vision.deadline_miss_rate|vision|截止期违约率|图像进入本机至发布返回|未取得|未核|未核|不可测或未配置|无绝对截止期、释放点或视觉预算|BLOCKED|P2 / A19|dashboard/pages/latency.js:468|
|vision.preprocess_share|vision|预处理占比|图像进入本机至发布返回|未取得|vision#0 n=50|P95 0.15213953316854445|未见有效值|P95 0.15213953316854445|PASS|—|dashboard/pages/latency.js:468|
|vision.inference_share|vision|推理调用占比|图像进入本机至发布返回|未取得|vision#0 n=50|P95 0.47332618584434183|未见有效值|P95 0.47332618584434183|PASS|—|dashboard/pages/latency.js:468|
|vision.postprocess_share|vision|后处理占比|图像进入本机至发布返回|未取得|vision#0 n=50|P95 0.2119201781261297|未见有效值|P95 0.2119201781261297|PASS|—|dashboard/pages/latency.js:468|
|vision.overwrites|vision|图像覆盖数|图像进入本机至发布返回|未取得|vision#0 n=50|P95 32|未见有效值|P95 32|LIMITATION|—|dashboard/pages/latency.js:468|
|vision.queue_length|vision|等待队列长度|图像进入本机至发布返回|未取得|vision#0 n=50|P95 0|0|取帧后槽位，不能重建等待期间深度|LIMITATION|P2 / A20|dashboard/pages/latency.js:468|
|vision.fps|vision|输出帧率|图像进入本机至发布返回|未取得|vision#0 n=49|P95 8.396079897164778|未见有效值|P95 8.396079897164778|LIMITATION|—|dashboard/pages/latency.js:468|

### 注册与专项 · 全链路时延

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|profile.clock|全链路时延|业务趋势与资源关联横轴|阶段、事件、预算和资源|546 个控制周期|未核|未核|539 个时刻|保留 546 次起点，不得以接收间隔解释执行节奏|CONFIRMED_BUG|P1 / A04|server/profiler.py:130|
|waterfall.occurrence|全链路时延|多次取锁变化量|回调和周期相邻起点|本次 443，参考 513 ns|未核|未核|+227 ns|−70 ns|CONFIRMED_BUG|P1 / A10|dashboard/components/waterfall.js:295|

### 注册与专项 · 历史

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|summary.queue_length|历史|等待队列长度单位|ROS 2 订阅、图端点、回调|五次为 0|未核|未核|0 ms|0 帧|CONFIRMED_BUG|P2 / A09|dashboard/pages/history.js:199|
|summary.local_dropped|历史|累计丢弃单位|ROS 2 订阅、图端点、回调|五次快照|未核|未核|16.2 / 27 ms|均值 16.2、最大 27 帧|CONFIRMED_BUG|P2 / A09|dashboard/pages/history.js:199|

### 注册与专项 · 故障

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|history.incidents|故障|归档故障和产物可见性|事件、前后录制、登记产物|仅导出 0 故障归档|未核|未核|当前范围暂无记录|未收录和无故障不能等同|LIMITATION|P2 / A16|showcase/replay.js:310|

### 注册与专项 · 离线回放

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|replay.jitter|离线回放|缩放后负抖动超限率|回调和周期相邻起点|夹具 −9、1、2 ms，预算 5|未核|未核|0%|1/3|CONFIRMED_BUG|P1 / A05|showcase/replay.js:118|
|replay.rate|离线回放|缩放后组违约率|图像进入本机至发布返回|夹具窗口仅 1 ms，预算 5|未核|未核|50%|0%|CONFIRMED_BUG|P1 / A06|showcase/replay.js:166|
|replay.identity|离线回放|不匹配范围的记录|同会话记录和窗口|无匹配范围|未核|未核|10 样本、50 帧|空或拒绝|CONFIRMED_BUG|P1 / A11|showcase/replay.js:4|
|history.selection|离线回放|有效样本与尾部代表性|同会话记录和窗口|8.318 秒快照跨度|未核|未核|10 个快照，50 帧|帧 P99 等于最大，仅本段|LIMITATION|P2 / A18|showcase/build.py:115|
|history.weight|离线回放|空窗口时间权重|同会话记录和窗口|样本数零|未核|未核|缺 weight_ms|本地响应权重 0，均值 null|CONFIRMED_BUG|P3 / A24|showcase/replay.js:342|

### 注册与专项 · 视觉与感知

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|replay.task|视觉与感知|跨任务同帧入口|任务目录 summary、topology、地图、轨迹、objects、detections|link 为空|未核|未核|查看同帧图像与空间证据|独立探索任务|CONFIRMED_BUG|P2 / A14|dashboard/pages/robot.js:372|

### 注册与专项 · 设备采集

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|board.same_kind|设备采集|同类节点选择|devfreq、thermal、debugfs|夹具 75、4|未核|未核|按顺序为 4 或 75|保留两节点或指明选择规则|CONFIRMED_BUG|P1 / A02|adapters/rk3576/hardware.cpp:57|
|board.vendor_parse|设备采集|load 文本语法|devfreq、thermal、debugfs|夹具 1: 93%|未核|未核|1|没有驱动适配时应拒绝|SUSPICIOUS|P2 / A03|adapters/rk3576/hardware.cpp:61|

### 注册与专项 · 运行总览

|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|
|---|---|---|---|---|---|---|---|---|---|---|---|
|stale.net|运行总览|设备过期后的吞吐|/proc/net/dev、链路元数据和 RSCP Ping/Pong|age=5376.3 ms|未核|未核|14 KiB/s|无当前值|CONFIRMED_BUG|P1 / A07|dashboard/pages/overview.js:296|
