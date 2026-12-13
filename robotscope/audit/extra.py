"""Check first sample vs axis, every public card, and an injected summary fetch failure."""

import collections

from archive import packed
from base import DB, TMP, save, table
from browser import button, cards
from playwright.sync_api import expect, sync_playwright
from service import service


def main():
    data = packed(TMP / "branch.html")
    e = {}
    check = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1500, "height": 940})
        p.set_default_timeout(11000)
        p.goto((TMP / "branch.html").as_uri() + "#overview", timeout=45000)
        p.wait_for_selector(".kpi strong")
        button(p, "起点").click()
        p.wait_for_timeout(380)
        e["offset_before_first_ms"] = (
            data["timeline"]["first"] - data["timeline"]["axis_first"]
        )
        e["before_first"] = cards(p)
        for row in data["samples"]:
            button(p, "下个样本").click()
            p.wait_for_function(
                "async n=>(await import('rs/core/store.js')).context().last?.seq===n",
                arg=row["seq"],
            )
            p.wait_for_timeout(360)
            s = row["data"]["system"]
            hw = row["data"]["hardware"]
            vals = [
                k[f + "_Bps"]
                for k in row["data"]["network"]["interfaces"]
                if k["name"] != "lo"
                for f in ["rx", "tx"]
            ]
            expected = [
                s["cpu_pct"],
                100 * (1 - s["mem_available"] / s["mem_total"]),
                hw["npu"]["load_pct"],
                max(x["celsius"] for x in hw["temperatures"]),
                sum(vals) / 1024 if None not in vals else None,
                row["data"]["agent"]["rtt_ms"],
            ]
            for key, a, v in zip(
                ["cpu", "mem", "npu", "temp", "rx+tx", "rtt"],
                expected,
                cards(p),
                strict=True,
            ):
                passed = (
                    v == "—"
                    if a is None
                    else v != "—" and abs(float(v.replace(",", "")) - a) <= 0.0500001
                )
                check.append([row["seq"], key, a, v, passed])
        table("cards", "样本 字段 独算 DOM 含显示舍入相符", check)
        p.evaluate("location.hash='robot'")
        p.locator("[role=tab][data-tab=vision]").first.click()
        button(p, "查看同帧图像与空间证据").click()
        p.wait_for_timeout(700)
        e["mission_target"] = [
            p.url.split("#")[-1],
            "独立任务归档" in p.locator("#view").inner_text(),
        ]
        p.close()
        with service(DB / "vision.sqlite") as (url, _):
            p = b.new_page()
            counts = collections.Counter()
            p.on(
                "request",
                lambda req: (
                    counts.update([req.url.split("/api/")[-1].split("?")[0]])
                    if "/api/" in req.url
                    else None
                ),
            )
            p.goto(url + "/#history")
            expect(button(p, "计算统计")).to_be_enabled()
            button(p, "计算统计").click()
            area = p.locator(".panel").filter(has_text="有效读数").last
            expect(area).to_contain_text("统计已完成", timeout=9000)
            e["before_503"] = area.locator("tbody tr").count()
            p.route(
                "**/api/summary*",
                lambda route: route.fulfill(
                    status=503, body="{}", content_type="application/json"
                ),
            )
            expect(button(p, "计算统计")).to_be_enabled()
            button(p, "计算统计").click()
            expect(area).to_contain_text("HTTP 503")
            e.update(
                after_503=area.locator("tbody tr").count(),
                old_cpu_after_failure="系统 CPU" in area.inner_text(),
                notice=True,
                requests=dict(counts),
            )
            p.close()
        b.close()
    save("negative.json", e)


if __name__ == "__main__":
    main()
