"""Measure one visible overview window using a dedicated real 1 Hz Agent on localhost."""

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright
from dashboard_smoke import free_port


def resources(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (
        sum(map(int, fields[11:13])) / os.sysconf("SC_CLK_TCK"),
        int(fields[21]) * os.sysconf("SC_PAGE_SIZE") / 1048576,
    )


def children(pid):
    return subprocess.check_output(["ps", "--ppid", str(pid), "-o", "pid="], text=True).split()


def measure(module, seconds):
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        http, tcp = free_port(), free_port()
        while http == tcp:
            tcp = free_port()
        url = f"http://127.0.0.1:{http}"
        proc = subprocess.Popen(
            [
                module / "scripts/run",
                "local",
                "--device",
                "rk3576-ui-fixture",
                "--db",
                Path(temp) / "fixture.sqlite",
                "--port",
                str(http),
                "--telemetry-port",
                str(tcp),
            ],
            stdout=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(url + "/api/status", timeout=1):
                        break
                except OSError:
                    time.sleep(0.08)
            browser = pw.chromium.launch(args=["--disable-dev-shm-usage"])
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url, wait_until="domcontentloaded")
            expect(page.locator("footer")).to_contain_text("rk3576-ui-fixture", timeout=15000)
            page.wait_for_timeout(2500)
            cdp = page.context.new_cdp_session(page)
            cdp.send("Performance.enable")

            def metrics():
                return {
                    m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]
                }

            pids = {}
            for pid in children(proc.pid):
                if "robotscope-agen" in Path(f"/proc/{pid}/comm").read_text():
                    pids["agent"] = pid
                else:
                    pids["server"] = pid
                    pids["receiver"] = children(pid)[0]
            page.evaluate("""() => {window.removed=0;
              new MutationObserver(ms=>{for(const m of ms)for(const n of m.removedNodes)
                if(n.nodeType===1) window.removed+=1+n.querySelectorAll('*').length;
              }).observe(document.querySelector('#view'),{subtree:true,childList:true});}""")
            cdp.send("HeapProfiler.collectGarbage")
            start = time.monotonic()
            req = []
            page.on("request", lambda r: req.append(r.url.split("/api/")[-1].split("?")[0]))

            def storage():
                with urllib.request.urlopen(url + "/api/status") as resp:
                    return json.load(resp)["storage"]

            pre = storage()
            before, processes = metrics(), {k: resources(pid) for k, pid in pids.items()}
            page.wait_for_timeout(seconds * 1000)
            after, end = metrics(), {k: resources(pid) for k, pid in pids.items()}
            elapsed = time.monotonic() - start
            removed = page.evaluate("window.removed")
            cdp.send("HeapProfiler.collectGarbage")
            post = storage()
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(Path(temp) / "fixture.sqlite")) as db:
                bps, collect = db.execute(
                    "select sum(json_extract(payload,'$.wire_bytes'))*1000./(max(received_ms)-min(received_ms)),avg(json_extract(payload,'$.data.agent.collect_ms')) from records where kind='sample' and seq>1"
                ).fetchone()
            result = dict(
                http=req,
                commits=post["commits"] - pre["commits"],
                wire_Bps_est=round(bps, 2) if bps else None,
                collect_mean_ms=round(collect, 3) if collect is not None else None,
                seconds=round(elapsed, 3),
                renderer_task_ms=round((after["TaskDuration"] - before["TaskDuration"]) * 1000, 2),
                retained_js_mib=round(metrics()["JSHeapUsedSize"] / 1048576, 3),
                removed_elements=removed,
                layouts=after["LayoutCount"] - before["LayoutCount"],
                processes={
                    k: dict(
                        cpu_pct=round(100 * (end[k][0] - v[0]) / elapsed, 2),
                        rss_mib=round(end[k][1], 2),
                    )
                    for k, v in processes.items()
                },
            )
            browser.close()
            return result
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(10)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--module", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--seconds", type=int, default=12)
    options = p.parse_args()
    print(json.dumps(measure(options.module.resolve(), options.seconds)))
