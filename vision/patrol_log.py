import csv
import json
import logging
import math
import queue
import re
import subprocess
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import cv2
import numpy as np
import psutil

from .render import preview
from .settings import atomic_json


def utc():
    return datetime.now(timezone.utc).isoformat()


def logger(directory):
    log = logging.getLogger("patrol." + directory.name)
    log.setLevel(logging.INFO)
    for name, level in (("runtime.log", logging.INFO), ("errors.log", logging.WARNING)):
        h = RotatingFileHandler(
            directory / name, maxBytes=1_000_000, backupCount=1, encoding="utf-8"
        )
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        h.setLevel(level)
        log.addHandler(h)
    return log


# 资源统计按间隔采样并缓存，避免每处理一张图就重复读取系统接口。
class SystemStats:
    def __init__(self):
        self.temperature = {}
        for directory in Path("/sys/class/thermal").glob("thermal_zone*"):
            try:
                self.temperature[(directory / "type").read_text().strip()] = directory / "temp"
            except OSError:
                pass
        self.load = Path("/sys/class/devfreq/27700000.npu/load")
        self.debug = Path("/sys/kernel/debug/rknpu/load")
        self.allow_sudo = True
        self.last = -1e9
        self.values = {}
        psutil.cpu_percent()

    # 系统计数、温度或 NPU 负载可能缺测。报告记录读数来源和可用性。
    def sample(self):
        if time.monotonic() - self.last < 1:
            return self.values
        self.last = time.monotonic()

        def temp(name):
            try:
                return round(float(self.temperature[name].read_text()) / 1000, 2)
            except (KeyError, ValueError, OSError):
                return None

        raw = ""
        try:
            raw = self.debug.read_text()
        except OSError:
            if self.allow_sudo:
                try:
                    raw = subprocess.run(
                        ["sudo", "-n", "cat", str(self.debug)],
                        capture_output=True,
                        text=True,
                        timeout=0.2,
                        check=True,
                    ).stdout
                except (OSError, subprocess.SubprocessError):
                    self.allow_sudo = False
        parts = re.findall(r"(Core\d+)\s*:\s*(\d+)%", raw)
        cores = {name: int(val) for name, val in parts if len(val) <= 3 and int(val) <= 100}
        try:
            irq = (self.load.parent / "device/of_node/interrupt-names").read_bytes()
            count = len(re.findall(rb"npu\d+_irq\x00", irq))
        except OSError:
            count = 0
        complete = (count and count == len(parts) == len(cores)
                    and set(cores) == {f"Core{i}" for i in range(count)}
                    and re.fullmatch(r"\s*NPU load:\s*(?:Core\d+:\s*\d+%,\s*)+", raw))
        load = np.mean(list(cores.values())) if complete else None
        source = "rknpu/debugfs" if complete else None
        memory = psutil.virtual_memory()
        self.values = {
            "cpu_temp_c": temp("soc-thermal"),
            "npu_temp_c": temp("npu-thermal"),
            "npu_load_percent": round(float(load), 2) if load is not None else None,
            "npu_core_percent": cores,
            "npu_load_source": source,
            "system_cpu_percent": psutil.cpu_percent(),
            "available_memory_mib": round(memory.available / 1048576, 2),
            "system_memory_percent": memory.percent,
        }
        return self.values


# 把单帧激光表面候选跨视角关联，位置靠近且有足够观测才可成为确认地标。
class Landmarks:
    """Conservative cross-track association of isolated laser surfaces in one odometry epoch."""

    def __init__(self):
        self.items = {}
        self.by_track = {}

    def update(self, frame):
        pose = frame["robot_pose"]
        candidates = []
        claimed = set()
        if not pose:
            return
        for d in frame["detections"]:
            point = (d.get("laser_support") or {}).get("xyz_odom")
            track = d["track_id"]
            if point is None or track is None:
                continue
            key = (frame["epoch"], track)
            previous = self.by_track.get(key)
            if previous and math.dist(point, self.items[previous]["xyz"]) > 0.4:
                self.items[previous]["ambiguous"] = True
                continue
            matches = [
                i
                for i, item in self.items.items()
                if item["class"] == d["class"]
                and item["epoch"] == frame["epoch"]
                and not item["ambiguous"]
                and math.dist(point, item["xyz"]) <= 0.35
            ]
            candidates.append((d, point, key, [previous] if previous else matches))
        proposed = Counter(m[0] for _, _, _, m in candidates if len(m) == 1)
        for d, point, key, matches in candidates:
            if len(matches) > 1 or (
                matches and (proposed[matches[0]] != 1 or matches[0] in claimed)
            ):
                continue
            ident = matches[0] if matches else f"laser-{len(self.items) + 1:05d}"
            obj = self.items.setdefault(
                ident,
                {
                    "id": ident,
                    "class": d["class"],
                    "epoch": frame["epoch"],
                    "xyz": point,
                    "first_xy": pose["xy"],
                    "first_yaw": pose["yaw"],
                    "first_seen_ns": frame["stamp_ns"],
                    "distinct_view": False,
                    "observations": 0,
                    "tracks": [],
                    "ambiguous": False,
                },
            )
            angle = abs(math.remainder(pose["yaw"] - obj["first_yaw"], 2 * math.pi))
            baseline = math.dist(pose["xy"], obj["first_xy"])
            obj["distinct_view"] |= baseline >= 0.25 or (baseline >= 0.12 and angle >= 0.26)
            obj["observations"] += 1
            obj["last_seen_ns"] = frame["stamp_ns"]
            obj["xyz"] = (0.8 * np.asarray(obj["xyz"]) + 0.2 * np.asarray(point)).round(3).tolist()
            if key[1] not in obj["tracks"]:
                obj["tracks"].append(key[1])
            self.by_track[key] = ident
            d["landmark_candidate_id"] = ident
            claimed.add(ident)

    def confirmed(self):
        return [
            x
            for x in self.items.values()
            if x["distinct_view"] and x["observations"] >= 3 and not x["ambiguous"]
        ]


# 把截图写盘放到后台，队列已满时让推理继续，并由调用方记录本次截图是否入队。
class Snapshots:
    def __init__(self, directory, log):
        self.directory, self.log = directory, log
        self.pending = queue.Queue(maxsize=3)
        self.saved = []
        self.thread = threading.Thread(target=self.write, name="patrol_snapshots")
        self.thread.start()

    def write(self):
        while True:
            item = self.pending.get()
            if item is None:
                return
            rgb, frame = item
            stem = f"{frame['sequence']:06d}-{frame['stamp_ns']}"
            try:
                for suffix, im, options in (
                    ("raw.png", rgb, [cv2.IMWRITE_PNG_COMPRESSION, 2]),
                    ("annotated.jpg", preview(rgb, frame), [cv2.IMWRITE_JPEG_QUALITY, 88]),
                ):
                    dest = self.directory / f"{stem}-{suffix}"
                    if not cv2.imwrite(
                        str(dest),
                        cv2.cvtColor(im, cv2.COLOR_RGB2BGR),
                        options,
                    ):
                        raise OSError(dest)
                atomic_json(self.directory / (stem + ".json"), frame)
                self.saved.append(stem)
            except Exception:
                self.log.exception("截图保存失败")

    def offer(self, rgb, frame):
        try:
            self.pending.put_nowait((rgb, frame))
            return True
        except queue.Full:
            return False

    def close(self):
        self.pending.put(None)
        self.thread.join()


PERF = [
    "preprocess_ms",
    "inference_ms",
    "postprocess_ms",
    "detection_ms",
    "local_arrival_to_result_ms",
    "sim_header_to_result_ms",
    "detection_fps",
    "process_cpu_percent",
    "process_rss_mib",
    "system_cpu_percent",
    "available_memory_mib",
    "system_memory_percent",
    "cpu_temp_c",
    "npu_temp_c",
    "npu_load_percent",
    "npu_load_source",
    "npu_core_percent",
    "local_dropped",
]


# 一趟巡检的逐帧、逐框、性能和状态表分别写入，以曝光戳等字段对齐。
class Journal:
    def __init__(self, directory, metadata, interval, labels, log):
        self.directory, self.metadata, self.interval = directory, metadata, interval
        self.labels, self.log = labels, log
        self.start = utc()
        self.tick = time.monotonic()
        self.last_save = -1e9
        self.last = None
        self.first_at = self.last_at = None
        self.frames = 0
        self.totals = Counter()
        self.scores = Counter()
        self.landmarks = Landmarks()
        self.grid = None
        self.track_sum = Counter()
        self.files = []
        self.raw = self.open("detections.jsonl")
        self.detail = self.csv(
            "detections.csv",
            [
                "sequence",
                "stamp_ns",
                "recorded_utc",
                "epoch",
                "class_id",
                "class",
                "confidence",
                "x1",
                "y1",
                "x2",
                "y2",
                "track_id",
                "object_id",
                "landmark_candidate_id",
                "odom_x",
                "odom_y",
                "odom_yaw",
            ],
        )
        self.performance = self.csv(
            "performance.csv", ["sequence", "stamp_ns", "recorded_utc", *PERF]
        )
        self.viewer_snapshots = Snapshots(directory / "snapshots", log)
        self.snapshot_rgb = None
        self.snapshots_offered = 0

    def open(self, name):
        f = (self.directory / name).open("x", encoding="utf-8", newline="", buffering=65536)
        self.files.append(f)
        return f

    def csv(self, name, headers):
        writer = csv.writer(self.open(name))
        writer.writerow(headers)
        return writer

    def save(self, scene):
        confirmed = self.landmarks.confirmed()
        data = {
            "session": self.directory.name,
            **self.metadata,
            "objects": list(scene.objects.values()),
            "counts": self.last["counts"] if self.last else {},
            "last_stamp_ns": self.last["stamp_ns"] if self.last else None,
            "association": self.metadata.get("tracking_method", "same_class_short_term_iou"),
            "cross_view_method": "isolated_planar_laser_surfaces_in_odom",
            "laser_landmarks": list(self.landmarks.items.values()),
            "cross_view_supported_counts": dict(Counter(i["class"] for i in confirmed)),
            "whole_room_unique_counts": None,
        }
        atomic_json(self.directory / "objects.json", data)
        for f in self.files:
            f.flush()
        self.last_save = time.monotonic()
        return data

    # 单帧可包含多个检测或完全无框，统计时分别累加帧数、框数与轨迹次数。
    def append(self, frame, scene, coverage):
        now = time.monotonic()
        if self.first_at is None:
            self.first_at = now
        self.last_at = now
        self.frames += 1
        self.last = frame
        pose = frame["robot_pose"]
        pos = [*pose["xy"], pose["yaw"]] if pose else [None] * 3
        for d in frame["detections"]:
            name = d["class"]
            self.totals[name] += 1
            self.scores[name] += d["confidence"]
            self.track_sum[d["object_id"]] += d["confidence"]
            self.detail.writerow(
                [
                    frame["sequence"],
                    frame["stamp_ns"],
                    frame["recorded_utc"],
                    frame["epoch"],
                    d["class_id"],
                    name,
                    d["confidence"],
                    *d["bbox_xyxy"],
                    d["track_id"],
                    d["object_id"],
                    d.get("landmark_candidate_id"),
                    *pos,
                ]
            )
        frame["counts"].update(
            frame_total=len(frame["detections"]),
            cumulative_detections=dict(self.totals),
            active_tracks=len(scene.active),
            tracks_started=scene.tracks,
            whole_room_unique_counts=None,
        )
        self.raw.write(json.dumps(frame, separators=(",", ":"), allow_nan=False) + "\n")
        perf = frame["metrics"]
        self.performance.writerow(
            [
                frame["sequence"],
                frame["stamp_ns"],
                frame["recorded_utc"],
                *[
                    json.dumps(perf[k]) if isinstance(perf.get(k), dict) else perf.get(k)
                    for k in PERF
                ],
            ]
        )
        if self.snapshot_rgb is not None:
            if self.viewer_snapshots.offer(self.snapshot_rgb, frame):
                self.snapshots_offered += 1
            self.snapshot_rgb = None
        if self.frames == 1 or self.frames % 100 == 0:
            self.log.info(
                "帧 %d，backend=npu，推理 %.2f ms，已检测 %s",
                self.frames,
                perf["inference_ms"],
                dict(self.totals),
            )
        if now - self.last_save >= self.interval:
            return self.save(scene)

    # 关闭时汇总轨迹和地标，落盘后逐个关闭文件句柄。
    def close(self, scene, coverage):
        try:
            self.viewer_snapshots.close()
            snapshot = self.save(scene)
            w = self.csv(
                "objects.csv",
                [
                    "object_id",
                    "class",
                    "track_ids",
                    "first_seen_ns",
                    "last_seen_ns",
                    "observations",
                    "mean_confidence",
                    "max_confidence",
                    "landmark_candidates",
                    "map_position",
                ],
            )
            for obj in scene.objects.values():
                ids = {self.landmarks.by_track.get((obj["epoch"], t)) for t in obj["track_ids"]} - {
                    None
                }
                w.writerow(
                    [
                        obj["id"],
                        obj["class"],
                        json.dumps(obj["track_ids"]),
                        obj["first_seen_ns"],
                        obj["last_seen_ns"],
                        obj["observations"],
                        round(self.track_sum[obj["id"]] / obj["observations"], 5),
                        obj["confidence"],
                        json.dumps(sorted(ids)),
                        json.dumps(obj["map_position"])
                        if obj["map_position"] is not None
                        else None,
                    ]
                )
            return snapshot
        finally:
            for f in self.files:
                f.close()
