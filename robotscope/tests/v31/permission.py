"""Read the real sysfs as the unprivileged Agent. Check expiry with an opt-in snapshot."""

import contextlib
import os
import subprocess
import sys
import tempfile
import time

from board_check import ROOT, WORK, board, read, sampler, save

# isort: split
from playwright.sync_api import expect, sync_playwright


def main():
    assert os.geteuid() != 0
    original = os.environ.pop("ROBOTSCOPE_RKNPU_SNAPSHOT", None)
    with tempfile.TemporaryDirectory(dir=WORK) as parent:
        folder = board.Path(parent)
        db = folder / "local.sqlite"
        target = board.port()
        http = board.port()
        url = "http://127.0.0.1:" + str(http)

        def start(stack, args):
            p = subprocess.Popen(args, stdout=subprocess.DEVNULL)

            def stop():
                if p.poll() is None:
                    p.terminate()
                    p.wait(10)

            stack.callback(stop)
            return p

        def agent(stack, device):
            return start(
                stack,
                [
                    WORK / "build/robotscope-agent",
                    "--port",
                    str(target),
                    "--interval-ms",
                    "500",
                    "--device",
                    device,
                ],
            )

        with contextlib.ExitStack() as stack:
            s = start(
                stack,
                [
                    sys.executable,
                    ROOT / "server/app.py",
                    "--db",
                    db,
                    "--port",
                    str(http),
                    "--telemetry-port",
                    str(target),
                    "--receiver",
                    WORK / "build/robotscope-receiver",
                ],
            )
            status = board.wait(url, s)
            p = agent(stack, "direct")
            time.sleep(2)

            def snapshot(device):
                rows = board.api(url, "window", device=device, session=status["session"])[
                    "records"
                ]
                assert rows
                n = rows[-1]["data"]["hardware"]["npu"]
                return {
                    k: n.get(k)
                    for k in (
                        "quality",
                        "reason",
                        "load_pct",
                        "hz",
                        "age_ms",
                        "ttl_ms",
                        "valid_cores",
                        "total_cores",
                    )
                }

            evidence = {"direct": snapshot("direct")}
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                page = b.new_page(viewport={"width": 1550, "height": 960})
                page.goto(url + "/#overview")
                if evidence["direct"]["quality"] == "permission_denied":
                    expect(page.locator(".kpi").nth(2)).to_contain_text("无权")
                    expect(page.locator(".kpi strong").nth(2)).to_have_text("不可用")
                else:
                    assert evidence["direct"]["quality"] == "valid"
                evidence["dom"] = page.locator(".kpi").nth(2).inner_text()
                b.close()
            p.terminate()
            p.wait(8)
            with sampler(folder):
                second = agent(stack, "mirror")
                time.sleep(2)
                evidence["mirror"] = snapshot("mirror")
                assert evidence["mirror"]["quality"] == "valid"
            time.sleep(2.1)
            evidence["expired"] = snapshot("mirror")
            assert (
                evidence["expired"]["quality"] == "stale"
                and evidence["expired"]["load_pct"] is None
            )
            assert evidence["expired"]["age_ms"] > evidence["expired"]["ttl_ms"] > 0
            if evidence["direct"]["quality"] == "permission_denied":
                assert evidence["direct"]["age_ms"] is None
            second.terminate()
            second.wait(8)
        with read(db) as c:
            assert c.execute("select count(distinct instance) from devices").fetchone()[0] == 2
        print(evidence)
        save("permission.json", evidence)
    if original:
        os.environ["ROBOTSCOPE_RKNPU_SNAPSHOT"] = original


if __name__ == "__main__":
    main()
