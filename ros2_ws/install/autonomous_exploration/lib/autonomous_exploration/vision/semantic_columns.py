"""Fuse intact bottle silhouettes with vertically cropped views using calibrated image planes."""

import math
from dataclasses import dataclass

import numpy as np


@dataclass
class ColumnView:
    origin: np.ndarray
    projection: np.ndarray
    normal: np.ndarray
    ray: np.ndarray | None
    box: tuple[float, float, float, float]
    focal: tuple[float, float]
    cut: str
    confidence: float


def record_column(samples, frame, det, origin):
    cal = frame.get("calibration", {})
    if det["confidence"] < 0.65 or not cal.get("K"):
        return
    left, top, right, bottom = det["bbox_xyxy"]
    width, height = frame["width"], frame["height"]
    if min(left, width - right) < 4 or right - left < 5 or bottom - top < 5:
        return
    at_top, at_bottom = top < 4, height - bottom < 4
    if at_top and at_bottom:
        return
    cut = "top" if at_top else "bottom" if at_bottom else ""
    if not cut and (det.get("clipped") or not det.get("ray")):
        return
    k = np.asarray(cal["K"]).reshape(3, 3)
    projection = k @ np.asarray(cal["rotation_map_from_optical"]).reshape(3, 3).T
    u = (left + right) * 0.5
    normal = projection[0] - u * projection[2]
    normal /= np.linalg.norm(normal)
    # A pan supplies fresh measurements of one bearing, without creating a new baseline.
    key = (*np.round(origin[:2] / 0.09).astype(int), int(12 * u / width), cut)
    if key not in samples or det["confidence"] > samples[key].confidence:
        samples[key] = ColumnView(
            origin, projection, normal, None if cut else np.asarray(det["ray"]),
            (left, top, right, bottom), (k[0, 0], k[1, 1]), cut, det["confidence"],
        )


def limited(samples, cut):
    selected = [p for p in samples.values() if bool(p.cut) == cut]
    if len(selected) > 14:
        selected = [selected[i] for i in np.linspace(0, len(selected) - 1, 14, dtype=int)]
    return selected


def reprojection(point, views, physical_height=None):
    widths, heights = [], []
    for v in views:
        projected = v.projection @ (point - v.origin)
        depth = projected[2]
        if not 0.22 < depth < 8:
            continue
        x, y = projected[:2] / depth
        left, top, right, bottom = v.box
        w, h = right - left, bottom - top
        if abs(x - (left + right) / 2) > 2.0 + 0.24 * w:
            continue
        if not v.cut and abs(y - (top + bottom) / 2) > 2.0 + 0.25 * h:
            continue
        if v.cut:
            # The centre may lie past the cropped edge. The visible part must still
            # overlap the projected height measured from the intact view.
            half = 0.72 * physical_height * v.focal[1] / depth + 3
            if bottom < y - half or top > y + half or h > 2.1 * half:
                continue
        widths.append(w * depth / v.focal[0])
        heights.append(h * depth / v.focal[1])
    if len(widths) < max(2, 0.75 * len(views)):
        return None
    return float(np.median(widths)), float(np.median(heights))


def estimate_columns(full, cropped):
    seeds, angles, origins = [], [], []
    for a in full:
        for b in cropped:
            if np.linalg.norm(a.origin[:2] - b.origin[:2]) < 0.45:
                continue
            crossing = b.normal @ a.ray
            angle = abs(crossing)
            if angle < 0.17:
                continue
            distance = b.normal @ (b.origin - a.origin) / crossing
            if not 0.22 < distance < 8:
                continue
            seeds.append(a.origin + distance * a.ray)
            angles.append(angle)
            origins.extend((a.origin[:2], b.origin[:2]))
    if len(seeds) < max(4, 0.65 * len(full) * len(cropped)):
        return None
    point = np.median(seeds, axis=0)
    spread = float(np.percentile(np.linalg.norm(seeds - point, axis=1), 80))
    if point[2] < 0 or spread > 0.10:
        return None
    intact = reprojection(point, full)
    if not intact:
        return None
    partial = reprojection(point, cropped, intact[1])
    if not partial or not 0.63 <= partial[0] / intact[0] <= 1.60:
        return None
    sites = len(np.unique(np.round(np.asarray(origins) / 0.20), axis=0))
    angle = float(np.median(angles))
    return dict(
        point=point, width=intact[0], height=intact[1], method="multiview_image_columns",
        uncertainty=max(0.07, spread + 0.015 / angle), views=sites,
        parallax=math.asin(min(1.0, angle)),
    )


def add_column_groups(groups, tracks, grid):
    claimed = {t for g in groups for t in g["tracks"]}
    usable = [t for t in tracks if t not in claimed and len(t.seen) >= 3]
    full = [(t, limited(t.columns, False)) for t in usable]
    cropped = [(t, limited(t.columns, True)) for t in usable]
    candidates = []
    for a, views in full:
        if len(views) < 2:
            continue
        for b, partial in cropped:
            if len(partial) < 2 or (a is not b and not a.seen.isdisjoint(b.seen)):
                continue
            est = estimate_columns(views, partial)
            if est and (not grid or grid.footprint(est["point"], est["width"], est["height"])):
                candidates.append(({a, b}, est))
    for owners, estimate in sorted(candidates, key=lambda v: v[1]["uncertainty"]):
        centre = estimate["point"]
        if owners & claimed or any(
            owners & others and np.linalg.norm(centre - other["point"]) > 0.22
            for others, other in candidates
        ):
            continue
        nearby = [
            g for g in groups
            if np.linalg.norm(g["estimate"]["point"] - centre) <= 0.16
            and all(t.seen.isdisjoint(u.seen) for t in owners for u in g["tracks"])
        ]
        ordered = sorted(owners, key=lambda t: t.key)
        if nearby:
            if len(nearby) != 1:
                continue
            nearby[0]["tracks"].extend(ordered)
        else:
            groups.append(dict(tracks=ordered, estimate=estimate))
        claimed.update(owners)
