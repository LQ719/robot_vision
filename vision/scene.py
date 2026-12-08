import json
import math
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .detector import iou_one
from .settings import atomic_json


# 根据本帧相机朝向重投影旧框，使原地转向时同一个物体仍有机会匹配。
def rotate_track_box(track, camera):
    box = track["box"]
    earlier = track.get("camera")
    if camera is None or earlier is None or np.linalg.norm(camera[2] - earlier[2]) > 0.10:
        return box
    x1, y1, x2, y2 = box
    corners = np.array([[x1, y1, 1], [x1, y2, 1], [x2, y1, 1], [x2, y2, 1]])
    predicted = corners @ (camera[0] @ earlier[1]).T
    if np.min(predicted[:, 2]) <= 0.05:
        return None
    uv = predicted[:, :2] / predicted[:, 2, None]
    return np.r_[uv.min(axis=0), uv.max(axis=0)]


class Scene:
    """Greedy one-to-one, same-class image association within one camera epoch."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.active = {}
        self.objects = {}
        self.tracks = 0
        self.epoch = 0
        self.previous = None
        self.identity = None

    # 先匹配相邻帧的短期轨迹，再用空间位置关联长期实例，分别统计当前可见与历史记录。
    def update(self, detections, stamp, arrival, identity, camera=None):
        if self.identity != identity or (self.previous is not None and stamp < self.previous):
            self.active.clear()
            self.epoch += 1
        self.identity, self.previous = identity, stamp
        gap = self.cfg["track_gap_s"]
        self.active = {
            i: t
            for i, t in self.active.items()
            if arrival - t["arrival"] <= gap and (stamp - t["stamp"]) * 1e-9 <= gap
        }
        visible = Counter(d["class"] for d in detections)
        for d in detections:
            d["stamp_ns"] = stamp
        if not self.cfg["tracking"]:
            return {"visible": dict(visible), "recorded": {}, "map_anchored": {}}

        pairs = []
        boxes = {track: rotate_track_box(old, camera) for track, old in self.active.items()}
        for index, d in enumerate(detections):
            box = np.array(d["bbox_xyxy"])
            for track, old in self.active.items():
                if old["class"] == d["class"] and boxes[track] is not None:
                    score = float(iou_one(box, boxes[track][None])[0])
                    if score >= self.cfg["track_iou"]:
                        pairs.append((score, index, track))
        matched, used = {}, set()
        for _, index, track in sorted(pairs, reverse=True):
            if index not in matched and track not in used:
                matched[index] = track
                used.add(track)

        claimed = set()
        # 先保留当前活跃轨迹占用的实例编号，再为空间位置相符的新轨迹分配实例。
        radius = self.cfg["spatial"]["association_m"]
        for index, t in list(matched.items()):
            old = self.objects[self.active[t]["object"]]
            pos = detections[index]["map_position"]
            if (
                pos is not None
                and old["map_position"] is not None
                and math.dist(pos, old["map_position"]) > radius
            ):
                del matched[index]
                continue
            claimed.add(old["id"])
        candidates = {}
        for index, d in enumerate(detections):
            if index in matched or d["map_position"] is None:
                continue
            candidates[index] = [
                o["id"]
                for o in self.objects.values()
                if o["id"] not in claimed
                and o["epoch"] == self.epoch
                and o["class"] == d["class"]
                and o["map_position"] is not None
                and math.dist(d["map_position"], o["map_position"]) <= radius
            ]
        proposals = Counter(i for ids in candidates.values() for i in ids)
        for index, d in enumerate(detections):
            if index in matched:
                track = matched[index]
                oid = self.active[track]["object"]
            else:
                self.tracks += 1
                track = self.tracks
                near = candidates.get(index, [])
                oid = near[0] if len(near) == 1 and proposals[near[0]] == 1 else None
                if oid is None:
                    oid = f"obj-{len(self.objects) + 1:06d}"
                    self.objects[oid] = {
                        "id": oid,
                        "class": d["class"],
                        "epoch": self.epoch,
                        "first_seen_ns": stamp,
                        "observations": 0,
                        "map_position": None,
                        "track_ids": [],
                        "confidence": 0,
                    }
                else:
                    # 解绑旧图像轨迹，避免它在后续帧中再次认领同一物体。
                    self.active = {t: a for t, a in self.active.items() if a["object"] != oid}
                self.objects[oid]["track_ids"].append(track)
            d["track_id"], d["object_id"] = track, oid
            obj = self.objects[oid]
            obj["last_seen_ns"] = stamp
            obj["observations"] += 1
            obj["confidence"] = max(obj["confidence"], d["confidence"])
            if d["map_position"] is not None:
                obj["map_position"] = d["map_position"]
            self.active[track] = {
                "class": d["class"],
                "box": np.array(d["bbox_xyxy"]),
                "camera": camera,
                "object": oid,
                "arrival": arrival,
                "stamp": stamp,
            }
        return {
            "visible": dict(visible),
            "recorded": dict(Counter(o["class"] for o in self.objects.values())),
            "map_anchored": dict(
                Counter(o["class"] for o in self.objects.values() if o["map_position"] is not None)
            ),
        }


# 逐帧写日志并定期保存物体清单，回读时按会话与曝光戳对应现场图像。
class Recorder:
    def __init__(self, root, metadata, interval):
        name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
        self.directory = Path(root) / name
        self.directory.mkdir(parents=True)
        self.log = (self.directory / "frames.jsonl").open("x", encoding="utf-8", buffering=1)
        self.metadata = {"session": name, **metadata}
        self.interval = interval
        self.last_save = -float("inf")
        self.last = None

    def append(self, frame, scene, coverage):
        self.log.write(
            json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        )
        self.last = frame
        if time.monotonic() - self.last_save >= self.interval:
            return self.save(scene, coverage)

    def save(self, scene, coverage):
        data = {
            **self.metadata,
            "association": "same_class_short_term_iou_with_optional_gated_3d",
            "counts": self.last["counts"] if self.last else None,
            "last_stamp_ns": self.last["stamp_ns"] if self.last else None,
            "coverage": coverage.summary() if coverage is not None else None,
            "objects": list(scene.objects.values()),
        }
        atomic_json(self.directory / "scene.json", data)
        self.last_save = time.monotonic()
        return data

    def close(self, scene, coverage):
        try:
            return self.save(scene, coverage)
        finally:
            self.log.close()
