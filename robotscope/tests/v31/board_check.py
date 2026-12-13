"""Use the original isolated ROS 2 experiment, with one authorized reader and fresh evidence."""

import contextlib
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time

from health import OUT, ROOT, WORK, capture, log, safe

sys.path.insert(0, str(ROOT / "audit"))
import base

base.OUT = OUT
import board
from base import get, read, save, table


@contextlib.contextmanager
def sampler(folder):
    sample = folder / "rknpu.json"
    with (folder / "source.jsonl").open("x") as f:
        p = subprocess.Popen(
            [sys.executable, ROOT / "scripts/rknpu_snapshot.py", sample, "--authorized-cat"],
            stdout=f,
        )
        try:
            for _ in range(50):
                if sample.is_file():
                    break
                if p.poll() != None:
                    raise RuntimeError("分核接口不可用")
                time.sleep(0.1)
            assert sample.is_file()
            os.environ["ROBOTSCOPE_RKNPU_SNAPSHOT"] = str(sample)
            # Reuse the same driver sample. Never open debugfs from a second reader.
            board.vendor = lambda field: json.loads(sample.read_text())["raw"]
            yield sample
        finally:
            p.terminate()
            p.wait(5)
            os.environ.pop("ROBOTSCOPE_RKNPU_SNAPSHOT", None)


def source(folder):
    return {
        r["mono_ms"]: r
        for r in map(json.loads, (folder / "source.jsonl").read_text().splitlines())
    }


def cross(folder, db, windows, raw, wire, dom, probes, snap, observed, sent):
    board_audit(db, windows, raw, wire, dom, probes, snap, observed, sent)
    with read(db) as c:
        records = [
            json.loads(r[0])
            for r in c.execute("select payload from records where kind='sample' order by seq")
        ]
        spans = [
            json.loads(r[0]) for r in c.execute("select payload from spans order by start_ns")
        ]
        incidents = c.execute("select count(*) from incidents").fetchone()[0]
    idx = {(s["stage"], s["sequence"]): s for s in spans}
    outputs = []
    for at, seq, ms, q, drop in observed:
        inf = idx.get(("inference", seq))
        wait = idx.get(("queue_wait", seq))
        root = idx.get(("local_e2e", seq))
        if not (inf and wait and root):
            continue
        ms2 = (inf["end_ns"] - inf["start_ns"]) / 1e6
        q2 = (wait["end_ns"] - wait["start_ns"]) / 1e6
        ok = (
            abs(ms - ms2) < 0.00500001
            and abs(q - q2) < 1e-6
            and abs(root["attributes"]["frame_drop_rate"] - drop / (drop + seq)) < 1e-9
        )
        outputs.append([seq, ms, ms2, q, q2, drop, ok])
    table("ros-output", "序号 独立订阅推理ms 跨度推理ms 独立排队ms 跨度排队ms 丢帧 一致", outputs)
    hits = {r["seq"]: r for r in snap}
    driver = source(folder)
    with (base.OUT / "driver-samples.jsonl").open("w") as f:
        for x in driver.values():
            f.write(json.dumps(x) + "\n")
    chain = []
    errors = []
    dom_stale = []
    for x in dom:
        if x[2] and x[0]:
            dom_stale.append([x[0], x[7], x[8], x[-1]])
    for r in records:
        seq = r["seq"]
        d = r["data"]
        hw = d["hardware"]
        n = hw["npu"]
        t = n.get("sample_mono_ms")
        packet = driver.get(t, {})
        txt = packet.get("raw", "")
        vals = [int(x) for x in re.findall(r"Core[01]:\s*(\d+)%", txt)]
        independent = sum(vals) / 2 if len(vals) == 2 else None
        v = get(d, "ros.vision./robot_vision/results") or {}
        views = [
            x
            for x in dom
            if x[0] == seq and x[1] and not x[2] and len(x) > 10 and x[6] not in ("—", "不可用")
        ]
        matched = [x for x in views if float(x[6]) == independent]
        # Rerender occurs on animation frame. Count every sampled stable value.
        view = views[-1][6] if views else None
        ok = (
            n.get("quality") == "valid"
            and n.get("vendor_core_load") == txt
            and n["load_pct"] == independent
            and n["max_core_pct"] == max(vals)
            and n["valid_cores"] == 2
            and n == get(wire.get(seq), "hardware.npu")
            and r == hits.get(seq)
            and len(matched) == len(views)
        )
        if not ok:
            errors.append([seq, n.get("quality"), len(views), len(matched)])
        phase = next((a for a, start, end, hz in windows if start <= d["mono_ms"] < end), "edge")
        chain.append(
            [
                seq,
                phase,
                t,
                n.get("age_ms"),
                txt,
                n.get("devfreq_raw"),
                *[(n.get("cores_pct") or {}).get(k) for k in ["Core0", "Core1"]],
                independent,
                get(wire.get(seq), "hardware.npu.load_pct"),
                n.get("load_pct"),
                get(hits.get(seq), "data.hardware.npu.load_pct"),
                view,
                n["hz"],
                v.get("input_fps"),
                v.get("detection_fps"),
                v.get("queue_wait_ms"),
                v.get("inference_ms"),
                max(x["celsius"] for x in hw["temperatures"]),
                d["system"]["cpu_pct"],
                d["agent"]["collect_ms"],
                ok,
            ]
        )
    table(
        "chain",
        "序号 阶段 驱动单调ms 时龄ms 分核原文 调频原文 Core0 Core1 独算均值 Agent SQLite API DOM Hz 输入FPS 处理FPS 队列ms 推理ms 最高温 CPU 采集ms 一致",
        chain,
    )
    table("stop", "序号 温度 吞吐 标记", dom_stale)
    data = {
        "samples": len(records),
        "wire": len([k for k in wire if type(k) == int]),
        "api": len(hits),
        "dom_samples": sum(x[12] != None for x in chain),
        "mismatch": errors,
        "stop_count": len(dom_stale),
        "stopped_clear": sum(x[1:3] == ["—", "—"] for x in dom_stale),
        "roots": sum(s["stage"] == "local_e2e" for s in spans),
        "spans": len(spans),
        "incidents": incidents,
        "published": len(sent),
        "subscribed": len(observed),
        "matched": len(outputs),
        "valid_outputs": sum(x[-1] for x in outputs),
        "mean_collect_ms": statistics.mean(x[-2] for x in chain),
    }
    save("board.json", data)
    print(data)
    assert (
        not errors
        and len(records) > 0
        and data["dom_samples"] > 0
        and data["stopped_clear"] == len(dom_stale) > 0
    )
    assert data["valid_outputs"] == len(outputs) > 0


board_audit = board.analyse


def main():
    log("vision-start")
    folder = WORK / "vision-run"
    folder.mkdir(mode=0o700)
    board.analyse = lambda *args: cross(folder, *args)
    with sampler(folder):
        original = board.poll

        def guarded(pid, raw, probes, stop):
            def monitor():
                while not stop.wait(1):
                    if not safe(capture()):
                        stop.set()

            threading.Thread(target=monitor, daemon=True).start()
            original(pid, raw, probes, stop)

        board.poll = guarded
        board.trial(folder)
    log("vision-end")


if __name__ == "__main__":
    main()
