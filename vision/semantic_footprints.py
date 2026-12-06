"""Match calibrated detections to furniture supports actually observed by planar lidar."""

from collections import deque
from itertools import combinations

import numpy as np


def measured_components(grid):
    yy, xx = np.where(grid.cells >= 65)
    remaining = set(zip(xx.tolist(), yy.tolist()))
    parts = []
    while remaining:
        seed = remaining.pop()
        points, queue = [seed], deque([seed])
        while queue:
            x, y = queue.popleft()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = (x + dx, y + dy)
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        points.append(neighbor)
                        queue.append(neighbor)
        xy = grid.origin + ((np.asarray(points) + 0.5) * grid.resolution) @ grid.rotation.T
        if np.ptp(xy, axis=0).max() < 2.5:
            parts.append(xy)
    return sorted(parts, key=lambda p: tuple(p.mean(axis=0)))


def measured_shapes(parts, label, resolution):
    if label in ("cabinet", "refrigerator"):
        for points in parts:
            if len(points) < 5:
                continue
            low, high = points.min(axis=0), points.max(axis=0)
            size = high - low
            if 0.23 <= min(size) and 0.40 <= max(size) <= 2.4:
                # Only observed cells are projected, including for a partial cabinet face.
                yield (low + high) * 0.5, points, float(np.linalg.norm(size)), 1.0
        return
    chair = label == "chair"
    max_side = 0.80 if chair else 2.2
    legs = np.array([p.mean(axis=0) for p in parts if np.ptp(p, axis=0).max() <= 0.21])
    used = set()
    for i, origin in enumerate(legs):
        delta = legs - origin
        distance = np.linalg.norm(delta, axis=1)
        nearby = [j for j in np.argsort(distance)[:22] if 0.18 <= distance[j] <= max_side]
        for j, k in combinations(nearby, 2):
            if abs(delta[j] @ delta[k]) > 0.15 * distance[j] * distance[k]:
                continue
            if chair and max(distance[j], distance[k]) > 2 * min(distance[j], distance[k]):
                continue
            # A measured right angle gives a footprint centre along the opposite diagonal.
            fourth = legs[j] + legs[k] - origin
            dist = np.linalg.norm(legs - fourth, axis=1)
            other = int(dist.argmin())
            ids = [i, j, k]
            if other not in ids and dist[other] <= max(
                2.2 * resolution, 0.075 * max(distance[j], distance[k])
            ):
                ids.append(other)
            if chair and len(ids) < 4:
                continue
            key = tuple(sorted(ids))
            if key in used:
                continue
            used.add(key)
            centre = legs[ids].mean(axis=0) if len(ids) == 4 else (legs[j] + legs[k]) * 0.5
            yield (
                centre,
                legs[ids],
                float(np.linalg.norm(legs[j] - legs[k])),
                (1.35 if len(ids) == 4 else 0.72),
            )


def visible(grid, origin, target, cache):
    key = (*np.round(origin[:2] / 0.12).astype(int), *np.round(target / grid.resolution).astype(int))
    if key not in cache:
        delta = target - origin[:2]
        distance = np.linalg.norm(delta)
        along = np.arange(0.14, distance - 0.18, grid.resolution * 0.8)
        xy = origin[:2] + along[:, None] * delta / max(0.01, distance)
        ij = np.floor(((xy - grid.origin) @ grid.rotation) / grid.resolution).astype(int)
        valid = (ij >= 0).all(axis=1) & (ij[:, 0] < grid.cells.shape[1]) & (ij[:, 1] < grid.cells.shape[0])
        values = grid.cells[ij[valid, 1], ij[valid, 0]]
        cache[key] = bool(
            len(values) and np.all(valid) and not np.any(values >= 65) and np.mean(values < 0) < 0.25
        )
    return cache[key]


def projected_match(probe, support, grid, cache):
    origin, matrix, box, width, _ = probe
    h = (support - origin) @ matrix.T
    if h[:, 2].min() <= 0.18 or h[:, 2].min() > 8.0:
        return 0.0
    uv = h[:, :2] / h[:, 2, None]
    x1, y1, x2, y2 = box
    left, right = max(0.0, uv[:, 0].min()), min(width, uv[:, 0].max())
    overlap = max(0.0, min(right, x2) - max(left, x1))
    iou = overlap / max(1.0, max(right, x2) - min(left, x1))
    if iou < 0.40:
        return 0.0
    inside = (
        (uv[:, 0] >= x1 - 0.04 * (x2 - x1))
        & (uv[:, 0] <= x2 + 0.04 * (x2 - x1))
        & (uv[:, 1] >= y1 + 0.02 * (y2 - y1))
        & (uv[:, 1] <= y2 + 0.04 * (y2 - y1))
    )
    if inside.sum() < 2:
        return 0.0
    if not any(visible(grid, origin, xy, cache) for xy in support[inside, :2]):
        return 0.0
    return float(iou)


def locate_footprints(pool, parts, grid):
    available = [t for t in pool if t.probes and t.peak >= 0.65 and len(t.seen) >= 3]
    available.sort(key=lambda t: -len(t.seen))
    cache, proposals = {}, []
    for centre, corners, width, weight in measured_shapes(parts, pool[0].label, grid.resolution):
        support = np.column_stack([corners, np.full(len(corners), grid.z)])
        strong, weak, origins, scores = [], [], [], []
        for t in available:
            probes = list(t.probes.values())
            quality = np.array([projected_match(p, support, grid, cache) for p in probes])
            good = quality >= 0.56
            if np.mean(quality >= 0.40) >= 0.38:
                weak.append(t)
            if (
                good.mean() < 0.55
                or not good.any()
                or any(not t.seen.isdisjoint(other.seen) for other in strong)
            ):
                continue
            strong.append(t)
            for p, q in zip(probes, quality):
                if q >= 0.56:
                    origins.append(p[0])
                    scores.append(q)
        if not origins or np.linalg.norm(np.ptp(origins, axis=0)) < 0.18:
            continue
        views = len(set(tuple(v) for v in np.round(np.array(origins)[:, :2] / 0.16).astype(int)))
        if views < 3:
            continue
        score = weight * np.median(scores) * (views + 0.5 * len(strong))
        est = dict(
            point=np.array([*centre, grid.z]),
            method="multiview_lidar_footprint",
            width=width,
            uncertainty=max(grid.resolution * 2, width * 0.13),
            views=views,
            parallax=None,
        )
        supports = frozenset(tuple(p) for p in corners)
        proposals.append((score, strong, weak, est, supports))
    groups, taken, possible = [], set(), set()
    prior_supports = []
    for _, strong, weak, estimate, supports in sorted(proposals, key=lambda v: -v[0]):
        # Overlapping boxes and partial hypotheses for the same supports compete for their image tracks.
        if any(t in taken for t in strong) or any(
            len(supports & previous) >= 2 for previous in prior_supports
        ):
            continue
        groups.append({"tracks": list(strong), "estimate": estimate})
        prior_supports.append(supports)
        taken.update(strong)
        possible.update(weak)
    return groups, taken | possible
