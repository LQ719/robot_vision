#!/usr/bin/env python3
"""Offline ONLY. Match the saved inventory to a separately supplied Fortress scene."""

import argparse
import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
from scipy.ndimage import distance_transform_edt, map_coordinates
from scipy.optimize import least_squares, linear_sum_assignment

from evaluate_map import Raster

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CLASSES = {
    "blue_chair": "chair",
    "lab_table": "table",
    "sample_bottle": "bottle",
    "cabinet": "cabinet",
    "supply_crate": "cardboard_box",
}


# 递归组合场景对象及父对象的位姿，为每个物体得到独立的世界坐标真值。
def truth(scene):
    objects = scene["objects"]

    def location(key):
        o = objects[key]
        x, y, _, a = o["pose"]
        if "support" in o:
            tx, ty, angle = location(o["support"])
            c, s = math.cos(angle), math.sin(angle)
            return tx + c * x - s * y, ty + s * x + c * y, angle + a
        return x, y, a

    return [
        (name, CLASSES[o["model"]], list(location(name)[:2]))
        for name, o in objects.items()
        if o["model"] in CLASSES
    ]


def rotate(points, a):
    c, s = math.cos(a), math.sin(a)
    return points @ np.array([[c, s], [-s, c]])


# 用实测静止扫描对齐参考雷达地图，位姿对齐完成后才比较物体位置。
def register(scan, raster):
    # 将启动时的实测激光扫描与独立的 5 厘米参考栅格做配准。
    # IMU 航向轴已与仿真世界轴对齐，这里再拟合剩余的小偏航差。
    origin = np.asarray(scan["origin"][:2])
    points = np.asarray(scan["xy"]) - origin
    if len(points) < 40 or not np.isfinite(points).all():
        raise ValueError("Stationary scan has insufficient finite returns")
    dt = distance_transform_edt(raster.cells != 100) * raster.resolution

    def distances(x, y):
        u = (x - raster.origin[0]) / raster.resolution - 0.5
        v = (y - raster.origin[1]) / raster.resolution - 0.5
        shape = u.shape
        return map_coordinates(
            dt, [v.ravel(), u.ravel()], order=1, mode="constant", cval=0.75, prefilter=False
        ).reshape(shape)

    def residual(p, xy=points):
        a = rotate(xy, p[2]) + p[:2]
        return distances(a[:, 0], a[:, 1])

    grid = np.arange(-4.9, 5.0, 0.10)
    seeds = []
    sub = points[::3]
    for y in grid:
        xall = grid[:, None] + sub[:, 0]
        cost = np.minimum(distances(xall, np.broadcast_to(y + sub[:, 1], xall.shape)), 0.35).mean(axis=1)
        i = cost.argmin()
        seeds.append((cost[i], grid[i], y))
    _, x, y = min(seeds)
    fit = least_squares(
        residual, [x, y, 0.0], bounds=([-6, -6, -0.20], [6, 6, 0.20]), loss="soft_l1", f_scale=0.025
    )
    offset = fit.x[:2] - rotate(origin, fit.x[2])
    median, p90 = np.percentile(residual(fit.x), [50, 90])
    if median > 0.06 or p90 > 0.15:
        raise ValueError(f"World registration unreliable: median {median:.3f}, p90 {p90:.3f} m")
    return offset, fit.x[2], [round(median, 4), round(p90, 4)]


# 按类别建立估计与真值的距离矩阵，门限内的一对一匹配用于统计命中、漏报和重复。
def evaluate(snapshot, scene_path, lidar_ref, gate):
    inventory = json.loads((snapshot / "objects.json").read_text())
    session = snapshot.parent / ".semantic-sessions" / inventory["mission_id"]
    captures = sorted(session.glob("scan-*.json"))
    if (snapshot / "first-lidar-scan.json").is_file():
        captures = [snapshot / "first-lidar-scan.json"]
    if not captures:
        raise ValueError("Need independent measured scan from this mission for world registration")
    scans = [json.loads(c.read_text()) for c in captures]
    scan = min(scans, key=lambda s: s["stamp_ns"])
    if scan["frame"] != inventory["map_frame"]:
        raise ValueError("Frame mismatch")
    offset, yaw, fit = register(scan, Raster(lidar_ref))
    actual = truth(yaml.safe_load(scene_path.read_text()))
    predicted = inventory["objects"]
    by_id = {o["id"]: o for o in predicted}
    matches, missing, extra = [], [], []
    for cls in sorted({a[1] for a in actual} | {o["class"] for o in predicted}):
        ref = [(k, p) for k, c, p in actual if c == cls]
        pred = [
            (o["id"], rotate(np.asarray(o["map_xy_m"]), yaw) + offset) for o in predicted if o["class"] == cls
        ]
        paired, used = set(), set()
        if ref and pred:
            d = np.linalg.norm(
                np.array([p for _, p in pred])[:, None, :] - np.array([p for _, p in ref]), axis=2
            )
            # 给越过门限的配对足够大代价，防止优化器为了缩短总距离而牺牲有效配对数。
            ii, jj = linear_sum_assignment(np.where(d <= gate, d, (len(pred) + len(ref) + 1) * gate))
            for i, j in zip(ii, jj):
                if d[i, j] <= gate:
                    obj = by_id[pred[i][0]]
                    matches.append(
                        dict(
                            id=obj["id"],
                            instance=ref[j][0],
                            label=cls,
                            error_m=round(d[i, j], 3),
                            observation_frames=obj["observations"],
                            image_tracks=len(obj["track_ids"]),
                            observation_span_s=round(
                                (obj["last_seen_ns"] - obj["first_seen_ns"]) * 1.0e-9, 2
                            ),
                        )
                    )
                    paired.add(i)
                    used.add(j)
        missing.extend(k for j, (k, _) in enumerate(ref) if j not in used)
        for i, (k, p) in enumerate(pred):
            if i not in paired:
                duplicates = [ref[j][0] for j in sorted(used) if np.linalg.norm(p - ref[j][1]) <= gate]
                extra.append(
                    dict(id=k, label=cls, world_xy=p.round(3).tolist(), duplicate_candidates=duplicates)
                )
    return dict(
        mission_id=inventory["mission_id"],
        scene_sha256=hashlib.sha256(scene_path.read_bytes()).hexdigest(),
        world_from_map_xy_yaw=[*offset.tolist(), float(yaw)],
        scan_fit_median_p90_m=fit,
        match_gate_m=gate,
        truth_counts=dict(Counter(a[1] for a in actual)),
        reported_counts=dict(Counter(o["class"] for o in predicted)),
        matched=len(matches),
        false_positive=len(extra),
        within_gate_of_already_matched_instance=sum(bool(o["duplicate_candidates"]) for o in extra),
        missed=len(missing),
        precision=len(matches) / len(predicted) if predicted else None,
        recall=len(matches) / len(actual) if actual else None,
        matches=matches,
        matched_error_median_p95_max_m=(
            np.percentile([m["error_m"] for m in matches], [50, 95, 100]).round(3).tolist()
            if matches
            else None
        ),
        unmatched_truth=missing,
        unmatched_reports=extra,
    )


# 将给定位置的真值点反投影到已记录画面，区分“当时没拍到”和“拍到了却没出框”。
def probe_exposures(snapshot, scene, transform, requested):
    """Offline image evidence at user-specified heights above the Gazebo floor."""
    locations = {name: (label, xy) for name, label, xy in truth(scene)}
    offset, yaw = np.array(transform[:2]), transform[2]
    probes = {}
    for name, height in requested:
        label, xy = locations[name]
        z = float(height)
        if not np.isfinite(z):
            raise ValueError("标注高度必须为有限值")
        position = np.r_[rotate(np.asarray(xy) - offset, -yaw), z]
        counts = dict(
            world_xyz_m=[*xy, z], calibrated_frames=0, in_frustum=0, inside_box=0, inside_full_box=0
        )
        probes[name] = label, position, counts
    with (snapshot / "detections.jsonl").open() as stream:
        for line in stream:
            f = json.loads(line)
            cal = f.get("calibration", {})
            if f.get("origin") is None or not cal.get("rotation_map_from_optical") or not cal.get("K"):
                continue
            image_from_map = (
                np.array(cal["K"]).reshape(3, 3) @ np.array(cal["rotation_map_from_optical"]).reshape(3, 3).T
            )
            for label, position, counts in probes.values():
                counts["calibrated_frames"] += 1
                u, v, depth = image_from_map @ (position - f["origin"])
                if depth <= 0.2 or not (0 <= u / depth < f["width"] and 0 <= v / depth < f["height"]):
                    continue
                counts["in_frustum"] += 1
                boxes = []
                for d in f["detections"]:
                    x1, y1, x2, y2 = d["bbox_xyxy"]
                    if d["class"] == label and x1 <= u / depth <= x2 and y1 <= v / depth <= y2:
                        boxes.append(d)
                counts["inside_box"] += bool(boxes)
                counts["inside_full_box"] += any(d.get("clipped") is False for d in boxes)
    return {name: counts for name, (_, _, counts) in probes.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--scene", type=Path, default=FIXTURES / "semantic_room/indoor_lab.yaml")
    parser.add_argument("--lidar-reference", type=Path, default=FIXTURES / "fortress_room/lidar_truth.yaml")
    parser.add_argument("--gate-m", type=float, default=0.65)
    parser.add_argument(
        "--probe",
        nargs=2,
        action="append",
        metavar=("INSTANCE", "WORLD_Z_M"),
        help="also project a scene annotation into the recorded images for diagnosis",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--require-perfect",
        action="store_true",
        help="exit with status 1 if any independently annotated instance is missed, duplicated or extra",
    )
    args = parser.parse_args()
    result = evaluate(args.snapshot, args.scene, args.lidar_reference, args.gate_m)
    if args.probe:
        result["offline_image_probes"] = probe_exposures(
            args.snapshot, yaml.safe_load(args.scene.read_text()), result["world_from_map_xy_yaw"], args.probe
        )
    report = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as writer:
            writer.write(report + "\n")
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(writer.name, args.output)
    print(report)
    if args.require_perfect and (result["missed"] or result["false_positive"]):
        raise SystemExit(1)
