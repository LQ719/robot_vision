"""Local laser coverage and reachable goals in measured odometry coordinates."""

from collections import deque

import cv2
import numpy as np


# 独立巡检的局部栅格分别记录激光测到的区域、相机看过的位置和车体走过的位置。
class SurveyGrid:
    def __init__(self, resolution=0.16, cells=321):
        self.res = resolution
        self.n = cells
        self.origin = None
        self.odds = np.zeros((cells, cells), np.int16)
        self.visual = np.zeros_like(self.odds, np.uint8)
        self.visited = np.zeros_like(self.visual)
        self.goal_visits = np.zeros_like(self.visual)
        self.last_rays = None
        self.visual_frames = 0
        self.clipped = False

    def cell(self, xy):
        return tuple(np.floor((np.asarray(xy)[:2] - self.origin) / self.res).astype(int))

    def world(self, cell):
        return self.origin + (np.asarray(cell) + 0.5) * self.res

    def inside(self, pt):
        return 0 <= pt[0] < self.n and 0 <= pt[1] < self.n

    # 把有效的激光束投到平面，将终点前的自由空间与障碍端点分开记账。
    def scan(self, origin, rotation, msg, stamp):
        if self.origin is None:
            self.origin = np.array(origin[:2]) - self.n * self.res / 2
        start = self.cell(origin)
        if not self.inside(start):
            self.clipped = True
            return
        ranges = np.asarray(msg.ranges, dtype=float)
        valid = (ranges >= msg.range_min) & ((ranges <= msg.range_max) | np.isposinf(ranges))
        angles = msg.angle_min + np.arange(len(ranges)) * msg.angle_increment
        r = np.minimum(ranges[valid], msg.range_max)
        angles = angles[valid]
        local = np.column_stack((r * np.cos(angles), r * np.sin(angles), np.zeros_like(r)))
        endpoints = local @ rotation.T + origin
        pixels = np.floor((endpoints[:, :2] - self.origin) / self.res).astype(int)
        hit = np.isfinite(ranges[valid]) & (r < msg.range_max - 0.03)
        clear, obstacles = np.zeros_like(self.visual), np.zeros_like(self.visual)
        for pt, stopped in zip(pixels, hit):
            end = tuple(pt)
            cv2.line(clear, start, end, 1, 1)
            if self.inside(end) and stopped:
                obstacles[end[1], end[0]] = 1
            if not self.inside(end):
                self.clipped = True
        np.clip(self.odds - clear + 5 * obstacles, -8, 12, out=self.odds)
        self.last_rays = (stamp, start, endpoints, pixels)

    # 只有实际相机观测与激光证据配得上时才增加视觉覆盖，沿路走过不能代替看过。
    def observe(self, ns, optical_from_odom, info):
        if self.last_rays is None or self.origin is None:
            return
        stamp, start, points, pixels = self.last_rays
        if abs(stamp - ns) > 100_000_000:
            return
        mat, offset = optical_from_odom
        optical = points @ mat.T + offset
        z = optical[:, 2]
        inds = np.where(z > 0.1)[0]
        u = info.k[0] * optical[inds, 0] / z[inds] + info.k[2]
        v = info.k[4] * optical[inds, 1] / z[inds] + info.k[5]
        for i in inds[(u >= 0) & (u < info.width) & (v >= 0) & (v < info.height)]:
            cv2.line(self.visual, start, tuple(pixels[i]), 1, 1)
        self.visual_frames += 1

    def mark_position(self, xy):
        if self.origin is not None:
            pt = self.cell(xy)
            if self.inside(pt):
                self.visited[pt[1], pt[0]] = 1

    # 到障碍或未知边界的距离乘分辨率得到米，用要求的净空筛出可行格。
    def walkable(self, clearance):
        free = self.odds < 0
        separation = cv2.distanceTransform(free.astype(np.uint8), cv2.DIST_L2, 5)
        return free & (separation * self.res >= clearance)

    # 以当前位置为起点作连通搜索，在可行区域选择前沿并沿父格回溯路线。
    def plan(self, xy, clearance):
        if self.origin is None:
            return [], "waiting_for_laser_map"
        start = self.cell(xy)
        allowed = self.walkable(clearance)
        if not self.inside(start) or not allowed[start[1], start[0]]:
            return [], "insufficient_local_clearance"
        # 只搜索从车当前位置经已观测自由格能够连通的区域。
        parent = {start: None}
        todo = deque([start])
        while todo:
            x, y = todo.popleft()
            for pt in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if self.inside(pt) and allowed[pt[1], pt[0]] and pt not in parent:
                    parent[pt] = (x, y)
                    todo.append(pt)
        points = np.array(list(parent), dtype=int)
        x, y = points.T
        dist = np.hypot(x - start[0], y - start[1]) * self.res
        boundary = cv2.dilate((self.odds == 0).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(
            bool
        )
        unvisited = (
            cv2.distanceTransform((self.visited == 0).astype(np.uint8), cv2.DIST_L2, 5) * self.res
        )
        candidates = (dist > 0.65) & (unvisited[y, x] > 0.48) & (self.goal_visits[y, x] == 0)
        if not candidates.any():
            return [], "reachable_frontiers_exhausted"
        score = (
            2 * boundary[y, x]
            + 1.5 * (self.visual[y, x] == 0)
            + np.minimum(unvisited[y, x], 2)
            - 0.38 * dist
        )
        score[~candidates] = -np.inf
        goal = tuple(points[score.argmax()])
        cells = [goal]
        while cells[-1] != start:
            cells.append(parent[cells[-1]])
        cells.reverse()
        return [tuple(self.world(c)) for c in cells], "route"

    def exclude_goal(self, xy):
        if self.origin is not None:
            cv2.circle(self.goal_visits, self.cell(xy), max(1, round(0.45 / self.res)), 1, -1)

    # 恢复覆盖前核对上一趟的停车位姿、时间与栅格形状，避免拼接不连续的地图。
    def restore(self, directory, mission, pose):
        old = mission.get("final_pose") or {}
        if not (
            mission.get("gazebo_verified")
            and mission.get("stopped_verified")
            and old.get("frame") == pose["frame"] == "odom"
            and 0 <= pose["stamp_ns"] - old["stamp_ns"] <= 600_000_000_000
            and np.linalg.norm(np.asarray(pose["xy"]) - old["xy"]) < 0.10
            and abs(np.arctan2(np.sin(pose["yaw"] - old["yaw"]), np.cos(pose["yaw"] - old["yaw"])))
            < 0.15
        ):
            raise ValueError("与上次停车的里程计位置、方向或仿真时间不连续")
        with np.load(directory / "coverage.npz", allow_pickle=False) as data:
            origin = data["origin_xy"]
            if (
                origin.shape != (2,)
                or not np.isfinite(origin).all()
                or float(data["resolution"]) != self.res
            ):
                raise ValueError("覆盖网格坐标或分辨率不兼容")
            for key, arr in (
                ("log_odds", self.odds),
                ("visually_observed", self.visual),
                ("visited_centers", self.visited),
            ):
                if data[key].shape != arr.shape:
                    raise ValueError("栅格尺寸不符")
                arr[:] = data[key]
            self.origin = origin.copy()
            if "excluded_goals" in data:
                self.goal_visits[:] = data["excluded_goals"]
        self.visual_frames = mission["coverage"]["laser_projected_camera_frames"]
        self.clipped = mission["coverage"]["grid_clipped"]
        self.last_rays = None

    # 报告区分已观察、已访问和局部网格分母，不能据此推断整个房间的真值面积。
    def summary(self):
        free = self.odds < 0
        known = free | (self.odds >= 2)
        ys, xs = np.where(known)
        area = self.res**2
        surveyed = int(known.sum())
        seen = int((free & (self.visual != 0)).sum())
        bounds = (
            None if not surveyed else [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
        )
        bounds_cells = (
            0 if not bounds else (bounds[2] - bounds[0] + 1) * (bounds[3] - bounds[1] + 1)
        )
        return {
            "frame": "odom",
            "grid_m": self.res,
            "origin_xy": self.origin.tolist() if self.origin is not None else None,
            "sampled_bounds_cells": bounds,
            "grid_clipped": self.clipped,
            "laser_known_free_m2": round(int(free.sum()) * area, 3),
            "camera_seen_free_m2": round(seen * area, 3) if self.visual_frames else None,
            "known_free_not_seen_m2": round((int(free.sum()) - seen) * area, 3)
            if self.visual_frames
            else None,
            "unknown_in_sampled_rectangle_m2": round((bounds_cells - surveyed) * area, 3)
            if surveyed
            else None,
            "visited_center_cells": int(self.visited.sum()),
            "laser_projected_camera_frames": self.visual_frames,
            "whole_room_coverage_fraction": None,
        }

    def save(self, directory):
        np.savez_compressed(
            directory / "coverage.npz",
            log_odds=self.odds,
            visually_observed=self.visual,
            visited_centers=self.visited,
            excluded_goals=self.goal_visits,
            resolution=self.res,
            origin_xy=self.origin if self.origin is not None else [],
        )
        if self.origin is None:
            return
        image = np.full((*self.odds.shape, 3), 105, np.uint8)
        image[self.odds < 0] = [225, 225, 225]
        image[(self.odds < 0) & (self.visual != 0)] = [170, 215, 170]
        image[self.odds >= 2] = [38, 38, 38]
        image[self.visited != 0] = [205, 104, 32]
        x, y, w, h = cv2.boundingRect(((self.odds != 0) | (self.visited != 0)).astype(np.uint8))
        cropped = np.flipud(image[max(0, y - 2) : y + h + 2, max(0, x - 2) : x + w + 2])
        cv2.imwrite(
            str(directory / "plots" / "coverage.png"),
            cv2.resize(cropped, None, fx=5, fy=5, interpolation=cv2.INTER_NEAREST),
        )
