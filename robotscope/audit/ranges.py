"""Audit all 55 contiguous telemetry subsets, independent of replay and server code."""

from collections import defaultdict

from archive import packed
from base import DB, DBS, TMP, compare, json, read, table
from recount import num, scalar
from service import raw


def measurements(r):
    d = r["data"]
    s = d["system"]
    a = d["agent"]
    vals = {
        "cpu": s["cpu_pct"],
        "mem": 100 * (1 - s["mem_available"] / s["mem_total"]),
        "used": s["mem_total"] - s["mem_available"],
        "available": s["mem_available"],
        "temp": max(t["celsius"] for t in d["hardware"]["temperatures"]),
        "rtt": a["rtt_ms"],
        "collect": a["collect_ms"],
        "drops": a["queue_dropped"],
    }
    for k in ("npu", "gpu"):
        vals[k] = d["hardware"][k]["load_pct"]
    for k in ("rx", "tx"):
        items = [i[k + "_Bps"] for i in d["network"]["interfaces"] if i["name"] != "lo"]
        vals[k] = sum(items) if None not in items else None
    ros = d["ros"]
    for name, x in ros.get("vision", {}).items():
        if ros.get("available") and not ros["rates"][name].get("timeout"):
            vals.update({name + " " + k: v for k, v in x.items()})
    return vals


def main():
    d = packed(TMP / "new.html")
    samples = raw(DB / "vision.sqlite")
    audit = []
    for lo in range(len(samples)):
        for hi in range(lo, len(samples)):
            sel = samples[lo : hi + 1]
            values = list(map(measurements, sel))
            key = str(sel[0]["id"]) + "-" + str(sel[-1]["id"])
            batch = d["ranges"][key]
            for mode, metrics in [
                ("summary", batch["summary"][0]["metrics"]),
                ("distribution", batch["distributions"]),
            ]:
                for name, stat in metrics.items():
                    a = [x.get(name) for x in values]
                    s = scalar(a)
                    criteria = ["mean", "n", "max"]
                    if mode == "distribution":
                        sums = weight = 0
                        trend = [None] * 40
                        first, last = sel[0]["received_ms"], sel[-1]["received_ms"]
                        for j, (v, r) in enumerate(zip(a, sel)):
                            if not num(v):
                                continue
                            pos = int(
                                40 * (r["received_ms"] - first) / (last - first + 1)
                            )
                            trend[pos] = (
                                max(v, trend[pos]) if trend[pos] is not None else v
                            )
                            if j and num(a[j - 1]):
                                dt = (
                                    r["data"]["mono_ms"] - sel[j - 1]["data"]["mono_ms"]
                                )
                                if (
                                    r["seq"] == sel[j - 1]["seq"] + 1
                                    and 0 < dt <= 3 * r["data"]["agent"]["interval_ms"]
                                ):
                                    sums += dt * a[j - 1]
                                    weight += dt
                        s.update(
                            first=first,
                            last=last,
                            weight_ms=weight,
                            time_mean=sums / weight if weight else None,
                            trend=trend,
                        )
                        criteria.extend(
                            [
                                "min",
                                "missing",
                                "stddev",
                                "50",
                                "95",
                                "99",
                                "first",
                                "last",
                                "weight_ms",
                                "time_mean",
                                "bins",
                                "trend",
                            ]
                        )
                    flat = {**stat, **stat.get("percentiles", {})}
                    delta = [
                        k
                        for k in criteria
                        if not (
                            compare(s[k], flat.get(k))
                            if k != "trend"
                            else all(
                                compare(q, w)
                                for q, w in zip(s[k], flat[k], strict=True)
                            )
                        )
                    ]
                    audit.append(
                        [
                            key,
                            mode,
                            name,
                            s["n"],
                            s["mean"],
                            flat["mean"],
                            s["max"],
                            flat["max"],
                            ",".join(delta) or "相符",
                        ]
                    )
    table(
        "ranges",
        "记录区间 模式 指标 有效数 独算均值 公开均值 独算最大 公开最大 差异",
        audit,
    )
    more = defaultdict(list)
    for path in DBS[:3]:
        with read(path) as c:
            spans = [
                json.loads(r[0])
                for r in c.execute("select payload from spans order by start_ns")
            ]
        bytrace = defaultdict(dict)
        maxima = defaultdict(int)
        for s in spans:
            bytrace[s["trace_id"]][s["stage"]] = s["end_ns"] - s["start_ns"]
        for s in spans:
            key = (path.stem, s["process_instance_id"])
            attr = s["attributes"]
            n = s["end_ns"] - s["start_ns"]
            checks = {}
            if s["stage"] == "local_e2e":
                checks.update(
                    {
                        k + "_share": bytrace[s["trace_id"]][k] / n
                        for k in ["inference", "preprocess", "postprocess"]
                    }
                )
                checks.update(
                    latest_age_ms=n / 1e6,
                    frame_drop_rate=attr["overwrites"]
                    / (s["sequence"] + attr["overwrites"]),
                )
            if s["stage"] == "execution" and s["pipeline"] == "control":
                maxima[key] = max(n, maxima[key])
                checks.update(
                    max_observed_ms=maxima[key] / 1e6,
                    execution_overrun=int(n / 1e6 > attr["target_period_ms"]),
                )
                if "period_ms" in attr:
                    checks.update(
                        period_overrun=int(attr["period_ms"] > attr["target_period_ms"])
                    )
            for k, v in checks.items():
                more[path.stem, k].append((attr.get(k), v))
    table(
        "derived",
        "库 业务字段 数量 相符 独算最小 独算最大",
        [
            [
                *k,
                len(a),
                sum(compare(x, y) for x, y in a),
                min(x[1] for x in a),
                max(x[1] for x in a),
            ]
            for k, a in more.items()
        ],
    )


if __name__ == "__main__":
    main()
