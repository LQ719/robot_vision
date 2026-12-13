"""Generate the review ledger from registry, original records, expression sites and actual DOM."""

import csv
import hashlib
import re
from collections import Counter, defaultdict

from archive import packed
from base import DB, OUT, TMP, Path, get, load, rows, table
from service import raw

P = "PASS"
B = "BLOCKED"
C = "CONFIRMED_BUG"
S = "SUSPICIOUS"
L = "LIMITATION"
N = "NOT_APPLICABLE"
# Profile, primary source, collector, wire, storage, service, view API, observation timing and missingness.
FLOW = """system|/proc/stat、meminfo、pressure、loadavg、uptime|src/collectors/system.cpp:13|data.system|records.payload|server/observations.py:350|window.records[].data.system|按 interval_ms 采样，差分用相邻节拍或 mono_ms，历史以接收时间筛选|首次差分及不可读计数为空，零有效
disk|/proc/diskstats、statvfs(配置路径)|src/collectors/system.cpp:83|data.system.disks、filesystem|records.payload|server/observations.py:28|window.records[].data.system|每采样，累计从内核启动或设备注册算|无读数为空，趋势要求同启动连续采样
hardware|devfreq、thermal、debugfs|adapters/rk3576/hardware.cpp:13|data.hardware|records.payload|server/observations.py:350|window.records[].data.hardware|每 hardware_every 次，驱动窗口独立，拓扑 30 s|缺失或不可读为 null 和 reason，分核有单独原因，旧值见 A07
process|/proc/PID/{stat,io,fd,status,schedstat}|src/collectors/process.cpp:132|data.processes[]|records.payload|server/observations.py:389|window.records[].data.processes / lifecycles|相邻 mono_ms，同 PID 和 start_ticks|首读 CPU 为空，权限和部分扫描需看状态
thread|/proc/PID/task/TID/{stat,status,schedstat,sched}|src/collectors/process.cpp:292|data.processes[].tasks[]|records.payload|server/correlation.py:141|window.records[].data.processes / traces.evidence|同进程同 TID 和启动标识，累计为线程生存期|首读空，可选深度及 schedstats 未开时缺失
agent|采集循环、发送队列、心跳和自进程|src/core/agent.cpp:125|data.agent、processes[]|records.payload|server/correlation.py:9|window.records[].data.agent / profile.resources|每次唤醒，采集侧单调时钟，累计自启动|无 Pong 为空，进程未选为缺测
transport|/proc/net/dev、链路元数据和 RSCP Ping/Pong|src/collectors/network.cpp:12|data.network.interfaces[]、agent|records.payload|server/observations.py:350|window.records[].data.network / summary|相邻有效采样实际 mono_ms，图用接收时间|新接口、回退、缺项为空，不代表 DDS
observer|ROS 2 订阅、图端点、回调|adapters/ros2/adapter.py:92|data.ros|records.payload|server/observations.py:350|window.records[].data.ros|最新快照，最多 32 次到达，推理滚动 120 次，接收单调钟|超过 4 s 的快照无效，单话题 timeout 另判，见 A22
ros|Observer.accept 与发布跨度|adapters/ros2/adapter.py:92|batch.spans[].attributes 或起止 ns|spans.payload|server/traces.py:137|profile.groups[].stats / traces.spans|按回调单调 ns，趋势 received_ms，跨端需要时钟质量|无父段、时钟证据或积压测量为 null
vision|图像进入本机至发布返回|../vision/frame_trace.py:37|batch.spans[]|spans.payload|server/profiler.py:54|profile.groups[].stats / traces.spans|每已埋点帧，按实例、进程、模型、后端、话题和运行分组|只含已形成埋点的帧，首 FPS 空，链缺失另判
planning|探索工作线程与规划执行埋点|../ros2_ws/src/autonomous_exploration/src/profile.cpp:1|batch.spans[]|spans.payload|server/profiler.py:54|profile.groups[].stats / traces.spans|按每次调用，单调 ns，接收时间选窗|未执行阶段无样本，成功不代表到达
control|回调和周期相邻起点|include/robotscope/realtime.hpp:5|batch.spans[]|spans.payload|server/correlation.py:70|profile.groups[].stats / profile.control|按进程和周期，单调 ns，接收时间选窗|首周期无相邻差，无 release/deadline 不构造
actuation|命令与独立底盘反馈|server/motion.py:1|反馈事件、时间戳|无实车归档|server/motion.py:1|仅注册或夹具，未证实实车字段|按命令及同一时钟域|无反馈时不可推断停车
tracing|接收批次、服务处理及事务|server/hub.py:24|batch.dropped、depth 及服务计时|records.payload.monitor 或服务状态|server/history.py:299|profile.resources / status|每批或上次事务，非本帧写入时间|不可见时无值；生产、接收和抽样分开
event|设备和观察器事件、服务告警|server/hub.py:63|data.events[]|events / records.payload|server/query.py:239|events[]|接收墙钟，设备实例和筛选范围|限量分页，正文可被隐去
incident|事件、前后录制、登记产物|server/recorder.py:1|触发事件和同实例样本|incidents / incident_records / artifacts|server/query.py:22|incidents / incident / artifacts|触发点前后按接收单调钟及存档边界|缺失、截断与未公开均不能说明无故障
history|同会话记录和窗口|server/history.py:253|RSCP sample|records / sessions|server/observations.py:449|sessions / summary / distribution|全会话或接收时间闭区间，权重用相邻单调钟|无效不入分母，分布缺失计数另列
latency|阶段、事件、预算和资源|src/transport/receiver.cpp:24|RSCP Trace 批次|spans.payload / records|server/profiler.py:142|profile / traces / trace-minutes|单调时长，接收墙钟范围，完整组先统计再抽稀|无预算不计算超限，小样本不能稳定估尾
mission|任务目录 summary、topology、地图、轨迹、objects、detections|server/missions.py:1|无，读取独立文件|文件归档|server/missions.py:278|mission / detections|按任务和仿真源戳，独立最终快照|无真值时覆盖率空，禁止借用其他任务
lab|docs/evidence/lab/*.json|server/experiments.py:94|无，实验文件|实验归档|server/experiments.py:97|lab.groups[].raw、metrics、stats|每个实验各自的组和统计窗|缺测不补，模拟与设备实验分开
training|validation/public-train/train|server/experiments.py:10|无，训练 CSV、测试 JSON|训练文件|server/experiments.py:79|experiment(training)|每 epoch 或独立测试集，按类别|原始标签和预测未复验
performance|validation/robotscope|server/experiments.py:10|无，基准文件|性能归档|server/experiments.py:79|experiment(bench)|按基准轮次和预热设置|缺少原始运行时不可验证硬件真实性
patrol|validation/patrol/mission|server/experiments.py:10|无，巡检报告|巡检归档|server/experiments.py:79|experiment(patrol)|各段仿真时间和外墙钟分开|缺实车真值
algorithm|ros2_ws/src/autonomous_exploration/docs/validation|server/experiments.py:10|无，场景 CSV 和 JSON|试验归档|server/experiments.py:79|experiment(algorithm)|按场景、版本和该次回放|缺独立真值或分母时不判
reports|只读文件清单与下载|server/experiments.py:51|无，资产索引|项目文件|showcase/build.py:218|experiments / mission.files / assets|文件时间或单次打包|不在白名单的资产不可用
collection|配置文件及采集目录|server/collection_view.py:1|采集清单、可选录制|采集归档|showcase/build.py:159|collection|每次录制，公开环境来自临时目录|无录制和未配置需分开
settings|设备 metadata 及当前服务配置|src/collectors/system.cpp:107|data.metadata / 服务配置|records.payload / 当前服务|server/app.py:163|status / devices|归档与当前服务独立|脱敏字段不可推断
shared|共享导航、提示和动态结果|dashboard/app.js:64|依当前组件|多源，见引用位置|server/query.py:97|依调用位置|回放按光标，实时按在线范围|条件分支缺输入时不能判定""".replace(
    "；", "，"
)
flows = {a: b for a, *b in (x.split("|") for x in FLOW.splitlines())}


def sites():
    with (OUT / "sites.tsv").open() as f:
        return list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))[1:]


src = sites()
picked = {}
reg = rows("registry")
render = rows("render")
public = packed(TMP / "branch.html")
record = raw(DB / "vision.sqlite")[-1]["data"]
stats = rows("statistics")
metrics = {}
lookup = {}
bylabel = defaultdict(list)


def squash(t):
    return (
        re.sub(r"\s+", " ", str(t)).strip().replace("│", "/").replace("|", "／")[:130]
    )


def sig(name):
    label = name.removesuffix(" 指标说明").rstrip("?").strip()
    label = re.sub(r"^(cpu\d+) [\d.]+ %$", r"\1 使用率与频率", label)
    label = re.sub(r"^\d+ · .*? · (%|MiB)$", r"所选进程 · \1", label)
    return label


def link(flow):
    return dict(
        zip(
            [
                "原始数据源",
                "采集位置",
                "协议",
                "数据库位置",
                "服务端",
                "接口",
                "窗口与时钟",
                "缺失处理",
            ],
            flows[flow],
        )
    )


def add(
    key,
    module,
    name,
    flow,
    code,
    field="未隔离子字段",
    unit="参见控件",
    formula="依源表达式，未独立重算",
    raw_value="未取得",
    db="未核",
    api="未核",
    ui="未见有效值",
    ref="缺少独立参照",
    status=B,
    issue="",
    proof="sites.tsv",
    stage="未独立验证",
    original=None,
    limits="依业务与源定义，未设统一阈值",
):
    assert key not in metrics
    z = dict(
        ID=key,
        模块=module,
        指标=squash(name),
        链路=flow,
        字段或含义=field,
        原单位=original or unit,
        显示单位=unit,
        范围与有效性=limits,
        计算或前端处理=squash(formula),
        原始值=squash(raw_value),
        库值=squash(db),
        API值=squash(api),
        前端值=squash(ui),
        独立值=squash(ref),
        状态=status,
        问题=issue or "—",
        范围=stage,
        前端位置=code,
        证据=proof,
    )
    z.update(link(flow))
    metrics[key] = z
    return key


def bound(key, unit):
    if key in ["process.cpu_pct", "agent.cpu_pct"]:
        return "按单核计，可大于 100%"
    if unit.startswith("%"):
        return "0 到 100，驱动语义另核"
    if unit == "ratio":
        return "0 到 1，分母须有效"
    if "jitter" in key:
        return "有符号有限数"
    if unit in ("ms", "Hz", "count", "B", "B/s"):
        return "非负有限数，缺失非零"
    return "按数据源，不设通用正常范围"


def regrows():
    card = {x[1]: x for x in rows("cards") if x[0] == "10"}
    fields = {
        "system.mem_used": "system.mem_total − system.mem_available",
        "hardware.npu_pct": "hardware.npu.load_pct",
        "hardware.gpu_pct": "hardware.gpu.load_pct",
        "hardware.temperature": "hardware.temperatures[].celsius",
        "transport.rtt_ms": "agent.rtt_ms",
        "transport.rx_Bps": "network.interfaces[].rx_Bps",
        "transport.tx_Bps": "network.interfaces[].tx_Bps",
        "agent.cpu_pct": "processes[Agent].cpu_pct",
        "agent.rss": "processes[Agent].rss",
        "process.processes": "len(processes)",
        "process.fd": "processes[].fd.count",
    }
    names = {
        "system.cpu_pct": "cpu",
        "system.mem_pct": "mem",
        "transport.rtt_ms": "rtt",
        "hardware.npu_pct": "npu",
        "hardware.temperature": "temp",
    }
    vals = {**fields}
    vals.update(
        {
            "system.mem_used": record["system"]["mem_total"]
            - record["system"]["mem_available"],
            "hardware.temperature": max(
                t["celsius"] for t in record["hardware"]["temperatures"]
            ),
            "process.processes": len(record["processes"]),
        }
    )
    for side in ["rx", "tx"]:
        vals["transport." + side + "_Bps"] = sum(
            v[side + "_Bps"]
            for v in record["network"]["interfaces"]
            if v["name"] != "lo"
        )
    for key, name, source, unit, desc, period, clock in reg:
        flow, short = key.split(".", 1)
        code = {
            "system": "core/metrics.js:71",
            "hardware": "pages/overview.js:296",
            "agent": "components/correlation.js:182",
            "thread": "pages/process.js:1",
            "process": "pages/process.js:1",
            "transport": "pages/network.js:169",
            "tracing": "components/correlation.js:199",
            "actuation": "pages/robot.js:518",
        }.get(flow, "pages/latency.js:468")
        field = fields.get(key, key)
        if short.endswith("_psi"):
            field = "system.pressure." + short[:-4] + ".some_avg10_pct"
        if flow in ("thread", "process") and key not in fields:
            field = (
                "processes[]."
                + ("tasks[]." if flow == "thread" else "")
                + {
                    "runtime_ms": "scheduler.runtime_ns",
                    "runqueue_ms": "scheduler.wait_ns",
                    "context_switches": "context.voluntary_ctxt_switches、nonvoluntary_ctxt_switches",
                    "faults": "minor_faults、major_faults",
                }.get(short, short)
            )
        v = vals[key] if type(vals.get(key)) in [float, int] else get(record, field)
        args = dict(
            field=field,
            unit=unit,
            formula=desc,
            limits=bound(key, unit),
            proof="registry.tsv、drivers.tsv",
        )
        if v is not None and type(v) in (float, int):
            args.update(
                db=v,
                api=v,
                proof="http.json、archive.tsv",
                status=L,
                stage="公开样本 10 的存储与接口，采集未独立证明",
            )
        if key in names:
            c = card[names[key]]
            args.update(
                ui=c[3],
                ref=c[2],
                stage="公开 10 条字段到卡片，物理真值另列",
                proof="cards.tsv、http.json、neighbors.tsv",
                status=P,
            )
            if key == "system.mem_pct":
                args.update(
                    raw_value="MemAvailable="
                    + str(record["system"]["mem_available"])
                    + " B"
                )
            if key == "hardware.temperature":
                args.update(
                    status=C,
                    issue="A07",
                    proof="cards.tsv、board-ui.tsv",
                    original="m°C",
                    stage="采样换算相符，实时过期未清",
                )
        if key == "hardware.npu_pct":
            args.update(
                raw_value="100@950000000Hz",
                ref="空闲 0/0，连续推理逐核峰值 39/0%",
                status=C,
                issue="A01",
                stage="当前驱动不代表利用率",
                proof="driver.json、board-chain.tsv、continuous.tsv",
            )
        if key == "hardware.gpu_pct":
            args.update(
                raw_value="0@300000000Hz",
                ui="0",
                ref="空闲相符，未压测",
                status=S,
                issue="A17",
                proof="driver.json、board-raw.tsv",
            )
        if key.startswith(("transport.rx", "transport.tx")):
            args.update(
                ui=load("browser-public.json")["network_cards"][
                    0 if "rx" in key else 1
                ],
                ref="非回环求和见 cross.json",
                status=P,
                stage="仅默认非回环数据列，切换帮助见 A08",
                proof="cross.json、integrity.json、browser-public.json",
                unit="KiB/s",
                original="B/s",
                formula=desc + "，显示除 1024",
            )
        if flow in ("ros", "vision", "planning", "control"):
            rows1 = sorted(
                [x for x in stats if x[1] == key and "#" in x[0] and int(x[3])],
                key=lambda x: (not x[0].startswith("vision#"), -int(x[3])),
            )
            objs = {r[1] for r in rows("batch")}
            sl = key.removesuffix("_ms")
            timing = sl in objs and key.endswith("_ms")
            args.update(
                field=(sl + " 的 end_ns − start_ns")
                if timing
                else "attributes." + short,
                original="ns" if timing else unit,
                proof="statistics.tsv、timing.json、batch.tsv",
            )
            if rows1:
                r = rows1[0]
                args.update(
                    db=r[0] + " n=" + r[3],
                    api="P95 " + r[13],
                    ref="P95 " + r[8],
                    stage="首个有值组，SQL→统计 API，无原始传感器真值",
                    status=L,
                )
                if timing:
                    args.update(
                        status=P,
                        raw_value="单调起止 ns 见 "
                        + (
                            "frames.tsv"
                            if flow in ["vision", "ros"]
                            else "spans.payload"
                        ),
                        stage="该组起止差及聚合，时间轴见 A04",
                    )
                if short in [
                    "period_ms",
                    "jitter_ms",
                    "period_overrun",
                    "execution_overrun",
                    "max_observed_ms",
                    "latest_age_ms",
                    "inference_share",
                    "preprocess_share",
                    "postprocess_share",
                    "frame_drop_rate",
                    "publish_to_receive_ms",
                ]:
                    if flow != "ros" or short == "publish_to_receive_ms":
                        args.update(
                            status=P,
                            stage="以存档起止、周期目标或覆盖数重算，限对应已记录组",
                            proof="statistics.tsv、timing.json、derived.tsv、receipt.tsv",
                        )
                if short == "max_observed_ms":
                    args["formula"] = (
                        "同进程自启动以来各回调执行时长的运行最大值，非所选窗极值"
                    )
                if short == "publish_to_receive_ms":
                    args["field"] = "同父 publish 与 callback 起点差，重建附加值"
                if key == "vision.local_e2e_ms":
                    args.update(
                        ui="P95 " + load("browser-public.json")["scores"][3],
                        raw_value="帧 30 为 231000104 ns",
                        proof="frames.tsv、statistics.tsv、browser-public.json",
                    )
                if key == "vision.inference_ms":
                    args.update(
                        ui="帧 30 为 "
                        + str(
                            round(
                                next(
                                    float(x[6])
                                    for x in rows("frames")
                                    if x[0:2] == ["vision", "30"]
                                    and x[3] == "inference"
                                ),
                                4,
                            )
                        )
                        + " ms",
                        proof="frames.tsv、statistics.tsv、render.tsv",
                    )
                if key == "vision.queue_length":
                    args.update(
                        ui="0",
                        ref="取帧后槽位，不能重建等待期间深度",
                        issue="A20",
                        proof="frames.tsv、browser-public.json、anomaly.tsv",
                    )
            if key in [
                "control.deadline_miss",
                "control.deadline_miss_count",
                "control.deadline_miss_rate",
                "control.consecutive_misses",
                "control.scheduling_delay_ms",
                "control.response_ms",
                "vision.deadline_miss_rate",
            ]:
                args.update(
                    issue="A19",
                    ref="无绝对截止期、释放点或视觉预算",
                    ui="不可测或未配置",
                    proof="browser-motion.json、timing.json",
                )
            if key == "ros.hz":
                v1 = rows("ros")[-1]
                args.update(
                    flow_override="observer",
                    field="ros.rates[topic].hz",
                    formula="最近最多 32 次连续到达 (n−1)/跨度秒",
                    db=v1[4],
                    api=v1[4],
                    ref=v1[5],
                    proof="ros.tsv",
                    status=P,
                    stage="观察器到达率与回调起点近似对照，非发布率",
                )
        if flow == "actuation":
            args.update(issue="A19", ui="物理停车反馈未接入", proof="odom.json")
        # The stored system sampler can be audited independently from live hardware.
        verified = {
            "process.threads": ("process", "线程总数", "所有已匹配进程加总"),
            "process.fd": ("process", "FD 总数", "所有已匹配进程加总"),
            "process.rss": ("process", "RSS MiB", "进程表 RSS 列"),
            "process.cpu_pct": ("process", "CPU %", "进程表 CPU 列"),
            "process.processes": ("process", "监控进程", "匹配进程个数"),
            "process.faults": ("process", "小 / 大缺页", "小缺页与大缺页分列"),
            "thread.context_switches": (
                "process",
                "主动 / 被动切换",
                "分列显示，非两项求和",
            ),
            "agent.cpu_pct": ("latency", "CPU 使用率", "采集自进程"),
            "agent.rss": ("latency", "常驻内存", "采集自进程"),
        }
        if key in verified:
            location, caption, note = verified[key]
            _, _, v, calc, ui, passed = next(
                x for x in rows("display") if x[:2] == [location, caption]
            )
            assert passed == "True"
            args.update(
                status=P,
                db=v,
                api=v,
                ui=ui,
                ref=calc,
                proof="display.tsv、http.json、archive.tsv",
                stage="公开末样本至显示，仅核传递与单位。" + note,
            )
            if key == "process.rss":
                args.update(unit="MiB", original="B", formula="rss 字节除 2^20")
            if key in ("process.faults", "thread.context_switches"):
                args["formula"] = note
        flow = args.pop("flow_override", flow)
        add(key, flow, name, flow, "dashboard/" + code, **args)
        bylabel[name].append(key)


pages = dict(
    zip(
        "overview hardware process network robot latency exploration map plans vision patrol experiments training performance history collection reports incidents events settings".split(),
        "运行总览 系统资源 进程与线程 网络通信 ROS2与机器人 全链路时延 探索 地图 规划 视觉与感知 巡检 实验对比 训练 性能基准 历史 采集 报告 故障 事件 设置".split(),
    )
)
pf = dict(
    zip(
        pages,
        "system system process transport observer latency mission mission mission mission patrol lab training performance history collection reports incident event settings".split(),
    )
)
files = dict(
    zip(
        pages,
        "overview overview process network robot latency missions missions missions missions experiments experiments experiments experiments history collection experiments incidents events workbench".split(),
    )
)


def pagefile(tab):
    return "dashboard/" + ("" if tab == "collection" else "pages/") + files[tab] + ".js"


def forfile(f):
    return {
        "network": "transport",
        "overview": "system",
        "ui": "shared",
        "business": "observer",
        "robot": "observer",
        "missions": "mission",
        "spatial": "mission",
        "waterfall": "latency",
        "correlation": "latency",
        "profileCharts": "latency",
        "charts": "shared",
        "experiments": "lab",
        "events": "event",
        "incidents": "incident",
        "distribution": "history",
        "timeline": "history",
        "replay": "history",
        "workbench": "settings",
        "metrics": "system",
        "evidence": "incident",
    }.get(Path(f).stem, pf.get(Path(f).stem, "shared"))


def flowof(tab, n, p):
    f = pf[tab]
    if tab in ("overview", "hardware", "robot", "network"):
        for pat, r in [
            ("温度|温区|GPU|NPU|节流|冷却|驱动", "hardware"),
            ("磁盘|块设备|累计读|累计写", "disk"),
            ("进程|RSS|单核|线程", "process"),
            ("接口|吞吐|RX|TX|IP |网卡|协议|链路|RTT|心跳", "transport"),
            ("耗时 / 采样|遥测|采样|积压|发送错误|重连|Agent", "agent"),
            (
                "结果|控制|任务|探索|视觉|感知|IMU|相机|激光|里程计|推理|ROS|当前位置|运动",
                "observer",
            ),
        ]:
            if re.search(pat, n):
                return r
    if tab == "experiments" and re.search(
        "场景|参数|配准|匹配|可观测|实走|覆盖|停车|地图|节点|限速|拒绝|误差|障碍|规划轮数",
        n + p,
    ):
        return "algorithm"
    if tab == "process" and re.search("线程名|TID|调度|切换", n):
        return "thread"
    if tab == "vision" and n in ["当前视觉输出", "同源阶段耗时变化", "推理队列"]:
        return "observer"
    return f


conditions = {}


def condition(page, fields, flow):
    for name, source in fields.items():
        conditions[page, name] = (flow, source)


condition(
    "robot",
    {
        "线速度": "values./odom.linear",
        "角速度": "values./odom.angular",
        "位置 x / y": "values./odom.x,y",
        "本帧检测数量": "vision[topic].detection_count",
        "输入 · FPS": "vision[topic].input_fps",
        "输出 · FPS": "vision[topic].detection_fps",
        "上一输出序号": "vision[topic].previous_output_sequence",
        "预览编码耗时": "vision[topic].previous_preview_encode_ms",
        "发布耗时": "vision[topic].previous_result_publish_ms",
        "待处理帧 / 本地丢弃": "vision[topic].queue_length、local_dropped",
        "接收 Hz": "rates[topic].hz",
        "最近间隔 ms": "rates[topic].interval_ms",
        "距接收 s": "rates[topic].age_s",
        "接收端单调时间 ms": "rates[topic].last_rx_mono_ms",
        "DDS 丢失": "rates[topic].dds_reported_lost",
        "父帧": "values./tf[].parent",
        "子帧": "values./tf[].child",
        "关节": "values./joint_states.names",
        "位置": "values./joint_states.position",
        "速度": "values./joint_states.velocity",
        "规划尝试 / 成功": "values./exploration/status",
        "当前 / 前一状态": "values./exploration/status",
        "任务状态原因": "values./exploration/status.reason",
        "本帧 · ms": "vision[topic].inference_ms",
        "P50 · ms": "vision[topic].inference_p50_ms",
        "P95 · ms": "vision[topic].inference_p95_ms",
        "P99 · ms": "vision[topic].inference_p99_ms",
        "观察器业务告警配置": "rules",
    },
    "observer",
)
condition(
    "process",
    {
        "FD": "fd.count",
        "小 / 大缺页": "minor_faults,major_faults",
        "主动 / 被动切换": "context.*ctxt_switches",
        "进程": "name",
        "CPU %": "cpu_pct",
        "采样数": "lifecycles.items[].samples",
        "峰值 CPU": "lifecycles.peak_cpu",
        "RSS MiB": "rss",
        "VmSize MiB": "vsize",
        "读取 / 写入 MiB": "io.read_bytes,write_bytes",
        "PID / PPID": "pid,ppid",
        "线程": "threads",
        "启动标识": "start_ticks",
        "线程名": "tasks.name",
        "TID": "tasks.tid",
        "调度策略 / 优先级": "tasks.policy,priority,rt_priority",
    },
    "process",
)
condition(
    "network",
    {
        "接口 RX": "interfaces[].rx_Bps",
        "接口 TX": "interfaces[].tx_Bps",
        "累计 RX / TX MiB": "interfaces[].rx_bytes,tx_bytes",
        "RX / TX 错误": "interfaces[].rx_errors,tx_errors",
        "RX / TX 丢弃": "interfaces[].rx_drops,tx_drops",
        "收 / 发包": "interfaces[].rx_packets,tx_packets",
        "链路": "interfaces[].state",
        "IP 地址": "interfaces[].ips",
        "RX 速率": "interfaces[].rx_Bps",
        "TX 速率": "interfaces[].tx_Bps",
        "扫描状态": "sockets",
        "遥测负载接收率": "payload_Bps",
    },
    "transport",
)
condition(
    "network",
    {
        "观察接收 Hz": "rates[topic].hz",
        "源戳节奏 Hz": "rates[topic].header_hz",
        "距接收 s": "rates[topic].age_s",
        "业务端埋点 Hz": "vision[topic].detection_fps",
        "发布 / 订阅端点": "graph",
        "时钟质量": "clock_quality",
        "队列等待 / 模型推理": "vision[topic].queue_wait_ms,inference_ms",
        "输入至结果就绪": "vision[topic].local_arrival_to_result_ms",
    },
    "observer",
)
condition(
    "hardware",
    {
        "核心": "cores[].name",
        "负载 %": "cores[].pct",
        "频率 MHz": "cores[].khz",
        "在线观测": "cores[].online",
        "调频策略": "cores[].governor",
        "系统内存可用 / 总量": "mem_available,mem_total",
        "缓存 / 缓冲": "cached,buffers",
        "热节流计数": "cores[].throttle_count",
        "CPU / 内存 / I/O 压力（10 秒）": "pressure.*.some_avg10_pct",
    },
    "system",
)
condition(
    "overview",
    {
        "累计读取 MiB": "disks[].read_bytes",
        "累计写入 MiB": "disks[].write_bytes",
        "磁盘可用 / 总量": "filesystem.available,total",
    },
    "disk",
)
condition(
    "overview",
    {
        "Swap 可用 / 总量": "swap_free,swap_total",
        "系统 CPU": "cpu_pct",
        "内存使用": "mem_pct",
        "内存使用率 · %": "mem_pct",
    },
    "system",
)
condition(
    "overview",
    {
        "NPU 负载": "npu.load_pct",
        "NPU 驱动 · %": "npu.load_pct",
        "温度 °C": "temperatures[].celsius",
        "最高温度": "max(temperatures[].celsius)",
        "GPU 驱动 · %": "gpu.load_pct",
        "GPU 驱动负载 / 频率": "gpu.load_pct,hz",
    },
    "hardware",
)
condition(
    "overview",
    {
        "采集耗时 / 采样周期": "collect_ms,interval_ms",
        "队列积压 / 累计丢弃": "queue_depth,queue_dropped",
        "心跳 RTT": "rtt_ms",
    },
    "agent",
)
condition(
    "events",
    {
        "接收时间": "at_ms",
        "等级": "level",
        "设备 / 实例": "device,instance",
        "原始事件类型": "type",
        "PID": "pid",
        "次数": "按筛选分组计数",
        "观测详情": "detail",
    },
    "event",
)
mission = {
    "探索距离 / 仿真耗时": "summary.distance_m,elapsed_sim_s",
    "返航误差": "summary.home_error_m",
    "可达自由覆盖率": "summary.reachable_free_coverage",
    "DFS 节点 / 路径": "summary.nodes,paths",
    "相机处理帧 / 推理 P95": "semantic.frames,performance.inference_ms.p95",
    "规划次数 / 失败": "summary.plans,planning_failures",
    "定位实例 / 类别": "semantic.confirmed_total,confirmed_classes",
    "二维框 / 待定位轨迹": "semantic.per_class.*.detections_2d,pending",
    "状态 / 阶段": "summary.state,current_motion",
    "结束原因": "summary.reason",
    "二维检测框": "semantic.per_class.*.detections_2d",
    "定位实例": "semantic.per_class.*.confirmed",
    "置信度": "objects[].confidence",
    "曝光时间 ns": "frames[].stamp_ns",
    "图像像素": "frames[].width,height",
    "二维框数": "frames[].box_count",
    "位置 m": "objects[].position",
    "距离 m": "summary.*_distance_m",
    "实际长度 m": "topology.edges[]",
    "尝试 / 遍历": "topology.edges[]",
    "目标 x / y": "plans[]",
    "光学坐标系": "frames[].optical_frame",
}
for key in ["vision", "exploration", "map", "plans"]:
    condition(key, mission, "mission")


def explore():
    # Additional numerical paths, including hidden raw-detail fields, scoped to the last archived sample.
    items = defaultdict(list)

    def walk(o, field):
        if isinstance(o, list):
            for x in o:
                walk(x, field + "[]")
        elif isinstance(o, dict):
            for k, v in o.items():
                walk(v, (field + "." if field else "") + k)
        elif type(o) in (int, float, bool) or o is None:
            items[field].append(o)

    walk(public["samples"][-1]["data"], "")
    for name, a in sorted(items.items()):
        flow = {
            "network": "transport",
            "processes": "process",
            "metadata": "settings",
            "ros": "observer",
            "events": "event",
        }.get(name.split(".")[0], name.split(".")[0])
        if ".tasks[]" in name:
            flow = "thread"
        if ".disks" in name or ".filesystem" in name:
            flow = "disk"
        if flow not in flows:
            flow = "agent"
        vals = [x for x in a if x is not None]
        status = L if vals else B
        units = "字段维度未证实"
        original = None
        for pat, unit in [
            (r"_ms$", "ms"),
            (r"_ns$", "ns"),
            (r"_s$", "s"),
            (r"_pct$|percent$", "%"),
            (r"\\.hz$|_hz$", "Hz"),
            (r"_fps$", "FPS"),
            (
                r"_bytes$|\\.(mem_total|mem_available|buffers|cached|swap_free|swap_total|rss|vsize|available|total)$",
                "B",
            ),
            (r"_Bps$", "B/s"),
            (r"khz$", "kHz"),
            ("celsius$", "°C"),
            ("mib$", "MiB"),
            (
                "dropped|count|drops|errors|packets|heartbeats|faults|queue_length|reconnects|received|threads|switches",
                "计数",
            ),
        ]:
            if re.search(pat.replace("\\\\", "\\"), name, re.I):
                units = unit
                break
        issue = ""
        val = vals[0] if vals else "null"
        ref = "公开叶值逐项对库，不推断物理含义"
        raw_value = "未保留采集前读数"
        proof = "archive.tsv、http.json"
        if name in ("hardware.npu.load_pct", "hardware.gpu.load_pct"):
            issue = "A01" if ".npu." in name else "A17"
            status = C if issue == "A01" else S
            raw_value = "100@950000000Hz" if issue == "A01" else "0@300000000Hz"
            ref = "参见分阶段驱动对照"
            proof = "board-chain.tsv"
        if name in ["hardware.npu.hz", "hardware.gpu.hz"]:
            status = P
            ref = "本机 cur_freq 同值，非忙碌率"
            proof = "driver.json、board-raw.tsv"
            raw_value = "950000000" if ".npu." in name else "300000000"
            units = "Hz"
        if name in ["system.mem_total", "system.filesystem.total", "system.swap_total"]:
            field = {
                "system.mem_total": "mem_total",
                "system.filesystem.total": "fs.total",
                "system.swap_total": "swap_total",
            }[name]
            row = next(x for x in rows("neighbors") if x[0] == field)
            ref = row[4]
            proof = "neighbors.tsv"
            raw_value = ref
            if float(ref) == float(val) and row[1] == row[5]:
                status = P
        if name.endswith(".celsius"):
            original = "m°C"
        add(
            "raw." + name,
            "原始详情",
            name,
            flow,
            "dashboard/components/ui.js:1",
            name,
            units,
            "保留原始 JSON 值，数组取首个非空，归档末样本",
            raw_value,
            val,
            val,
            "公开数据包 " + str(val),
            ref,
            status,
            issue,
            proof,
            "只核公开包与数据链，原始详情并非每字段都有独立卡片",
            original,
            bound(name, units),
        )


def direct_checks():
    r = record
    s = r["system"]
    a = r["agent"]
    hw = r["hardware"]
    procs = r["processes"]
    v = r["ros"]["vision"]["/robot_vision/results"]
    checks = {}

    def mark(
        tab,
        name,
        value,
        field,
        unit="",
        formula="原值格式化",
        proof="http.json、archive.tsv、render.tsv",
        div=1,
        original=None,
    ):
        value = value if isinstance(value, list) else [value]
        checks[tab, name] = (value, field, unit, formula, proof, div, original)

    for n, q, k, u in [
        ("系统 CPU", s["cpu_pct"], "system.cpu_pct", "%"),
        (
            "内存使用",
            100 * (1 - s["mem_available"] / s["mem_total"]),
            "system.mem_pct",
            "%",
        ),
        ("心跳 RTT", a["rtt_ms"], "agent.rtt_ms", "ms"),
    ]:
        mark("overview", n, q, k, u, proof="cards.tsv、http.json")
    for n, x, k, u in [
        ("监控进程", len(procs), "匹配进程个数", "个"),
        ("线程总数", sum(z["threads"] for z in procs), "Σthreads", "个"),
        ("CPU 最高", max(z["cpu_pct"] for z in procs), "max(cpu_pct)", "% 单核"),
        ("RSS 最大", max(z["rss"] for z in procs) / 2**20, "max(rss)/2^20", "MiB"),
        ("FD 总数", sum(z["fd"]["count"] for z in procs), "Σfd.count", "个"),
    ]:
        mark("process", n, x, "data.processes[]", u, k)
    for n, field in [
        ("遥测 RTT", "rtt_ms"),
        ("采样抖动", "jitter_ms"),
        ("超大样本丢弃", "oversize_dropped"),
    ]:
        mark(
            "network",
            n,
            a[field],
            "agent." + field,
            "ms" if field.endswith("ms") else "个",
        )
    mark(
        "network",
        "重连 / 发送错误",
        [a["reconnects"], a["send_errors"]],
        "agent.reconnects,send_errors",
        "次",
    )
    mark(
        "network",
        "队列 / 丢弃",
        [a["queue_depth"], a["queue_dropped"]],
        "agent.queue_depth,queue_dropped",
        "条",
    )
    mark(
        "network",
        "采样间隔 / 抖动",
        [a["interval_ms"], a["jitter_ms"]],
        "agent.interval_ms,jitter_ms",
        "ms",
    )
    mark(
        "network",
        "输入至结果就绪",
        v["local_arrival_to_result_ms"],
        "vision.local_arrival_to_result_ms",
        "ms",
    )
    mark(
        "network",
        "队列等待 / 模型推理",
        [v["queue_wait_ms"], v["inference_ms"]],
        "vision.queue_wait_ms,inference_ms",
        "ms",
    )
    for n, field in [
        ("本帧检测数量", "detection_count"),
        ("上一输出序号", "previous_output_sequence"),
        ("发布耗时", "previous_result_publish_ms"),
    ]:
        mark(
            "robot",
            n,
            v[field],
            "vision." + field,
            "ms" if field.endswith("ms") else "个或序号",
        )
    mark(
        "robot",
        "待处理帧 / 本地丢弃",
        [v["queue_length"], v["local_dropped"]],
        "vision.queue_length,local_dropped",
        "帧",
    )
    mark(
        "robot",
        "滚动分位数观测数",
        [v["inference_samples"], 120],
        "vision.inference_samples,deque.maxlen",
        "个",
    )
    mark("hardware", "采样开销", a["collect_ms"], "agent.collect_ms", "ms")
    mark(
        "hardware",
        "缓存 / 缓冲",
        [s["cached"], s["buffers"]],
        "system.cached,buffers",
        "MiB",
        "字节除 2^20",
        div=2**20,
        original="B",
    )
    mark(
        "hardware",
        "系统内存可用 / 总量",
        [s["mem_available"], s["mem_total"]],
        "system.mem_available,mem_total",
        "GiB",
        "字节除 2^30",
        div=2**30,
        original="B",
    )
    for name, source, keys in [
        ("磁盘可用 / 总量", s["filesystem"], ["available", "total"]),
        ("Swap 可用 / 总量", s, ["swap_free", "swap_total"]),
    ]:
        mark(
            "overview",
            name,
            [source[k] for k in keys],
            ",".join(keys),
            "GiB",
            "字节除 2^30",
            div=2**30,
            original="B",
        )
    for c in s["cores"]:
        mark(
            "overview",
            c["name"] + " 使用率与频率",
            [c["pct"], c["khz"]],
            "system.cores[].pct,system.cores[].khz",
            "% / MHz",
            "同一核心的使用率按百分数显示，频率 kHz 除 1000",
            div=[1, 1000],
            original="% / kHz",
        )
    summary = public["mission"]["summary"]
    e = load("archive.json")["mission"]
    m = e["motion"]
    for name, ref, unit, formula in [
        ("返航误差", m[-1], "m", "hypot(x−x0,y−y0)"),
        (
            "探索距离 / 仿真耗时",
            [m[2], e["time_sim_s"]],
            "m / s",
            "Σ相邻位姿欧氏距离，耗时仅核归档",
        ),
        ("DFS 节点 / 路径", e["topology"], "个", "节点及边数组长度"),
        (
            "定位实例 / 类别",
            [sum(e["objects"].values()), len(e["objects"])],
            "个",
            "objects 按 class 分组",
        ),
        (
            "相机处理帧 / 推理 P95",
            [
                e["frames"],
                float(
                    next(
                        x[4]
                        for x in rows("semantic")
                        if x[:2] == ["inference_ms", "p95"]
                    )
                ),
            ],
            "帧 / ms",
            "检测日志行数，线性插值分位",
        ),
        (
            "规划次数 / 失败",
            [summary["plans"], summary["planning_failures"]],
            "次",
            "任务摘要计数，未证明到达",
        ),
        (
            "二维框 / 待定位轨迹",
            [e["total_boxes"], public["mission"]["pending"]],
            "个",
            "逐帧框数求和及待定数组长度",
        ),
    ]:
        for t in ("vision", "plans", "exploration", "map"):
            mark(
                t,
                name,
                ref,
                mission[name],
                unit,
                formula,
                "archive.json、semantic.tsv、missions.tsv、render.tsv",
            )
    mark("settings", "采样周期", a["interval_ms"], "agent.interval_ms", "ms")
    main = procs[0]
    cpu = s["cores"][0]
    task = main["tasks"][0]
    net = r["network"]["interfaces"][0]
    hist = public["sessions"][0]
    for title, fields, unit in [
        ("PID / PPID", "pid ppid", "标识"),
        ("CPU %", "cpu_pct", "%"),
        ("线程", "threads", "个"),
        ("小 / 大缺页", "minor_faults major_faults", "次"),
        ("PID", "pid", "标识"),
    ]:
        mark(
            "process",
            title,
            [main[q] for q in fields.split()],
            "processes[0]." + fields,
            unit,
        )
    for n, field in [("RSS MiB", "rss"), ("VmSize MiB", "vsize")]:
        mark(
            "process",
            n,
            main[field],
            field,
            "MiB",
            "字节除 2^20",
            div=2**20,
            original="B",
        )
    mark("process", "FD", main["fd"]["count"], "fd.count", "个")
    mark("process", "TID", task["tid"], "tasks[].tid", "标识")
    mark(
        "process",
        "调度策略 / 优先级",
        [task["policy"], task["priority"]],
        "tasks[].policy,priority",
        "序号",
    )
    mark(
        "process",
        "主动 / 被动切换",
        [task["context"][k + "_ctxt_switches"] for k in ["voluntary", "nonvoluntary"]],
        "tasks[].context",
        "次",
    )
    mark("hardware", "CPU 单核 %", main["cpu_pct"], "processes[].cpu_pct", "%")
    mark(
        "hardware",
        "RSS MiB",
        main["rss"],
        "processes[].rss",
        "MiB",
        "字节除 2^20",
        div=2**20,
        original="B",
    )
    mark("hardware", "线程", main["threads"], "processes[].threads", "个")
    mark(
        "hardware", "启动标识", main["start_ticks"], "processes[].start_ticks", "ticks"
    )
    mark("hardware", "负载 %", cpu["pct"], "cores[0].pct", "%")
    mark(
        "hardware",
        "频率 MHz",
        cpu["khz"],
        "cores[0].khz",
        "MHz",
        "kHz 除 1000",
        div=1000,
        original="kHz",
    )
    mark(
        "overview",
        "视觉输入 / 输出",
        [v["input_fps"], v["detection_fps"]],
        "ros.vision[topic].input_fps,detection_fps",
        "FPS",
    )
    mark(
        "overview",
        "推理 / 本地输入至结果",
        [v["inference_ms"], v["local_arrival_to_result_ms"]],
        "ros.vision[topic].inference_ms,local_arrival_to_result_ms",
        "ms",
    )
    mark(
        "overview",
        "监控进程 / 已知故障窗口",
        [len(procs), hist["incidents"]],
        "processes,session.incidents",
        "个",
    )
    mark(
        "overview",
        "采集耗时 / 采样周期",
        [a["collect_ms"], a["interval_ms"]],
        "agent.collect_ms,interval_ms",
        "ms",
    )
    mark(
        "overview",
        "队列积压 / 累计丢弃",
        [a["queue_depth"], a["queue_dropped"]],
        "agent.queue_depth,queue_dropped",
        "条",
    )
    for side, n in [("read", "累计读取 MiB"), ("write", "累计写入 MiB")]:
        mark(
            "overview",
            n,
            s["disks"][0][side + "_bytes"],
            "disks[0]." + side + "_bytes",
            "MiB",
            "字节除 2^20",
            div=2**20,
            original="B",
        )
    mark(
        "overview",
        "温度 °C",
        hw["temperatures"][0]["celsius"],
        "temperatures[0].celsius",
        "°C",
    )
    for n, field in [
        ("累计 RX / TX MiB", "bytes"),
        ("收 / 发包", "packets"),
        ("RX / TX 错误", "errors"),
        ("RX / TX 丢弃", "drops"),
    ]:
        mark(
            "network",
            n,
            [net[f + "_" + field] for f in ("rx", "tx")],
            "interfaces[lo].rx/tx_" + field,
            "MiB" if field == "bytes" else "次",
            "字节除 2^20" if field == "bytes" else "直接计数",
            div=2**20 if field == "bytes" else 1,
        )
    for f in ["rx", "tx"]:
        mark(
            "network",
            f.upper() + " 速率",
            net[f + "_Bps"],
            "interfaces[lo]." + f + "_Bps",
            "KiB/s",
            "B/s 除 1024",
            div=1024,
            original="B/s",
        )
    mark(
        "network",
        "数量",
        r["network"]["sockets"]["tcp"]["states_hex"]["01"],
        "sockets.tcp.states_hex.01",
        "个",
    )
    rx = r["ros"]["rates"]["/robot_vision/results"]
    for n, k, u in [
        ("接收 Hz", "hz", "Hz"),
        ("最近间隔 ms", "interval_ms", "ms"),
        ("距接收 s", "age_s", "s"),
        ("接收端单调时间 ms", "last_rx_mono_ms", "ms"),
        ("DDS 丢失", "dds_reported_lost", "条"),
    ]:
        mark("robot", n, rx[k], "ros.rates[/robot_vision/results]." + k, u)
    mark(
        "robot",
        "当前 MHz",
        hw["npu"]["hz"],
        "hardware.npu.hz",
        "MHz",
        "Hz 除 10^6",
        div=10**6,
        original="Hz",
    )
    mark("settings", "显式 PID", r["metadata"]["pids"], "metadata.pids", "标识")
    mark(
        "settings",
        "遥测协议版本",
        r["metadata"]["wire_version"],
        "metadata.wire_version",
        "版本",
    )
    proof = "archive.tsv、render.tsv、ranges.tsv"
    mark(
        "history",
        "时长",
        (hist["ended_ms"] - hist["started_ms"]) / 1000,
        "sessions",
        "秒",
        "结束减开始",
        proof,
    )
    mark(
        "history", "设备数", len(public["devices"]), "devices", "个", "唯一设备", proof
    )
    mark(
        "history", "样本数", len(public["samples"]), "records", "条", "仅 sample", proof
    )
    dist = public["ranges"]["2-11"]["distributions"]["cpu"]
    for lab, ks in [
        ("有效 / 缺失", "n missing"),
        ("最小 / 最大", "min max"),
        ("样本均值", "mean"),
        ("时间加权均值", "time_mean"),
        ("标准差", "stddev"),
    ]:
        mark(
            "history",
            lab,
            [dist[t] for t in ks.split()],
            "distribution.cpu." + ks,
            "个" if lab == "有效 / 缺失" else "%",
            "公开全窗，对照独立分桶、同实例连续区间权重",
            proof,
        )
    mark(
        "history",
        "P50 / P95 / P99",
        [dist["percentiles"][x] for x in ["50", "95", "99"]],
        "distribution.cpu.percentiles",
        "%",
        "最近秩",
        proof,
    )
    for n, t in [
        ("CPU 使用率", procs[1]["cpu_pct"]),
        ("常驻内存", procs[1]["rss"]),
        ("采集耗时", a["collect_ms"]),
        ("遥测心跳往返时间", a["rtt_ms"]),
    ]:
        mark(
            "latency",
            n,
            t,
            "monitor." + n,
            "B" if n == "常驻内存" else "%" if n == "CPU 使用率" else "ms",
        )
    frame = {
        int(r[1]): float(r[6])
        for r in rows("frames")
        if r[0] == "vision" and r[3] == "local_e2e"
    }
    for n, val in [
        ("参考耗时", frame[13]),
        ("所选耗时", frame[30]),
        ("变化比例", (frame[30] / frame[13] - 1) * 100),
        ("有效样本", len(frame)),
    ]:
        mark(
            "latency",
            n,
            val,
            "vision.local_e2e_ms",
            "%" if n == "变化比例" else "帧" if n == "有效样本" else "ms",
            "已配对 30 和 13，差值除参考",
            "frames.tsv、browser-public.json",
        )
    ob = public["mission"]["objects"][0]
    edge = public["mission"]["topology"]["edges"][0]
    plan = public["mission"]["plans"][0]
    info = "archive.json、render.tsv、semantic.tsv"
    for tab in ["vision", "exploration", "map", "plans"]:
        mark(
            tab,
            "二维检测框",
            e["detections"]["table"],
            "semantic.per_class.table.detections_2d",
            "个",
            "逐帧按类计数",
            info,
        )
        mark(
            tab,
            "定位实例",
            e["objects"]["table"],
            "semantic.per_class.table.confirmed",
            "个",
            "融合实例按类计数",
            info,
        )
        mark(
            tab,
            "距离 m",
            summary["dfs_distance_m"],
            "summary.dfs_distance_m",
            "m",
            "核归档首行与分段",
            info,
        )
        if tab != "plans":
            for n, f, u in [
                ("位置 m", "map_xy_m", "m"),
                ("置信度", "confidence", "0–1"),
                ("观测数", "observations", "次"),
            ]:
                mark(
                    tab,
                    n,
                    ob[f],
                    "objects[0]." + f,
                    u,
                    "首个已确认对象，仅对照归档",
                    info,
                )
    for n, x, f, u in [
        ("源时间 s", plan["time"], "plans.time", "s"),
        ("目标 x / y", [plan["goal_x"], plan["goal_y"]], "plans.goal", "m"),
        ("路径编号", edge["id"], "edges.id", "编号"),
        ("起点 → 终点", [edge["from"], edge["to"]], "edges.from,to", "节点"),
        ("实际长度 m", edge["length"], "edges.length", "m"),
    ]:
        mark("plans", n, x, f, u, "归档首行，非底盘真值", info)
    f = public["frames"][0]
    mark(
        "vision",
        "曝光时间 ns",
        int(f["stamp_ns"]),
        "frames.stamp_ns",
        "ns",
        "字符串转整型核对",
        info,
    )
    mark(
        "vision",
        "图像像素",
        [f["width"], f["height"]],
        "frames.width,height",
        "像素",
        "首帧原始检测文件",
        info,
    )
    mark(
        "vision",
        "二维框数",
        len(f["detections"]),
        "frames.detections",
        "个",
        "首帧列表大小",
        info,
    )
    tt = public["tables"]["training/test_metrics.json"]
    for n, q in [
        ("mAP50", tt["map50"]),
        ("mAP50–95", tt["map50_95"]),
        ("精确率 Precision", tt["per_class"]["bottle"]["precision"]),
        ("召回率 Recall", tt["per_class"]["bottle"]["recall"]),
        ("AP50", tt["per_class"]["bottle"]["ap50"]),
    ]:
        mark(
            "training",
            n,
            q,
            "test_metrics.json",
            "0–1",
            "逐项比照来源，不外推准确率",
            "archive.tsv、render.tsv",
        )
    return checks


def nums(t):
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", t.replace(",", ""))]


def stem(tab, n):
    return "ui." + tab + "." + hashlib.sha256(n.encode()).hexdigest()[:9]


def uirows():
    checks = direct_checks()
    bindings = {(x[0], x[1]): x for x in rows("bindings")}
    assert len(bindings) == len(rows("bindings"))
    references = []
    group = defaultdict(list)
    for i, (t, kind, panel, n, v) in enumerate(render, 2):
        tab = t.split(".")[0]
        label = sig(n)
        if kind in ("panel", "help"):
            continue
        group[tab, label].append((i, t, kind, panel, n, v))
    cache = {}
    for f, l, c, k, n, e in src:
        if k not in ("table", "text", "cards", "tuple"):
            continue
        for x in (n, sig(n)):
            cache.setdefault(x, []).append((f, l, c, k, n, e))
    for (tab, label), instances in group.items():
        i, path, k, p, n, v = next((r for r in instances if r[5]), instances[0])
        if k == "state" and tab == "overview" and re.fullmatch(r"cpu\d+ [\d.]+ %", n):
            v = n.split(" ", 1)[1] + " / " + v
        picked[tab, label] = i
        key = stem(tab, label)
        lookup[tab, label] = key
        candidates = sorted(
            cache.get(label, []) or cache.get(p, []),
            key=lambda x: (x[0] != pagefile(tab), x[3] == "text"),
        )
        code, expr = (
            (candidates[0][0] + ":" + candidates[0][1], candidates[0][5])
            if candidates
            else (pagefile(tab) + ":1", "动态字段，未解析到单一表达式")
        )
        flow, field = conditions.get(
            (tab, label), (flowof(tab, label, p), p + " · " + label if p else label)
        )
        vals = dict(
            ui=v or "无首行或图形",
            field=field,
            formula=expr,
            proof="render.tsv#" + str(i),
            stage="已见控件，缺少同口径独立数值",
        )
        if (tab, label) in checks:
            values, field, unit, formula, proof, div, original = checks[tab, label]
            scales = div if isinstance(div, list) else [div] * len(values)
            ref = [q / d for q, d in zip(values, scales, strict=True)]
            seen = nums(v)
            decimals = [
                len(w.partition(".")[2])
                for w in re.findall(r"-?\d+(?:\.\d+)?", v.replace(",", ""))
            ]
            ok = len(ref) == len(seen) and all(
                abs(x - y) <= 0.5 * 10 ** (-max(1, d)) + 1e-8
                for x, y, d in zip(ref, seen, decimals)
            )
            fitted = " / ".join(str(round(q, 7)) for q in ref)
            source = " / ".join(str(q) for q in values)
            vals.update(
                unit=unit,
                field=field,
                original=original,
                formula=formula,
                proof=proof,
                raw_value="归档文件或记录字段",
                db="文件归档" if flow in ("mission", "training") else source,
                api=source,
                ref=fitted,
                status=P if ok else B,
                stage="公开末样本/归档首行显示与直接重算"
                if ok
                else "量纲或字段需人工复核",
            )
            references.append([tab, label, source, fitted, v, ok])
        if (
            tab == "latency"
            and k == "table"
            and label
            in ["P50", "P95", "P99", "最大观测值", "样本", "观测值 · ms", "序号"]
            or tab == "latency"
            and label == "均值"
        ):
            d = next(
                x for x in stats if x[0] == "vision#0" and x[1] == "vision.local_e2e_ms"
            )
            q = (
                30
                if label == "序号"
                else float(
                    d[
                        {
                            "均值": 5,
                            "P50": 6,
                            "P95": 8,
                            "P99": 9,
                            "最大观测值": 10,
                            "观测值 · ms": 10,
                            "样本": 3,
                        }[label]
                    ]
                )
            )
            if nums(v) and abs(nums(v)[0] - q) <= 0.000501:
                vals.update(
                    field="vision.local_e2e_ms",
                    unit="序号或个" if label in ["序号", "样本"] else "ms",
                    formula="帧内单调起止差，排序后取最近秩或直接聚合",
                    db="50 个根段",
                    api=v,
                    raw_value="frames.tsv",
                    ref=q,
                    status=P,
                    stage="仅时延总览视觉主指标",
                    proof="frames.tsv、statistics.tsv、browser-public.json",
                )
        if (
            tab in ("vision", "plans", "map", "exploration")
            and label == "可达自由覆盖率"
        ):
            vals.update(
                status=L,
                issue="A18",
                ref="任务无独立可达区域真值",
                api="null",
                proof="archive.json、render.tsv",
            )
        if tab == "training":
            vals.update(
                status=L,
                ref="报告字段已比对，缺少独立测试标注与预测重评",
                proof="archive.tsv、render.tsv",
            )
        if flow in ["lab", "algorithm", "performance", "patrol"] and v:
            vals.update(
                status=L,
                ref="仅核归档来源，未证明实验外推性或物理真值",
                proof="archive.tsv、statistics.tsv",
            )

        if (tab, label) in bindings:
            _, _, line, field, scope, source, formula, unit, ref, actual, ok = (
                bindings.pop((tab, label))
            )
            assert int(line) == i and actual == v and ok == "True" and ref == actual
            if field.startswith("metadata.") or tab == "settings":
                flow = "settings"
            elif field.startswith("hardware."):
                flow = "hardware"
            elif field.startswith("processes"):
                flow = "thread" if "tasks" in field else "process"
            elif field.startswith("system.disks"):
                flow = "disk"
            elif field.startswith("network."):
                flow = "transport"
            elif field.startswith("ros."):
                flow = "observer"
            elif field.startswith(("vision.", "spans.")):
                flow = "vision"
            mission = scope.startswith("独立任务")
            computed = (
                "除" in formula
                or "标准差" in formula
                or "中位数" in formula
                or label == "缺失"
            )
            vals.update(
                status=P,
                field=field,
                unit=unit,
                formula=formula,
                raw_value=scope,
                db="文件归档"
                if mission
                else ("原始各行见证据" if computed else source),
                api="派生字段，见证据" if computed else source,
                ref=ref,
                stage=scope + "，仅核该控件的字段选择和格式",
                proof="bindings.tsv、render.tsv#"
                + line
                + ("、archive.tsv" if mission else "、http.json"),
            )
        curves = [
            z for z in rows("plots") if z[0] == tab and label in (z[1], sig(z[2]))
        ]
        if curves and all(x[-1] == "True" for x in curves):
            count = sum(int(x[3]) for x in curves)
            err = max(float(x[5]) for x in curves)
            vals.update(
                unit=label.rsplit(" · ", 1)[-1],
                status=P,
                field="、".join(z[2] for z in curves),
                formula="接收时间横轴，按系列量纲映射到实际 SVG 坐标，跳过缺测",
                db="vision 库原始跨度或遥测序列",
                api="公开样本",
                ui=str(count) + " 个坐标点",
                ref=f"最大坐标误差 {err} px",
                proof="plots.tsv、archive.tsv、arrivals.tsv",
                stage="只核曲线几何，不背书源值语义",
            )
            if label == "GPU 驱动 · %":
                vals.update(status=S, issue="A17")
        if (
            label == "时延直方图及累积分布图"
            and tab == "latency"
            and len(rows("histogram")) == 16
            and all(x[-1] == "True" for x in rows("histogram"))
        ):
            vals.update(
                status=P,
                field="vision.local_e2e_ms",
                unit="ms、个、%",
                formula="16 桶计数，累计计数除以 50",
                db="50 个视觉根段",
                api="16 个桶",
                ui="16 桶及累计曲线",
                ref="合计 50，末点 100%",
                proof="histogram.tsv、frames.tsv",
                stage="公开全窗 SVG 与每桶悬浮文本",
            )

        def wrong(num, why, proof, status=C):
            vals.update(
                issue=num,
                status=status,
                ref=why,
                proof=proof,
                stage="问题复现或限制见 " + num,
            )

        if tab == "overview" and label == "GPU 驱动负载 / 频率":
            wrong(
                "A17", "空闲可对照，缺少受控 GPU 负载", "driver.json、board-raw.tsv", S
            )
        if label in (
            "NPU 负载",
            "NPU 驱动 · %",
            "NPU 负载 · %",
            "CPU、NPU 与时延关联 · %",
            "NPU 是否伴随推理变慢",
            "NPU / GPU",
            "NPU · %",
            "驱动负载 %",
        ) and tab in ["overview", "robot", "latency", "hardware"]:
            wrong("A01", "devfreq 不代表忙碌率", "board-chain.tsv、driver.json")
        if label == "最高温度":
            wrong("A07", "过期应清空", "board-ui.tsv")
        if label == "非回环吞吐":
            wrong(
                "A08",
                "卡片 RX+TX，火花图只含 RX，另见 A07",
                "cross.json、browser-public.json",
            )
        if label in ("接口 RX", "接口 TX"):
            wrong(
                "A08", "选中 lo 后仍说明非回环，数值本身单独核对", "browser-public.json"
            )
        if label in ("线速度", "角速度", "位置 x / y") and tab == "robot":
            wrong("A22", "话题超时 5 秒应失效", "odom.json")
        if label == "任务 / 录制根目录":
            wrong("A13", "路径未公开", "browser-public.json")
        if tab == "collection" and label == "环境 / 模式":
            wrong(
                "A23",
                "来自临时目录配置，非采集会话",
                "render.tsv、showcase/build.py:159",
                L,
            )
        if tab == "incidents" and label in ("窗口状态", "归档路径"):
            wrong("A16", "无公开故障证据", "browser-public.json", L)
        if tab == "latency" and label == "变化量":
            wrong("A10", "同名阶段诊断配对与表格不同", "duplicate.json")
        if tab == "latency" and label in ("超限率", "时延预算", "预算"):
            wrong("A19", "本次未配置视觉预算", "browser-public.json", L)
        if tab == "latency" and label == "接收时刻":
            wrong("A04", "接收时刻本身准确，不能替代业务时间", "batch.tsv", L)
        if tab == "robot" and label == "NPU 厂商逐核原始读数":
            wrong("A01", "仅字符串或无权读取", "driver.json、browser-public.json", L)
        if tab == "reports" and label == "下载":
            wrong(
                "A12",
                "任务文件链接生成失败，实验区另核",
                "archive.json、browser-public.json",
            )
        if tab == "history" and label == "指标":
            wrong("A09", "两个视觉计数显示 ms", "browser-vision.json")
        if tab == "history" and label == "均值":
            wrong("A15", "请求失败保留旧统计", "negative.json")
        add(key, pages[tab], label, flow, code, **vals)
        bylabel[label].append(key)
    assert not bindings
    table("display", "页面 指标 计算输入 独算 UI 一致", references)


def dedicated():
    # Separate the exceptional case from the normal, unbudgeted scope.
    for key, page, name, flow, site, current, source, expected, code, issue, proof in [
        (
            "board.same_kind",
            "设备采集",
            "同类节点选择",
            "hardware",
            "adapters/rk3576/hardware.cpp:57",
            "按顺序为 4 或 75",
            "夹具 75、4",
            "保留两节点或指明选择规则",
            C,
            "A02",
            "parser.txt",
        ),
        (
            "board.vendor_parse",
            "设备采集",
            "load 文本语法",
            "hardware",
            "adapters/rk3576/hardware.cpp:61",
            "1",
            "夹具 1: 93%",
            "没有驱动适配时应拒绝",
            S,
            "A03",
            "parser.txt",
        ),
        (
            "profile.clock",
            "全链路时延",
            "业务趋势与资源关联横轴",
            "latency",
            "server/profiler.py:130",
            "539 个时刻",
            "546 个控制周期",
            "保留 546 次起点，不得以接收间隔解释执行节奏",
            C,
            "A04",
            "batch.tsv",
        ),
        (
            "replay.jitter",
            "离线回放",
            "缩放后负抖动超限率",
            "control",
            "showcase/replay.js:118",
            "0%",
            "夹具 −9、1、2 ms，预算 5",
            "1/3",
            C,
            "A05",
            "fixture.json",
        ),
        (
            "replay.rate",
            "离线回放",
            "缩放后组违约率",
            "vision",
            "showcase/replay.js:166",
            "50%",
            "夹具窗口仅 1 ms，预算 5",
            "0%",
            C,
            "A06",
            "fixture.json",
        ),
        (
            "stale.net",
            "运行总览",
            "设备过期后的吞吐",
            "transport",
            "dashboard/pages/overview.js:296",
            "14 KiB/s",
            "age=5376.3 ms",
            "无当前值",
            C,
            "A07",
            "board-ui.tsv",
        ),
        (
            "summary.queue_length",
            "历史",
            "等待队列长度单位",
            "observer",
            "dashboard/pages/history.js:199",
            "0 ms",
            "五次为 0",
            "0 帧",
            C,
            "A09",
            "browser-public.json",
        ),
        (
            "summary.local_dropped",
            "历史",
            "累计丢弃单位",
            "observer",
            "dashboard/pages/history.js:199",
            "16.2 / 27 ms",
            "五次快照",
            "均值 16.2、最大 27 帧",
            C,
            "A09",
            "cross.json",
        ),
        (
            "waterfall.occurrence",
            "全链路时延",
            "多次取锁变化量",
            "control",
            "dashboard/components/waterfall.js:295",
            "+227 ns",
            "本次 443，参考 513 ns",
            "−70 ns",
            C,
            "A10",
            "duplicate.json",
        ),
        (
            "replay.identity",
            "离线回放",
            "不匹配范围的记录",
            "history",
            "showcase/replay.js:4",
            "10 样本、50 帧",
            "无匹配范围",
            "空或拒绝",
            C,
            "A11",
            "browser-public.json",
        ),
        (
            "replay.task",
            "视觉与感知",
            "跨任务同帧入口",
            "mission",
            "dashboard/pages/robot.js:372",
            "查看同帧图像与空间证据",
            "link 为空",
            "独立探索任务",
            C,
            "A14",
            "negative.json",
        ),
        (
            "history.incidents",
            "故障",
            "归档故障和产物可见性",
            "incident",
            "showcase/replay.js:310",
            "当前范围暂无记录",
            "仅导出 0 故障归档",
            "未收录和无故障不能等同",
            L,
            "A16",
            "browser-public.json",
        ),
        (
            "history.selection",
            "离线回放",
            "有效样本与尾部代表性",
            "history",
            "showcase/build.py:115",
            "10 个快照，50 帧",
            "8.318 秒快照跨度",
            "帧 P99 等于最大，仅本段",
            L,
            "A18",
            "archive.json",
        ),
        (
            "service.clock",
            "ROS2与机器人",
            "跨设备单向时延",
            "ros",
            "server/traces.py:137",
            "本机发布至回调",
            "43 对同机起点",
            "未测物理双端",
            B,
            "A21",
            "receipt.tsv",
        ),
        (
            "history.weight",
            "离线回放",
            "空窗口时间权重",
            "history",
            "showcase/replay.js:342",
            "缺 weight_ms",
            "样本数零",
            "本地响应权重 0，均值 null",
            C,
            "A24",
            "browser-public.json",
        ),
    ]:
        add(
            key,
            page,
            name,
            flow,
            site,
            field=name,
            ui=current,
            raw_value=source,
            ref=expected,
            status=code,
            issue=issue,
            proof=proof,
            stage="专项边界用例，见问题卡",
        )


def indicator_map():
    # Unexecuted captions remain candidates, not proven metrics. Never infer success from a name.
    extra = []
    cross = []
    ids = {}
    claims = defaultdict(list)
    for k, m in metrics.items():
        if k.startswith("ui."):
            claims[m["指标"]].append(k)
    reg_by_id = {x[0] for x in reg}
    for i, (f, l, c, t, n, expression) in enumerate(src, 2):
        mod = forfile(f)
        name = sig(n)
        candidates = claims.get(name, [])
        same = [key for key in candidates if pagefile(key.split(".")[1]) == f]
        target = ""
        if t in ["cards", "table", "text", "tuple"]:
            if len(same) == 1:
                target = same[0]
            elif len(candidates) == 1:
                target = candidates[0]
        if not target and n in reg_by_id:
            target = n
        if not target and t in ["cards", "table", "tuple"] and re.search("[一-龥]", n):
            if (f, name) not in ids:
                z = "candidate." + str(len(ids) + 1).zfill(3)
                ids[f, name] = z
                extra.append(
                    [
                        z,
                        f,
                        l,
                        t,
                        name,
                        mod,
                        expression,
                        B,
                        "未在该来源隔离验证，可能含标题、选择器及重复列",
                    ]
                )
            target = ids[f, name]
        # The status applies to this source occurrence, not to similarly named live values.
        cross.append(
            [
                i,
                f,
                l,
                c,
                t,
                mod,
                target or "site." + str(i),
                B,
                "候选同名绑定，需单独复核" if target else "非独立确定值，保留原表达式",
            ]
        )
    table("conditional", "编号 代码 行 种类 候选项 来源 表达式 状态 边界", extra)
    table("source-index", "源行 文件 行 列 种类 数据族 关联或独立位置 状态 说明", cross)
    evidence = []
    for i, (tab, k, p, n, v) in enumerate(render, 2):
        label = sig(n)
        view = tab.split(".")[0]
        if k in ["panel", "help"]:
            target = lookup.get((view, label))
            if not target and len(bylabel.get(label, [])) == 1:
                target = bylabel[label][0]
            evidence.append(
                [
                    i,
                    tab,
                    k,
                    label,
                    target or "text." + str(i),
                    B,
                    "帮助或标题本身未作数值证明",
                ]
            )
        else:
            target = lookup[view, label]
            m = metrics[target]
            first = picked[view, label]
            status = m["状态"] if i == first else B
            evidence.append(
                [
                    i,
                    tab,
                    k,
                    label,
                    target,
                    status,
                    "代表值见指标表"
                    if i == first
                    else "同名重复出现，未从代表行继承通过",
                ]
            )
    table("reverse", "渲染行 页面 类型 名称 审计编号 状态 范围", evidence)


def main():
    uirows()
    regrows()
    explore()
    dedicated()
    indicator_map()
    levels = {line[0]: line[1] for line in rows("issues")}
    for v in metrics.values():
        v["级别"] = levels.get(v["问题"], "—")
    table(
        "metrics",
        " ".join(next(iter(metrics.values())).keys()),
        [x.values() for x in metrics.values()],
    )
    table(
        "flows",
        "数据族 原始来源 采集位置 协议 存储 服务 接口 统计窗和时钟 有效性和缺失",
        [[k, *v] for k, v in flows.items()],
    )
    print(Counter(m["状态"] for m in metrics.values()))


if __name__ == "__main__":
    main()
