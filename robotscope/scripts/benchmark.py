#!/usr/bin/env python3
"""A/B a real local ROS image and RKNN/CPU DetectionService under a fixed-rate input."""

import argparse
import hashlib
import json
import os
import platform
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.request
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import cv2
import numpy as np
from vision.settings import DEFAULT_CONFIG, config


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stage(args, monitored, folder, experiment=None):
    import rclpy
    from sensor_msgs.msg import Image
    from std_msgs.msg import String
    from vision.rosio import SENSOR_QOS

    folder.mkdir()
    cfg = config(DEFAULT_CONFIG)
    cfg.update(
        backend=args.backend,
        session_root=str(folder / "frames"),
        manifest=str(cfg["manifest"]),
        camera_topic="/robotscope_bench/camera",
        max_fps=8,
    )
    path = folder / "vision.json"
    path.write_text(json.dumps(cfg, default=str))
    rgb = cv2.imread(str(ROOT / "assets/meeting.jpg"))
    height, width = rgb.shape[:2]
    image = Image(height=height, width=width, encoding="bgr8", step=width * 3, data=rgb.tobytes())
    image.header.frame_id = "bench_camera"
    seen = []

    def received(msg):
        seen.append((time.monotonic(), json.loads(msg.data)["metrics"]))

    with ExitStack() as stack:

        def launch(name, command):
            f = stack.enter_context((folder / (name + ".log")).open("w"))
            child = subprocess.Popen(
                command,
                stdout=f,
                stderr=subprocess.STDOUT,
                env=dict(
                    os.environ,
                    VISION_PYTHON=sys.executable,
                    ROBOTSCOPE_TRACE=os.getenv("ROBOTSCOPE_TRACE", "") if monitored else "",
                ),
            )

            def close():
                if child.poll() is None:
                    child.send_signal(signal.SIGTERM)
                    try:
                        child.wait(
                            40
                            if name == "bag"
                            else 15
                            if name in ("server", "local", "edge")
                            else 8
                        )
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()

            stack.callback(close)
            return child

        rclpy.init()
        stack.callback(rclpy.try_shutdown)
        node = rclpy.create_node("robotscope_benchmark_camera")
        stack.callback(node.destroy_node)
        cam = node.create_publisher(Image, cfg["camera_topic"], SENSOR_QOS)
        node.create_subscription(String, cfg["results_topic"], received, 8)
        board = launch("detector", [ROOT / "scripts/start-board", "--config", path])
        http, port = free_port(), free_port()
        while port == http:
            port = free_port()
        if experiment is not None:
            experiment.start(launch, board, folder, http, port)
        elif monitored:
            launch(
                "observer",
                [
                    sys.executable,
                    ROOT / "robotscope/adapters/ros2/adapter.py",
                    "--output",
                    folder / "ros.json",
                ],
            )
            launch(
                "server",
                [
                    sys.executable,
                    ROOT / "robotscope/server/app.py",
                    "--db",
                    folder / "history.sqlite",
                    "--port",
                    str(http),
                    "--receiver",
                    Path(os.environ.get("ROBOTSCOPE_BIN", ROOT / "robotscope/build"))
                    / "robotscope-receiver",
                    "--telemetry-port",
                    str(port),
                ],
            )
            launch(
                "agent",
                [
                    Path(os.environ.get("ROBOTSCOPE_BIN", ROOT / "robotscope/build"))
                    / "robotscope-agent",
                    "--device",
                    "RK3576-benchmark",
                    "--pid",
                    str(board.pid),
                    "--ros-file",
                    folder / "ros.json",
                    "--port",
                    str(port),
                ],
            )
        started = time.monotonic()
        due = started
        window = None
        while window is None or time.monotonic() - window < args.seconds:
            now = time.monotonic()
            if now >= due:
                image.header.stamp = node.get_clock().now().to_msg()
                cam.publish(image)
                if experiment is not None and window is not None:
                    experiment.sent += 1
                due = now + 1 / 15
            rclpy.spin_once(node, timeout_sec=0.009)
            if board.poll() is not None or (window is None and now - started > 30):
                raise RuntimeError(f"no working detector; see {folder}")
            if window is None and len(seen) >= (48 if experiment is not None else 10):
                seen.clear()
                window = time.monotonic()
                if experiment is not None:
                    experiment.measure()
        if len(seen) < 3:
            raise RuntimeError("too few detection results")
        duration = seen[-1][0] - seen[0][0]
        samples = [
            dict(
                offset_s=t - seen[0][0],
                **{
                    k: m.get(k)
                    for k in (
                        "inference_ms",
                        "local_arrival_to_result_ms",
                        "process_cpu_percent",
                        "process_rss_mib",
                        "local_dropped",
                    )
                },
            )
            for t, m in seen
        ]
        (folder / "measurements.json").write_text(json.dumps(samples, allow_nan=False))

        def q(key, p):
            data = [m[key] for _, m in seen if m.get(key) is not None]
            return round(float(np.percentile(data, p)), 3) if data else None

        result = dict(
            seconds=args.seconds,
            outputs=len(seen),
            received_hz=round((len(seen) - 1) / duration, 3),
            fps_p50=q("detection_fps", 50),
            input_fps_p50=q("input_fps", 50),
            inference_ms=[q("inference_ms", n) for n in (50, 95, 99)],
            vision_cpu_p50=q("process_cpu_percent", 50),
            vision_peak_rss_mib=q("process_rss_mib", 100),
            local_latency_p95=q("local_arrival_to_result_ms", 95),
        )
        if experiment is not None:
            result["local_latency_p99"] = q("local_arrival_to_result_ms", 99)
            result["input_sent"] = experiment.sent
            result.update(experiment.finish())
        elif monitored:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{http}/api/status", timeout=2
            ) as response:
                result["storage"] = json.load(response)["storage"]
            with closing(sqlite3.connect(folder / "history.sqlite")) as db:
                received_records = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT payload FROM records WHERE kind='sample' ORDER BY id"
                    )
                ]
            data = [r["data"] for r in received_records]
            own = [p for r in data for p in r["processes"] if p.get("name") == "robotscope-agen"]
            if not own or not any(
                "/robot_vision/results" in d.get("ros", {}).get("vision", {}) for d in data
            ):
                raise RuntimeError("monitor did not capture agent and real vision metrics")
            result["agent_cpu_mean"] = round(
                statistics.mean(p["cpu_pct"] for p in own if p["cpu_pct"] is not None), 3
            )
            result["agent_peak_rss_mib"] = round(max(p["rss"] for p in own) / 1048576, 3)
            result["samples"] = len(data)
            result["jitter_p95_ms"] = round(
                float(np.percentile([d["agent"]["jitter_ms"] for d in data], 95)), 3
            )
            result["queue_peak"] = max(d["agent"]["queue_depth"] for d in data)
            result["queue_dropped"] = data[-1]["agent"]["queue_dropped"]
            result["telemetry_Bps"] = round(
                sum(r["wire_bytes"] for r in received_records[1:])
                * 1000
                / (data[-1]["mono_ms"] - data[0]["mono_ms"]),
                1,
            )
        return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seconds", type=int, default=20)
    p.add_argument("--domain", type=int, default=209)
    p.add_argument("--backend", choices=["npu", "cpu"], default="npu")
    args = p.parse_args()
    if not 5 <= args.seconds <= 3600 or not 0 <= args.domain <= 232:
        p.error("invalid measurement window or domain")
    os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(args.domain))
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    manifest_path = Path(config(DEFAULT_CONFIG)["manifest"])
    manifest = json.loads(manifest_path.read_text())
    model = manifest_path.parent / manifest["rknn" if args.backend == "npu" else "onnx"]
    result = dict(
        kernel=platform.release(),
        started_utc=datetime.now(timezone.utc).isoformat(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        model=model.name,
        model_sha256=hashlib.sha256(model.read_bytes()).hexdigest(),
        image_sha256=hashlib.sha256((ROOT / "assets/meeting.jpg").read_bytes()).hexdigest(),
        agent_sha256=hashlib.sha256(
            (
                Path(os.environ.get("ROBOTSCOPE_BIN", ROOT / "robotscope/build"))
                / "robotscope-agent"
            ).read_bytes()
        ).hexdigest(),
        architecture=platform.machine(),
        backend=args.backend,
        git=subprocess.check_output(
            ["git", "describe", "--always", "--dirty"], cwd=ROOT, text=True
        ).strip(),
        image="assets/meeting.jpg",
        domain=args.domain,
        input_hz_target=15,
        output_limit_hz=8,
    )
    for name in ("off", "on"):
        result[name] = stage(args, name == "on", args.out / name)
    text = json.dumps(result, indent=2)
    (args.out / "summary.json").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
