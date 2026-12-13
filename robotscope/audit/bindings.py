"""Audit representative text, units, clocks and compound values against independent files."""

import json
import statistics
from datetime import datetime
from zoneinfo import ZoneInfo

import yaml
from archive import packed
from base import DB, ROOT, TMP, read, rows, table
from service import raw


def main():
    blob = packed(TMP / "branch.html")
    records = raw(DB / "vision.sqlite")
    last = records[-1]
    d = last["data"]
    s = d["system"]
    meta = d["metadata"]
    ros = d["ros"]
    graph = ros["graph"]
    (result,) = ros["vision"]
    slots = {}
    for i, (route, k, p, label, v) in enumerate(rows("render"), 2):
        if k in ("panel", "help") or not v:
            continue
        slots.setdefault((route.partition(".")[0], label), (i, v))
    output = []

    def check(
        tab,
        label,
        key,
        value,
        expected=None,
        explain="原字段文本",
        unit="文本",
        source="vision 库末样本",
    ):
        line, actual = slots[tab, label]
        ref = str(value) if expected is None else expected
        output.append(
            [
                tab,
                label,
                line,
                key,
                source,
                value,
                explain,
                unit,
                ref,
                actual,
                ref == actual,
            ]
        )

    def clock(t):
        return datetime.fromtimestamp(t / 1000, ZoneInfo("Asia/Shanghai")).strftime(
            "%Y/%m/%d %H:%M:%S"
        )

    check("overview", "设备 / 型号", "metadata.model", meta["model"])
    check(
        "overview", "系统 / 架构", "metadata.os,arch", meta["os"] + " · " + meta["arch"]
    )
    check("overview", "块设备", "system.disks[0].name", s["disks"][0]["name"])
    check(
        "overview",
        "温区",
        "hardware.temperatures[0].zone",
        d["hardware"]["temperatures"][0]["zone"],
    )
    check("hardware", "核心", "system.cores[0].name", s["cores"][0]["name"])
    check("hardware", "调频策略", "system.cores[0].governor", s["cores"][0]["governor"])
    for title, key in [
        ("设备", "device"),
        ("遥测会话", "session"),
        ("Agent 实例", "instance"),
    ]:
        assert blob["devices"][0][key] == last[key]
        check("settings", title, key, last[key])
    for title, a, b in [
        ("版本 / Git", "version", "git"),
        ("操作系统 / 内核", "os", "kernel"),
    ]:
        check("settings", title, f"metadata.{a},{b}", meta[a] + " / " + meta[b])
    check(
        "settings",
        "观察器 / DDS 域",
        "ros.available,domain",
        [ros["available"], ros["domain"]],
        ("快照可用" if ros["available"] else "缺失") + " / " + str(ros["domain"]),
        "可用性与观察器所报域",
    )
    leader = max(d["processes"], key=lambda p: p["cpu_pct"])
    check("hardware", "受监控进程", "processes[0].name", d["processes"][0]["name"])
    check("process", "名称", "processes[0].name", d["processes"][0]["name"])
    check(
        "process",
        "线程名",
        "processes[0].tasks[0].name",
        d["processes"][0]["tasks"][0]["name"],
    )
    tracks = {}
    for r in records:
        for p in r["data"]["processes"]:
            tracks.setdefault((p["pid"], p["start_ticks"]), []).append(p)
    assert all(len(values) == len(records) for values in tracks.values())

    def growth(track):
        return track[-1]["rss"] - track[0]["rss"]

    rising = max(tracks.values(), key=growth)
    assert any(a["rss"] > b["rss"] for a, b in zip(rising, rising[1:]))
    for tab, top, delta in [
        ("hardware", "哪个匹配进程占用单核最多", "内存是否在增长"),
        ("process", "当前匹配进程的主要负载", "同启动实例的 RSS 变化"),
    ]:
        check(
            tab,
            top,
            "processes[].cpu_pct",
            [leader["name"], leader["pid"], leader["cpu_pct"]],
            f"{leader['name']} (PID {leader['pid']}) · {leader['cpu_pct']:.1f}% 单核，当前匹配进程中最高",
            "同样本按进程单核占用取最大",
            "%",
        )
        check(
            tab,
            delta,
            "processes[].rss,system.mem_available",
            [rising[0]["rss"], rising[-1]["rss"], s["mem_available"]],
            f"{rising[-1]['name']} · {len(rising)} 次观测 RSS {growth(rising) / 2**20:+.2f} MiB；系统可用 {s['mem_available'] / 2**20:,.1f} MiB",
            "按 PID 和启动标识分组，首末差最大的进程。窗内有回落",
            "MiB",
            "vision 库连续 10 条",
        )
    check(
        "network",
        "接收时间",
        "received_ms",
        last["received_ms"],
        clock(last["received_ms"]),
        "上海时区，精确到秒",
        "时间",
    )
    dt = last["receiver_mono_ms"] - records[-2]["receiver_mono_ms"]
    rate = last["wire_bytes"] * 1000 / dt
    assert rate == last["payload_Bps"]
    check(
        "network",
        "遥测负载接收率",
        "wire_bytes,receiver_mono_ms → payload_Bps",
        [last["wire_bytes"], dt],
        f"{rate / 1024:.1f} KiB/s",
        "当前线长除接收单调时间差，按 1024 换算",
        "KiB/s",
        "vision 末两样本",
    )
    check("network", "结果话题", "ros.vision.keys", result)
    check("robot", "最近结果", "ros.vision.keys", result)
    check(
        "network",
        "时钟质量",
        "ros.clock_quality.method",
        ros["clock_quality"]["method"],
    )
    nic = d["network"]["interfaces"][0]
    check("network", "接口", "network.interfaces[0].name", nic["name"])
    check("network", "链路", "network.interfaces[0].state", nic["state"])
    check(
        "network",
        "类型",
        "network.interfaces[0].kind",
        nic["kind"],
        {"loopback": "回环"}[nic["kind"]],
        "接口类别中文映射",
    )
    proto = next(iter(d["network"]["sockets"]))
    check("network", "协议", "network.sockets.keys", proto)
    check(
        "network",
        "原始状态",
        "network.sockets.tcp.states_hex",
        min(d["network"]["sockets"][proto]["states_hex"]),
    )
    (preview,) = [q for q in graph["topics"] if q.endswith("/preview/compressed")]
    check("network", "Topic", "ros.graph.topics.keys", preview)
    endpoints = graph["topics"][preview]
    counts = [len(endpoints[k]) for k in ("publishers", "subscribers")]
    assert counts == [endpoints["publisher_count"], endpoints["subscriber_count"]]
    check(
        "network",
        "发布 / 订阅端点",
        "ros.graph.topics[preview]",
        counts,
        " / ".join(map(str, counts)),
        "对快照两类端点列表分别计数",
        "个",
    )
    topic = next(iter(graph["topics"]))
    check("robot", "Topic", "ros.graph.topics.keys", topic)
    check(
        "robot",
        "Node",
        "ros.graph.topics[0].publishers[0].node",
        graph["topics"][topic]["publishers"][0]["node"],
    )
    check("robot", "名称", "ros.graph.services[0]", graph["services"][0][0])
    check("robot", "类型", "ros.graph.services[0].types", graph["services"][0][1][0])
    check("robot", "数据来源", "hardware.npu.source", d["hardware"]["npu"]["source"])
    with read(DB / "vision.sqlite") as c:
        spans = [
            (r[0], json.loads(r[1]))
            for r in c.execute("select received_ms,payload from spans")
        ]
    roots = [(t, sp) for t, sp in spans if sp["stage"] == "local_e2e"]

    def duration(sp):
        return (sp["end_ns"] - sp["start_ns"]) / 1e6

    slow_time, slow = max(roots, key=lambda item: duration(item[1]))
    check(
        "latency",
        "Trace ID",
        "spans.trace",
        slow["trace_id"],
        slow["trace_id"][-14:],
        "最慢根段 ID 的末 14 位",
        "标识",
        "vision 库全部视觉根段",
    )
    publish = [
        duration(sp)
        for t, sp in spans
        if sp["stage"] == "publish" and sp["pipeline"] == "vision"
    ]
    sd = statistics.pstdev(publish)
    check(
        "latency",
        "标准差",
        "vision.publish_ms",
        sd,
        f"{sd:.3f}".rstrip("0").rstrip("."),
        "逐阶段结束减起点，按总体标准差取三位小数",
        "ms",
        "vision 库视觉发布阶段",
    )
    check(
        "latency",
        "缺失",
        "vision.publish_ms",
        len(roots) - len(publish),
        explain="逐帧唯一发布阶段数与根段数比较",
        unit="个",
        source="vision 库全部视觉根段",
    )
    assert (
        len(roots)
        == len(
            {
                s["parent_span_id"]
                for _, s in spans
                if s["stage"] == "publish" and s["pipeline"] == "vision"
            }
        )
        == len(publish)
    )
    split = []
    parents = {sp["span_id"]: (t, sp) for t, sp in roots}
    for t, s in spans:
        if s["stage"] == "inference":
            rt, root = parents[s["parent_span_id"]]
            assert root["trace_id"] == s["trace_id"]
            split.append(
                [
                    s["sequence"],
                    rt,
                    t,
                    t - rt,
                    (s["start_ns"] - root["start_ns"]) / 1e6,
                    (s["end_ns"] - root["end_ns"]) / 1e6,
                ]
            )
    table(
        "arrivals", "帧 根段接收ms 推理接收ms 接收差ms 起点差ms 终点差ms", sorted(split)
    )
    # Validate the values at the selected trace's receive cursor, independently of global last.
    samples = [
        r
        for r in records
        if r["received_ms"] <= slow_time
        and result in r["data"]["ros"].get("vision", {})
    ]
    series = [x["data"]["ros"]["vision"][result] for x in samples]
    assert len({(v["session"], v["model"]) for v in series}) == 1
    current = series[-1]

    def diff(k):
        return current[k] - statistics.median(v[k] for v in series[:-1])

    where = f"序号 {slow['sequence']} 接收点之前第 {samples[-1]['seq']} 条遥测"
    change = [diff(k) for k in ["detection_fps", "inference_ms", "queue_wait_ms"]]
    check(
        "vision",
        "同源阶段耗时变化",
        "ros.vision.detection_fps,inference_ms,queue_wait_ms",
        change,
        f"与此前 {len(series) - 1} 次遥测快照中位数比较 · 输出 {change[0]:+.2f} FPS，推理 {change[1]:+.2f} ms，排队 {change[2]:+.2f} ms",
        "末快照减前序中位数",
        "FPS 与 ms",
        where,
    )
    check(
        "vision",
        "推理队列",
        "ros.vision.queue_length,queue_wait_ms,local_dropped",
        [current[k] for k in ["queue_length", "queue_wait_ms", "local_dropped"]],
        f"视觉槽 {current['queue_length']} 帧 · 等待 {current['queue_wait_ms']:.1f} ms · 累计业务跳帧 {current['local_dropped']}",
        "槽位、等待及累计丢弃分别格式化",
        "帧和 ms",
        where,
    )
    mission = blob["mission"]
    folder = ROOT.parent / "ros2_ws/exploration_runs" / mission["id"]

    def load_yaml(name):
        return yaml.load(
            (folder / name).read_text(),
            Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
        )

    summary = load_yaml("summary.yaml")
    obj = json.loads((folder / "objects.json").read_text())["objects"][0]
    edge = load_yaml("topology.yaml")["paths"][0]
    assert edge["id"] == mission["topology"]["edges"][0]["id"]
    for tab in ("vision", "map", "exploration", "plans"):
        check(
            tab,
            "状态 / 阶段",
            "state,current_motion",
            summary["state"] + " · " + summary["current_motion"],
            source="独立任务 summary.yaml",
        )
        check(
            tab, "结束原因", "reason", summary["reason"], source="独立任务 summary.yaml"
        )
        if tab != "plans":
            check(
                tab, "编号", "objects[0].id", obj["id"], source="独立任务 objects.json"
            )
            check(
                tab,
                "定位方式",
                "objects[0].method",
                obj["method"],
                source="独立任务 objects.json",
            )
            check(
                tab,
                "类别",
                "objects[0].class",
                obj["class"],
                {"cardboard_box": "纸箱"}[obj["class"]],
                "首个对象类别中文映射",
                source="独立任务 objects.json",
            )
    check(
        "plans",
        "状态",
        "paths[0].state",
        edge["state"],
        source="独立任务 topology.yaml",
    )
    check(
        "plans",
        "尝试 / 遍历",
        "paths[0].attempts,traversed",
        [edge["attempts"], edge["traversed"]],
        str(edge["attempts"]) + " / " + json.dumps(edge["traversed"]),
        "首边次数与实际遍历标志",
        "次与布尔值",
        "独立任务 topology.yaml",
    )
    table(
        "bindings",
        "页面 指标 渲染行 字段 来源 原始或计算值 口径 单位 独算 界面 一致",
        output,
    )
    assert all(r[-1] for r in output), [
        (r[0], r[1], r[-3], r[-2]) for r in output if not r[-1]
    ]


if __name__ == "__main__":
    main()
