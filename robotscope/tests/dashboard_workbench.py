"""Real Chromium acceptance against the read-only board archives; screenshots are explicit outputs."""

from dashboard_v3 import navigate

import argparse
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from dashboard_archive import service

PAGES = [
    "overview",
    "hardware",
    "process",
    "network",
    "map",
    "exploration",
    "plans",
    "vision",
    "robot",
    "patrol",
    "performance",
    "experiments",
    "training",
    "collection",
    "history",
    "reports",
    "events",
    "incidents",
    "settings",
]
MISSION = "completed-1796965368311312355-2418"


def check(database, out, collection=None, stamped_root=None, incident_db=None):
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw, service(database, collection) as url:
        browser = pw.chromium.launch(args=["--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.wait_for_selector("nav .navgroup")
        slider = page.get_by_role("slider", name="遥测回放时间")
        expect(slider).to_be_enabled()
        cursor = slider.input_value()
        sel = page.get_by_role("combobox", name="任务归档")
        room_report = page.locator("figure.room-report")
        sel.select_option(MISSION)
        for w, h in [(1440, 900), (1280, 720), (1920, 1080), (2560, 1440)]:
            page.set_viewport_size({"width": w, "height": h})
            for tab in PAGES:
                navigate(page, tab)
                if tab in ("map", "exploration", "plans", "vision"):
                    expect(page.get_by_text("118.73 m / 1,563.5 s", exact=True)).to_be_visible()
                if tab == "exploration":
                    original = room_report.get_by_role(
                        "img", name="房间探索与物体统计原图 · " + MISSION
                    )
                    expect(original).to_be_visible()
                    original.evaluate("img => img.decode()")
                else:
                    expect(room_report).to_have_count(0)
                if tab in (
                    "performance",
                    "experiments",
                    "training",
                    "reports",
                    "patrol",
                ):
                    expect(page.get_by_text("已读取归档实验结果", exact=False)).to_be_visible()
                if tab == "network":
                    expect(page.get_by_role("heading", name="ROS 2 Topic 通信状态")).to_be_visible()
                    expect(page.get_by_role("heading", name="业务链路延迟分析")).to_be_visible()
                if tab == "network" and w == 1440:
                    expect(page.locator(".peer-list .peer").first).to_be_visible()
                if tab == "vision" and w == 1440:
                    page.get_by_role("button", name="读取逐帧检测").click()
                    expect(page.get_by_text("本批 12 帧", exact=False)).to_be_visible()
                    page.get_by_role("button", name="查看检测框").first.click()
                    expect(page.locator("#drawer")).to_contain_text("像素框 xyxy")
                    page.get_by_role("button", name="关闭", exact=True).click()
                if tab == "process" and w == 1440:
                    page.get_by_role("button", name="查询已观测进程").click()
                    expect(page.get_by_text("截至 ", exact=False).first).to_be_visible()
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=document.documentElement.clientWidth"
                ), (w, h, tab)
                assert slider.input_value() == cursor, (tab, cursor)
                if w == 1440:
                    page.evaluate("window.scrollTo(0,0)")
                    page.screenshot(path=out / (tab + ".png"))
            if w == 1440:
                navigate(page, "exploration")
                with page.expect_popup() as opened:
                    room_report.get_by_role("link").click()
                full_size = opened.value
                expected_url = url + "/api/mission-asset?id=" + MISSION + "&kind=room"
                expect(full_size).to_have_url(expected_url)
                archive_root = Path(__file__).resolve().parents[2] / "ros2_ws/exploration_runs"
                original_png = archive_root / MISSION / "room-summary.png"
                assert page.request.get(expected_url).body() == original_png.read_bytes()
                full_size.close()
                sel.select_option("completed-1796531466927652618-15305")
                expect(room_report).to_contain_text("该任务未保存房间统计原图")
                expect(room_report.locator("img")).to_have_count(0)
                sel.select_option(MISSION)
                expect(room_report.get_by_role("img")).to_be_visible()
                canvas = page.locator("canvas.spatial").first
                canvas.scroll_into_view_if_needed()
                canvas.hover()
                page.mouse.wheel(0, -180)
                coord = canvas.bounding_box()
                x = coord["x"] + 80
                y = coord["y"] + 90
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x + 45, y + 22)
                page.mouse.up()
                page.get_by_label("占据栅格", exact=True).uncheck()
                page.get_by_label("占据栅格", exact=True).check()
                page.get_by_role("button", name="适应视野").first.click()
                page.get_by_role("button", name="查看同帧照片").first.click()
                expect(page.locator(".evidence-image img")).to_be_visible()
                assert page.locator(".evidence-image img").evaluate(
                    "im=>im.complete && im.naturalWidth>0"
                )
                with page.expect_download() as dl:
                    page.get_by_role("button", name="导出任务分析 JSON").click()
                assert dl.value.suggested_filename.endswith("-analysis.json")
                with page.expect_download() as png:
                    page.get_by_role("button", name="生成当前图层 PNG").click()
                assert png.value.suggested_filename.endswith("-map.png")
                navigate(page, "network")
                page.get_by_text("Linux 网络接口分析", exact=True).click()
                expect(page.get_by_role("combobox", name="网络接口")).to_be_visible()
                page.locator("summary").filter(has_text="业务排查与指标说明").click()
                picker = page.get_by_role("combobox", name="故障排查场景")
                for k in (
                    "input",
                    "output",
                    "inference",
                    "camera",
                    "scan",
                    "imu",
                    "qos",
                    "peer",
                    "task",
                    "control",
                    "resource",
                    "backlog",
                    "response",
                ):
                    picker.select_option(k)
                    expect(page.get_by_text("仍待确认", exact=True)).to_be_visible()
                page.get_by_role("button", name="查看指标口径").click()
                expect(page.locator("#drawer")).to_be_visible()
                page.get_by_role("button", name="关闭", exact=True).click()
        navigate(page, "history")
        page.get_by_role("button", name="计算分布与差值").click()
        expect(page.get_by_role("button", name="导出本次统计")).to_be_visible()
        with page.expect_download() as exp:
            page.get_by_role("button", name="导出本次统计").click()
        assert exp.value.suggested_filename == "robotscope-distribution.json"
        page.get_by_text("时间范围与图例", exact=True).click()
        before = int(slider.get_attribute("max")) - int(slider.get_attribute("min"))
        page.get_by_role("button", name="放大时间范围").click()
        page.wait_for_function(
            "(w)=>{const e=document.querySelector('#replay input[type=range]');return e.max-e.min<w;}",
            arg=before,
        )
        page.get_by_role("button", name="还原整段会话").click()
        scope = page.evaluate(
            """async()=>{const {ranks}=await import('/components/ui.js');const root=document.createElement('div');const show=ranks(root);show([['low',2]],'%');const low=root.querySelector('progress');const first=[low.value,low.max];show([['parallel',175]],'%');const hi=root.querySelector('progress');return [...first,hi.value,hi.max];}"""
        )
        assert scope == [2, 100, 175, 200], scope
        if stamped_root:
            with service(database, collection, stamped_root) as timed_url:
                page.goto(timed_url + "#exploration")
                page.get_by_role("combobox", name="任务归档").select_option("room-west")
                track = page.get_by_role("slider", name="任务传感器时间")
                expect(track).to_be_visible()
                track.evaluate("e=>{e.value=e.min;e.dispatchEvent(new Event('input'))}")
                expect(page.get_by_text("已记录 1 点", exact=False)).to_be_visible()
                expect(page.get_by_text("最后已记录位姿 x/y m", exact=True)).to_be_visible()
                expect(room_report).to_be_hidden()
                expect(page.get_by_role("button", name="导出任务分析 JSON")).to_have_count(0)
                page.get_by_role("button", name="返回最终快照").click()
                expect(page.get_by_role("button", name="导出任务分析 JSON")).to_be_visible()
                expect(room_report).to_be_visible()
        if incident_db:
            with service(incident_db, collection) as fault_url:
                page.set_viewport_size({"width": 1440, "height": 900})
                page.goto(fault_url + "#incidents")
                row = page.locator("#view .scroller button.link").first
                expect(row).to_be_visible()
                row.click()
                header = page.get_by_role("heading", name="故障窗口 · ", exact=False)
                export = page.get_by_role("link", name="下载诊断报告")
                expect(export).to_be_visible()
                data = page.request.get(fault_url + export.get_attribute("href")).json()
                assert (
                    data["sample_coverage"]["samples"] > 0
                    and data["related_events"]
                    and data["root_cause"] is None
                )
                header.evaluate("h=>{h.scrollIntoView({block:'start'});window.scrollBy(0,-140);}")
                page.screenshot(path=out / "incidents.png")
                navigate(page, "events")
                expect(page.locator("#view table tbody tr").first).to_be_visible()
                page.evaluate("window.scrollTo(0,0)")
                page.screenshot(path=out / "events.png")
        assert not errors, errors
        browser.close()
    print(
        "19 pages × four sizes, shared cursor, archive map/photograph, report download and 13 diagnostic scenarios passed."
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--screenshots", required=True, type=Path)
    p.add_argument("--collection-root", type=Path)
    p.add_argument("--stamped-root", type=Path)
    p.add_argument("--incident-db", type=Path)
    args = p.parse_args()
    check(
        args.db,
        args.screenshots,
        args.collection_root,
        args.stamped_root,
        args.incident_db,
    )
