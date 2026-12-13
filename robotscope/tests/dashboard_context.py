"""Explicitly labeled V1-schema browser fixtures for instance, time and transport edge cases."""

from dashboard_v3 import navigate

import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import threading
from contextlib import contextmanager

from playwright.sync_api import expect, sync_playwright
from dashboard_archive import service

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from history import SCHEMA
from app import Handler, Server

BASE = 1700000000000


def record(sid, i, device, instance, seq, time_ms):
    start = 15 if seq <= 100 else 3000
    cpu = 0 if instance == "old" else 65
    return dict(
        session=sid,
        id=i,
        device=device,
        instance=instance,
        seq=seq,
        kind="sample",
        events=[],
        receiver_mono_ms=time_ms - BASE,
        received_ms=time_ms,
        wire_bytes=30,
        data=dict(
            mono_ms=time_ms - BASE,
            wall_ms=time_ms,
            metadata={"interval_ms": 200},
            system=dict(cpu_pct=cpu, mem_pct=None, cores=[]),
            agent=dict(interval_ms=200),
            hardware={"npu": {"reason": "Permission denied", "load_pct": None}},
            ros=dict(available=False, reason="adapter disabled"),
            network=dict(interfaces=[dict(name="eth-fixture", rx_bytes=10, rx_Bps=None, tx_Bps=0)]),
            processes=[
                dict(
                    pid=42,
                    start_ticks=start,
                    ppid=1,
                    threads=1,
                    fd={"count": 0, "types": {}},
                    name=f"fixture-{instance}-{start}",
                    cpu_pct=140 + cpu,
                    rss=20 * 1048576,
                    state="R",
                    tasks=[],
                )
            ],
        ),
    )


def make_archive(path):
    with sqlite3.connect(path) as con:
        con.executescript(SCHEMA)
        con.execute("DROP INDEX record_instance_time")  # original archive has no V2 covering index
        for index, sid in enumerate(("fixture-A", "fixture-B")):
            base = BASE + index * 500000
            con.execute(
                "INSERT INTO sessions VALUES(?,?,?,'stopped','isolated fixture')",
                (sid, base, base + 90000),
            )
            for instance in ("old", "new"):
                con.execute(
                    "INSERT INTO devices VALUES(?,?,?,?)",
                    (sid, "fixture-board", instance, json.dumps({"interval_ms": 200})),
                )
            for seq in range(1, 206):
                for j, instance in enumerate(("old", "new")):
                    i = 2 * seq + j
                    t = base + seq * 200 + (10000 if seq >= 130 else 0)
                    r = record(sid, i, "fixture-board", instance, seq, t)
                    if seq in (10, 175):
                        e = dict(
                            type="fd_high",
                            level="WARN",
                            pid=42,
                            detail="isolated fixture " + str(seq),
                        )
                        r["events"].append(e)
                        con.execute(
                            "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                sid,
                                i,
                                0,
                                r["device"],
                                t,
                                "WARN",
                                e["type"],
                                42,
                                e["detail"],
                            ),
                        )
                    con.execute(
                        "INSERT INTO records VALUES(?,?,?,?,?,?,?,?)",
                        (
                            sid,
                            i,
                            r["device"],
                            instance,
                            t,
                            "sample",
                            seq,
                            json.dumps(r),
                        ),
                    )


@contextmanager
def finite_sse(db):
    calls = []

    class Fixture(Handler):
        def do_GET(self):
            if self.path == "/api/status":
                status = dict(
                    mode="live",
                    session="fixture-A",
                    server_ms=round(time.time() * 1000),
                    storage=dict(state="DEGRADED", error="isolated fixture storage failure"),
                )
                self.reply(200, "application/json", json.dumps(status).encode())
            elif self.path.startswith("/api/live"):
                n = len(calls) + 1
                calls.append(self.headers.get("Last-Event-ID"))
                r = record(
                    "fixture-A",
                    1000 + n,
                    "fixture-board",
                    "new",
                    n,
                    round(time.time() * 1000),
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(f"retry: 250\nid: {r['id']}\ndata: {json.dumps(r)}\n\n".encode())
                self.wfile.flush()
            else:
                super().do_GET()

    server = Server(("127.0.0.1", 0), Fixture)
    server.path = db
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", calls
    finally:
        server.shutdown()
        thread.join(2)
        server.server_close()


def checks():
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        db = Path(folder) / "fixture.sqlite"
        make_archive(db)
        before = db.stat().st_mtime_ns
        errors = []
        browser = pw.chromium.launch(args=["--disable-dev-shm-usage"])
        page = browser.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        with service(db) as url:
            page.goto(url, wait_until="domcontentloaded")
            expect(page.get_by_role("slider", name="遥测回放时间")).to_be_enabled()
            page.locator("#session").select_option("fixture-A")
            dev = page.locator("#device")
            dev.select_option('["fixture-board","old"]')
            expect(page.locator("footer")).to_contain_text("fixture-board / old")
            expect(page.locator(".kpi strong").nth(0)).to_have_text("0")
            expect(page.locator(".kpi strong").nth(1)).to_have_text("—")
            expect(page.locator(".kpi-foot").nth(2)).to_contain_text("权限不足")
            navigate(page, "process")
            expect(page.get_by_text("fixture-old-3000", exact=True).last).to_be_visible()
            expect(page.get_by_text("fixture-new-3000", exact=True)).to_have_count(0)
            page.locator("#advanced summary").click()
            page.locator("#pid").fill("999")
            expect(page.get_by_text("fixture-old-3000", exact=True)).to_have_count(0)
            page.locator("#pid").fill("42")
            page.get_by_role("button", name="42 / 1", exact=True).click()
            expect(page.locator("dialog")).to_contain_text("42 / 3000")
            page.keyboard.press("Escape")
            page.locator("#advanced summary").click()
            slider = page.get_by_role("slider", name="遥测回放时间")
            slider.focus()
            page.keyboard.press("Home")
            expect(page.locator("footer")).to_contain_text(" · #1")
            expect(page.get_by_text("fixture-old-15", exact=True).last).to_be_visible()
            page.get_by_role("button", name="下个样本").click()
            expect(page.locator("footer")).to_contain_text(" · #2")
            for rate in ("0.5", "1", "5", "10", "2"):
                page.get_by_role("combobox", name="回放倍率").select_option(rate)
                expect(page.get_by_role("combobox", name="回放倍率")).to_have_value(rate)
            page.get_by_role("button", name="播放", exact=True).click()
            page.wait_for_timeout(620)
            page.get_by_role("button", name="暂停回放").click()
            seq = int(page.locator("footer").inner_text().split("#")[-1])
            assert 4 <= seq <= 24, seq
            cursor = slider.input_value()
            page.wait_for_timeout(300)
            assert slider.input_value() == cursor
            navigate(page, "events")
            # Early or late scheduling only affects how many events have occurred. Explicit future filtering is stable.
            page.get_by_role("combobox", name="相对回放时间").select_option("future")
            expect(
                page.get_by_role("button", name="isolated fixture 175", exact=True)
            ).to_be_visible()
            page.get_by_role("button", name="isolated fixture 175", exact=True).click()
            page.get_by_role("button", name="查看此刻资源").click()
            expect(page.locator("footer")).to_contain_text(" · #175")
            assert int(slider.input_value()) > int(cursor)
            page.locator("#range").select_option("custom")
            page.locator("#from").fill("2020-01-01T00:00")
            page.locator("#to").fill("2020-01-01T01:00")
            page.get_by_role("button", name="应用范围").click()
            expect(page.locator("footer")).to_contain_text("等待")
            page.locator("#range").select_option("full")
            expect(slider).to_be_enabled()
            dev.select_option("*")
            expect(page.get_by_role("heading", name="设备实例概览")).to_be_visible()
            expect(page.locator("#view tbody tr")).to_have_count(2)
            page.get_by_role("button", name="fixture-board", exact=True).last.click()
            expect(dev).to_have_value('["fixture-board","old"]')
            dev.select_option('["fixture-board","new"]')
            expect(page.locator(".kpi strong").nth(0)).to_have_text("65")
            navigate(page, "history")
            page.get_by_role("combobox", name="会话 A", exact=True).select_option("fixture-A")
            page.get_by_role("combobox", name="会话 B", exact=True).select_option("fixture-B")
            page.get_by_role("button", name="计算统计").click()
            expect(page.get_by_text("统计已完成", exact=False)).to_be_visible()
            assert "205" in page.locator("#view").inner_text()
            rates = page.evaluate("""async () => {
                const {counterRate}=await import('/core/metrics.js');
                const r=(seq,mono,boot)=>({session:'fixture',device:'d',instance:'i',seq,received_ms:mono,
                    data:{mono_ms:mono,metadata:{boot_id:boot,interval_ms:1000}}});
                const a=r(1,1000,'a'),b=r(2,2000,'a');
                return [counterRate(a,b,4,4),counterRate(a,b,4,14),counterRate(a,b,14,4),
                    counterRate(a,r(2,2000,'b'),4,14),counterRate(a,r(4,6000,'a'),4,14),
                    counterRate(a,b,null,14)];
            }""")
            assert rates == [0, 10, None, None, None, None], rates
            assert db.stat().st_mtime_ns == before
        empty = Path(folder) / "empty.sqlite"
        empty.touch()
        with service(empty) as url:
            page.goto(url, wait_until="domcontentloaded")
            expect(page.get_by_role("heading", name="等待设备采样")).to_be_visible()
            navigate(page, "robot")
            expect(page.get_by_role("heading", name="ROS 2 观察器状态")).to_be_visible()
            assert empty.stat().st_size == 0
        # Real browser EventSource reconnects to a deliberately finite, labeled SSE fixture response.
        with finite_sse(db) as (url, calls):
            page.goto(url, wait_until="domcontentloaded")
            expect(page.locator("#storage")).to_contain_text("存储降级")
            expect(page.locator("footer")).to_contain_text("fixture-board / new")
            page.wait_for_timeout(1200)
            assert len(calls) > 1 and any(calls), calls
            page.locator("#pause").click()
            frozen = page.locator("footer").inner_text()
            page.wait_for_timeout(800)
            assert page.locator("footer").inner_text() == frozen
            page.locator("#pause").click()
            expect(page.locator("footer")).not_to_have_text(frozen)
        assert not errors, errors
        browser.close()
    print(
        "V1/empty archive, 205 samples × two instances, PID reuse, gaps, speed, event jump, comparison, SSE retry, pause and degraded storage passed."
    )


if __name__ == "__main__":
    checks()
