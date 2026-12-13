"""Isolated RK3576 audit. Fixed file input only, no motion, no config changes.
Run from robotscope with AU pointing at a private working directory with build/.
"""

import contextlib
import os
import re
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

from base import ROOT, TMP, Path, get, json, pct, sqlite3, table
from driver import vendor
from service import api, port, wait

sys.path.insert(0, str(ROOT.parent))
MONO = lambda: time.monotonic_ns() / 1e6


def tee(client, target, wire):
    # Observe only the locally launched Agent's RSCP output on loopback.
    with client, socket.create_connection(("127.0.0.1", target)) as remote:

        def back():
            try:
                while data := remote.recv(65536):
                    client.sendall(data)
            except OSError:
                pass

        threading.Thread(target=back, daemon=True).start()
        buf = b""
        try:
            while data := client.recv(65536):
                remote.sendall(data)
                buf += data
                while len(buf) >= 20:
                    magic, ver, k, n, seq = struct.unpack("!IHHIQ", buf[:20])
                    assert magic == 0x52534350 and ver == 1
                    if len(buf) < n + 20:
                        break
                    body, buf = buf[20 : n + 20], buf[n + 20 :]
                    if k == 1:
                        wire["hello"] = json.loads(body)
                    if k == 2:
                        wire[seq] = json.loads(
                            zlib.decompress(body[1:]) if body[:1] == b"\0" else body
                        )
        except OSError:
            pass


def serve(s, target, wire):
    try:
        while True:
            threading.Thread(
                target=tee, args=(s.accept()[0], target, wire), daemon=True
            ).start()
    except OSError:
        pass


def slurp(p):
    try:
        return Path(p).read_text().strip()
    except OSError:
        return ""


def poll(pid, raw, probes, stop):
    npu = next(Path("/sys/class/devfreq").glob("*npu"))
    gpu = next(Path("/sys/class/devfreq").glob("*gpu"))
    while not stop.is_set():
        now = MONO()
        cores = vendor("load")
        vals = [int(x) for x in re.findall(r"Core\d+:\s*(\d+)%", cores)]
        temps = {
            slurp(p / "type"): int(slurp(p / "temp"))
            for p in Path("/sys/class/thermal").glob("thermal_zone*")
        }
        cpu = {
            l.split()[0]: list(map(int, l.split()[1:9]))
            for l in slurp("/proc/stat").splitlines()
            if l.startswith("cpu")
        }
        mem = {
            l.split(":")[0]: int(l.split()[1]) * 1024
            for l in slurp("/proc/meminfo").splitlines()
            if len(l.split()) > 1
        }
        proc = slurp("/proc/" + str(pid) + "/stat").rpartition(") ")[-1].split()
        stat = os.statvfs("/")
        net = {
            l.split(":")[0].strip(): [int(l.split(":")[1].split()[j]) for j in [0, 8]]
            for l in slurp("/proc/net/dev").splitlines()[2:]
        }
        disk = {
            l.split()[2]: [int(l.split()[j]) * 512 for j in (5, 9)]
            for l in slurp("/proc/diskstats").splitlines()
            if len(l.split()) >= 10
        }
        hz = slurp(npu / "cur_freq")
        raw.append(
            [
                now,
                slurp(npu / "load"),
                hz,
                *((vals + [None, None])[:2]),
                slurp(gpu / "load"),
                slurp(gpu / "cur_freq"),
                max(temps.values()) / 1000,
                round(MONO() - now, 3),
            ]
        )
        probes.append(
            dict(
                t=now,
                cpu=cpu,
                mem=mem,
                proc=proc,
                net=net,
                disk=disk,
                temps=temps,
                fs=(stat.f_blocks * stat.f_frsize, stat.f_bavail * stat.f_frsize),
                freq=[
                    int(slurp(p / "cpufreq/scaling_cur_freq") or 0)
                    for p in sorted(Path("/sys/devices/system/cpu").glob("cpu[0-9]"))
                ],
            )
        )
        if max(temps.values()) >= 78000:
            stop.set()
        stop.wait(0.19)


def render(url, stop, dom):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": 1480, "height": 930})
        page.goto(url + "/#overview")
        page.wait_for_selector(".kpi strong", timeout=16000)
        while not stop.is_set():
            s = page.evaluate("""async()=>{const m=await import('/core/store.js'), c=m.context();return [c.last?.seq,c.live,c.stale,c.age,
             ...Array.from(document.querySelectorAll('.kpi strong'),e=>e.innerText),document.getElementById('fresh').innerText]}""")
            dom.append(s)
            stop.wait(0.46)
        b.close()


def trial(folder):
    os.environ.update(
        ROS_DOMAIN_ID="184",
        ROS_LOCALHOST_ONLY="1",
        ROBOTSCOPE_TRACE="rs-audit-" + str(os.getpid()),
        VISION_PYTHON=sys.executable,
    )
    import cv2
    import rclpy
    from sensor_msgs.msg import Image
    from std_msgs.msg import String
    from vision.rosio import SENSOR_QOS
    from vision.settings import DEFAULT_CONFIG, config

    cfg = config(DEFAULT_CONFIG)
    cfg.update(
        backend="npu",
        max_fps=30,
        camera_topic="/robotscope_audit/camera",
        session_root=str(folder / "frames"),
        manifest=str(cfg["manifest"]),
    )
    (folder / "cfg.json").write_text(json.dumps(cfg, default=str))
    rgb = cv2.imread(str(ROOT.parent / "assets/meeting.jpg"))
    h, w = rgb.shape[:2]
    msg = Image(height=h, width=w, encoding="bgr8", step=w * 3, data=rgb.tobytes())
    msg.header.frame_id = "audit_camera"
    http = port()
    tc = port()
    while tc == http:
        tc = port()
    url = "http://127.0.0.1:" + str(http)
    db = folder / "live.sqlite"
    raw = []
    probes = []
    dom = []
    wire = {}
    observed = []
    windows = []
    snap = []
    sent = []
    with contextlib.ExitStack() as stack:

        def launch(name, cmd):
            f = stack.enter_context((folder / (name + ".log")).open("w"))
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT)

            def close():
                if p.poll() == None:
                    p.terminate()
                    try:
                        p.wait(12)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()

            stack.callback(close)
            return p

        rclpy.init()
        stack.callback(rclpy.try_shutdown)
        node = rclpy.create_node("robotscope_board_auditor")
        stack.callback(node.destroy_node)
        if node.get_node_names() != ["robotscope_board_auditor"]:
            raise RuntimeError("isolated domain occupied")
        cam = node.create_publisher(Image, cfg["camera_topic"], SENSOR_QOS)

        def receive(x):
            t = MONO()
            m = json.loads(x.data)
            observed.append(
                [
                    t,
                    m.get("sequence"),
                    m["metrics"]["inference_ms"],
                    m["metrics"]["queue_wait_ms"],
                    m["metrics"]["local_dropped"],
                ]
            )

        node.create_subscription(String, cfg["results_topic"], receive, 16)
        board = launch(
            "detector",
            [ROOT.parent / "scripts/start-board", "--config", folder / "cfg.json"],
        )
        observer = launch(
            "observer",
            [
                sys.executable,
                ROOT / "adapters/ros2/adapter.py",
                "--output",
                folder / "ros.json",
            ],
        )
        server = launch(
            "service",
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
                TMP / "build/robotscope-receiver",
            ],
        )
        status = wait(url, server)
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        threading.Thread(target=serve, args=(listener, tc, wire), daemon=True).start()
        agent = launch(
            "agent",
            [
                TMP / "build/robotscope-agent",
                "--port",
                str(listener.getsockname()[1]),
                "--device",
                "audit-board",
                "--pid",
                str(board.pid),
                "--ros-file",
                folder / "ros.json",
            ],
        )
        stop = threading.Event()
        poller = threading.Thread(
            target=poll, args=(board.pid, raw, probes, stop), daemon=True
        )
        viewer = threading.Thread(target=render, args=(url, stop, dom), daemon=True)
        poller.start()
        viewer.start()

        def end():
            stop.set()
            viewer.join(12)
            poller.join(3)

        stack.callback(end)
        for name, hz, seconds in [
            ("idle", 0, 8),
            ("low", 2, 8),
            ("normal", 8, 9),
            ("high_input", 20, 10),
            ("stopped", 0, 8),
        ]:
            begin = due = MONO()
            print(name, flush=True)
            while MONO() - begin < seconds * 1000:
                if stop.is_set() or any(
                    p.poll() != None for p in (server, agent, board, observer)
                ):
                    raise RuntimeError("test interrupted")
                if hz and MONO() >= due:
                    msg.header.stamp = node.get_clock().now().to_msg()
                    cam.publish(msg)
                    sent.append(MONO())
                    due = sent[-1] + 1000 / hz
                rclpy.spin_once(node, timeout_sec=0.004)
            windows.append((name, begin, MONO(), hz))
            snap.extend(
                api(url, "window", session=status["session"], limit=90)["records"]
            )
        agent.terminate()
        agent.wait(8)
        until = MONO() + 4400
        while MONO() < until:
            rclpy.spin_once(node, timeout_sec=0.1)
        snap.extend(api(url, "window", session=status["session"], limit=96)["records"])
    analyse(db, windows, raw, wire, dom, probes, snap, observed, sent)


def analyse(db, windows, raw, wire, dom, probes, snap, observed, sent):
    with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as con:
        records = [
            json.loads(x[0])
            for x in con.execute(
                "select payload from records where kind='sample' order by seq"
            )
        ]
        roots = [
            json.loads(x[0])
            for x in con.execute(
                "select payload from spans where pipeline='vision' and json_extract(payload,'$.stage')='local_e2e'"
            )
        ]
    byseq = {r["seq"]: r for r in snap}
    snap_dom = {
        s[0]: s for s in dom if s[0] and not s[2] and len(s) > 10 and s[6] != "—"
    }

    def nearest(t):
        return min(range(len(raw)), key=lambda i: abs(raw[i][0] - t))

    def phase(t):
        return next((n for n, a, b, hz in windows if a <= t < b), "edge")

    counts = []
    hw = []
    phases = []
    prev = None
    for r in records:
        seq = r["seq"]
        d = r["data"]
        t = d["mono_ms"]
        i = nearest(t)
        a = raw[i]
        s = d["system"]
        f = probes[i]
        npu = d["hardware"]["npu"]
        v = get(d, "ros.vision./robot_vision/results") or {}
        row = snap_dom.get(seq, [None] * 11)
        counts.append(
            [
                seq,
                phase(t),
                t,
                round(a[0] - t, 3),
                *a[1:5],
                get(wire.get(seq), "hardware.npu.load_pct"),
                npu["load_pct"],
                get(byseq.get(seq), "data.hardware.npu.load_pct"),
                row[6],
                npu["hz"],
                d["hardware"]["gpu"]["load_pct"],
                v.get("inference_ms"),
                v.get("queue_wait_ms"),
                v.get("local_dropped"),
                get(d, "ros.rates./robot_vision/results.timeout"),
                row[4],
                row[5],
                row[7],
                d["system"]["cpu_pct"],
                d["system"]["mem_pct"],
                max(x["celsius"] for x in d["hardware"]["temperatures"]),
            ]
        )

        def check(k, x, y):
            hw.append(
                [
                    seq,
                    k,
                    x,
                    y,
                    round(x - y, 7)
                    if type(x) in (int, float) and type(y) in (int, float)
                    else None,
                ]
            )

        for k, n in [
            ("mem_total", "MemTotal"),
            ("mem_available", "MemAvailable"),
            ("buffers", "Buffers"),
            ("cached", "Cached"),
            ("swap_free", "SwapFree"),
            ("swap_total", "SwapTotal"),
        ]:
            check(k, s[k], f["mem"][n])
        for j, k in enumerate(["total", "available"]):
            check("fs." + k, s["filesystem"][k], f["fs"][j])
        for core in s["cores"]:
            check(core["name"] + ".khz", core["khz"], f["freq"][int(core["name"][3:])])
        for x in d["hardware"]["temperatures"]:
            check(x["zone"], x["celsius"], f["temps"][x["zone"]] / 1000)
        for typ, kinds, items in [
            ("net", ["rx_bytes", "tx_bytes"], d["network"]["interfaces"]),
            ("disk", ["read_bytes", "write_bytes"], s["disks"]),
        ]:
            for x in items:
                if x["name"] in f[typ]:
                    for j, k in enumerate(kinds):
                        check(x["name"] + "." + k, x[k], f[typ][x["name"]][j])
        proc = next(
            (p for p in d["processes"] if p.get("name") != "robotscope-agen"), None
        )
        if proc and len(f["proc"]) >= 22:
            for k, j, rhs in [
                ("rss", 21, os.sysconf("SC_PAGE_SIZE")),
                ("threads", 17, 1),
                ("vsize", 20, 1),
                ("start_ticks", 19, 1),
                ("minor_faults", 7, 1),
                ("major_faults", 9, 1),
            ]:
                check("process." + k, proc[k], int(f["proc"][j]) * rhs)
        if prev:
            for name, val in f["cpu"].items():
                changes = [a - b for a, b in zip(val, prev["cpu"][name])]
                if sum(changes) > 0:
                    true = 100 * (1 - sum(changes[3:5]) / sum(changes))
                    check(
                        name + ".pct",
                        s["cpu_pct"]
                        if name == "cpu"
                        else s["cores"][int(name[3:])]["pct"],
                        true,
                    )
            if proc and f["proc"] and prev["proc"]:
                rate = lambda probe: sum(map(int, probe["proc"][11:13]))
                check(
                    "process.cpu_pct",
                    proc.get("cpu_pct"),
                    100000
                    * (rate(f) - rate(prev))
                    / (f["t"] - prev["t"])
                    / os.sysconf("SC_CLK_TCK"),
                )
        prev = f
    for n, lo, hi, hz in windows:
        pts = [x for x in raw if lo <= x[0] < hi]
        valid = [x for x in pts if x[3] != None and x[4] != None]
        seen = [x for x in observed if lo <= x[0] < hi]

        def summary(j):
            return (
                [
                    round(statistics.mean(x[j] for x in valid), 3),
                    max(x[j] for x in valid),
                ]
                if valid
                else [None, None]
            )

        tasks = [x for x in roots if lo <= x["start_ns"] / 1e6 < hi]
        phases.append(
            [
                n,
                hz,
                round((hi - lo) / 1000, 3),
                sum(lo <= x < hi for x in sent),
                len(seen),
                len(tasks),
                len(pts),
                len(valid),
                *summary(3),
                *summary(4),
                len([x for x in pts if x[1].startswith("100@")]),
                pct([x[2] for x in seen], 50),
                pct([x[3] for x in seen], 95),
                max(x[7] for x in pts),
            ]
        )
    table(
        "board-phases",
        "阶段 目标输入Hz 秒 发布 结果订阅 视觉根段 原始读数 分核有效 Core0均值 Core0最大 Core1均值 Core1最大 devfreq100次数 推理P50ms 排队P95ms 最高温度",
        phases,
    )
    table(
        "board-chain",
        "序号 阶段 mono_ms 近邻偏差ms driver_load cur_freq Core0 Core1 Agent SQLite API DOM NPU频率 GPU负载 推理ms 排队ms 历史累计跳帧 结果超时 DOM_CPU DOM_MEM DOM_TEMP CPU MEM TEMP",
        counts,
    )
    table(
        "board-raw",
        "阶段 mono_ms NPU原文 Hz Core0 Core1 GPU原文 GPU频率 最热温区 读取跨度ms",
        [[phase(x[0]), *x] for x in raw],
    )
    table("board-check", "序号 字段 Agent 独立近邻 差值", hw)
    table("board-ui", "序号 实时模式 过期 年龄ms CPU 内存 NPU 温度 吞吐 RTT 状态", dom)
    table("board-output", "mono_ms 结果序号 推理ms 排队ms 累计丢帧", observed)
    print(phases, sum(type(x) == int for x in wire), len(records), len(dom), flush=True)


if __name__ == "__main__":
    folder = Path(tempfile.mkdtemp(dir=TMP, prefix="trial-"))
    print("private trial directory", folder, flush=True)
    trial(folder)
