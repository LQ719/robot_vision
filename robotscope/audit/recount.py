"""Independent stats. Uses raw SQL and HTTP only, never imports RobotScope's statistics."""

import json
import math
import statistics as st
import subprocess
import sys
from collections import Counter, defaultdict

from base import DBS, ROOT, compare, get, pct, read, save, table
from service import api, key, raw, service


def num(v):
    return type(v) in (float, int) and math.isfinite(v)


def scalar(a, budget=None, absolute=False):
    v = [x for x in a if num(x)]
    n = len(v)
    edge = min(v, default=None)
    hi = max(v, default=None)
    bins = [0] * 16
    if n:
        for x in v:
            bins[min(15, int(16 * (x - edge) / (hi - edge or 1)))] += 1
    result = dict(
        n=n,
        missing=len(a) - n,
        min=edge,
        max=hi,
        mean=st.fmean(v) if n else None,
        stddev=st.pstdev(v) if n else None,
        bins=bins,
    )
    result.update({str(p): pct(v, p) for p in (50, 90, 95, 99)})
    if budget is not None and n:
        result["deadline_miss_rate"] = (
            sum((abs(x) if absolute else x) > budget for x in v) / n
        )
    return result


def compare_stat(dest, group, label, items, actual, absolute=False, skip=()):
    expect = scalar(items, actual.get("budget_ms"), absolute)
    flat = {**actual, **actual.get("percentiles", {})}
    bad = [
        k for k, v in expect.items() if k not in skip and not compare(flat.get(k), v)
    ]
    dest.append(
        [
            group,
            label,
            len(items),
            expect["n"],
            expect["min"],
            expect["mean"],
            expect["50"],
            expect["90"],
            expect["95"],
            expect["99"],
            expect["max"],
            expect["stddev"],
            expect.get("deadline_miss_rate"),
            flat.get("95"),
            ",".join(bad) or "相符",
        ]
    )


def main():
    stats = []
    frames = []
    details = {}
    roll = []
    for file in sorted((ROOT / "docs/evidence/lab").glob("*.json")):
        doc = json.loads(file.read_text())
        q = []
        for i, g in enumerate(doc["groups"]):
            items = [x["ms"] for x in g["raw"]]
            compare_stat(stats, "lab/" + doc["kind"], str(i), items, g["stats"])
            q.append(scalar(items))
            met = g["metrics"]
            for name, reference in [
                ("success_rate", q[-1]["n"] / len(items)),
                (
                    "deadline_miss_rate",
                    sum(x.get("miss", 0) for x in g["raw"]) / len(items),
                ),
            ]:
                if name in met:
                    assert compare(met[name], reference)
        for k, v in doc["delta_ms"].items():
            assert compare(v, q[1][k] - q[0][k])
    for db in DBS[:3]:
        rows = raw(db)
        request = key(rows[0])
        label = db.stem
        with read(db) as c:
            spans = [
                json.loads(x[0])
                for x in c.execute("SELECT payload FROM spans ORDER BY start_ns")
            ]
        bytrace = defaultdict(list)
        timegroups = defaultdict(list)
        for s in spans:
            bytrace[s["trace_id"]].append(s)
            timegroups[s["received_ms"]].append(s)
        report = details[label] = dict(
            total=len(spans),
            traces=len(bytrace),
            distinct_received=len(timegroups),
            max_same_ms=max(map(len, timegroups.values())),
            max_business_separation_ms=max(
                (max(x["start_ns"] for x in g) - min(x["start_ns"] for x in g)) / 1e6
                for g in timegroups.values()
            ),
            inverted_start_order=sum(
                b["received_ms"] < a["received_ms"] for a, b in zip(spans, spans[1:])
            ),
            multi_seq_same_ms=sum(
                len(set(x["sequence"] for x in g)) > 1 for g in timegroups.values()
            ),
            status=dict(Counter(x["status"] for x in spans)),
        )
        tasks = [
            s for s in spans if s["stage"] == "execution" and s["pipeline"] == "control"
        ]
        roots = [s for s in spans if s["stage"] == "local_e2e"]
        if tasks:
            by_process = defaultdict(list)
            for t in tasks:
                by_process[t["process_instance_id"]].append(t)
            pairs = [
                (a, b)
                for items in by_process.values()
                for a, b in zip(items, items[1:])
            ]
            diffs = [(b["start_ns"] - a["start_ns"]) / 1e6 for a, b in pairs]
            errs = [t["attributes"] for a, t in pairs]
            report["process_cycles"] = [len(v) for v in by_process.values()]
            workers = [
                s
                for s in spans
                if s["pipeline"] == "planning" and s["stage"] == "worker"
            ]
            report.update(
                cycles=len(tasks),
                period_mismatch=sum(
                    not compare(d, e.get("period_ms")) for d, e in zip(diffs, errs)
                ),
                jitter_mismatch=sum(
                    not compare(d - e["target_period_ms"], e.get("jitter_ms"))
                    for d, e in zip(diffs, errs)
                ),
                no_deadline=sum("deadline_miss" not in x["attributes"] for x in tasks),
                negative_jitter=sum(x["jitter_ms"] < 0 for x in errs),
                max_jitter=max(e["jitter_ms"] for e in errs),
                min_jitter=min(e["jitter_ms"] for e in errs),
                execution_over_budget=sum(
                    s["end_ns"] - s["start_ns"]
                    > s["attributes"]["target_period_ms"] * 1e6
                    for s in tasks
                ),
                worker_overlap=sum(
                    any(
                        w["process_instance_id"] == s["process_instance_id"]
                        and w["start_ns"] < s["end_ns"]
                        and s["start_ns"] < w["end_ns"]
                        for w in workers
                    )
                    for s in tasks
                ),
                same_time_cycles=len(tasks) - len(set(x["received_ms"] for x in tasks)),
            )
        if roots:
            ordered = sorted(roots, key=lambda s: s["end_ns"] - s["start_ns"])
            complete = 0
            linked = 0
            out_of_order = 0
            planned = []
            for s in roots:
                members = bytrace[s["trace_id"]]
                pieces = [
                    x
                    for x in members
                    if x["parent_span_id"] == s["span_id"] and x["pipeline"] == "vision"
                ]
                complete += sorted(s["attributes"]["expected"].split(",")) == sorted(
                    x["stage"] for x in pieces
                )
                linked += any(
                    x["pipeline"] == "ros" and x["parent_span_id"] == s["span_id"]
                    for x in members
                )
                out_of_order += sum(
                    x["end_ns"] > s["end_ns"] or x["start_ns"] < s["start_ns"]
                    for x in pieces
                )
                planned.append(s["sequence"])
                end = s["start_ns"]
                covered = 0
                for x in sorted(pieces, key=lambda v: v["start_ns"]):
                    covered += max(0, x["end_ns"] - max(end, x["start_ns"]))
                    end = max(end, x["end_ns"])
                for x in members:
                    frames.append(
                        [
                            label,
                            s["sequence"],
                            x["pipeline"],
                            x["stage"],
                            x["start_ns"],
                            x["end_ns"],
                            (x["end_ns"] - x["start_ns"]) / 1e6,
                            x["received_ms"],
                            (x["start_ns"] - s["start_ns"]) / 1e6,
                            (s["end_ns"] - s["start_ns"] - covered) / 1e6
                            if x == s
                            else None,
                        ]
                    )
            report.update(
                visual=len(roots),
                complete_visual=complete,
                with_callback=linked,
                callback_orphans=sum(
                    not any(t["stage"] == "local_e2e" for t in g)
                    for g in bytrace.values()
                ),
                outside_root=out_of_order,
                range=[min(planned), max(planned)],
                sequence_gaps=max(planned) - min(planned) + 1 - len(set(planned)),
                p50_seq=ordered[(len(ordered) - 1) // 2]["sequence"],
                max_seq=ordered[-1]["sequence"],
            )
        with service(db) as (url, copy):
            profile = api(url, "profile", **request, context="resource")
            if tasks:
                report["api_control"] = [
                    api(url, "profile", **request, group=g["id"], view="control")[
                        "control"
                    ]
                    for g in profile["groups"]
                    if g["pipeline"] == "control"
                ]
            for n, g in enumerate(profile["groups"]):
                series = defaultdict(list)
                for s in spans:
                    a = s["attributes"]
                    pipe = s["pipeline"]
                    if (pipe, s["process_instance_id"]) != (
                        g["pipeline"],
                        g["process"],
                    ) or any(
                        a.get(k) != g[k] for k in ["model", "backend", "run", "topic"]
                    ):
                        continue
                    prefix = pipe + "."
                    mid = prefix + s["stage"] + "_ms"
                    series[mid].append((s["end_ns"] - s["start_ns"]) / 1e6)
                    for field, v in a.items():
                        if prefix + field != mid:
                            series[prefix + field].append(
                                int(v) if type(v) == bool else v
                            )
                    if pipe == "ros":
                        for pub in bytrace[s["trace_id"]]:
                            if (
                                pub["stage"] == "publish"
                                and pub["parent_span_id"] == s["parent_span_id"]
                            ):
                                v = (s["start_ns"] - pub["start_ns"]) / 1e6
                                series["ros.publish_to_receive_ms"].append(
                                    v
                                    if v >= 0
                                    and a.get("delay_method") == "local monotonic"
                                    else None
                                )
                for k, stat in g["stats"].items():
                    compare_stat(
                        stats,
                        label + "#" + str(n),
                        k,
                        series[k],
                        stat,
                        k == "control.jitter_ms",
                    )
            for k, field in {
                "cpu": "system.cpu_pct",
                "mem": "system.mem_pct",
                "npu": "hardware.npu.load_pct",
                "gpu": "hardware.gpu.load_pct",
                "rtt": "agent.rtt_ms",
                "collect": "agent.collect_ms",
                "available": "system.mem_available",
                "drops": "agent.queue_dropped",
                "/robot_vision/results inference_ms": "ros.vision./robot_vision/results.inference_ms",
                "/robot_vision/results detection_fps": "ros.vision./robot_vision/results.detection_fps",
                "/robot_vision/results local_arrival_to_result_ms": "ros.vision./robot_vision/results.local_arrival_to_result_ms",
                "/vision/performance inference_ms": "ros.vision./vision/performance.inference_ms",
            }.items():

                def value(r):
                    d = r["data"]
                    if k.startswith("/") and (
                        not get(d, "ros.available")
                        or get(d, "ros.rates." + k.split()[0] + ".timeout")
                    ):
                        return None
                    return get(d, field)

                a = [value(r) for r in rows]
                dist = api(url, "distribution", metric=k, **request)
                compare_stat(stats, label + "/distribution", k, a, dist, skip=("90",))
                nume = den = 0
                for i in range(1, len(a)):
                    p, r = rows[i - 1 : i + 1]
                    dt = r["data"]["mono_ms"] - p["data"]["mono_ms"]
                    if (
                        r["seq"] == p["seq"] + 1
                        and num(a[i - 1])
                        and num(a[i])
                        and 0 < dt <= 3 * get(r["data"], "agent.interval_ms")
                    ):
                        nume += dt * a[i - 1]
                        den += dt
                correct = nume / den if den else None
                roll.append(
                    [
                        label,
                        k,
                        den,
                        dist.get("weight_ms"),
                        correct,
                        dist["time_mean"],
                        compare(correct, dist["time_mean"]),
                    ]
                )
            for mode in ("json", "csv", "report"):
                result = subprocess.check_output(
                    [
                        sys.executable,
                        "scripts/export.py",
                        "--db",
                        copy,
                        "--format",
                        mode,
                    ],
                    text=True,
                )
                if mode == "json":
                    assert [
                        x for x in json.loads(result) if x["kind"] == "sample"
                    ] == rows
                if mode == "report":
                    avg = st.fmean(
                        x["data"]["system"]["cpu_pct"]
                        for x in rows
                        if num(x["data"]["system"]["cpu_pct"])
                    )
                    assert f"| {len(rows)} | {avg:.2f} |" in result
                    report["report_cpu_mean"] = avg
                if mode == "csv":
                    report["csv_lines"] = len(result.splitlines())
    save("timing.json", details)
    table(
        "statistics",
        "分组 指标或实验侧 全部 n 最小 均值 P50 P90 P95 P99 最大 总体标准差 超限率 原报P95 差异",
        stats,
    )
    table("weighted", "库 指标 复算权重ms API权重ms 复算均值 API均值 一致", roll)
    table(
        "frames",
        "库 序号 模块 阶段 起点ns 终点ns 独算ms 接收ms 起点偏移ms 父段内未覆盖ms",
        frames,
    )
    print(len(stats), "statistics", len(roll), "weighted", len(frames), "stages")
    for row in stats:
        if row[-1] != "相符":
            print(row[0:4], row[-1])


if __name__ == "__main__":
    main()
