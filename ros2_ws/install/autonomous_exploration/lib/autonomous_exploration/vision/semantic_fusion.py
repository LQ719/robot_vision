"""Fuse only measured image tracks and range/bearing evidence in one exploration frame."""

from collections import Counter, defaultdict
import math

import numpy as np

from .semantic_columns import add_column_groups, record_column
from .semantic_footprints import locate_footprints, measured_components, shared_box_contour

FOOTPRINT_CLASSES = {"chair", "table", "dining table", "cabinet", "refrigerator"}

# Reject implausibly tiny triangulated furniture. These lower bounds never set a range.
MIN_WIDTH = {
    "table": 0.18,
    "dining table": 0.18,
    "chair": 0.12,
    "cabinet": 0.12,
    "bed": 0.30,
    "couch": 0.30,
    "refrigerator": 0.16,
    "bench": 0.16,
}


class Track:
    def __init__(self, key, label):
        self.key, self.label = key, label
        self.seen = set()
        self.views = {}
        self.bearing_boxes = {}
        self.columns = {}
        self.hits = []
        self.probes = {}
        self.best = None
        self.peak = 0.0
        self.score_sum = 0.0

    def add(self, frame, det):
        stamp, score = frame["stamp_ns"], det["confidence"]
        if stamp in self.seen:
            return
        self.seen.add(stamp)
        self.score_sum += score
        self.peak = max(self.peak, score)
        priority = score + (0.10 if det.get("clipped") is False else 0.0)
        if det.get("evidence") and (self.best is None or priority > self.best[0]):
            self.best = (priority, score, det["evidence"], stamp, det["bbox_xyxy"])
        if score < 0.5 or frame.get("origin") is None:
            return
        origin = np.asarray(frame["origin"])
        if self.label == "bottle":
            record_column(self.columns, frame, det, origin)
        if det.get("laser_xyz_m") is not None:
            self.hits.append((origin, det["laser_xyz_m"]))
        cal = frame.get("calibration", {})
        probe = None
        if self.label in FOOTPRINT_CLASSES and cal.get("K"):
            matrix = (
                np.array(cal["K"]).reshape(3, 3) @ np.array(cal["rotation_map_from_optical"]).reshape(3, 3).T
            )
            site = tuple(np.round(origin / 0.14).astype(int))
            probe = (origin, matrix, det["bbox_xyxy"], frame["width"], priority)
            if site not in self.probes or priority > self.probes[site][-1]:
                self.probes[site] = probe
        if det.get("clipped") or not det.get("ray"):
            return
        # Repeated images from a stationary camera are one geometric viewpoint.
        cell = tuple(np.floor(origin / 0.09).astype(int))
        view = (
            score,
            origin,
            np.asarray(det["ray"]),
            det["angular_width"],
            det["angular_width"]
            * (det["bbox_xyxy"][3] - det["bbox_xyxy"][1])
            / max(1.0, det["bbox_xyxy"][2] - det["bbox_xyxy"][0]),
        )
        if cell not in self.views or score > self.views[cell][0]:
            self.views[cell] = view
            if probe is not None:
                self.bearing_boxes[cell] = probe
            else:
                self.bearing_boxes.pop(cell, None)


def view_arrays(tracks):
    cells = {}
    for track in tracks:
        for cell, sample in track.views.items():
            if cell not in cells or sample[0] > cells[cell][0]:
                cells[cell] = sample
    values = list(cells.values())
    return tuple(np.array(v) for v in zip(*values)) if values else None


def ray_errors(point, origins, rays):
    offsets = point - origins
    depth = np.einsum("ij,ij->i", offsets, rays)
    error = np.linalg.norm(offsets - depth[:, None] * rays, axis=1)
    return depth, error


def laser_estimate(track):
    if len(track.hits) < 3:
        return None
    origins, points = (np.asarray(v) for v in zip(*track.hits))
    if np.linalg.norm(np.ptp(origins, axis=0)) < 0.18:
        return None
    estimate = np.median(points, axis=0)
    deviations = np.linalg.norm(points[:, :2] - estimate[:2], axis=1)
    if np.percentile(deviations, 80) > 0.25:
        return None
    width = 0.4
    if track.views:
        width = np.median([v[3] * np.linalg.norm(estimate - v[1]) for v in track.views.values()])
    return dict(
        point=estimate,
        width=float(width),
        uncertainty=float(max(0.12, width * 0.25, np.median(deviations))),
        method="laser_surface",
        parallax=None,
        views=len(set(tuple(np.round(o, 1)) for o in origins)),
    )


def overlaps_observations(a, b):
    return any(not x.seen.isdisjoint(y.seen) for x in a for y in b)


def radius(width):
    # A surface return and a box centre can differ by a fraction of the object's extent.
    return min(0.85, 0.20 + 0.34 * width)


def same_location(a, b):
    gate = radius(max(a["width"], b["width"]))
    if a["method"] == b["method"] == "multiview_bearings":
        gate = min(gate, max(0.14, 1.8 * (a["uncertainty"] + b["uncertainty"])))
    return np.linalg.norm(a["point"][:2] - b["point"][:2]) <= gate


def compatible_view(track, estimate):
    values = view_arrays([track])
    if values is None or track.peak < 0.55:
        return False
    _, origins, rays, widths, _ = values
    depth, errors = ray_errors(estimate["point"], origins, rays)
    width = estimate["width"]
    # Laser supplies a point at scan height, so compare horizontal bearing to its surface.
    if estimate["method"] in ("laser_surface", "multiview_lidar_footprint"):
        rel = estimate["point"][:2] - origins[:, :2]
        horizontal = rays[:, :2] / np.maximum(1.0e-6, np.linalg.norm(rays[:, :2], axis=1)[:, None])
        depth = (rel * horizontal).sum(axis=1)
        errors = abs(rel[:, 0] * horizontal[:, 1] - rel[:, 1] * horizontal[:, 0])
    sizes = widths * depth
    good = (
        (depth > 0.18)
        & (depth < 8.0)
        & (sizes > 0.4 * width)
        & (sizes < 2.5 * width)
        & (errors < 0.06 + 0.19 * width + np.maximum(depth, 0) * 0.012)
    )
    return good.mean() >= 0.75


def ray_seeds(origins, rays):
    # Bound pair generation; all measured viewpoints still score each proposed location.
    ids = np.linspace(0, len(rays) - 1, min(len(rays), 180), dtype=int)
    origins, rays = origins[ids], rays[ids]
    seeds = {}
    for i, (origin, ray) in enumerate(zip(origins, rays)):
        delta = origins - origin
        cosine = rays @ ray
        denom = np.maximum(1.0 - cosine**2, 1.0e-9)
        along = delta @ ray
        right = np.einsum("ij,ij->i", delta, rays)
        a = (along - cosine * right) / denom
        b = cosine * a - right
        p, q = origin + a[:, None] * ray, origins + b[:, None] * rays
        good = (
            (np.arange(len(rays)) > i)
            & (denom > 0.012)
            & (np.linalg.norm(delta, axis=1) > 0.32)
            & (np.minimum(a, b) > 0.22)
            & (np.maximum(a, b) < 8.0)
            & (p[:, 2] > -0.12)
            & (np.linalg.norm(p - q, axis=1) < 0.12)
        )
        for point in (p[good] + q[good]) * 0.5:
            seeds.setdefault(tuple(np.round(point / 0.12).astype(int)), point)
    return list(seeds.values())


def resolve_class(pool, grid=None, box_parts=()):
    eligible = [t for t in pool if len(t.seen) >= 3 and t.peak >= 0.65]
    groups = []
    unused = set(eligible)
    while unused:
        pool_views = [(i, v) for i, t in enumerate(eligible) if t in unused for v in t.views.values()]
        best = None
        if len(pool_views) >= 3:
            owners = np.array([i for i, _ in pool_views])
            _, origins, rays, widths, heights = (np.array(v) for v in zip(*(v for _, v in pool_views)))
            sizes = np.bincount(owners, minlength=len(eligible))
            # Count translated camera locations once even after multiple yaw sweeps.
            _, sites = np.unique(np.round(origins[:, :2] / 0.20).astype(int), axis=0, return_inverse=True)
            for point in ray_seeds(origins, rays):
                depth, err = ray_errors(point, origins, rays)
                span = widths * depth
                height = heights * depth
                tol = 0.030 + np.maximum(depth, 0) * np.clip(0.09 * widths, 0.006, 0.035)
                mask = (depth > 0.22) & (depth < 8.0) & (err < tol * 1.65)
                if mask.sum() < 3:
                    continue
                h, w = np.median(height[mask]), np.median(span[mask])
                mask &= (height > h * 0.68) & (height < h * 1.47) & (span > w * 0.42) & (span < w * 2.35)
                counts = np.bincount(owners[mask], minlength=len(eligible))
                valid = (counts > 0) & (counts >= sizes * 0.60)
                ids = sorted(np.flatnonzero(valid), key=lambda i: (-counts[i], i))
                source = []
                for i in ids:
                    if not overlaps_observations([eligible[i]], source):
                        source.append(eligible[i])
                    else:
                        valid[i] = False
                mask &= valid[owners]
                if not source or mask.sum() < 3:
                    continue
                dirs = rays[mask]
                end = dirs[np.argmin(dirs @ dirs[0])]
                angle = math.acos(float(np.clip((dirs @ end).min(), -1, 1)))
                if angle < 0.105 or np.linalg.norm(np.ptp(origins[mask], axis=0)) < 0.32:
                    continue
                w = float(np.median(span[mask]))
                if w < MIN_WIDTH.get(source[0].label, 0.025):
                    continue
                support = grid.footprint(point, w, float(np.median(height[mask]))) if grid else 1.0
                if not support:
                    continue
                # If a track observes a compact isolated laser surface, require metric agreement.
                measured = [np.median([p for _, p in t.hits], axis=0) for t in source if len(t.hits) >= 3]
                consistent = sum(np.linalg.norm(p[:2] - point[:2]) < radius(w) + 0.08 for p in measured)
                if measured and not consistent:
                    continue
                sites_n = len(set(sites[mask]))
                jitter = float(np.median(abs(height[mask] / np.median(height[mask]) - 1.0)))
                accuracy = float(np.median(err[mask] / tol[mask]))
                score = sites_n + min(4, len(source)) * 0.65 + min(4, consistent) * 1.7
                score *= support * min(1.0, angle / 0.29) / (1.0 + 2.8 * jitter + 0.38 * accuracy)
                if best is None or score > best[0]:
                    # Fit from the inliers; a drifting partial box must not pull the solution.
                    rr, oo = rays[mask], origins[mask]
                    mats = np.eye(3) - rr[:, :, None] * rr[:, None, :]
                    weight = 1 / np.maximum(0.035, tol[mask]) ** 2
                    matrix = np.einsum("i,ijk->jk", weight, mats)
                    if np.linalg.cond(matrix) > 1800:
                        continue
                    refined = np.linalg.solve(matrix, np.einsum("i,ijk,ik->j", weight, mats, oo))
                    if np.linalg.norm(refined - point) > radius(w):
                        continue
                    final_depth, residual = ray_errors(refined, oo, rr)
                    if np.any((final_depth <= 0.18) | (final_depth >= 8.0)):
                        continue
                    w = float(np.median(widths[mask] * final_depth))
                    h = float(np.median(heights[mask] * final_depth))
                    # An edge occluded by a wall can give a valid seed on the wall, yet
                    # the fitted box centre lies in measured empty space at laser height.
                    if w < MIN_WIDTH.get(source[0].label, 0.025) or (
                        grid and not grid.footprint(refined, w, h)
                    ):
                        continue
                    if measured and all(
                        np.linalg.norm(p[:2] - refined[:2]) >= radius(w) + 0.08 for p in measured
                    ):
                        continue
                    uncertainty = max(
                        0.055,
                        float(
                            (np.median(residual) + 0.008 + 0.003 * np.median(depth[mask]))
                            / math.sin(min(angle, math.pi / 2))
                        ),
                    )
                    if uncertainty > min(0.50, 0.23 + 0.15 * w):
                        continue
                    best = (
                        score,
                        source,
                        dict(
                            point=refined,
                            width=w,
                            height=h,
                            uncertainty=uncertainty,
                            method="multiview_bearings",
                            parallax=angle,
                            views=sites_n,
                        ),
                    )
        if best:
            _, source, estimate = best
        else:
            ranged = [(t, laser_estimate(t)) for t in eligible if t in unused]
            ranged = [(t, e) for t, e in ranged if e is not None]
            if not ranged:
                break
            t, estimate = max(ranged, key=lambda pair: len(pair[0].hits))
            source = [t]
        unused.difference_update(source)
        nearby = [
            g
            for g in groups
            if not overlaps_observations(source, g["tracks"]) and (
                same_location(g["estimate"], estimate)
                or (box_parts and shared_box_contour(g["estimate"], estimate, box_parts, grid))
            )
        ]
        if len(nearby) == 1:
            group = nearby[0]
            group["tracks"].extend(source)
            if box_parts and estimate["width"] > group["estimate"]["width"] and shared_box_contour(
                group["estimate"], estimate, box_parts, grid
            ):
                group["estimate"] = estimate
        elif nearby:
            continue
        else:
            group = dict(tracks=list(source), estimate=estimate)
            groups.append(group)
        for t in eligible:
            if (
                t in unused
                and not overlaps_observations([t], group["tracks"])
                and compatible_view(t, group["estimate"])
            ):
                group["tracks"].append(t)
                unused.remove(t)
    return groups


def fuse(frames, grid=None):
    tracks = {}
    raw = Counter()
    for f in frames:
        for d in f.get("detections", []):
            key = (f["segment"], d["track_id"])
            if key not in tracks:
                tracks[key] = Track(key, d["class"])
            tracks[key].add(f, d)
            raw[d["class"]] += 1

    groups = []
    by_label = defaultdict(list)
    for track in tracks.values():
        by_label[track.label].append(track)
    parts = None
    for label, pool in by_label.items():
        if grid and parts is None and (label == "cardboard_box" or any(t.probes for t in pool)):
            parts = measured_components(grid)
        if grid and any(t.probes for t in pool):
            anchors, claimed = locate_footprints(pool, parts, grid)
            groups.extend(anchors)
            pool = [t for t in pool if t not in claimed]
            # A silhouette visible only through a doorway has an image centre tied to
            # the occluding wall. Keep the detection and its range evidence for later association.
            for track in pool:
                for cell, probe in track.bearing_boxes.items():
                    if grid.occluded_box_edge(*probe[:4]):
                        track.views.pop(cell, None)
        localized = resolve_class(pool, grid, parts if grid and label == "cardboard_box" else ())
        if label == "bottle":
            add_column_groups(localized, pool, grid)
        groups.extend(localized)
    placed = {t for g in groups for t in g["tracks"]}
    unplaced = []
    for t in tracks.values():
        if t in placed:
            continue
        matches = [
            g
            for g in groups
            if t.label == g["tracks"][0].label
            and not overlaps_observations([t], g["tracks"])
            and compatible_view(t, g["estimate"])
        ]
        if len(matches) == 1:
            matches[0]["tracks"].append(t)
        else:
            unplaced.append(t)

    objects = []
    for g in groups:
        ts, est = g["tracks"], g["estimate"]
        times = set.union(*(t.seen for t in ts))
        seed = min(ts, key=lambda t: min(t.seen))
        evidence = max((t.best for t in ts if t.best), default=None)
        objects.append(
            dict(
                id=f"{seed.key[0]}-{seed.key[1]:04d}",
                **{"class": seed.label},
                confidence=max(t.peak for t in ts),
                mean_confidence=round(sum(t.score_sum for t in ts) / len(times), 4),
                map_xy_m=est["point"][:2].round(2).tolist(),
                method=est["method"],
                uncertainty_m=round(max(est["uncertainty"], 0.16 * est["width"]), 2),
                geometric_views=est["views"],
                parallax_deg=round(math.degrees(est["parallax"]), 1) if est["parallax"] else None,
                observations=len(times),
                first_seen_ns=min(times),
                last_seen_ns=max(times),
                track_ids=[f"{t.key[0]}/{t.key[1]}" for t in ts],
                best_view=dict(
                    source=evidence[2], stamp_ns=evidence[3], confidence=evidence[1], bbox_xyxy=evidence[4]
                )
                if evidence
                else None,
            )
        )
    objects.sort(key=lambda o: (o["first_seen_ns"], o["id"]))
    for n, obj in enumerate(objects, 1):
        obj["map_label"] = f"{n:02d}"
    unresolved = [
        dict(
            track=f"{t.key[0]}/{t.key[1]}",
            **{"class": t.label},
            observations=len(t.seen),
            confidence=t.peak,
            map_xy_m=None,
        )
        for t in unplaced
    ]
    return objects, unresolved, dict(raw)


def stable_ids(objects, session, stamp, fallback=None):
    """Keep public IDs through new sightings, including worker restarts and manual saves."""
    import fcntl
    import json
    from .settings import atomic_json

    # Both the live map and the PNG exporter can materialize the same sensor timestamp.
    session.mkdir(parents=True, exist_ok=True)
    registry = session / "object-ids.json"
    with (session / ".object-ids.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = (
            json.loads(registry.read_text())
            if registry.is_file()
            else (fallback or {"next": 1, "stamp": -1, "entries": {}})
        )
        pairs = []
        for i, obj in enumerate(objects):
            tracks = set(obj["track_ids"])
            for ident, entry in old["entries"].items():
                if entry["class"] == obj["class"]:
                    common = len(tracks.intersection(entry["tracks"]))
                    if common:
                        pairs.append((-common, math.dist(obj["map_xy_m"], entry["xy"]), ident, i))
        used, assigned = set(), {}
        for _, _, ident, i in sorted(pairs):
            if i not in assigned and ident not in used:
                assigned[i] = ident
                used.add(ident)
        for i, obj in enumerate(objects):
            ident = assigned.get(i)
            if ident is None:
                ident = f"OBJ-{old['next']:04d}"
                old["next"] += 1
            obj["id"] = ident
            obj["map_label"] = ident[4:]
            if stamp >= old["stamp"] or ident not in old["entries"]:
                old["entries"][ident] = {
                    "class": obj["class"],
                    "xy": obj["map_xy_m"],
                    "tracks": obj["track_ids"],
                }
        old["stamp"] = max(stamp, old["stamp"])
        atomic_json(registry, old)
        return old
