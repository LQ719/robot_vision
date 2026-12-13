"""Invert the actual Chromium SVG curves and histogram against raw SQLite inputs."""

import json
import re

from board_check import base

# isort: split
from base import DB, TMP, get, read, rows, table
from playwright.sync_api import sync_playwright
from ranges import measurements
from recount import scalar
from service import raw


def main():
    assert base.OUT.name == "v3.1"
    data = raw(DB / "vision.sqlite")
    for row in data:
        n = row["data"]["hardware"]["npu"]
        assert n["load_pct"] == 100 and "quality_version" not in n
        n["load_pct"] = None
    times = [x["received_ms"] for x in data]
    mono = [x["data"]["mono_ms"] for x in data]
    curves = []

    def check(tab, order, expected, fixed=None, stamps=None, bounds=None):
        ticks = stamps if stamps is not None else times
        axes = ticks if isinstance(ticks[0], list) else [ticks] * len(expected)
        left, right = bounds if bounds else (axes[0][0], axes[0][-1])
        assert all(len(a) == len(t) for a, t in zip(expected, axes, strict=True)) and right > left
        plot = p.locator(".plot svg").nth(order)
        item = plot.evaluate("""s=>({w:s.viewBox.baseVal.width,h:s.viewBox.baseVal.height,label:s.getAttribute('aria-label'),
        paths:[...s.children[1].children].map(g=>g.lastElementChild.getAttribute('d')),
        names:[...s.parentElement.previousElementSibling.children].map(z=>z.innerText)})""")
        ymax = (
            fixed
            or max(
                q
                for row, axis in zip(expected, axes)
                for t, q in zip(axis, row)
                if q is not None and left <= t <= right
            )
            * 1.08
            or 1
        )
        for field, values, path, axis in zip(
            item["names"], expected, item["paths"], axes, strict=True
        ):
            out = [(float(x), float(y)) for x, y in re.findall(r"[ML]([-\d.]+),([-\d.]+)", path)]
            want = [
                (
                    40 + (t - left) * (item["w"] - 48) / (right - left),
                    item["h"] - 25 - (item["h"] - 35) * v / ymax,
                )
                for t, v in zip(axis, values)
                if v is not None and left <= t <= right
            ]
            error = max(
                (max(abs(a - c), abs(b - d)) for (a, b), (c, d) in zip(out, want)),
                default=0,
            )
            curves.append(
                [
                    tab,
                    item["label"],
                    field.rstrip("?").strip(),
                    len(want),
                    len(out),
                    round(error, 5),
                    error <= 0.0500001 and len(want) == len(out),
                ]
            )

    def field(name, div=1):
        return [v / div if (v := get(r["data"], name)) is not None else None for r in data]

    def measured(key, div=1):
        return [v / div if (v := measurements(r)[key]) is not None else None for r in data]

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1560, "height": 1000})
        p.set_default_timeout(11000)
        p.goto((TMP / "branch.html").as_uri() + "#overview", timeout=30000)
        p.wait_for_selector(".kpi strong")
        disks = []
        for key in ["read_bytes", "write_bytes"]:
            x = [r["data"]["system"]["disks"][0][key] for r in data]
            t = field("mono_ms")
            disks.append(
                [None]
                + [
                    (x[j] - x[j - 1]) * 1000 / ((t[j] - t[j - 1]) * 2**20)
                    for j in range(1, len(x))
                ]
            )
        for name, values in {
            "resource": [measured("cpu"), measured("mem")],
            "freq": [
                [r["data"]["system"]["cores"][j]["khz"] / 1000 for r in data] for j in range(8)
            ],
            "memory": [measured("used", 2**30), measured("available", 2**30)],
            "load": [[r["data"]["system"]["load"][j] for r in data] for j in range(3)],
            "io": disks,
            "accelerator": [measured("npu"), measured("gpu")],
        }.items():
            p.get_by_label("总览指标", exact=True).select_option(name)
            p.wait_for_timeout(390)
            check(
                "overview",
                0,
                values,
                100 if name in ["accelerator", "resource"] else None,
            )
        p.evaluate("location.hash='process'")
        p.wait_for_selector(".plot svg")
        p.wait_for_timeout(490)
        groups = {}
        for record in data:
            for proc in record["data"]["processes"]:
                groups.setdefault((proc["pid"], proc["start_ticks"]), []).append(proc)
        for j, (key, scale) in enumerate([("cpu_pct", 1), ("rss", 2**20)]):
            lines = sorted(groups.values(), key=lambda a: a[-1][key], reverse=True)
            check(
                "process",
                j,
                [[x[key] / scale if x[key] is not None else None for x in seq] for seq in lines],
            )
        check(
            "process",
            2,
            [[sum(x["fd"]["count"] for x in r["data"]["processes"]) for r in data]],
        )
        p.evaluate("location.hash='network'")
        p.get_by_text("Linux 网络接口分析", exact=True).first.click()
        p.get_by_text("RobotScope 自身遥测质量", exact=True).first.click()
        p.wait_for_timeout(400)
        check("network", 0, [measured(x, 1024) for x in ["rx", "tx"]])
        check("network", 1, [field("agent." + x) for x in ["rtt_ms", "jitter_ms"]])
        p.evaluate("location.hash='robot'")
        p.locator("[role=tab][data-tab=vision]").first.click()
        p.wait_for_timeout(400)
        for j, keys in enumerate(
            (
                ["input_fps", "detection_fps"],
                [
                    "inference_ms",
                    "inference_p50_ms",
                    "inference_p95_ms",
                    "inference_p99_ms",
                ],
            )
        ):
            check(
                "robot",
                j,
                [field("ros.vision./robot_vision/results." + k) for k in keys],
            )

        p.evaluate("location.hash='latency'")
        p.wait_for_selector(".histogram rect")
        values = [float(x[6]) for x in rows("frames") if x[0] == "vision" and x[3] == "local_e2e"]
        hist = scalar(values)["bins"]
        box = p.locator(".histogram").first
        bars = box.locator("rect").evaluate_all(
            "rr=>rr.map(r=>[+r.dataset.count,r.querySelector('title').textContent])"
        )
        points = [
            float(v)
            for v in re.findall(r" V([0-9.]+)", box.locator("path[data-total]").get_attribute("d"))
        ]
        bins = []
        for j, (q, (seen, label), y) in enumerate(zip(hist, bars, points, strict=True)):
            cdf = 100 * sum(hist[: j + 1]) / len(values)
            curve = 100 * (176 - y) / 144
            tooltip = float(re.search(r"([\d.]+)%", label)[1])
            bins.append(
                [
                    j,
                    q,
                    seen,
                    cdf,
                    round(curve, 6),
                    label,
                    abs(cdf - curve) < 1e-6 and abs(cdf - tooltip) < 0.050001 and seen == q,
                ]
            )
        table(
            "histogram",
            "桶号 独算 SVG 独算累计百分比 图上累计百分比 悬浮文本 一致",
            bins,
        )
        with read(DB / "vision.sqlite") as c:
            spans = [
                (r[0], json.loads(r[1]))
                for r in c.execute(
                    "select start_ns/1000000., payload from spans order by start_ns"
                )
            ]
        bounds = (spans[0][0], spans[-1][0])
        roots = [(t, sp) for t, sp in spans if sp["stage"] == "local_e2e"]
        model = {s["parent_span_id"]: (t, s) for t, s in spans if s["stage"] == "inference"}
        stamp = [t for t, sp in roots]
        # Each span keeps its own actual starting time, including a split batch in frame 45.
        infer = sorted((model[sp["span_id"]] for _, sp in roots), key=lambda x: x[0])

        def duration(s):
            return (s["end_ns"] - s["start_ns"]) / 1e6

        check(
            "latency",
            0,
            [
                [duration(sp) for t, sp in roots],
                [duration(sp) for t, sp in infer],
            ],
            stamps=[stamp, [t for t, sp in infer]],
            bounds=bounds,
        )
        p.locator(".latency-tabs button").nth(5).click()
        p.get_by_text("同帧队列长度", exact=True).first.wait_for()
        p.wait_for_timeout(400)
        check("latency", 1, [measured("cpu"), measured("npu")], stamps=mono, bounds=bounds)
        check(
            "latency", 2, [measured("rx", 1024), measured("tx", 1024)], stamps=mono, bounds=bounds
        )
        check(
            "latency",
            3,
            [[sp["attributes"]["queue_length"] for t, sp in roots]],
            stamps=stamp,
            bounds=bounds,
        )
        p.locator(".latency-tabs button").nth(7).click()
        p.get_by_text("采集端 CPU", exact=True).first.wait_for()
        p.wait_for_timeout(400)
        check("latency", 0, [measured("collect"), measured("rtt")])
        check(
            "latency",
            1,
            [
                [
                    next(
                        x["cpu_pct"]
                        for x in r["data"]["processes"]
                        if x["name"] == "robotscope-agen"
                    )
                    for r in data
                ]
            ],
        )
        table("plots", "页面 图形 图例 独算点数 SVG点数 最大坐标差px 一致", curves)
        assert all(r[-1] for r in bins)
        print("checked", len(curves), "curves and", len(bins), "histogram bins")
        assert all(r[-1] for r in curves), [r for r in curves if not r[-1]]
        b.close()


if __name__ == "__main__":
    main()
