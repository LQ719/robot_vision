"""Loopback-only stability run, bounded workload. Preserve failed runs."""

import contextlib
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
from board_check import (
    OUT,
    ROOT,
    WORK,
    board,
    capture,
    log,
    read,
    safe,
    sampler,
    save,
    source,
    table,
)

# isort: split
from base import pct
from playwright.sync_api import sync_playwright
from rknnlite.api import RKNNLite
from vision.detector import Detector, letterbox
from vision.settings import config

now = board.MONO
pid = os.getpid()
hz = os.sysconf("SC_CLK_TCK")


def ticks(p):
    f = Path("/proc", str(p), "stat").read_text().rpartition(") ")[-1].split()
    return int(f[11]) + int(f[12])


def run(folder):
    log("stability-start")
    folder.mkdir(mode=0o700)
    db = folder / "live.sqlite"
    model = Detector(config())
    rgb = cv2.cvtColor(cv2.imread(str(ROOT.parent / "assets/meeting.jpg")), cv2.COLOR_BGR2RGB)
    image, _ = letterbox(rgb, model.size, model.spec["pad_rgb"])
    model.close()
    stats = []
    calls = []
    wire = {}
    dom = []
    probes = []
    windows = []
    samples = []
    shots = []
    with sampler(folder), contextlib.ExitStack() as stack:

        def launch(name, args):
            f = stack.enter_context((folder / (name + ".log")).open("x"))
            p = subprocess.Popen(args, stdout=f, stderr=f)

            def close():
                if p.poll() is None:
                    p.terminate()
                    p.wait(12)

            stack.callback(close)
            return p

        http = board.port()
        tc = board.port()
        url = f"http://127.0.0.1:{http}"
        server = launch(
            "server",
            [
                sys.executable,
                ROOT / "server/app.py",
                "--db",
                db,
                "--port",
                str(http),
                "--telemetry-port",
                str(tc),
                "--receiver",
                WORK / "build/robotscope-receiver",
            ],
        )
        status = board.wait(url, server)
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        links = []
        offline = threading.Event()

        def accept():
            try:
                while True:
                    c = listener.accept()[0]
                    if offline.is_set():
                        c.close()
                        continue
                    links.append(c)
                    threading.Thread(target=board.tee, args=(c, tc, wire), daemon=True).start()
            except OSError:
                pass

        threading.Thread(target=accept, daemon=True).start()
        agent = launch(
            "agent",
            [
                WORK / "build/robotscope-agent",
                "--port",
                str(listener.getsockname()[1]),
                "--device",
                "rk3576-stability",
                "--pid",
                str(pid),
                "--interval-ms",
                "500",
            ],
        )
        stop = threading.Event()

        def guard():
            while not stop.is_set():
                s = capture()
                if not safe(s):
                    stop.set()
                    return
                stats.append(
                    [
                        now(),
                        s["mem_kib"]["MemAvailable"],
                        max(s["zones_c"].values()),
                        ticks(agent.pid),
                        int(
                            re.search(
                                r"VmRSS:\s+(\d+)", Path(f"/proc/{agent.pid}/status").read_text()
                            )[1]
                        ),
                    ]
                )
                stop.wait(0.98)

        def probe():
            while not stop.is_set():
                cpu = [
                    list(map(int, x.split()[1:9]))
                    for x in Path("/proc/stat").read_text().splitlines()
                    if re.fullmatch("cpu[0-9]+", x.split()[0])
                ]
                net = list(
                    map(
                        int,
                        next(
                            x for x in Path("/proc/net/dev").read_text().splitlines() if "lo:" in x
                        )
                        .split(":")[1]
                        .split(),
                    )
                )
                probes.append((now(), cpu, ticks(pid), ticks(f"{pid}/task/{pid}"), net))
                stop.wait(0.05)

        for f in guard, probe:
            threading.Thread(target=f, daemon=True).start()
        stack.callback(stop.set)
        b = stack.enter_context(sync_playwright()).chromium.launch()
        stack.callback(b.close)
        page = b.new_page(viewport={"width": 1600, "height": 1050})
        page.goto(url + "/#overview")
        page.wait_for_selector(".kpi strong", timeout=16000)
        js = """async()=>{const c=document.getElementById('view').dataset;return [Number(c.sampleSeq),c.quality!=='valid',...Array.from(document.querySelectorAll('.kpi strong'),e=>e.innerText),document.getElementById('fresh').innerText]}"""
        udp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        udp.bind(("127.0.0.1", 0))
        udp.settimeout(0.3)
        count = 0
        due = 0
        for label, seconds, mask in [
            ("idle", 8, None),
            ("core0", 9, RKNNLite.NPU_CORE_0),
            ("drain", 6, None),
            ("core1", 9, RKNNLite.NPU_CORE_1),
            ("cool", 7, None),
            ("cpu_udp", 7, None),
            ("before", 9, None),
            ("cut", 5, None),
            ("recover", 35, None),
        ]:
            if label == "cut":
                offline.set()
                links[-1].shutdown(socket.SHUT_RDWR)
            else:
                offline.clear()
            engine = None
            if mask is not None:
                engine = RKNNLite()
                assert engine.load_rknn(str(model.model)) == 0
                assert engine.init_runtime(core_mask=mask) == 0
            start = now()
            try:
                while now() - start < seconds * 1000:
                    if stop.is_set() or agent.poll() is not None or server.poll() is not None:
                        raise RuntimeError("guard stopped trial")
                    if engine:
                        t = now()
                        out = engine.inference(inputs=[image[None]], data_format=["nhwc"])
                        assert out is not None
                        calls.append([label, t, now()])
                    elif label == "cpu_udp":
                        sum(range(250000))
                        udp.sendto(bytes(1024), udp.getsockname())
                        assert len(udp.recv(1200)) == 1024
                        count += 1
                    else:
                        time.sleep(0.08)
                    if now() > due:
                        d = page.evaluate(js)
                        dom.append([label, *d])
                        due = now() + 320
                        if (
                            label in ("core1", "cut", "recover")
                            and label not in shots
                            and now() - start > 3700
                        ):
                            page.screenshot(path=OUT / (label + ".png"))
                            shots.append(label)
            finally:
                if engine:
                    engine.release()
            windows.append([label, start, now()])
            print(label, len(calls), len(wire), dom[-1], flush=True)
        stop.set()
        agent.terminate()
        agent.wait(8)
        time.sleep(0.4)
        cursor = {}
        while True:
            page_data = board.api(url, "window", session=status["session"], limit=96, **cursor)
            segment = page_data["records"]
            samples.extend(segment)
            if not page_data["more_before"]:
                break
            cursor = {"at": segment[0]["received_ms"], "anchor_id": segment[0]["id"] - 1}
    (folder / "observations.json").write_text(
        json.dumps(
            [stats, calls, wire, dom, probes, windows, samples, count, len(links), model.sha]
        )
    )
    log("stability-end")
    analyse(folder)


def analyse(folder):
    db = folder / "live.sqlite"
    stats, calls, wire, dom, probes, windows, samples, count, nlinks, sha = json.loads(
        (folder / "observations.json").read_text()
    )
    wire = {int(k): v for k, v in wire.items() if k.isdigit()}
    table("stability-health", "mono_ms 可用KiB 最高温 Agent时钟滴答 RSS_KiB", stats)
    table("stability-ui", "阶段 序号 失效 CPU 内存 NPU 温度 网络 RTT 标记", dom)
    table("continuous", "分配 开始ms 结束ms", calls)
    driver = source(folder)
    with read(db) as c:
        rows = [
            json.loads(x[0])
            for x in c.execute("select payload from records where kind='sample' order by seq")
        ]
    hits = {x["seq"]: x for x in samples if x["kind"] == "sample"}
    chain = []
    checks = []
    diffs = {}
    neterrors = []
    last = None
    for x in rows:
        seq = x["seq"]
        d = x["data"]
        n = d["hardware"]["npu"]
        t = d["mono_ms"]
        label = next((l for l, a, b in windows if a <= t < b), "edge")
        packet = driver.get(n["sample_mono_ms"], {})
        raw = packet.get("raw", "")
        vals = [int(k) for k in re.findall(r"Core[01]:\s*(\d+)%", raw)]
        vals = (vals + [None, None])[:2]
        avg = sum(vals) / 2 if None not in vals else None
        views = [y[5] for y in dom if y[1] == seq and not y[2] and y[5] not in ("不可用", "—")]
        ok = (
            avg is not None
            and n["load_pct"] == avg
            and raw == n["vendor_core_load"]
            and wire[seq]["hardware"]["npu"] == n
            and hits.get(seq) == x
            and all(float(y) == avg for y in views)
        )
        chain.append(
            [
                label,
                seq,
                t,
                raw,
                *vals,
                n["devfreq_raw"],
                n["hz"],
                avg,
                wire[seq]["hardware"]["npu"]["load_pct"],
                n["load_pct"],
                hits[seq]["data"]["hardware"]["npu"]["load_pct"],
                views[-1] if views else None,
                d["agent"]["collect_ms"],
                d["agent"]["reconnects"],
                ok,
            ]
        )
        p = min(probes, key=lambda r: abs(r[0] - t))
        observed_pid = d["metadata"]["pids"][0]
        proc = next(a for a in d["processes"] if a["pid"] == observed_pid)
        thread = next((a for a in proc["tasks"] if a["tid"] == observed_pid), {})
        net = next(k for k in d["network"]["interfaces"] if k["name"] == "lo")
        if last and x["seq"] == last[0] + 1:
            _, q, ot, on = last

            def compare(key, v, ref, label=label, seq=seq):
                if v is not None and ref is not None:
                    checks.append([label, seq, key, v, ref, abs(v - ref)])
                    diffs.setdefault(key, []).append(abs(v - ref))

            for k, a in enumerate(d["system"]["cores"]):
                delta = [v - z for v, z in zip(p[1][k], q[1][k])]
                if sum(delta):
                    compare(a["name"], a["pct"], 100 * (1 - sum(delta[3:5]) / sum(delta)))
            for i, name, value in [
                (2, "process", proc["cpu_pct"]),
                (3, "main_thread", thread.get("cpu_pct")),
            ]:
                compare(name, value, 100000 * (p[i] - q[i]) / hz / (p[0] - q[0]))
            for name, ind in [("rx", 0), ("tx", 8)]:
                f = name + "_bytes"
                compare(name + "_drops", net[name + "_drops"], p[4][ind + 3])
                compare(
                    name + "_Bps",
                    net[name + "_Bps"],
                    1000 * (p[4][ind] - q[4][ind]) / (p[0] - q[0]),
                )
                if net[name + "_Bps"] != None:
                    neterrors.append(abs(net[name + "_Bps"] - 1000 * (net[f] - on[f]) / (t - ot)))
        last = (seq, p, t, net)
    table(
        "stability-chain",
        "阶段 序号 mono_ms 驱动 Core0 Core1 调频原文 Hz 独算均值 Agent SQLite API DOM 采集ms 重连 一致",
        chain,
    )
    table("stability-probe", "阶段 序号 字段 采集 近邻独算 绝对差", checks)
    ms = stats[-1][0] - stats[0][0]
    cost = [a[13] for a in chain]
    missing = rows[-1]["seq"] - rows[0]["seq"] + 1 - len(rows)
    result = {
        "elapsed_s": ms / 1000,
        "samples": len(rows),
        "missing": missing,
        "loss": missing / (missing + len(rows)),
        "valid": sum(x[-1] for x in chain),
        "dom_samples": sum(x[12] != None for x in chain),
        "errors": [x[1] for x in chain if not x[-1]],
        "model_sha256": sha,
        "udp_echo": count,
        "connections": nlinks,
        "max_reconnects": max(x[14] for x in chain),
        "cut_clear": sum(y[0] == "cut" and y[2] and y[6:8] == ["—", "—"] for y in dom),
        "recovered": sum(y[0] == "recover" and not y[2] for y in dom),
        "max_rss_kib": max(a[-1] for a in stats),
        "agent_cpu_one_core_pct": 100000 * (stats[-1][3] - stats[0][3]) / hz / ms,
        "mean_collect_ms": statistics.mean(cost),
        "p95_collect_ms": pct(cost, 95),
        "peak_c": max(a[2] for a in stats),
        "min_available_kib": min(a[1] for a in stats),
        "phases": {
            l: {
                "samples": len(g),
                "calls": sum(y[0] == l for y in calls),
                "max0": max(x[4] for x in g),
                "max1": max(x[5] for x in g),
            }
            for l, a, b in windows
            if (g := [r for r in chain if r[0] == l])
        },
        "median_abs_errors": {k: statistics.median(a) for k, a in diffs.items()},
        "rate_recalc_max_error": max(neterrors),
    }
    save("stability.json", result)
    print(result)
    assert (
        result["cut_clear"]
        and result["recovered"]
        and result["max_reconnects"]
        and not result["errors"]
    )


if __name__ == "__main__":
    run(WORK / "stability-render")
