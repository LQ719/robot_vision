"""Match previously blocked display values to independent data, and verify archive privacy."""

import base64
import csv
import datetime
import hashlib
import json
import re
import sys
from collections import defaultdict

from board_check import OUT, ROOT, WORK, read, save, table

# isort: split
from archive import packed

sys.path.insert(0, str(ROOT / "showcase"))
import build


def clock(ms, full=False):
    dt = datetime.datetime.fromtimestamp(ms / 1e3, datetime.timezone(datetime.timedelta(hours=8)))
    return dt.strftime(("%Y/%m/%d " if full else "") + "%H:%M:%S")


def verify(case, database, html):
    schema = build.review(database)
    packet = packed(html)
    assert packet["reviewed"] == schema
    assert "connect-src 'none'" in html.read_text()

    def private(x):
        if isinstance(x, dict):
            assert not (set(x) & build.DROP)
            for v in x.values():
                private(v)
        elif isinstance(x, list):
            for v in x:
                private(v)
        elif isinstance(x, str):
            assert not build.PRIVATE.search(x)
            assert not x.startswith("SQLite format")

    private({k: v for k, v in packet.items() if k != "assets"})
    for name, (filename, mime, blob) in packet["assets"].items():
        assert ".." not in name and not filename.endswith((".db", ".sqlite", ".jsonl"))
        raw = base64.b64decode(blob)
        assert b"SQLite format 3" not in raw
        if not mime.startswith("image/"):
            assert not build.PRIVATE.search(raw.decode())
    with read(database) as c:
        samples = [
            json.loads(row[0])
            for row in c.execute("select payload from records where kind='sample' order by seq")
        ]
        spans = [
            json.loads(row[0]) for row in c.execute("select payload from spans order by start_ns")
        ]
        eventrows = list(
            c.execute(
                "select e.*, r.instance from events e join records r on r.id=e.id and r.session=e.session order by at_ms desc, e.id desc, ordinal desc"
            )
        )
        assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert c.execute("select count(*) from incidents").fetchone()[0] == 0
    assert len(spans) == schema["spans"] and len(samples) == schema["samples"]
    assert all(x[k] == schema[k] for x in samples for k in ("device", "instance", "session"))
    v = json.loads((OUT / case / "visible.json").read_text())
    assert "公开归档未提供故障窗口" in v["trace"]
    assert json.loads((OUT / case / "browser-errors.json").read_text()) == []
    rows = list(csv.reader((OUT / case / "render.tsv").open(), delimiter="\t"))[1:]

    def shown(page, field):
        return next(t[4] for t in rows if t[0] == page and t[3] == field)

    first = samples[0]["received_ms"]
    last = samples[-1]["received_ms"]
    latest = samples[-1]["data"]
    state = {}

    def items(page, keys, reason):
        for k in keys.split("|"):
            state[page + "/" + k] = reason

    assert (
        shown("overview", "Linux Agent") == "已记录样本"
        and shown("overview", "遥测连接") == "归档记录"
    )
    assert shown("overview", "SQLite 存储") == "读取历史"
    items("overview", "Linux Agent|遥测连接|SQLite 存储", "核对独立样本、来源字段及只读文件模式")
    ros = latest["ros"]
    topics = ros["graph"]["topics"]
    assert ros["available"] and shown("overview", "ROS 2 观察器") == "快照可用"
    camera = topics["/robotscope_bench/camera"]
    assert camera["publisher_count"] > 0 and any(t.endswith("Image") for t in camera["types"])
    assert shown("overview", "相机输入") == "图像发布者已发现"
    assert (
        ros["vision"].get("/robot_vision/results") and shown("overview", "视觉推理") == "已有结果"
    )
    items(
        "overview",
        "ROS 2 观察器|相机输入|视觉推理",
        "末条快照可用、图像发布者数量和结果存在性，非物理相机验证",
    )
    for topic, name in [("/scan", "激光雷达"), ("/imu", "IMU"), ("/odom", "里程计")]:
        assert topic not in topics and shown("overview", name) == "未发现发布者"
        items("overview", name, "独立查询图中无该话题，仅验证未发现发布者的文案")
    assert (
        "/exploration/status" not in ros["values"]
        and shown("overview", "自主探索") == "未收到任务状态"
    )
    items("overview", "自主探索", "查询原始任务状态键的缺失值传递")
    inst = defaultdict(list)
    for sample in samples:
        for p in sample["data"]["processes"]:
            inst[f"{p['pid']} / {p['start_ticks']}"].append((sample["received_ms"], p))
    for key, name, span, n, cpu, rss, link in v["lifecycles"]:
        selected = inst[key]
        assert int(n) == len(selected) > 0 and name == selected[-1][1]["name"]
        assert span == clock(selected[0][0]) + " – " + clock(selected[-1][0])
        for k, text, scale in [("cpu_pct", cpu, 1), ("rss", rss, 2**20)]:
            peak = max(p[k] for _, p in selected if p[k] is not None)
            assert abs(peak / scale - float(text.split()[0].strip("%"))) < 0.0500001
    assert len(v["lifecycles"]) == len(inst) > 0
    items(
        "process",
        "PID / 启动标识|进程|首末观测|采样数|峰值 CPU|峰值 RSS",
        "按 PID 和 start_ticks 分组，原始记录全窗重算并核对全部进程行",
    )
    assert all(
        x["detail"] == "ROS 2 日志正文未公开" for x in packet["events"] if x["type"] == "rosout"
    )
    names = {
        "endpoints_changed": "ROS 端点变化",
        "thread_created": "发现线程",
        "rosout": "ROS 日志",
    }
    for t, d, l, name, k, pid, n, detail in v["events"]:
        assert n == "1" and l == "信息" and name == names[k]
        match = [
            x
            for x in eventrows
            if x["type"] == k
            and x["level"] == "INFO"
            and clock(x["at_ms"], True) == t
            and x["device"] + " / " + x["instance"][:8] == d
            and str(x["pid"] or "—") == pid
            and (x["detail"] if k != "rosout" else "ROS 2 日志正文未公开") == detail
        ]
        assert match, (t, k, pid)
    assert len(v["events"]) == 18
    items(
        "events",
        "接收时间|设备 / 实例|等级|中文名称|原始事件类型|PID|次数|观测详情",
        "首屏逐条对照 events 与 records 联表，日志仅核对脱敏标记",
    )
    cfg = v["settings"]
    m = latest["metadata"]
    assert (
        cfg["当前服务版本"] == "3.1" and cfg["数据库 / 当前服务状态"] == database.name + " · 只读"
    )
    assert cfg["当前服务录制 / 回放权限"] == "关闭 / 关闭" and cfg["预览服务配置"] == "关闭"
    assert cfg["任务 / 录制根目录"] == "未公开 · 未公开"
    assert cfg["匹配进程名"] == "未记录名称" and m["names"] == []
    assert json.loads(cfg["常驻进程策略"]) == {
        "pids": m["critical_pids"],
        "names": m["critical_names"],
    }
    assert ros["rules"] == [] and cfg["观察器业务告警配置"] == "本快照未启用业务数值规则"
    assert (
        not set(m["parameters"]) - {"device", "pids", "port", "ros_file"}
        and cfg["采样内阈值"] == "未登记阈值"
    )
    items(
        "settings",
        "当前服务版本|数据库 / 当前服务状态|当前服务录制 / 回放权限|预览服务配置|匹配进程名|常驻进程策略|观察器业务告警配置|采样内阈值",
        "对照已审核文件名、离线只读模式、CSP、原库 metadata 与 ros.rules。只判配置显隐",
    )
    assert shown("collection", "环境 / 模式") == "未收录录制会话，环境与模式未知"
    raw = {
        r["mono_ms"]: r["raw"]
        for r in map(json.loads, (OUT / "short-driver.jsonl").read_text().splitlines())
    }
    points = []
    for sample, exported in zip(samples, packet["samples"], strict=True):
        n = sample["data"]["hardware"]["npu"]
        e = exported["data"]["hardware"]["npu"]
        if case == "public":
            text = raw[n["sample_mono_ms"]]
            a = [int(x) for x in re.findall(r"Core\d+:\s*(\d+)%", text)]
            assert len(a) == 2 and text == n["vendor_core_load"] and n["quality"] == "valid"
            mean = sum(a) / 2
            assert mean == e["load_pct"] == n["load_pct"] and e["max_core_pct"] == max(a)
            points.append(
                [
                    sample["seq"],
                    sample["received_ms"],
                    n["sample_mono_ms"],
                    *a,
                    mean,
                    n["load_pct"],
                    e["load_pct"],
                    n["age_ms"],
                ]
            )
        else:
            assert (
                n["load_pct"] == 100
                and e["load_pct"] is None
                and e["quality"] == "legacy_unreliable"
            )
    if case == "public":
        assert float(v["cards"][2]) == points[-1][5]
        assert "2 / 2" in v["hw"] and "历史 · 有效" in v["hw"]
        svg = [
            (float(x), float(y)) for x, y in re.findall(r"[ML]([-\d.]+),([-\d.]+)", v["paths"][0])
        ]
        assert len(svg) == len(points)
        for (x, y), row in zip(svg, points):
            assert abs(x - (40 + (row[1] - first) * (svg[-1][0] - 40) / (last - first))) <= 0.05001
            assert abs(y - (130 - row[5] * 1.2)) <= 0.05001
        table("archive-chain", "序号 接收ms 驱动ms Core0 Core1 独算 数据库 回放 时龄ms", points)
    else:
        assert v["cards"][2] == "不可用" and not v["paths"][0] and "历史负载不可用" in v["hw"]
    traces = defaultdict(dict)
    for s in spans:
        if s["pipeline"] == "vision":
            traces[s["trace_id"]][s["stage"]] = s
    frames = sorted(
        [x for x in traces.values() if "local_e2e" in x],
        key=lambda x: x["local_e2e"]["duration_ns"],
    )
    assert len(frames) == schema["frames"]
    comparison = []
    for frame in [frames[(len(frames) - 1) // 2], frames[-1]]:
        root = frame["local_e2e"]
        start, end = root["start_ns"], root["end_ns"]
        assert end - start == root["duration_ns"]
        intervals = sorted(
            (max(start, s["start_ns"]), min(end, s["end_ns"]))
            for s in frame.values()
            if s["parent_span_id"] == root["span_id"]
        )
        covered = 0
        pos = start
        for a, b in intervals:
            covered += max(0, b - max(a, pos))
            pos = max(pos, b)
        values = [
            (frame[k]["end_ns"] - frame[k]["start_ns"]) / 1e6 if k in frame else None
            for k in (
                "local_e2e",
                "queue_wait",
                "inference",
                "decode",
                "preprocess",
                "postprocess",
                "tracking",
                "serialization",
                "publish",
            )
        ]
        comparison.append([case, root["sequence"], *values, (end - start - covered) / 1e6])
    assert [x[1] for x in comparison] == [schema["reference"], schema["slow"]]
    if case == "legacy":
        assert comparison[1][3] > comparison[0][3] and comparison[1][4] < comparison[0][4]
    assert f"直接子阶段未覆盖 {comparison[1][-1]:.4f} ms" in v["trace"]
    if case == "public":
        assert "主要原因尚不明确" in v["trace"]
    result = {
        "verified": state,
        "frames": len(frames),
        "samples": len(samples),
        "spans": len(spans),
        "events_checked": len(v["events"]),
        "processes_checked": len(inst),
        "npu_svg_points": len(points),
        "sha256": hashlib.sha256(html.read_bytes()).hexdigest(),
        "db_sha256": schema["sha256"],
        "source": schema["source"],
        "first_ms": first,
        "last_ms": last,
    }
    return result, comparison


def main():
    files = ROOT / "build-showcase-v31"
    result = {}
    both = []
    for case, database, html in [
        ("legacy", WORK / "tests/vision.sqlite", files / "legacy/index.html"),
        ("public", ROOT / "data/v3.1-private/vision.sqlite", files / "index.html"),
    ]:
        result[case], comparison = verify(case, database, html)
        both += comparison
        print(case, len(result[case]["verified"]), comparison)
    save("archive.json", result)
    table(
        "cases",
        "归档 帧 根段ms 排队ms 推理ms 解码ms 预处理ms 后处理ms 跟踪ms 序列化ms 发布ms 未被直接子段覆盖ms",
        both,
    )
    for invalid in (WORK / "tests/motion.sqlite", WORK / "vision-run/live.sqlite"):
        if not invalid.exists():
            continue
        try:
            build.review(invalid)
        except ValueError:
            continue
        raise AssertionError("unreviewed source accepted")
    print(
        "PASS independent ledger checks, original driver, chart, root intervals, privacy and unknown DB rejection"
    )


if __name__ == "__main__":
    main()
