"""Loopback transport acceptance using two real photos and the selected real model."""

import argparse
import json
import os
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import cv2
import numpy as np

from vision.settings import DEFAULT_CONFIG, ROOT, atomic_json, read_json


# 使用独立话题前缀和临时配置，把发图、识别、查看和结果订阅串成可重复的 ROS 回环。
def exercise(directory, backend, domain, manifest, gui=False, frames_per_phase=20):
    os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(domain))
    import rclpy
    from sensor_msgs.msg import Image, CompressedImage
    from std_msgs.msg import String
    from vision.rosio import SENSOR_QOS, stamp_ns

    prefix = "/vision_test_" + uuid.uuid4().hex[:8]
    raw = prefix + "/rgb"
    cfg = read_json(DEFAULT_CONFIG)
    cfg.update(
        manifest=str(manifest.resolve()),
        session_root=str(directory / "sessions"),
        results_topic=prefix + "/results",
        scene_topic=prefix + "/scene",
        preview_topic=prefix + "/preview",
        relay_topic=prefix + "/relay",
        backend=backend,
        max_fps=8,
    )
    path = directory / "loop-config.json"
    atomic_json(path, cfg)
    processes = []

    def command(*args):
        out = (directory / (f"{len(processes)}-{args[0]}.log")).open("w")
        try:
            entry = {"serve": "start-board", "view": "start-pc"}.get(args[0])
            base = (
                [str(ROOT / "scripts" / entry), *args[1:]]
                if entry
                else [str(ROOT / "scripts/run"), *args]
            )
            proc = subprocess.Popen(
                [*base, "--config", str(path)],
                env={**os.environ, "VISION_PYTHON": sys.executable},
                cwd=ROOT,
                stdout=out,
                stderr=subprocess.STDOUT,
            )
        finally:
            out.close()
        processes.append(proc)
        return proc

    # 先给子进程正常退出的机会，再处理超时，以便区分关闭问题与识别结果错误。
    def stop(proc):
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise RuntimeError("子进程退出超时")

    rclpy.init()
    node = rclpy.create_node("local_vision_fixture")
    inputs, results, previews = {}, [], []
    node.create_subscription(
        String, cfg["results_topic"], lambda m: results.append(json.loads(m.data)), 1
    )
    node.create_subscription(
        CompressedImage,
        cfg["preview_topic"],
        lambda m: previews.append(stamp_ns(m.header)),
        SENSOR_QOS,
    )
    pub = node.create_publisher(Image, raw, SENSOR_QOS)
    num_sent = 0
    started = time.monotonic()
    try:
        board = command("serve", "--camera", cfg["relay_topic"])
        reader = command(
            "view",
            *([] if gui else ["--headless"]),
            "--frames",
            "5" if gui else "0",
            "--save",
            str(directory / "received.jpg"),
            "--scene-json",
            str(directory / "pc-scene.json"),
        )
        capture = command(
            "capture",
            "--camera",
            raw,
            "--group",
            "loopback",
            "--frames",
            "2",
            "--hz",
            "2",
            "--out",
            str(directory / "capture"),
        )
        probe = command(
            "inspect",
            "--seconds",
            "6",
            "--camera",
            raw,
            "--output",
            str(directory / "probe.json"),
            "--image",
            str(directory / "probe.jpg"),
        )
        for group, picture, target in [
            ("first", "meeting.jpg", "bottle"),
            ("second", "table.jpg", "dining table"),
        ]:
            relay = command("relay", "--camera", raw)
            start_count = len(results)
            bgr = cv2.imread(str(ROOT / "assets" / picture))
            h, w = bgr.shape[:2]
            padded = np.zeros((h, w * 3 + 8), dtype=np.uint8)
            padded[:, : w * 3] = bgr.reshape(h, -1)
            frame = Image(height=h, width=w, encoding="bgr8", step=w * 3 + 8, data=padded.tobytes())
            frame.header.frame_id = "fixture_optical"
            end, due = time.monotonic() + 30 + frames_per_phase * 1.5, 0
            while len(results) - start_count < frames_per_phase and time.monotonic() < end:
                now = time.monotonic()
                if now >= due:
                    frame.header.stamp = node.get_clock().now().to_msg()
                    inputs[stamp_ns(frame.header)] = (group, [w, h])
                    pub.publish(frame)
                    num_sent += 1
                    due = now + 0.045
                rclpy.spin_once(node, timeout_sec=0.01)
                if board.poll() is not None or relay.poll() is not None:
                    raise RuntimeError(f"视觉进程意外退出，详情见 {directory}")
            part = results[start_count:]
            assert len(part) >= frames_per_phase, (group, len(part))
            for f in part:
                assert inputs[f["stamp_ns"]] == (group, f["image_size"])
                assert f["backend"] == backend and f["robot_pose"] is None
                assert all(
                    d["stamp_ns"] == f["stamp_ns"] and d["map_position"] is None
                    for d in f["detections"]
                )
            repeated = [
                [d["object_id"] for d in f["detections"] if d["class"] == target] for f in part
            ]
            assert repeated[0] and all(ids == repeated[0] for ids in repeated), (target, repeated)
            stop(relay)
            assert relay.returncode == 0
            # 给 DDS 留出发现端点下线的时间，让周期性观察者能看到这次变更。
            end = time.monotonic() + 2.4
            while time.monotonic() < end:
                rclpy.spin_once(node, timeout_sec=0.05)
        assert results[-1]["epoch"] > results[0]["epoch"]
        assert capture.wait(timeout=5) == 0
        if gui:
            assert reader.wait(timeout=5) == 0
        assert probe.wait(timeout=8) == 0
        sampled = read_json(directory / "probe.json")["camera"]
        assert sampled["topic"] == raw and sampled["received_frames"] > 1
        assert cv2.imread(str(directory / "probe.jpg")) is not None
        assert cv2.imread(str(directory / "received.jpg")) is not None
        assert len(list((directory / "capture/loopback/images").glob("*.jpg"))) == 2
        stop(board)
        assert board.returncode == 0
        (session,) = list((directory / "sessions").iterdir())
        scene = read_json(session / "scene.json")
        if not gui:
            deadline = time.monotonic() + 5
            while read_json(directory / "pc-scene.json") != scene and time.monotonic() < deadline:
                time.sleep(0.05)
            reader.send_signal(signal.SIGINT)
            assert reader.wait(timeout=5) == 0
        pc_scene = read_json(directory / "pc-scene.json")
        assert pc_scene["objects"] and pc_scene["session"] == scene["session"]
        assert gui or pc_scene == scene
        frames = [json.loads(s) for s in (session / "frames.jsonl").read_text().splitlines()]
        assert len(frames) >= 2 * frames_per_phase
        assert scene["coverage"] is None and all(
            o["map_position"] is None for o in scene["objects"]
        )
        assert any(o["observations"] >= frames_per_phase for o in scene["objects"])
        assert set(previews) & {f["stamp_ns"] for f in frames}
        rates = [f["metrics"]["detection_fps"] for f in frames if f["metrics"]["detection_fps"]]
        report = {
            "test": "local ROS 2 raw -> JPEG relay -> detector -> results and PC viewer",
            "viewer": "Tk" if gui else "headless",
            "source": ["COCO 000000465822", "COCO 000000419312"],
            "domain": domain,
            "localhost_only": True,
            "backend": backend,
            "raw_frames_sent": num_sent,
            "frames_recorded": len(frames),
            "previews_received": len(previews),
            "fps_limit": cfg["max_fps"],
            "median_detection_fps": statistics.median(rates),
            "median_inference_ms": statistics.median(f["metrics"]["inference_ms"] for f in frames),
            "median_process_cpu_percent": statistics.median(
                f["metrics"]["process_cpu_percent"] for f in frames
            ),
            "peak_sampled_rss_mib": max(f["metrics"]["process_rss_mib"] for f in frames),
            "p95_local_arrival_to_result_ms": float(
                np.percentile([f["metrics"]["local_arrival_to_result_ms"] for f in frames], 95)
            ),
            "test_elapsed_s": round(time.monotonic() - started, 2),
            "epochs": sorted({f["epoch"] for f in frames}),
            "session": session.name,
            "scene_objects": len(scene["objects"]),
            "pc_final_snapshot_matches_board": pc_scene == scene,
            "captured_source_frames": 2,
        }
        atomic_json(directory / "summary.json", report)
        print(json.dumps(report, indent=2))
    finally:
        for proc in processes:
            stop(proc)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    p.add_argument("--backend", choices=["npu", "cpu"], default="npu")
    p.add_argument("--domain", type=int, default=86, help="仅供 localhost 测试的独立 DDS 域")
    p.add_argument("--manifest", type=Path, default=ROOT / "models/coco.json")
    p.add_argument("--gui", action="store_true", help="用实际 Tk 窗口接收图像，需要 DISPLAY")
    p.add_argument("--frames-per-phase", type=int, default=20)
    a = p.parse_args()
    if a.frames_per_phase < 5:
        p.error("每段至少处理 5 帧")
    if a.out:
        a.out.mkdir(parents=True, exist_ok=False)
        exercise(a.out.resolve(), a.backend, a.domain, a.manifest, a.gui, a.frames_per_phase)
    else:
        with tempfile.TemporaryDirectory() as td:
            exercise(Path(td), a.backend, a.domain, a.manifest, a.gui, a.frames_per_phase)
