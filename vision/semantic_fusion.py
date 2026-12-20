"""Fuse only measured image tracks and range/bearing evidence in one exploration frame."""

from collections import Counter, defaultdict
import math

import numpy as np

from .semantic_columns import add_column_groups, record_column
from .semantic_footprints import carton_contour, locate_footprints, measured_components, shared_box_contour

FOOTPRINT_CLASSES = {"chair", "table", "dining table", "cabinet", "refrigerator"}

# 拒绝三角定位后尺寸过小的家具。类别宽度下限只用于检验，不用来反推距离。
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


# Track 保存一次短期轨迹的证据。之后还要判断不同时段的轨迹是否指向同一物体。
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

    # 每个带框观测带有曝光戳与相机位置。同一位置反复拍摄只保留代表视图，防止静止高帧率放大权重。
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
        # 相机静止时连续拍摄的多帧只代表一个几何视点。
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


# 将多个轨迹的代表视图放进同一组数组，便于同时计算它们到候选点的几何误差。
def view_arrays(tracks):
    cells = {}
    for track in tracks:
        for cell, sample in track.views.items():
            if cell not in cells or sample[0] > cells[cell][0]:
                cells[cell] = sample
    values = list(cells.values())
    return tuple(np.array(v) for v in zip(*values)) if values else None


# 对“相机到候选点”的向量作沿视线和垂直视线分解，分别得到深度和横向残差。
def ray_errors(point, origins, rays):
    offsets = point - origins
    depth = np.einsum("ij,ij->i", offsets, rays)
    error = np.linalg.norm(offsets - depth[:, None] * rays, axis=1)
    return depth, error


# 检查激光落点能否稳定聚在一起，离散度太大时保留为待判轨迹。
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


# 两条轨迹若曾同时可见，合并时必须处理它们属于两个实例的可能性。
def overlaps_observations(a, b):
    return any(not x.seen.isdisjoint(y.seen) for x in a for y in b)


def radius(width):
    # 激光打在表面，框中心接近物体中部，两种估计可相差一部分物体宽度。
    return min(0.85, 0.20 + 0.34 * width)


def same_location(a, b):
    gate = radius(max(a["width"], b["width"]))
    if a["method"] == b["method"] == "multiview_bearings":
        gate = min(gate, max(0.14, 1.8 * (a["uncertainty"] + b["uncertainty"])))
    return np.linalg.norm(a["point"][:2] - b["point"][:2]) <= gate


# 用候选三维位置回看原始视线，检验多数观测的方向、距离与外观尺寸能否相容。
def compatible_view(track, estimate):
    values = view_arrays([track])
    if values is None or track.peak < 0.55:
        return False
    _, origins, rays, widths, _ = values
    depth, errors = ray_errors(estimate["point"], origins, rays)
    width = estimate["width"]
    # 激光只给扫描高度处的表面点，因此以水平面上的观测方位进行比较。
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


# 两条视线需要足够的移动基线和夹角才能产生候选，几乎平行时深度对噪声很敏感。
def ray_seeds(origins, rays):
    # 限制参与两两组合的数量以控制开销，提出候选点后仍用全部实测视角评分。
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


# 先提出位置再寻找共同支持它的轨迹。求解交点后还要重查观测一致性与激光约束。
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
            # 在同一地面位置做几次环视也只算一个平移视点。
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
                # 若轨迹已有集中且独立的激光表面支撑，候选位置还须与实测距离相符。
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
                    # 只用满足一致性条件的观测拟合，避免被截断而偏移的框拉偏位置。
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
                    # 墙遮住一侧轮廓时，墙面上的初始候选也可能通过筛选，
                    # 最终还要检查拟合出的物体中心是否落入激光高度处实测的空地。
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


def _relative_position(pairs, centre, width):
    """Fit the planar offset between co-visible objects, cancelling common yaw errors."""
    # 每个实际相机位置仅计一票。两个框来自同一次曝光，法向约束
    # n_b · (P_box + offset - camera) = 0，以箱体视线消除共同航向偏差。
    sites = {}
    for origin, base, top in pairs:
        u, v = np.asarray(base[:2]), np.asarray(top[:2])
        if np.linalg.norm(u) < .1 or np.linalg.norm(v) < .1 or u @ v <= 0:
            continue
        n = np.array([-v[1], v[0]]) / np.linalg.norm(v)
        b = -float(n @ u) * np.linalg.norm(centre - origin[:2]) / np.linalg.norm(u)
        if abs(b) <= .65 * width:
            sites.setdefault(tuple(np.round(origin[:2] / .16)), []).append((*n, b))
    if len(sites) < 5:
        return None
    obs = np.asarray([np.median(values, axis=0) for values in sites.values()])
    a, b = obs[:, :2], obs[:, 2]
    keep = np.ones(len(obs), dtype=bool)
    for _ in range(3):
        if keep.sum() < max(4, .65 * len(obs)) or np.linalg.cond(a[keep]) > 8:
            return None
        offset = np.linalg.lstsq(a[keep], b[keep], rcond=None)[0]
        keep = np.abs(a @ offset - b) < max(.035, .12 * width)
    if keep.sum() < max(4, .65 * len(obs)) or np.linalg.norm(offset) > .55 * width:
        return None
    return centre + offset


def _supported_bottles(groups, frames, cartons, grid):
    # 相邻小物体可能投影到同一激光截面之上。保留同帧多实例，不按半径强行合并。
    bottles = [g for g in groups if g["tracks"][0].label == "bottle"]
    if not bottles or not cartons:
        return set()
    owners = {t.key: i for i, g in enumerate(bottles + cartons) for t in g["tracks"]}
    pairs = defaultdict(list)
    for frame in frames:
        if frame.get("origin") is None:
            continue
        rays = [(owners.get((frame["segment"], d["track_id"])), d["ray"])
                for d in frame.get("detections", []) if d.get("ray") is not None and not d.get("clipped")
                and d["confidence"] >= .55]
        for i, top in rays:
            if i is None or i >= len(bottles):
                continue
            for j, base in rays:
                if j is not None and j >= len(bottles):
                    pairs[i, j - len(bottles)].append((np.asarray(frame["origin"]), base, top))
    deferred = set()
    for j, box in enumerate(cartons):
        support = box["estimate"]
        centre = support["point"][:2]
        on_top = []
        for i, g in enumerate(bottles):
            est = g["estimate"]
            if not est.get("height") or not pairs[i, j]:
                continue
            bottom = est["point"][2] - .5 * est["height"]
            lid = support["point"][2] + .5 * support["height"]
            if (abs(bottom - lid) > max(.10, 2 * grid.resolution) or
                    np.linalg.norm(est["point"][:2] - centre) > .75 * support["width"] + grid.resolution):
                continue
            refined = _relative_position(pairs[i, j], centre, support["width"])
            if refined is not None and np.linalg.norm(refined - est["point"][:2]) < 3 * est["uncertainty"]:
                est["point"][:2] = refined
                est["method"] = "relative_multiview_on_lidar_support"
                est["uncertainty"] = max(est["uncertainty"], support["uncertainty"])
            on_top.append(g)
        reliable = [g for g in on_top if g["estimate"]["method"] == "relative_multiview_on_lidar_support"]
        if len(reliable) != 1:
            continue
        strong = reliable[0]
        for other in on_top:
            if (other is strong or overlaps_observations(other["tracks"], strong["tracks"]) or
                    3 * other["estimate"]["views"] > strong["estimate"]["views"]):
                continue
            # 只在同一底座上有唯一强解，且弱解无独立相对定位时，将其保留为待确认。
            deferred.update(other["tracks"])
    return deferred


def _contour_views(tracks, estimate, centre):
    """Cross-check the lidar centre against independent, unclipped image bearings and scale."""
    samples = view_arrays(tracks)
    if not samples or estimate["views"] < 8 or estimate["parallax"] < math.radians(30):
        return False
    _, origins, rays, widths, _ = samples
    horizontal = rays[:, :2]
    norm = np.linalg.norm(horizontal, axis=1)
    direction = horizontal / np.maximum(norm[:, None], 1.e-6)
    offset = centre - origins[:, :2]
    depth = np.sum(direction * offset, axis=1)
    residual = np.linalg.norm(offset - direction * depth[:, None], axis=1)
    scale = widths * depth / estimate["width"]
    votes = (norm > .1) & (residual < .22 * estimate["width"]) & (.65 < scale) & (scale < 1.4)
    return np.count_nonzero(votes) >= max(8, .75 * len(votes))


def _verify_groups(groups, frames, parts, grid):
    """Resolve competing claims before assigning unmatched tracks or publishing landmarks."""
    cartons, open_supports, deferred = [], [], set()
    for g in groups:
        ts, est = g["tracks"], g["estimate"]
        if ts[0].label != "cardboard_box" or est["method"] != "multiview_bearings":
            continue
        contour = carton_contour(est, parts, grid)
        closed = contour is not None
        if not closed and est["views"] >= 8 and est["parallax"] >= math.radians(30):
            contour = carton_contour(est, parts, grid, allow_open=True)
        if contour is None:
            weak = len(ts) == 1 and est["views"] < 5 and est["parallax"] < math.radians(12)
            if not any(t.hits for t in ts) and (weak or grid.wall_tip_only(
                    est["point"], est["width"], est.get("height", 0.))):
                deferred.update(ts)
            continue
        centre, component = contour
        hits = [hit for t in ts for hit in t.hits]
        if hits:
            # 已有独立测距时，图像投票不能推翻与轮廓矛盾的实测数据。
            sampled = hits[::max(1, len(hits) // 64)]
            samples = np.asarray([p for _, p in sampled])[:, :2]
            residual = np.min(np.linalg.norm(samples[:, None] - component, axis=2), axis=1)
            agree = residual <= 2.5 * grid.resolution
            if np.count_nonzero(agree) < max(3, .5 * len(samples)):
                continue
            if not closed:
                # 缺边纸箱只为同帧瓶子提供支撑证据，保留三角测量的箱心。
                sites = {tuple(np.round(o[:2] / .16)) for (o, _), ok in zip(sampled, agree) if ok}
                if len(sites) >= 5 and _contour_views(ts, est, est["point"][:2]):
                    open_supports.append(g)
                continue
        elif not closed or not _contour_views(ts, est, centre):
            continue
        est["point"][:2] = centre
        est["method"] = "multiview_lidar_contour"
        est["uncertainty"] = max(grid.resolution, est["uncertainty"])
        g["supports"] = frozenset(map(tuple, component))
        cartons.append(g)

    for g in groups:
        ts, est = g["tracks"], g["estimate"]
        label = ts[0].label
        if label in ("cabinet", "refrigerator") and g.get("supports") and not any(t.hits for t in ts):
            # 柜子在远处时可能借用了前景纸箱的激光轮廓。若已有独立测距支持的
            # 箱体占据相同截面，保留柜子的二维检测，等待新的视角消除深度歧义。
            if any(len(c["supports"] & g["supports"]) >= .8 * len(g["supports"]) and
                   c["estimate"]["views"] > est["views"] for c in cartons):
                deferred.update(ts)
        if (label in FOOTPRINT_CLASSES and est["method"] == "multiview_bearings" and
                est["parallax"] < math.radians(12) and est["uncertainty"] > .25 * est["width"]):
            for other in groups:
                anchor = other["estimate"]
                if (other["tracks"][0].label == label and anchor["method"] == "multiview_lidar_footprint"
                        and not overlaps_observations(ts, other["tracks"])
                        and np.linalg.norm(anchor["point"][:2] - est["point"][:2]) <=
                        .5 * anchor["width"] + est["uncertainty"]):
                    deferred.update(ts)
                    break
    deferred.update(_supported_bottles(groups, frames, cartons + open_supports, grid))
    return [g for g in groups if not deferred.intersection(g["tracks"])], deferred


# 按类别收集轨迹证据，分别处理家具轮廓、可三角定位的物体与未决轨迹。
def fuse(frames, grid=None, *, slam=False):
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
            # 门洞遮挡会使可见轮廓的中心跟着墙边移动。
            # 仍保留此框及测距证据，供后续视角关联。
            for track in pool:
                for cell, probe in track.bearing_boxes.items():
                    if grid.occluded_box_edge(*probe[:4]):
                        track.views.pop(cell, None)
        localized = resolve_class(pool, grid, parts if grid and label == "cardboard_box" else ())
        if label == "bottle":
            add_column_groups(localized, pool, grid)
        groups.extend(localized)
    deferred = set()
    if slam and grid and parts is not None:
        groups, deferred = _verify_groups(groups, frames, parts, grid)
    placed = {t for g in groups for t in g["tracks"]}
    unplaced = []
    for t in tracks.values():
        if t in placed:
            continue
        matches = [] if t in deferred else [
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


# 将本次估计和上次发布的实例配对，复用稳定编号。重算一次地图不应给所有物体换名。
def stable_ids(objects, session, stamp, fallback=None):
    """Keep public IDs through new sightings, including worker restarts and manual saves."""
    import fcntl
    import json
    from .settings import atomic_json

    # 在线地图和 PNG 导出器可能同时处理同一个传感器时间戳。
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
