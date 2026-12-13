#!/usr/bin/env python3
"""Compare two isolated workloads. Never publishes ROS messages or changes host network settings."""

import argparse
import concurrent.futures
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import heapq
import json
import os
from pathlib import Path
import platform
import queue
import resource
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]
from feedback import Stop
from metrics import summarize

CASES = {
    "queue": ("FIFO 与最新帧", "排队至处理完成", "有界 FIFO", "仅最新帧"),
    "monitor": ("监控开关", "视觉到结果生成", "关闭监控", "开启监控"),
    "sampling": ("Agent 采样频率", "采集耗时", "常规周期", "短周期"),
    "async": ("同步与异步", "提交到处理完成", "同步", "单工作线程"),
    "affinity": ("CPU 亲和性", "单次哈希耗时", "继承亲和性", "单核绑定"),
    "pressure": ("CPU 竞争", "控制任务响应", "空载", "同核计算竞争"),
    "planning": ("规划竞争", "控制任务响应", "空载", "同进程网格搜索"),
    "network": ("本机网络延时注入", "回环数据报收发", "直接收发", "接收前延迟"),
    "stop": ("仿真停车响应", "命令至持续零速", "基准减速度", "对照减速度"),
    "backend": ("CPU 与 NPU 推理", "模型调用耗时", "CPU", "NPU"),
    "copy": ("图像拷贝", "访问图像缓冲区", "复制", "共享只读视图"),
}
now = time.perf_counter_ns


def wait(t):
    left = (t - now()) / 1e9
    if left > 0:
        time.sleep(left)


def worker(a, b):
    n = a.samples
    period = round(a.period_ms * 1e6)
    data = bytearray(640 * 480 * 3)
    kind = a.case
    result = []
    extras = {}
    begin = now()
    cpu = time.process_time()

    def save(i, t, **kw):
        result.append(dict(i=i, ms=(now() - t) / 1e6, **kw))

    if kind == "queue":
        q = queue.Queue(1 if b else 8)

        def consume():
            while True:
                item = q.get()
                if item is None:
                    return
                i, t = item
                wait(now() + round(a.work_ms * 1e6))
                save(i, t)

        thread = threading.Thread(target=consume)
        thread.start()
        try:
            base = now()
            for i in range(n):
                wait(base + i * period)
                item = (i, now())
                try:
                    q.put_nowait(item)
                except queue.Full:
                    if b:
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            pass
                        q.put_nowait(item)
        finally:
            q.put(None)
            thread.join()
        extras.update(frame_drop_rate=(n - len(result)) / n, capacity=q.maxsize)
    elif kind == "async":

        def digest(i, t):
            hashlib.sha256(data).digest()
            save(i, t)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            jobs = []
            for i in range(n):
                t = now()
                if b:
                    jobs.append(pool.submit(digest, i, t))
                else:
                    digest(i, t)
            for job in jobs:
                job.result()
    elif kind in ("copy", "affinity"):
        if kind == "affinity" and b:
            os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
        for i in range(n):
            t = now()
            if kind == "copy":
                image = memoryview(data).toreadonly() if b else bytes(data)
                assert image[0] == data[0] and len(image) == len(data)
                del image
            else:
                hashlib.sha256(data).digest()
            save(i, t)
    elif kind == "network":
        with (
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rx,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx,
        ):
            rx.bind(("127.0.0.1", 0))
            rx.settimeout(2)
            for i in range(n):
                msg = i.to_bytes(4, "little") + bytes(1024)
                t = now()
                tx.sendto(msg, rx.getsockname())
                if b:
                    time.sleep(a.delay_ms / 1000)
                assert rx.recv(2048) == msg
                save(i, t)
            extras["payload_bytes"] = len(msg) * n
    elif kind == "stop":
        decel = a.deceleration * (1.25 if b else 1)
        extras.update(
            linear_limit_mps=0.01,
            angular_limit_radps=0.02,
            hold_ms=100,
            deceleration_mps2=decel,
            step_ms=10,
        )
        for i in range(n):
            token = str(i)
            stop = Stop(token, 0, "simulation", 0.01, 0.02, 100000000, 20000000)
            initial = 0.25 + 0.01 * (i % 10)
            at = 0
            while stop.confirmed_ns is None and at < 60000000000:
                at += 10000000
                stop.observe(token, at, max(0, initial - decel * at / 1e9), 0, True)
            result.append(
                dict(
                    i=i,
                    ms=stop.confirmed_ns / 1e6 if stop.confirmed_ns else None,
                    initial_mps=initial,
                )
            )
    elif kind in ("pressure", "planning"):
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
        stop = threading.Event()

        def compete():
            while not stop.is_set():
                if kind == "pressure":
                    hashlib.sha256(data).digest()
                else:
                    # Private 48x48 grid, no shared planner, cmd_vel, or DDS participant.
                    todo = [(0, 0)]
                    seen = {0}
                    while todo:
                        dist, pos = heapq.heappop(todo)
                        if pos == 48 * 48 - 1:
                            break
                        for step in (1, 48):
                            nxt = pos + step
                            if nxt >= 48 * 48 or nxt in seen or (step == 1 and nxt % 48 == 0):
                                continue
                            seen.add(nxt)
                            heapq.heappush(todo, (dist + 1, nxt))

        t = threading.Thread(target=compete)
        if b:
            t.start()
        try:
            release = now() + period
            for i in range(n):
                wait(release)
                start = now()
                hashlib.sha256(memoryview(data)[:8192]).digest()
                end = now()
                result.append(
                    dict(
                        i=i,
                        ms=(end - release) / 1e6,
                        delay_ms=(start - release) / 1e6,
                        miss=end > release + period,
                    )
                )
                release += period
        finally:
            stop.set()
            if b:
                t.join()
        extras["deadline_miss_rate"] = sum(r["miss"] for r in result) / n
    elapsed = (now() - begin) / 1e9
    extras.update(
        duration_s=elapsed,
        cpu_pct=100 * (time.process_time() - cpu) / elapsed,
        peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        cpus=sorted(os.sched_getaffinity(0)),
    )
    if kind in ("queue", "async"):
        extras["fps"] = len(result) / elapsed
    return dict(raw=result, metrics=extras)


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return str(s.getsockname()[1])


def sampling(a, b):
    interval = a.interval_ms // 2 if b else a.interval_ms
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "sample.db"
        cfg = Path(folder) / "agent.json"
        cfg.write_text(json.dumps(dict(self=True, names=[], interval_ms=interval)))
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ROBOTSCOPE_TRACE", "ROBOTSCOPE_SCHED_SECONDS")
        }
        p = subprocess.Popen(
            [
                ROOT / "scripts/run",
                "local",
                "--config",
                cfg,
                "--device",
                "lab-sampling",
                "--db",
                db,
                "--port",
                port(),
                "--telemetry-port",
                port(),
            ],
            stdout=subprocess.DEVNULL,
            env=env,
        )
        try:
            time.sleep(a.seconds)
            if p.poll() is not None:
                raise RuntimeError("采样进程提前退出")
        finally:
            p.terminate()
            p.wait(10)
        with closing(sqlite3.connect(db)) as c:
            samples = [
                json.loads(r[0])
                for r in c.execute("SELECT payload FROM records WHERE kind='sample' ORDER BY seq")
            ]
        if len(samples) < 2:
            raise ValueError("采样窗口过短")
        raw = [
            dict(
                i=s["seq"],
                ms=s["data"]["agent"]["collect_ms"],
                wire_bytes=s["wire_bytes"],
                jitter_ms=s["data"]["agent"]["jitter_ms"],
            )
            for s in samples
        ]
        duration = (samples[-1]["data"]["mono_ms"] - samples[0]["data"]["mono_ms"]) / 1000
        return dict(
            raw=raw,
            metrics=dict(
                interval_ms=interval, telemetry_Bps=sum(x["wire_bytes"] for x in raw[1:]) / duration
            ),
        )


def visual(a, b):
    path = a.cpu_run if a.case == "backend" and not b else a.npu_run
    if not path:
        raise ValueError("请提供实际 benchmark.py 运行结果")
    state = "on" if b and a.case == "monitor" else "off"
    summary = json.loads((path / "summary.json").read_text())
    data = json.loads((path / state / "measurements.json").read_text())
    key = "inference_ms" if a.case == "backend" else "local_arrival_to_result_ms"
    raw = [dict(i=i, ms=r[key], source=r) for i, r in enumerate(data)]
    lost = [r["local_dropped"] for r in data if r.get("local_dropped") is not None]
    drops = lost[-1] - lost[0] if len(lost) > 1 else None
    return dict(
        raw=raw,
        metrics=dict(
            frame_drop_rate=drops / (drops + len(data) - 1)
            if drops is not None and drops >= 0
            else None,
            cpu_pct=summary[state]["vision_cpu_p50"],
            peak_rss_mib=summary[state]["vision_peak_rss_mib"],
            fps=summary[state]["received_hz"],
            telemetry_Bps=summary[state].get("telemetry_Bps"),
        ),
        source={k: v for k, v in summary.items() if k not in ("off", "on")},
        window_s=summary[state]["seconds"],
    )


def experiment(a):
    title, measurement, *names = CASES[a.case]
    groups = []
    for i, name in enumerate(names):
        if a.case in ("backend", "monitor"):
            item = visual(a, i)
        elif a.case == "sampling":
            item = sampling(a, i)
        else:
            # A fresh process per variant isolates CPU affinity, peak RSS and thread lifetimes.
            cmd = [sys.executable, __file__, *sys.argv[1:], "--worker", str(i)]
            item = json.loads(subprocess.check_output(cmd, timeout=90))
        stats = summarize([r["ms"] for r in item["raw"]])
        if not stats["n"]:
            raise ValueError("暂无有效样本")
        if a.case == "stop":
            item["metrics"]["success_rate"] = stats["n"] / len(item["raw"])
        item.update(name=name, stats=stats)
        groups.append(item)
    if a.case == "backend":
        env = [g["source"] for g in groups]
        if (
            [x["backend"] for x in env] != ["cpu", "npu"]
            or any(
                env[0][k] != env[1][k]
                for k in (
                    "image_sha256",
                    "input_hz_target",
                    "output_limit_hz",
                    "architecture",
                    "kernel",
                )
            )
            or groups[0]["window_s"] != groups[1]["window_s"]
        ):
            raise ValueError("两组实验负载不匹配")
    before, after = [g["stats"] for g in groups]
    delta = {
        k: after["percentiles"][k] - v
        for k, v in before["percentiles"].items()
        if k in after["percentiles"]
    }
    return dict(
        schema_version=1,
        kind=a.case,
        title=title,
        measurement=measurement,
        created_utc=datetime.now(timezone.utc).isoformat(),
        simulated=a.case not in ("monitor", "sampling", "backend", "affinity", "copy"),
        parameters={
            k: v
            for k, v in vars(a).items()
            if k
            in {
                "queue": ("samples", "work_ms", "period_ms"),
                "async": ("samples",),
                "copy": ("samples",),
                "stop": ("samples", "deceleration"),
                "affinity": ("samples",),
                "pressure": ("samples", "period_ms"),
                "planning": ("samples", "period_ms"),
                "network": ("samples", "delay_ms"),
                "sampling": ("interval_ms", "seconds"),
                "monitor": ("npu_run",),
                "backend": ("cpu_run", "npu_run"),
            }[a.case]
        },
        environment=dict(
            platform=platform.platform(),
            python=sys.version,
            cpus=sorted(os.sched_getaffinity(0)),
            clock="仿真时间" if a.case == "stop" else "单调时钟",
            code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        ),
        groups=groups,
        delta_ms=delta,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=CASES)
    p.add_argument("--samples", type=int, default=120)
    p.add_argument("--period-ms", type=float, default=4)
    p.add_argument("--work-ms", type=float, default=6)
    p.add_argument("--delay-ms", type=float, default=2)
    p.add_argument("--interval-ms", type=int, default=500)
    p.add_argument("--deceleration", type=float, default=0.5)
    p.add_argument("--seconds", type=int, default=6)
    p.add_argument("--out", type=Path, default=ROOT / "data/lab")
    p.add_argument("--npu-run", type=Path)
    p.add_argument("--cpu-run", type=Path)
    p.add_argument("--worker", type=int, choices=(0, 1), help=argparse.SUPPRESS)
    a = p.parse_args()
    if not (
        2 <= a.samples <= 2000
        and 0 < a.period_ms <= 100
        and 0 < a.work_ms <= 100
        and 0 <= a.delay_ms <= 100
        and 0 < a.deceleration <= 20
        and 200 <= a.interval_ms <= 2000
        and 5 <= a.seconds <= 60
        and a.samples * max(a.work_ms, a.delay_ms, a.period_ms) <= 60000
    ):
        p.error("实验参数超出允许范围")
    if a.worker is not None:
        print(json.dumps(worker(a, a.worker), allow_nan=False))
        return
    doc = experiment(a)
    a.out.mkdir(parents=True, exist_ok=True)
    path = a.out / ("lab-" + a.case + "-" + uuid.uuid4().hex + ".json")
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, default=str, allow_nan=False))
    tmp.replace(path)
    print(path.name, doc["delta_ms"])


if __name__ == "__main__":
    main()
