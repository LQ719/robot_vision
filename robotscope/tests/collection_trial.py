#!/usr/bin/env python3
"""Exercise the real controller in the existing isolated ROS safety fixture. Motors are never connected."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack

ROOT = Path(__file__).resolve().parents[2]
EX = ROOT / "ros2_ws/src/autonomous_exploration"
sys.path[:0] = [str(ROOT), str(ROOT / "robotscope")]
import numpy as np
from capture.session import atomic, read
from capture.dataset import export


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def metrics(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        try:
            io = dict(l.split(": ") for l in Path(f"/proc/{pid}/io").read_text().splitlines())
        except (OSError, PermissionError):
            io = {}
        return (
            (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"),
            int(fields[21]) * os.sysconf("SC_PAGE_SIZE"),
            *[int(io[k]) if k in io else None for k in ("read_bytes", "write_bytes")],
        )
    except (FileNotFoundError, ProcessLookupError):
        raise RuntimeError("process exited during measurement")


def trial(opts):
    for key in (
        "ROS_DISCOVERY_SERVER",
        "FASTRTPS_DEFAULT_PROFILES_FILE",
        "FASTDDS_DEFAULT_PROFILES_FILE",
        "CYCLONEDDS_URI",
    ):
        os.environ.pop(key, None)
    spec = importlib.util.spec_from_file_location("safety_fixture", EX / "test/test_ros_safety.py")
    module = importlib.util.module_from_spec(spec)
    sys.argv[1:1] = [str(opts.binary), str(EX / "config/exploration.yaml")]
    spec.loader.exec_module(module)

    class Fixture(module.RosSafety):
        def relay(self, msg):
            self.ticks.append(time.monotonic_ns())
            super().relay(msg)

    f = Fixture("test_interrupt_saves_active_run")
    f.ticks = []
    if opts.mode in ("navigation", "full"):
        f.extra_node_args = ["-p", "record_decisions:=true"]
    root = opts.out.resolve()
    root.mkdir(parents=True, exist_ok=False)
    f.extra_node_args = [
        *getattr(f, "extra_node_args", ()),
        "-p",
        "control_timing_file:=" + str(root / "control.csv"),
    ]
    session = root / "sessions/fixture/trial"
    seen = []
    procs = {}
    maxrss = {}
    peaks = []

    def net():
        fields = (
            next(
                l for l in Path("/proc/net/dev").read_text().splitlines() if l.strip().startswith("lo:")
            )
            .split(":")[1]
            .split()
        )
        return int(fields[0]), int(fields[8])

    def disk():
        blocks = Path("/proc/diskstats")
        device = os.stat(root).st_dev
        for line in blocks.read_text().splitlines() if blocks.exists() else []:
            vals = line.split()
            if [int(vals[0]), int(vals[1])] == [os.major(device), os.minor(device)]:
                return vals[2], int(vals[5]) * 512, int(vals[9]) * 512
        return None

    def pct(data):
        return [round(float(np.percentile(data, p)), 3) for p in (50, 95, 99)] if len(data) else None

    with ExitStack() as stack:

        def launch(name, args):
            log = stack.enter_context((root / (name + ".log")).open("w"))
            p = subprocess.Popen(
                list(map(str, args)),
                stdout=log,
                stderr=subprocess.STDOUT,
                env=dict(os.environ, VISION_PYTHON=sys.executable),
            )
            procs[name] = p

            def stop():
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                    try:
                        p.wait(15)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()

            stack.callback(stop)
            return p

        f.setUp()
        stack.callback(f.doCleanups)
        procs["controller"] = f.proc
        if opts.vision:
            import cv2
            from sensor_msgs.msg import Image
            from std_msgs.msg import String
            from vision.settings import DEFAULT_CONFIG, config
            from vision.rosio import SENSOR_QOS

            cfg = config(DEFAULT_CONFIG)
            cfg.update(
                backend="npu",
                session_root=str(root / "frames"),
                camera_topic="/camera/image_raw",
                max_fps=8,
            )
            cfg["manifest"] = str(cfg["manifest"])
            (root / "vision.json").write_text(json.dumps(cfg, default=str))
            rgb = cv2.resize(cv2.imread(str(ROOT / "assets/meeting.jpg")), (320, 240))
            img = Image(height=240, width=320, encoding="bgr8", step=960, data=rgb.tobytes())
            img.header.frame_id = "camera"
            cam = f.bridge.create_publisher(Image, cfg["camera_topic"], SENSOR_QOS)

            def frame():
                img.header.stamp = module.rclpy.time.Time(nanoseconds=int(f.t * 1e9)).to_msg()
                cam.publish(img)

            f.bridge.create_timer(1 / 15, frame)
            f.bridge.create_subscription(
                String,
                cfg["results_topic"],
                lambda msg: seen.append((time.monotonic(), json.loads(msg.data)["metrics"])),
                8,
            )
            launch("vision", [ROOT / "scripts/start-board", "--config", root / "vision.json"])
        if opts.mode != "off":
            rec = launch(
                "pc_bag",
                [
                    sys.executable,
                    ROOT / "robotscope/scripts/collection.py",
                    "record",
                    "--mode",
                    opts.mode,
                    "--root",
                    root / "sessions",
                    "--robot",
                    "fixture",
                    "--session",
                    "trial",
                    "--scene",
                    "isolated-room",
                    "--batch",
                    "trial",
                    "--labels",
                    "isolated_fixture",
                    "--control-topics",
                ],
            )
            f.wait_for(lambda: (session / "recording.json").exists(), 12)
            if opts.mode != "monitor":
                f.wait_for(lambda: bool(read(session / "recording.json")["streams"]["/scan"]["written"]))
            port = free_port()
            launch(
                "pc_server",
                [
                    sys.executable,
                    ROOT / "robotscope/server/app.py",
                    "--db",
                    session / "telemetry/history.sqlite",
                    "--session-id",
                    "trial",
                    "--port",
                    free_port(),
                    "--telemetry-port",
                    port,
                ],
            )
            launch(
                "board_agent",
                [
                    ROOT / "robotscope/build/robotscope-agent",
                    "--device",
                    "fixture",
                    "--port",
                    port,
                    "--pid",
                    f.proc.pid,
                ],
            )
            if opts.mode in ("navigation", "full"):
                launch(
                    "board_spool",
                    [
                        sys.executable,
                        ROOT / "robotscope/scripts/collection.py",
                        "spool",
                        "--root",
                        root / "outbox",
                        "--robot",
                        "fixture",
                        "--session",
                        "trial",
                        "--destination",
                        root / "sessions",
                    ],
                )
        f.wait_for(lambda: f.status.get("input_ready"), 15)
        if opts.vision:
            f.wait_for(lambda: len(seen) >= 8, 35)
        f.call("start")
        f.wait_for(lambda: any(v != (0.0, 0.0) for v in f.commands), 10)
        seen.clear()
        f.ticks.clear()
        begin = time.monotonic()
        start = {k: metrics(p.pid) for k, p in procs.items()}
        net0 = net()
        disk0 = disk()
        end = begin + opts.seconds
        while time.monotonic() < end:
            f.executor.spin_once(timeout_sec=0.025)
            if not peaks or time.monotonic() - peaks[-1] > 0.5:
                peaks.append(time.monotonic())
                for k, p in procs.items():
                    maxrss[k] = max(maxrss.get(k, 0), metrics(p.pid)[1])
                if any(p.poll() is not None for p in procs.values()):
                    raise RuntimeError("a fixture process exited")
        elapsed = time.monotonic() - begin
        close = {k: metrics(p.pid) for k, p in procs.items()}
        net1 = net()
        disk1 = disk()
        periods = np.diff(f.ticks) / 1e6
        result = dict(
            mode=opts.mode,
            seconds=round(elapsed, 3),
            fixture=True,
            source="localhost RK3576 synthetic fixed-pose sensors, open scene",
            loopback_rx_tx_Bps=[round((b - a) / elapsed) for a, b in zip(net0, net1)],
            command_receive_period_ms=pct(periods),
            command_jitter_abs_ms=pct(np.abs(periods - 50)),
            command_intervals_over_100ms=int(sum(periods > 100)),
            processes={},
            vision_hz=(len(seen) - 1) / (seen[-1][0] - seen[0][0]) if len(seen) > 1 else None,
            inference_ms=pct([d["inference_ms"] for _, d in seen if d.get("inference_ms") is not None]),
            vision_local_latency_ms=pct(
                [
                    d["local_arrival_to_result_ms"]
                    for _, d in seen
                    if d.get("local_arrival_to_result_ms") is not None
                ]
            ),
            gazebo_rtf=None,
            navigation_success_rate=None,
            independent_guard_interventions=None,
            deadline_violations=None,
        )
        result["host_filesystem_io"] = (
            dict(
                device=disk0[0],
                read_Bps=round((disk1[1] - disk0[1]) / elapsed),
                write_Bps=round((disk1[2] - disk0[2]) / elapsed),
            )
            if disk0 and disk1
            else None
        )
        for k, first in start.items():
            last = close[k]
            result["processes"][k] = dict(
                cpu_one_core_pct=round(100 * (last[0] - first[0]) / elapsed, 3),
                sampled_peak_rss_mib=round(maxrss[k] / 1048576, 3),
                read_Bps=round((last[2] - first[2]) / elapsed) if first[2] is not None else None,
                write_Bps=round((last[3] - first[3]) / elapsed) if first[3] is not None else None,
            )
        if opts.kill_recorder:
            before = len(f.commands)
            rec.kill()
            rec.wait(4)
            f.wait_for(
                lambda: (
                    len(f.commands) >= before + 8 and any(v != (0.0, 0.0) for v in f.commands[before:])
                ),
                4,
            )
            from capture.session import catalog

            assert catalog(root / "sessions")[0]["state"] == "interrupted"
            result["commands_after_recorder_crash"] = len(f.commands) - before
        f.call("stop")
        if opts.mode != "off" and not opts.kill_recorder:
            tail = time.monotonic() + 1.1
            f.wait_for(lambda: time.monotonic() >= tail)
            rec.terminate()
            f.wait_for(lambda: rec.poll() is not None, 25)
            assert rec.returncode == 0
            state = read(session / "recording.json")
            result["queue_peak_bytes"] = state["queue_peak_bytes"]
            result["recorded_messages"] = sum(s["written"] for s in state["streams"].values())
            result["queue_dropped"] = sum(s["dropped"] for s in state["streams"].values())
            result["dds_reported_lost"] = sum(s["dds_reported_lost"] for s in state["streams"].values())
            assert read(session / "reports/integrity.json")["ok"]
    if opts.mode in ("navigation", "full") and not opts.kill_recorder:
        ds = export([session], root / "dataset", shard=32)
        assert ds["usable"], ds
        arrays = [np.load(root / "dataset" / s["path"], allow_pickle=False) for s in ds["shards"]]
        try:
            for data in arrays:
                assert (
                    data["X"].shape[1] == 364
                    and data["y"].shape[1] == 2
                    and data["laser_mask"].shape[1] == 360
                )
            result.update(
                valid=ds["valid"],
                rows=ds["rows"],
                valid_fraction=ds["valid"] / ds["rows"],
                controller_work_ms=pct(np.concatenate([d["work_ms"] for d in arrays])),
                controller_period_ms=pct(np.concatenate([d["period_ms"] for d in arrays])),
            )
        finally:
            for d in arrays:
                d.close()
    ticks = np.loadtxt(root / "control.csv", delimiter=",", skiprows=2, ndmin=2)
    ticks = ticks[(ticks[:, 0] >= begin * 1e9) & (ticks[:, 0] < (begin + elapsed) * 1e9)]
    assert len(ticks) > 4
    periods = np.diff(ticks[:, 0]) / 1e6
    work = ticks[:, 1] / 1e6
    result.update(
        timer_period_ms=pct(periods),
        timer_jitter_ms=pct(np.abs(periods - 50)),
        timer_work_ms=pct(work),
        deadline_violations=int(np.sum(work > 50)),
        missed_whole_periods=int(np.sum(periods >= 100)),
        interval_end_after_next_period=int(np.sum(periods + work[1:] > 50)),
        timer_ticks=len(ticks),
    )
    atomic(root / "measurement.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--binary",
        type=Path,
        default=ROOT
        / "robotscope/build-validation/install/autonomous_exploration/lib/autonomous_exploration/exploration_node",
    )
    p.add_argument("--mode", choices=("off", "monitor", "navigation", "full"), default="navigation")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seconds", type=float, default=6)
    p.add_argument("--vision", action="store_true")
    p.add_argument("--kill-recorder", action="store_true")
    trial(p.parse_args())
