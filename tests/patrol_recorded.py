"""Exercise the real board model, tracker, recorder and snapshot writer on archived ROS PNGs.

This is an offline regression entry point. It never creates a ROS node.
"""

import argparse
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

import cv2
import psutil

from vision.detector import Detector
from vision.patrol_log import Journal, SystemStats, logger, utc
from vision.patrol_report import stats, write_plot
from vision.scene import Scene
from vision.settings import ROOT, atomic_json, config, read_json


# 按档案中的真实曝光戳重放 PNG 并在板端推理，只评价这组画面和本次后端耗时。
def replay(source, out):
    cfg = config(ROOT / "config/patrol.json")
    spec = read_json(cfg["manifest"])
    cfg["nms_iou"] = spec["nms_iou"]
    directory = out / (
        datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%z") + "-" + uuid.uuid4().hex[:6]
    )
    directory.mkdir(parents=True)
    (directory / "snapshots").mkdir()
    model = Detector(cfg)
    tracker = Scene(cfg)
    log = logger(directory)
    journal = Journal(
        directory,
        {"model": spec["name"], "backend": "npu", "input": "archived_png"},
        2,
        model.labels,
        log,
    )
    hw = SystemStats()
    process = psutil.Process()
    process.cpu_percent()
    cv2.setNumThreads(2)
    calls = []
    pipeline = []
    counts = Counter()
    images = sorted(source.glob("*.png"), key=lambda f: int(f.stem))
    if not images:
        raise ValueError("没有按实际相机时间戳命名的 PNG")
    start = time.monotonic()
    try:
        for num, image in enumerate(images, 1):
            rgb = cv2.cvtColor(cv2.imread(str(image)), cv2.COLOR_BGR2RGB)
            ns = int(image.stem)
            dets, metric = model.detect(rgb)
            tracker_counts = tracker.update(dets, ns, ns / 1e9, "archived_rgb")
            calls.append(metric["inference_ms"])
            pipeline.append(metric["detection_ms"])
            counts.update(d["class"] for d in dets)
            metric.update(
                hw.sample(),
                detection_fps=None,
                process_cpu_percent=process.cpu_percent(),
                process_rss_mib=round(process.memory_info().rss / 1048576, 2),
                local_arrival_to_result_ms=None,
                sim_header_to_result_ms=None,
                local_dropped=None,
            )
            frame = {
                "source": "image_file",
                "source_kind": "offline_replay",
                "source_file": str(image),
                "backend": "npu",
                "sequence": num,
                "stamp_ns": ns,
                "epoch": tracker.epoch,
                "recorded_utc": utc(),
                "robot_pose": None,
                "image_size": [rgb.shape[1], rgb.shape[0]],
                "metrics": metric,
                "detections": dets,
                "counts": tracker_counts,
            }
            if num == 1 or (dets and num % 4 == 0):
                journal.snapshot_rgb = rgb
            journal.append(frame, tracker, None)
    finally:
        journal.close(tracker, None)
        model.close()
    result = {
        "source_kind": "offline_replay",
        "source": str(source),
        "images": len(images),
        "backend": "RK3576 NPU",
        "model_sha256": model.sha,
        "labels": model.labels,
        "class_order_source": spec.get("class_order_source"),
        "runtime": model.io,
        "inference_ms": stats(calls),
        "detection_ms": stats(pipeline),
        "offline_wall_s": round(time.monotonic() - start, 3),
        "live_fps": None,
        "counts_boxes": dict(counts),
        "tracks_started": tracker.tracks,
        "snapshots": len(journal.viewer_snapshots.saved),
    }
    atomic_json(directory / "summary.json", result)
    write_plot(
        directory / "offline-npu-ms.png",
        "Offline RK3576 model call on archived RGB",
        list(enumerate(calls)),
        "ms",
    )
    write_plot(
        directory / "offline-classes.png",
        "Boxes across archived images",
        [(n, counts[n]) for n in model.labels],
        "boxes",
        True,
    )
    print(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "validation/patrol/replayed-camera")
    a = parser.parse_args()
    replay(a.source, a.out)
