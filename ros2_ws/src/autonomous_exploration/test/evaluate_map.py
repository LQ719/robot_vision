#!/usr/bin/env python3
"""仅用于离线评价。将里程计地图投影到独立真值栅格，统计从可达位姿能观测的自由格。"""
import argparse
import csv
from collections import deque
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image
import yaml


class Raster:
    def __init__(self, metadata):
        metadata = Path(metadata)
        spec = yaml.safe_load(metadata.read_text())
        if spec.get("mode", "trinary") != "trinary":
            raise ValueError("评价器需要 trinary 栅格")
        self.origin = list(map(float, spec["origin"]))
        self.resolution = float(spec["resolution"])
        if self.resolution <= 0 or len(self.origin) != 3:
            raise ValueError("栅格分辨率或原点无效")
        gray = np.asarray(Image.open(metadata.parent / spec["image"]).convert("L"))[::-1] / 255.
        probability = gray if int(spec.get("negate", 0)) else 1. - gray
        self.cells = np.full(gray.shape, -1, dtype=np.int8)
        self.cells[probability < spec["free_thresh"]] = 0
        self.cells[probability > spec["occupied_thresh"]] = 100

    # 评价图按格心采样，旋转过的地图要先用原点姿态换到世界坐标。
    def world(self, x, y):
        return transform((x + .5) * self.resolution, (y + .5) * self.resolution, self.origin)

    def index(self, x, y):
        u, v = inverse(x, y, self.origin)
        return np.floor(u / self.resolution).astype(int), np.floor(v / self.resolution).astype(int)


def transform(x, y, pose):
    tx, ty, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    return tx + c * x - s * y, ty + s * x + c * y


def inverse(x, y, pose):
    tx, ty, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    return c * (x - tx) + s * (y - ty), -s * (x - tx) + c * (y - ty)


# 在独立参考图上先留出车身半径，再求从起点连通的自由格，得到车能到达的分母。
def reachable_centers(free, start, radius_cells):
    # 用物理转动包络确定可达基座，不把算法自己用的探索地图带入评价器。
    h, w = free.shape
    n = math.ceil(radius_cells + .5)
    padded = np.pad(free, n)
    safe = free.copy()
    for dy in range(-n, n + 1):
        for dx in range(-n, n + 1):
            if math.hypot(max(0, abs(dx) - .5), max(0, abs(dy) - .5)) <= radius_cells:
                safe &= padded[n + dy:n + dy + h, n + dx:n + dx + w]
    x, y = start
    if not (0 <= x < w and 0 <= y < h and safe[y, x]):
        raise ValueError("参考图中的基座起点没有物理净空，请核对出生位姿和世界到 odom 的变换")
    reach = np.zeros_like(safe)
    reach[y, x] = True
    queue = deque([(x, y)])
    while queue:
        x, y = queue.popleft()
        for a, b in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= a < w and 0 <= b < h and safe[b, a] and not reach[b, a]:
                reach[b, a] = True
                queue.append((a, b))
    return reach


def line_free(free, x, y, u, v):
    # 从格心沿线检查穿过的栅格。恰过格角时同时验证两侧，不从墙角缝隙透视。
    dx, dy = abs(u - x), abs(v - y)
    sx, sy = (1 if u > x else -1), (1 if v > y else -1)
    i = j = 0
    while i < dx or j < dy:
        diff = (2 * i + 1) * dy - (2 * j + 1) * dx
        if diff == 0:
            if not (free[y, x + sx] and free[y + sy, x]):
                return False
            x, y, i, j = x + sx, y + sy, i + 1, j + 1
        elif diff < 0:
            x, i = x + sx, i + 1
        else:
            y, j = y + sy, j + 1
        if not free[y, x]:
            return False
    return True


# 从可达格检查激光量程和遮挡，得到传感器能看见的分母，包含部分车身无法进入的位置。
def observable_free(laser_free, centers, range_cells):
    views = centers & laser_free
    visible = views.copy()
    vy, vx = np.where(views)
    # 绝大多数墙边自由格从最近安全位姿可见；迪卡尔距离排序使首个成功视线即可终止。
    # 排除隔着实墙的连通分量，提高包含大片室外自由区的参考图的评估速度。
    connected = views.copy()
    h, w = views.shape
    border = views & ~(np.roll(views, 1, 0) & np.roll(views, -1, 0) &
                       np.roll(views, 1, 1) & np.roll(views, -1, 1))
    queue = deque(zip(*np.where(border)))
    while queue:
        y, x = queue.popleft()
        for a, b in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= a < w and 0 <= b < h and laser_free[b, a] and not connected[b, a]:
                connected[b, a] = True
                queue.append((b, a))
    for y, x in zip(*np.where(connected & ~views)):
        d2 = (vx - x) ** 2 + (vy - y) ** 2
        candidates = np.flatnonzero(d2 <= range_cells ** 2)
        for i in candidates[np.argsort(d2[candidates])]:
            if line_free(laser_free, int(x), int(y), int(vx[i]), int(vy[i])):
                visible[y, x] = True
                break
    return visible


# 把估计图配准到独立参考图后再计数，分别报告车体可达和传感器可见覆盖。
def evaluate(reference, floor, estimate, start_world, world_from_odom, radius, max_range, truth_track=None):
    if (reference.cells.shape != floor.cells.shape or reference.origin != floor.origin or
            reference.resolution != floor.resolution):
        raise ValueError("碰撞平面与雷达平面参考图必须共用栅格几何")
    centers = reachable_centers(floor.cells == 0, floor.index(*start_world), radius / floor.resolution)
    seen = observable_free(reference.cells == 0, centers, max_range / reference.resolution)
    ry, rx = np.indices(reference.cells.shape)
    wx, wy = reference.world(rx, ry)
    ox, oy = inverse(wx, wy, world_from_odom)
    ex, ey = estimate.index(ox, oy)
    inside = (ex >= 0) & (ey >= 0) & (ex < estimate.cells.shape[1]) & (ey < estimate.cells.shape[0])
    sampled = np.full(reference.cells.shape, -1, dtype=np.int8)
    sampled[inside] = estimate.cells[ey[inside], ex[inside]]
    count = np.count_nonzero
    total = int(count(seen))
    if total == 0:
        raise ValueError("真值可观测区域为空")
    correct = int(count(seen & (sampled == 0)))
    stats = dict(observable_free_cells=total, observed_free_cells=correct,
                 coverage=correct / total, observable_unknown_cells=int(count(seen & (sampled == -1))),
                 outside_estimate_cells=int(count(seen & ~inside)),
                 observable_marked_occupied_cells=int(count(seen & (sampled == 100))),
                 unobservable_reference_free_cells=int(count((reference.cells == 0) & ~seen)),
                 unreachable_center_free_cells=int(count((floor.cells == 0) & ~centers)),
                 false_free_on_reference_obstacles=int(count((reference.cells == 100) & (sampled == 0))),
                 reference_resolution_m=reference.resolution, world_from_odom=list(world_from_odom),
                 start_world=list(start_world), physical_radius_m=radius, lidar_range_m=max_range)
    # 独立分母一是车体中心实际可达的真值自由格，另一个是传感器可见的自由格。
    # 前者按完整物理包络在参考图上 flood-fill。漏扫格和估计图边界外格均留在分母中。
    reachable = int(count(centers))
    mapped = int(count(centers & (sampled == 0)))
    stats.update(reachable_free_cells=reachable, correctly_mapped_reachable_cells=mapped,
                 reachable_free_coverage=mapped / reachable,
                 reachable_unobserved_cells=int(count(centers & (sampled == -1))),
                 reachable_marked_occupied_cells=int(count(centers & (sampled == 100))),
                 reachable_free_area_m2=reachable * floor.resolution ** 2,
                 robot_center_coverage=None)
    if truth_track is not None:
        visited = np.zeros_like(centers)
        previous = None
        with Path(truth_track).open(newline="") as stream:
            for row in csv.DictReader(stream):
                point = float(row["x_m"]), float(row["y_m"])
                if not all(map(math.isfinite, point)):
                    raise ValueError("真值轨迹含无效坐标")
                # 在连续位置间加密取样，运动覆盖率为中心实际经过的真值可达格比例。
                start = previous if previous is not None else point
                n = max(1, math.ceil(math.dist(start, point) / (.25 * floor.resolution)))
                for i in range(1, n + 1):
                    x, y = floor.index(*(a + (b - a) * i / n for a, b in zip(start, point)))
                    if 0 <= y < visited.shape[0] and 0 <= x < visited.shape[1]:
                        visited[y, x] = True
                previous = point
        if previous is None:
            raise ValueError("真值轨迹为空")
        visited_count = int(count(visited & centers))
        stats.update(visited_reachable_center_cells=visited_count, robot_center_coverage=visited_count / reachable)
    image = np.full((*seen.shape, 3), 175, dtype=np.uint8)
    image[reference.cells == 100] = (40, 40, 42)
    image[seen] = (245, 188, 75)
    image[seen & (sampled == 0)] = (72, 163, 127)
    image[seen & (sampled == 100)] = (191, 73, 66)
    return stats, Image.fromarray(image[::-1])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reference", required=True, type=Path, help="世界坐标系中的雷达平面真值 YAML")
    ap.add_argument("--floor", type=Path, help="对低矮家具等使用独立的底盘碰撞真值 YAML")
    ap.add_argument("--estimate", required=True, type=Path)
    ap.add_argument("--start-world", nargs=2, type=float, required=True)
    ap.add_argument("--world-from-odom", nargs=3, type=float, required=True, metavar=("X", "Y", "YAW"))
    ap.add_argument("--radius", type=float, required=True)
    ap.add_argument("--range", type=float, required=True)
    ap.add_argument("--truth-trajectory", type=Path, help="可选世界系真值轨迹，含 x_m,y_m 列")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.radius <= 0 or args.range <= 0:
        ap.error("半径和量程必须为正值")
    ref = Raster(args.reference)
    stats, overlay = evaluate(ref, Raster(args.floor) if args.floor else ref, Raster(args.estimate),
                              args.start_world, args.world_from_odom, args.radius, args.range, args.truth_trajectory)
    stats.update(reference=str(args.reference), floor=str(args.floor or args.reference),
                 estimate=str(args.estimate))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n")
    overlay.save(args.output.with_suffix(".png"))
    print(f"可达自由格 {stats['correctly_mapped_reachable_cells']}/{stats['reachable_free_cells']} "
          f"= {stats['reachable_free_coverage']:.3%}，传感器可见格覆盖 {stats['coverage']:.3%}")


if __name__ == "__main__":
    main()
