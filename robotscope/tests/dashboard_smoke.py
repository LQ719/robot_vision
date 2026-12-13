"""Optional real-browser acceptance. Install Playwright/Chromium on the test host."""

from dashboard_v3 import navigate

import argparse
import json
import signal
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "scripts/run"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def exercise(database, full_window):
    port, tcp = free_port(), free_port()
    while port == tcp:
        tcp = free_port()
    url = f"http://127.0.0.1:{port}"

    def api(endpoint):
        with urllib.request.urlopen(url + "/api/" + endpoint, timeout=2) as response:
            return json.load(response)

    def ready():
        for _ in range(80):
            try:
                if api("status"):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("dashboard did not start")

    def stop(child):
        if child.poll() is None:
            child.send_signal(signal.SIGTERM)
        assert child.wait(8) == 0

    target = subprocess.Popen(["sleep", "180"])
    local = subprocess.Popen(
        [
            RUN,
            "local",
            "--device",
            "RK3576-ui-fixture",
            "--port",
            str(port),
            "--telemetry-port",
            str(tcp),
            "--db",
            database,
            "--critical-pid",
            str(target.pid),
        ]
    )
    try:
        ready()
        with sync_playwright() as browser_tools:
            browser = browser_tools.chromium.launch(args=["--disable-dev-shm-usage"])
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url, wait_until="domcontentloaded")
            expect(page.locator("footer")).to_contain_text("RK3576-ui-fixture", timeout=12000)
            page.locator(".kpi").first.evaluate("(node) => window.firstMetric = node")
            page.get_by_role("button", name="暂停实时", exact=True).click()
            frozen = page.locator("footer").inner_text()
            page.wait_for_timeout(1300)
            assert page.locator("footer").inner_text() == frozen
            page.get_by_role("button", name="恢复实时", exact=True).click()
            expect(page.locator("footer")).not_to_have_text(frozen)
            assert page.locator(".kpi").first.evaluate("(node) => node === window.firstMetric")
            navigate(page, "events")
            expect(page.get_by_text(str(target.pid), exact=True).first).to_be_visible()
            if full_window:
                deadline = time.monotonic() + 75
                while time.monotonic() < deadline:
                    samples = api("records?kind=sample&limit=70")
                    if (
                        samples
                        and samples[0]["receiver_mono_ms"] - samples[-1]["receiver_mono_ms"]
                        >= 61000
                    ):
                        break
                    time.sleep(1)
                else:
                    raise AssertionError(
                        "insufficient samples to fill the 60-second pre-trigger window"
                    )
            target.terminate()
            target.wait(3)  # A zombie still has /proc/PID until reaped.
            expect(page.get_by_text("process_disappeared", exact=True).first).to_be_visible(
                timeout=12000
            )
            navigate(page, "incidents")
            deadline = time.monotonic() + 6
            while not api("incidents") and time.monotonic() < deadline:
                time.sleep(0.1)
            ident = api("incidents")[0]["incident_id"]
            page.get_by_role("button", name=ident[:12], exact=True).click(timeout=8000)
            expect(page.get_by_text("查看窗口内的原始采样")).to_be_visible()
            expect(page.get_by_role("heading", name="核查线索")).to_be_visible()
            deadline = time.monotonic() + 35
            while api("incidents")[0]["state"] == "open" and time.monotonic() < deadline:
                time.sleep(0.5)
            expect(page.get_by_text("查看窗口内的原始采样")).to_be_visible()
            incident = api("incident?id=" + ident)
            assert incident["state"] == "complete" and len(incident["records"]) >= 25
            records = incident["records"]
            times = {record["id"]: record["receiver_mono_ms"] for record in records}
            pre = (times[incident["first_id"]] - records[0]["receiver_mono_ms"]) / 1000
            post = (records[-1]["receiver_mono_ms"] - times[incident["last_trigger_id"]]) / 1000
            assert incident["coverage"] == dict(
                records=len(records),
                pre_ms=round(pre * 1000),
                post_ms=round(post * 1000),
            )
            if full_window:
                assert 57 <= pre <= 60 and 27 <= post <= 30, (pre, post)
            print(
                f"complete fault window: {len(records)} records, pre={pre:.3f}s post={post:.3f}s",
                flush=True,
            )
            page.close()
            stop(local)
            history = subprocess.Popen([RUN, "history", "--db", database, "--port", str(port)])
            try:
                ready()
                page = browser.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(url, wait_until="domcontentloaded")
                expect(page.locator("#mode")).to_have_value("history")
                expect(page.get_by_role("slider", name="遥测回放时间")).to_be_enabled()
                page.get_by_role("slider", name="遥测回放时间").focus()
                page.keyboard.press("Home")
                expect(page.locator("footer")).to_contain_text(" · #1")
                page.get_by_role("button", name="播放", exact=True).click()
                expect(page.locator("footer")).to_contain_text(" · #2", timeout=3000)
                page.get_by_role("button", name="暂停回放").click()
                for name in [
                    "进程与线程",
                    "网络通信",
                    "ROS 2 与机器人",
                    "事件时间线",
                    "数据采集",
                    "历史运行",
                    "故障与诊断",
                ]:
                    tab, heading = {
                        "进程与线程": ("process", "系统资源"),
                        "网络通信": ("network", "ROS 2 与通信"),
                        "ROS 2 与机器人": ("robot", "ROS 2 与通信"),
                        "事件时间线": ("events", "故障分析工作台"),
                        "数据采集": ("collection", "会话与数据管理"),
                        "历史运行": ("history", "会话与数据管理"),
                        "故障与诊断": ("incidents", "故障分析工作台"),
                    }[name]
                    navigate(page, tab)
                    expect(page.locator("h1")).to_have_text(heading)
                    expect(page.locator("#sections [aria-pressed=true]")).to_have_text(name)
                assert not errors, errors
                print("8 views, offline replay and event details passed")
            finally:
                stop(history)
            browser.close()
    finally:
        if local.poll() is None:
            stop(local)
        if target.poll() is None:
            target.terminate()
        target.wait()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path)
    p.add_argument(
        "--full-window",
        action="store_true",
        help="fill and check the full 60s/30s recorder window",
    )
    p.add_argument(
        "--archive",
        type=Path,
        help="run the viewport and interaction matrix on an existing SQLite archive",
    )
    p.add_argument(
        "--collection-root",
        type=Path,
        help="optional directory of labeled recording fixtures for archive acceptance",
    )
    p.add_argument(
        "--vision-db",
        type=Path,
        help="optional recorded ROS/RKNN telemetry for the six robot tabs",
    )
    p.add_argument("--screenshots", type=Path, help="save the eight 1440 × 900 archive views")
    args = p.parse_args()
    if args.archive:
        from dashboard_archive import archive_views

        archive_views(args.archive, args.collection_root, args.vision_db, args.screenshots)
        raise SystemExit(0)
    with tempfile.TemporaryDirectory() as temp:
        exercise(args.db or Path(temp) / "smoke.sqlite", args.full_window)
