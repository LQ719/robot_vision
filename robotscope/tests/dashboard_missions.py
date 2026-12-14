"""Live dashboard on loopback. Publish small local archives while Chromium stays on the same page."""
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright
from dashboard_archive import ROOT

OLD = "completed-1796965368311312355-2418"
NEW = "completed-1797155528123502839-71068"
ARCHIVES = ROOT.parent / "ros2_ws/exploration_runs"


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def check(page, url, folder):
    errors, reads = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: reads.append(r.url) if "/api/mission?" in r.url else None)
    page.goto(url + "/#exploration")
    sel = page.get_by_role("combobox", name="任务归档")
    img = page.locator("figure.room-report img")
    expect(sel).to_have_value("@latest")

    def displayed(mid):
        expect(img).to_have_attribute("alt", "房间探索与物体统计原图 · " + mid, timeout=9000)
        img.evaluate("im => im.decode()")
        return img.get_attribute("src")

    def publish(mid, room=True):
        dest = folder / (mid + ".partial")
        dest.mkdir()
        for name in ["summary.yaml", "map.yaml", "map.pgm", "trajectory_modes.csv"]:
            shutil.copy2(ARCHIVES / mid / name, dest)
        if room:
            shutil.copy2(ARCHIVES / mid / "room-summary.png", dest)
        dest.rename(folder / mid)

    publish(OLD)
    displayed(OLD)
    page.locator("#pause").click()
    publish(NEW, room=False)
    page.wait_for_timeout(4300)
    displayed(OLD)
    page.locator("#pause").click()
    expect(page.locator("figure.room-report")).to_contain_text("未保存房间统计原图", timeout=9000)
    report = folder / NEW / "room-summary.png"
    shutil.copy2(ARCHIVES / NEW / report.name, report)
    first = displayed(NEW)
    shutil.copy2(ARCHIVES / OLD / report.name, report)
    expect(img).not_to_have_attribute("src", first, timeout=9000)
    assert page.request.get(url + displayed(NEW)).body() == (ARCHIVES / OLD / report.name).read_bytes()
    sel.select_option(OLD)
    displayed(OLD)
    report.touch()
    count = len(reads)
    page.wait_for_timeout(4500)
    displayed(OLD)
    assert len(reads) == count
    sel.select_option("@latest")
    displayed(NEW)
    assert not errors, errors
    print("Live follow, delayed PNG, same-ID replacement, pause, manual pin and resume OK")


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        folder = Path(tmp) / "tasks"
        folder.mkdir()
        http = port()
        proc = subprocess.Popen([
            ROOT / "scripts/run", "server", "--port", http, "--telemetry-port", port(),
            "--db", Path(tmp) / "live.sqlite", "--mission-root", folder,
        ])
        url = "http://127.0.0.1:" + http
        try:
            browser = pw.chromium.launch()
            for _ in range(100):
                try:
                    with urllib.request.urlopen(url + "/api/status", timeout=2):
                        break
                except OSError:
                    time.sleep(0.1)
            check(browser.new_page(viewport={"width": 1600, "height": 1050}), url, folder)
            browser.close()
        finally:
            proc.terminate()
            assert proc.wait(10) == 0


if __name__ == "__main__":
    main()
