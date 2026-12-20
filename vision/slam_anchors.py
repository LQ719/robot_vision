"""Tie each exposure to nearby Karto vertices. Never use a current map/odom TF for past images."""
import csv
import json
import math

import numpy as np


def vertices(message):
    return {m.id: (m.pose.position.x, m.pose.position.y) for m in message.markers
            if m.ns == "slam_toolbox" and m.action == m.ADD and m.header.frame_id == "map"
            and math.isfinite(m.pose.position.x) and math.isfinite(m.pose.position.y)}


def decode_anchors(data):
    """Validate the compact C++ projection of one complete map-frame vertex set."""
    try:
        packet = json.loads(data)
        stamp = packet["stamp_ns"]
        if packet["frame"] != "map" or type(stamp) is not int or stamp <= 0:
            return None
        result = {}
        for key, x, y in packet["vertices"]:
            if (type(key) is not int or not 0 <= key <= 10000000 or key in result
                    or type(x) not in (int, float) or type(y) not in (int, float)
                    or not math.isfinite(x) or not math.isfinite(y)):
                return None
            result[key] = (x, y)
        return (stamp, result) if result else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def read_vertices(path):
    with path.open() as stream:
        return {int(row["id"]): (float(row["x_m"]), float(row["y_m"]))
                for row in csv.DictReader(stream)}


def anchor_for(origin, graph):
    if not graph or origin is None:
        return None
    # Choose from recent poses to disambiguate repeated visits to the same place.
    last = max(graph)
    key = min((i for i in graph if i > last - 8), key=lambda i: math.dist(graph[i], origin[:2]))
    p = graph[key]
    if math.dist(p, origin[:2]) > .65:
        return None
    anchor = [[key, *p]]
    for offset in range(1, 21):
        other = key + (offset // 2 if offset % 2 == 0 else -(offset + 1) // 2)
        if other in graph and .20 <= math.dist(p, graph[other]) <= 1.2:
            anchor.append([other, *graph[other]])
            break
    return anchor


def reproject(frames, graph):
    """Rebuild rays, measured hits and camera matrices before association and triangulation."""
    for frame in frames:
        if frame.get("origin") is None:
            continue
        anchors = frame.get("slam_anchors")
        if not anchors or any(i not in graph for i, _, _ in anchors):
            frame.update(origin=None, geometry="unverified_slam_anchor")
            continue
        # 已位于这版图上的观测无需再求旋转。上次校正后基线可能略短于选锚阈值。
        if all((x, y) == tuple(graph[k]) for k, x, y in anchors):
            continue
        i, x, y = anchors[0]
        a, b = np.array([x, y]), np.asarray(graph[i])
        angle = 0.
        if len(anchors) == 2:
            j, u, v = anchors[1]
            old = np.array([u, v]) - a
            new = graph[j] - b
            length = np.linalg.norm(old)
            if length < .20 or abs(np.linalg.norm(new) - length) > .10 * length:
                frame.update(origin=None, geometry="ambiguous_slam_rotation")
                continue
            angle = math.atan2(*new[::-1]) - math.atan2(*old[::-1])
        elif np.linalg.norm(b - a) >= .08:
            # A single translated vertex cannot constrain the camera heading.
            frame.update(origin=None, geometry="ambiguous_slam_heading")
            continue
        c, s = math.cos(angle), math.sin(angle)
        rot = np.array([[c, -s, 0.], [s, c, 0.], [0., 0., 1.]])
        shift = np.r_[b - rot[:2, :2] @ a, 0.]
        frame["origin"] = (rot @ frame["origin"] + shift).tolist()
        for det in frame["detections"]:
            if det.get("ray") is not None:
                det["ray"] = (rot @ det["ray"]).tolist()
            if det.get("laser_xyz_m") is not None:
                det["laser_xyz_m"] = (rot @ det["laser_xyz_m"] + shift).tolist()
        cal = frame.get("calibration", {})
        if "rotation_map_from_optical" in cal:
            matrix = np.array(cal["rotation_map_from_optical"]).reshape(3, 3)
            cal["rotation_map_from_optical"] = (rot @ matrix).ravel().tolist()
        # Portable exports can be processed again without applying the same correction twice.
        frame["slam_anchors"] = [[i, *graph[i]] for i, _, _ in anchors]
