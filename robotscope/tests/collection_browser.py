"""Optional Chromium check against a closed, explicitly labeled ROS fixture session."""

from dashboard_v3 import navigate

import argparse
from pathlib import Path
import socket
import subprocess
import time
import urllib.request
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


def check(folder):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(
        [
            ROOT / "scripts/run",
            "history",
            "--db",
            folder / "telemetry/history.sqlite",
            "--collection-root",
            folder.parent.parent,
            "--port",
            str(port),
            "--enable-replay",
        ]
    )
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                with urllib.request.urlopen(url + "/api/status", timeout=1):
                    break
            except OSError:
                time.sleep(0.05)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--disable-dev-shm-usage"])
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url, wait_until="domcontentloaded")
            navigate(page, "collection")
            expect(page.get_by_text("隔离测试", exact=True)).to_be_visible()
            expect(page.get_by_text("/scan", exact=True)).to_be_visible()
            expect(page.get_by_text("有效样本", exact=False).first).to_be_visible()
            expect(page.get_by_role("button", name="载入并暂停", exact=True)).to_be_enabled()
            assert page.locator("#view canvas").count() == 2
            assert not errors, errors
            browser.close()
            print(
                "Chromium: capture sessions, source label, native scan counts, dataset, radar/trajectory, isolated replay entry passed"
            )
    finally:
        proc.terminate()
        proc.wait(8)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    check(p.parse_args().folder.resolve())
