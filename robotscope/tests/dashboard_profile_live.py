"""End to end on loopback, measuring a test process, no ROS or robot I/O."""

import hashlib
import os
import socket
import sys
import subprocess
import time
from pathlib import Path
import tempfile
from playwright.sync_api import expect, sync_playwright
from dashboard_v3 import navigate
from dashboard_archive import ROOT

sys.path.insert(0, str(ROOT))
from tracing import new_id, Publisher


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def check(p, url, pub):
    errors, requests = [], []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("request", lambda r: requests.append(r.url))
    p.goto(url)
    expect(p.locator("#device option").last).to_contain_text("browser-fixture", timeout=12000)

    def measure(i):
        with pub.span(new_id(), "vision", "preprocess", i, attrs={"run": "isolated-hash"}):
            hashlib.sha256(bytes(32768)).digest()

    for i in range(5):
        measure(i)
    navigate(p, "latency")
    expect(p.locator(".score").last).to_contain_text("5", timeout=9000)
    p.locator("#pause").click()
    p.wait_for_timeout(750)
    for i in range(5, 13):
        measure(i)
    count = len([r for r in requests if "/api/profile?" in r])
    p.wait_for_timeout(2400)
    assert len([r for r in requests if "/api/profile?" in r]) == count
    expect(p.locator(".score").last).to_contain_text("5")
    p.locator("#pause").click()
    expect(p.locator(".score").last).to_contain_text("13", timeout=7000)
    p.locator(".latency-tabs button").last.click()
    expect(p.locator(".profile-view table").first).to_contain_text(pub.process, timeout=9500)
    expect(p.locator(".profile-view table").first).to_contain_text("13")
    expect(p.locator(".profile-view table").last).to_contain_text("预处理")
    expect(p.locator(".profile-view .score").last).to_contain_text("ms")
    assert len([r for r in requests if "/api/live" in r]) == 1, requests
    assert not errors, errors
    print("13 measured hash spans, paused window frozen, resumed, one SSE, no JS errors")


def run(check=check, policy=None):
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        http = port()
        name = "dash-" + new_id()
        cmd = [
            ROOT / "scripts/run",
            "local",
            "--port",
            http,
            "--telemetry-port",
            port(),
            "--device",
            "browser-fixture",
            "--db",
            Path(tmp) / "live.db",
        ]
        if policy:
            cmd += ["--latency-config", policy]
        proc = subprocess.Popen(cmd, env={**os.environ, "ROBOTSCOPE_TRACE": name})
        pub = Publisher(name)
        try:
            b = pw.chromium.launch()
            for _ in range(80):
                with socket.socket() as sock:
                    if not sock.connect_ex(("127.0.0.1", int(http))):
                        break
                time.sleep(0.1)
            page = b.new_page(viewport=dict(width=1600, height=1000))
            page.set_default_timeout(9000)
            check(page, "http://127.0.0.1:" + http, pub)
            b.close()
        finally:
            pub.close()
            proc.terminate()
            assert proc.wait(10) == 0


if __name__ == "__main__":
    run()
