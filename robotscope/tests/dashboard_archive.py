"""Chromium acceptance on a read-only existing archive. Optional screenshots use recorded values."""

from contextlib import contextmanager
import json
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
VIEWS = (
    "overview",
    "process",
    "network",
    "robot",
    "collection",
    "events",
    "history",
    "incidents",
)
SIZES = ((1366, 768), (1440, 900), (1920, 1080))


@contextmanager
def service(
    path, collection=None, mission_root=None, lab_root=None, latency_config=None
):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cmd = [ROOT / "scripts/run", "history", "--db", path, "--port", str(port)]
    if latency_config:
        cmd.extend(["--latency-config", latency_config])
    if lab_root:
        cmd.extend(["--lab-root", lab_root])
    if mission_root:
        cmd.extend(["--mission-root", mission_root])
    if collection:
        cmd.extend(["--collection-root", collection])
    proc = subprocess.Popen(cmd)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                with urllib.request.urlopen(url + "/api/status", timeout=1) as resp:
                    if json.load(resp)["mode"] == "history":
                        break
            except OSError:
                time.sleep(0.08)
        else:
            raise AssertionError("history service did not become ready")
        yield url
    finally:
        proc.terminate()
        assert proc.wait(8) == 0


def check_layout(page):
    metrics = page.evaluate("""() => ({
      w:document.documentElement.clientWidth, full:document.documentElement.scrollWidth,
      nav:document.querySelector('nav').getBoundingClientRect().right,
      main:document.querySelector('main').getBoundingClientRect().left,
      observers:window.activeObservers
    })""")
    assert metrics["full"] <= metrics["w"] and metrics["nav"] <= metrics["main"] + 1, (
        metrics
    )
    assert metrics["observers"] < 20, metrics


def archive_views(path, collection=None, vision_db=None, screenshots=None):
    if screenshots:
        screenshots.mkdir(exist_ok=True, parents=True)
    from dashboard_v3 import navigate

    with sync_playwright() as pw, service(path, collection) as url:
        browser = pw.chromium.launch(args=["--disable-dev-shm-usage"])
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("""window.activeObservers=0;
          window.ResizeObserver=class extends ResizeObserver {
            observe(...args){if(!this.counted){this.counted=true;window.activeObservers++;}return super.observe(...args);}
            disconnect(){if(this.counted){window.activeObservers--;this.counted=false;}return super.disconnect();}
          };""")
        page.goto(url, wait_until="domcontentloaded")
        expect(page.get_by_role("slider", name="遥测回放时间")).to_be_enabled()
        expect(page.locator("footer")).to_contain_text(" · #")
        cursor = page.get_by_role("slider", name="遥测回放时间").input_value()
        session = page.locator("#session").input_value()
        device = page.locator("#device").input_value()
        for width, height in SIZES:
            page.set_viewport_size(dict(width=width, height=height))
            for tab in VIEWS:
                navigate(page, tab)
                if tab == "collection" and collection:
                    sel = page.locator("#view table button.link").first
                    if sel.count():
                        sel.click()
                        expect(
                            page.get_by_text("有效样本 / 总决策", exact=True)
                        ).to_be_visible()
                elif tab == "history":
                    expect(page.get_by_role("button", name="计算统计")).to_be_visible()
                    page.get_by_role("button", name="计算统计").click()
                    expect(page.get_by_text("统计已完成", exact=False)).to_be_visible(
                        timeout=60000
                    )
                elif tab == "incidents":
                    ids = page.locator("#view .scroller button.link")
                    if ids.count():
                        ids.first.click()
                        expect(page.get_by_text("查看窗口内的原始采样")).to_be_visible()
                        report = page.get_by_role("link", name="下载诊断报告")
                        response = page.request.get(
                            report.get_attribute("href")
                            if report.get_attribute("href").startswith("http")
                            else url + report.get_attribute("href")
                        )
                        evidence = response.json()
                        assert (
                            evidence["root_cause"] is None
                            and evidence["triggers"]
                            and evidence["related_events"]
                        )
                        assert (
                            evidence["sample_coverage"]["samples"] > 0
                            and evidence["next_checks"]
                        )
                        next_page = page.get_by_role("button", name="下一页故障样本")
                        if next_page.is_visible() and next_page.is_enabled():
                            selector = page.get_by_role("combobox", name="原始样本编号")
                            before = selector.locator("option").all_text_contents()
                            next_page.click()
                            expect(
                                selector.locator("option").nth(len(before))
                            ).to_be_attached()
                            assert (
                                selector.locator("option").all_text_contents()[
                                    : len(before)
                                ]
                                == before
                            )
                        page.get_by_text("查看窗口内的原始采样").click()
                        expect(page.locator(".raw pre").first).to_contain_text(
                            "receiver_mono_ms"
                        )
                elif tab == "events":
                    expect(page.locator("#view table tbody tr").first).to_be_visible()
                check_layout(page)
                assert (
                    page.get_by_role("slider", name="遥测回放时间").input_value()
                    == cursor
                )
                assert (
                    page.locator("#session").input_value() == session
                    and page.locator("#device").input_value() == device
                )
                if screenshots and width == 1440:
                    page.evaluate("window.scrollTo(0,0)")
                    page.screenshot(
                        path=screenshots / (tab + ".png"), animations="disabled"
                    )
        page.set_viewport_size(dict(width=440, height=780))
        navigate(page, "overview")
        check_layout(page)
        if vision_db:
            with service(vision_db) as vision:
                page.set_viewport_size(dict(width=1440, height=900))
                page.goto(vision, wait_until="domcontentloaded")
                expect(page.locator("footer")).to_contain_text(" · #")
                navigate(page, "robot")
                for label in (
                    "ROS 2 拓扑",
                    "传感器",
                    "导航与任务",
                    "TF 与 QoS",
                    "NPU / GPU",
                    "视觉推理",
                ):
                    page.get_by_role("tab", name=label).click()
                    check_layout(page)
                expect(page.get_by_role("combobox", name="视觉结果话题")).to_have_value(
                    "/robot_vision/results"
                )
                if screenshots:
                    page.screenshot(
                        path=screenshots / "robot.png", animations="disabled"
                    )
        assert not errors, errors
        browser.close()
    print(
        "Three desktop sizes × eight views, narrow layout, shared cursor, fault pagination, bounded chart observers and archive analysis passed."
    )
