"""Cross-check saved board readings, independent ROS arrival intervals and same-batch timestamps."""

import statistics as st
from collections import defaultdict

from base import DBS, get, json, load, read, rows, save, table


def main():
    readings = defaultdict(list)
    match = []
    evidence = {}
    for seq, k, a, b, delta in rows("board-check"):
        if delta != "—":
            readings[k].append((int(seq), float(a), float(b), abs(float(delta))))
    for k, items in readings.items():
        delta = [v[3] for v in items]
        match.append(
            [
                k,
                len(items),
                *items[-1][:3],
                sum(x == 0 for x in delta),
                st.median(delta),
                max(delta),
            ]
        )
    table(
        "neighbors",
        "字段 配对 序号 采集值 独立读数 完全相同 绝对差中位 绝对差最大",
        match,
    )
    a = rows("board-chain")
    ui = rows("board-ui")
    evidence["board"] = {
        "rows": len(a),
        "envelope100": sum(x[8:11] == ["100"] * 3 for x in a),
        "DOM_100": sum(x[11] == "100" for x in a),
        "DOM_other": sum(x[11] not in ("100", "—") for x in a),
        "probe_distance_max_ms": max(abs(float(x[3])) for x in a),
        "stale_polls": sum(x[2] == "True" for x in ui),
        "stale_with_temp_net": sum(
            x[2] == "True" and x[7] != "—" and x[8] != "—" for x in ui
        ),
    }
    evidence["loop"] = {}
    for phase in ("idle", "loop", "drain"):
        z = [x for x in rows("continuous") if x[0] == phase]
        vals = [int(x[4]) for x in z]
        evidence["loop"][phase] = [
            len(z),
            min(vals),
            round(st.mean(vals), 4),
            max(vals),
            max(int(x[5]) for x in z),
            len([x for x in z if x[2].startswith("100@")]),
            vals[-1],
        ]
    loop = load("continuous.json")
    evidence["loop"]["calls_per_s"] = (
        1000 * loop["calls"] / (loop["end"] - loop["start"])
    )
    out = rows("board-output")
    evidence["independent_sensor"] = {
        "n": len(out),
        "unique": len(set(s[1] for s in out)),
        "sequence_breaks": sum(
            int(x[1]) + 1 != int(y[1]) for x, y in zip(out, out[1:])
        ),
        "last_dropped": out[-1][-1],
    }
    windows = []
    rx = []
    for db in DBS[:3]:
        with read(db) as c:
            samples = [
                json.loads(r[0])
                for r in c.execute(
                    "select payload from records where kind='sample' order by id"
                )
            ]
            spans = [
                json.loads(r[0])
                for r in c.execute("select payload from spans order by start_ns")
            ]
        for pipe, stage in sorted({(s["pipeline"], s["stage"]) for s in spans}):
            values = [s for s in spans if s["stage"] == stage and s["pipeline"] == pipe]
            if not values:
                continue
            groups = defaultdict(list)
            for x in values:
                groups[x["process_instance_id"], x["received_ms"]].append(x)
            folded = [
                max(v["start_ns"] for v in g) - min(v["start_ns"] for v in g)
                for g in groups.values()
            ]
            windows.append(
                [
                    db.stem,
                    pipe + "." + stage,
                    len(values),
                    len(set(x["received_ms"] for x in values)),
                    len(values) - len(groups),
                    max(folded) / 1e6,
                    sum(
                        a["received_ms"] > b["received_ms"]
                        for a, b in zip(values, values[1:])
                    ),
                ]
            )
        topic = "/robot_vision/results"
        received = [
            s
            for s in spans
            if s["stage"] == "callback" and s["attributes"]["topic"] == topic
        ]
        for r in samples:
            rate = get(r, "data.ros.rates." + topic) or {}
            if not rate.get("hz"):
                continue
            sel = [v for v in received if 0 <= rate["received"] - v["sequence"] < 32]
            if len(sel) < 2:
                continue
            v = [s["start_ns"] for s in sel]
            hz = (len(v) - 1) * 1e9 / (v[-1] - v[0])
            it = (v[-1] - v[-2]) / 1e6
            rx.append(
                [
                    db.stem,
                    r["seq"],
                    len(v),
                    rate["received"],
                    rate["hz"],
                    hz,
                    rate["interval_ms"],
                    it,
                    rate.get("jitter_ms"),
                    it - 1000 / hz if len(v) > 2 else None,
                    rate.get("sequence_gap"),
                ]
            )
        if db.stem == "vision":
            last = samples[-1]["data"]
            non = [i for i in last["network"]["interfaces"] if i["name"] != "lo"]
            evidence["overview"] = {
                k: sum(i[k + "_Bps"] for i in non) / 1024 for k in ("rx", "tx")
            }
            stats = defaultdict(list)
            for r in samples:
                a = get(r, "data.ros.vision." + topic)
                if a and not get(r, "data.ros.rates." + topic + ".timeout"):
                    for k in (
                        "queue_length",
                        "local_dropped",
                        "inference_ms",
                        "input_fps",
                        "detection_fps",
                        "queue_wait_ms",
                    ):
                        if type(a.get(k)) in (int, float):
                            stats[k].append(a[k])
            evidence["history"] = {
                k: [len(x), st.mean(x), max(x), x] for k, x in stats.items()
            }
            evidence["first"] = {
                k: get(samples[0]["data"], k)
                for k in [
                    "system.cpu_pct",
                    "system.mem_pct",
                    "hardware.npu.load_pct",
                    "agent.rtt_ms",
                ]
            }
    table(
        "batch",
        "库 阶段 段数 不同接收毫秒 同进程同刻额外段数 折叠跨度上限ms 起点逆序相邻对",
        windows,
    )
    table(
        "ros",
        "库 采样序号 同话题回调 累计 Adapter_Hz Trace起点Hz Adapter间隔ms Trace间隔ms Adapter抖动ms Trace抖动ms 序号缺口",
        rx,
    )
    save("cross.json", evidence)


if __name__ == "__main__":
    main()
