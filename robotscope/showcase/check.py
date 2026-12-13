"""Browser acceptance on a file, a subpath, or the actual GitHub Pages URL."""

import argparse
from contextlib import closing
import sqlite3
from pathlib import Path
import re
from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
FILE = HERE.parent / "build-showcase/index.html"
TABS = "overview hardware process network robot latency exploration map plans vision patrol experiments training performance history collection reports incidents events settings".split()


def verify_windows(page, db):
    """Compare all contiguous sample windows and a partial interval with the service."""
    from build import review, profiler, query

    spec = review(db)

    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        con.row_factory = sqlite3.Row
        (device,) = query(con, "devices", {"session": spec["session"]})
        keys = {k: device[k] for k in ("session", "device", "instance")}
        records = query(con, "window", keys)["records"]
        t = [r["received_ms"] for r in records]
        assert len(t) == spec["samples"]
        intervals = [{}, {"from": t[3] + 10, "to": t[6] - 11}]
        intervals.extend({"from": a, "to": b} for a in t for b in t if a <= b)
        for interval in intervals:
            for view in ("vision", "ros"):
                args = {**keys, **interval, "view": view, "context": "resource"}
                expected = profiler.profile(con, args)
                actual = page.evaluate(
                    """async q => {
                       const result = await (await import("rs/core/api.js")).api("profile", q);
                       delete result.lanes;
                       return result;
                    }""",
                    args,
                )
                # Lane origins can differ by sub-nanosecond rounding after zooming.
                expected.pop("lanes")
                for k in expected:
                    assert expected[k] == actual.get(k), (interval, view, k)
        print("PASS", len(intervals) * 2, "vision and ROS 2 profiles against SQLite")


def check(url, screenshot=None, db=None):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1540, "height": 960})
        page.set_default_timeout(6000)
        errors, requests = [], []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on(
            "console",
            lambda m: errors.append(m.text[:500]) if m.type == "error" else None,
        )
        page.on(
            "request",
            lambda req: (
                requests.append(req.url) if req.url.startswith(("https:", "http:")) else None
            ),
        )
        response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if response:
            assert response.ok, response.status
        expect(page.locator(".portfolio-trace")).to_be_visible(timeout=15000)
        expect(page.locator("#heading")).to_have_text("ROS 2 与通信")
        expect(page.locator("#view")).to_contain_text("/robot_vision/results")
        expect(page.locator("#mode")).to_have_value("history")
        expect(page.locator("nav [data-tab]")).to_have_count(10)
        from build import REVIEWED, review

        session = page.evaluate("robotScopeArchive.devices[0].session")
        spec = next(x for x in REVIEWED.values() if x["session"] == session)
        if db:
            assert spec == review(db)
        legacy = spec == REVIEWED["legacy"]
        expect(page.locator("#replay")).to_contain_text(str(spec["samples"]) + " 个样本")
        if screenshot:
            page.screenshot(path=screenshot)
        # After the document arrives the entire demo must also work offline.
        page.context.set_offline(True)
        if db:
            verify_windows(page, db)

        def button(label):
            return page.get_by_role("button", name=label, exact=True).first

        def route(tab):
            page.evaluate("(tab)=>location.hash=tab", tab)
            page.wait_for_function(
                "async tab => (await import('rs/core/store.js')).S.tab===tab", arg=tab
            )
            page.wait_for_timeout(140)

        slider = page.get_by_role("slider", name="遥测回放时间")
        before = slider.input_value()
        button("起点").click()
        expect(slider).not_to_have_value(before)
        initial = slider.input_value()
        button("播放").click()
        expect(slider).not_to_have_value(initial, timeout=4000)
        button("暂停回放").click()
        stopped = slider.input_value()
        page.wait_for_timeout(1150)
        assert slider.input_value() == stopped
        button("下个样本").click()
        expect(slider).not_to_have_value(stopped)
        button("终点").click()
        page.locator(".portfolio-trace").click()
        if legacy:
            expect(page.locator(".diagnosis")).to_contain_text("优先检查图像队列和工作线程")
        else:
            expect(page.locator(".diagnosis")).to_contain_text("已观测事实")
        expect(page.locator(".trace-focus")).to_contain_text("参考序号 " + str(spec["reference"]))
        expect(page.locator(".trace-focus")).to_contain_text("所选序号 " + str(spec["slow"]))
        expect(page.locator(".waterfall [data-span]")).to_have_count(10)
        if legacy:
            expect(page.locator(".diagnosis")).to_contain_text("120.7246 ms")
        page.locator(".latency-tabs button").first.click()
        expect(page.locator(".score").last).to_contain_text(str(spec["frames"]))
        if legacy:
            expect(page.locator(".score").nth(3)).to_contain_text("178.958")
        button("放大").click()
        expect(page.locator(".histogram path[data-total]")).not_to_have_attribute(
            "data-total", str(spec["frames"])
        )
        button("重置缩放").click()
        expect(page.locator(".histogram path[data-total]")).to_have_attribute(
            "data-total", str(spec["frames"])
        )
        page.locator(".tail-dot").first.click()
        if legacy:
            expect(page.locator(".diagnosis")).to_contain_text("231.0001 ms")
        else:
            expect(page.locator(".diagnosis")).to_contain_text("已观测事实")
        page.locator(".portfolio-links").get_by_text("探索地图").click()
        expect(page.locator("figure.room-report img")).to_be_visible()
        assert page.locator("figure.room-report img").evaluate(
            "async img=>{await img.decode();return img.naturalWidth>0}"
        )
        button("查看同帧照片").click()
        expect(page.locator(".evidence-image img")).to_be_visible()
        route("vision")
        button("读取逐帧检测").click()
        expect(page.locator("#view")).to_contain_text("本批 12 帧")
        page.locator(".portfolio-links").get_by_text("对比实验").click()
        expect(page.locator(".lab canvas")).to_be_visible()
        expect(page.get_by_label("实验归档", exact=True).locator("option")).to_have_count(11)
        with page.expect_download() as download:
            button("导出中文实验报告").click()
        assert download.value.path().stat().st_size > 0
        route("history")
        button("计算分布与差值").click()
        expect(button("导出本次统计")).to_be_visible()
        for tab in TABS:
            route(tab)
            assert page.locator("#view").inner_text().strip(), tab
            assert not page.locator("#notice").inner_text().strip(), (
                tab,
                page.locator("#notice").inner_text(),
            )
            assert not re.search(
                r"undefined|NaN|not iterable|请求失败|无法读取|查询失败|未能载入|读取失败|未能加载|此查询需要",
                page.locator("#view").inner_text(),
            ), tab
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), tab
        page.set_viewport_size({"width": 390, "height": 844})
        for tab in ["network", "latency", "experiments"]:
            route(tab)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), tab
        assert not errors, errors
        assert len(requests) == (0 if url.startswith("file:") else 1), requests
        browser.close()
        print(
            "PASS",
            url,
            "20 views, offline playback, pause, step, Trace, zoom, map, photo, detections, 11 experiments, download, mobile, no runtime requests",
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("url", nargs="?", default=FILE.resolve().as_uri())
    ap.add_argument("--screenshot", type=Path)
    ap.add_argument(
        "--db", type=Path, help="Compare profiles with the original read-only database"
    )
    opts = ap.parse_args()
    check(opts.url, opts.screenshot, opts.db)
