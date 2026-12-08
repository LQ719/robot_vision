"""Read board-side ROS sensors. Scene truth is not an input to this module."""

import math
import threading
import time
from collections import deque

import numpy as np
from geometry_msgs.msg import Transform, TransformStamped, Vector3
from nav_msgs.msg import Odometry
from rclpy.time import Time
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import CameraInfo, LaserScan
from tf2_ros import Buffer, TransformException, TransformListener

from .rosio import SENSOR_QOS, stamp_ns
from .spatial import rotation


# 扇区内的无效距离按无可用净空处理，原地转向还需要接近整圈的观测。
def scan_clearance(msg):
    ranges = np.asarray(msg.ranges)
    angles = msg.angle_min + np.arange(len(ranges)) * msg.angle_increment
    in_range = (ranges >= msg.range_min) & ((ranges <= msg.range_max) | np.isposinf(ranges))
    masked = np.where(in_range, np.minimum(ranges, msg.range_max), 0.0)

    def sector(lo, hi):
        a = (angles >= lo) & (angles <= hi)
        vals = masked[a]
        return float(vals.min()) if vals.size else 0.0

    # 原地转向需要整圈净空，某扇区有无效读数就不能认定该扇区安全。
    full = angles.size >= 8 and abs(msg.angle_increment) * angles.size >= math.radians(350)
    return {"front": sector(-0.48, 0.48), "all": float(masked.min()) if full else 0.0}


# 将雷达点同时投到图像和里程计系，只有框内支撑明确的回波才可作为物体的测距证据。
def laser_support(msg, optical, odom, info, boxes):
    """Accept isolated laser clusters only when both depth edges and image extents agree."""
    ranges = np.array(msg.ranges, dtype=float)
    angle = msg.angle_min + np.arange(len(ranges)) * msg.angle_increment
    finite = np.isfinite(ranges) & (ranges >= msg.range_min) & (ranges <= msg.range_max)
    r = np.where(finite, ranges, 0.0)
    pts = np.column_stack((r * np.cos(angle), r * np.sin(angle), np.zeros_like(r)))
    camera = pts @ optical[0].T + optical[1]
    z = camera[:, 2]
    front = finite & (z > 0.18)
    safe = np.where(front, z, 1.0)
    u = info.p[0] * camera[:, 0] / safe + info.p[2]
    v = info.p[5] * camera[:, 1] / safe + info.p[6]
    masks = []
    for b in boxes:
        x1, y1, x2, y2 = b
        masks.append(front & (u >= x1) & (u < x2) & (v >= y1 + 2) & (v < y2 - 2))
    if not masks:
        return []
    exclusive = np.sum(masks, axis=0) == 1
    out = []
    for b, mask in zip(boxes, masks):
        ids = np.flatnonzero(mask & exclusive)
        groups = (
            np.split(
                ids, np.flatnonzero((np.diff(ids) != 1) | (np.abs(np.diff(r[ids])) > 0.20)) + 1
            )
            if len(ids)
            else []
        )
        valid = []
        for group in groups:
            if len(group) < 3:
                continue
            left, right = int(group[0]) - 1, int(group[-1]) + 1
            if left < 0 or right >= len(r):
                continue
            depth = float(np.median(r[group]))
            neighbours = ranges[[left, right]]
            sides = np.isposinf(neighbours) | (
                (neighbours <= msg.range_max) & (neighbours > depth + 0.20)
            )
            span = float(np.ptp(u[group]))
            if not sides.all() or np.ptp(r[group]) > 0.25 or span < 0.35 * (b[2] - b[0]):
                continue
            if abs(np.median(u[group]) - (b[0] + b[2]) / 2) > 0.23 * (b[2] - b[0]):
                continue
            pos = np.median(pts[group] @ odom[0].T + odom[1], axis=0)
            valid.append(
                {"xyz_odom": pos.round(3).tolist(), "beams": len(group), "range_m": round(depth, 3)}
            )
        out.append(valid[0] if len(valid) == 1 else None)
    return out


class PatrolSensors:
    def __init__(self, node, topics, grid):
        self.grid = grid
        self.buffer = Buffer()
        self.odom_buffer = Buffer()
        self.listener = TransformListener(self.buffer, node)
        self.lock = threading.RLock()
        self.poses = deque(maxlen=120)
        self.scans = deque(maxlen=8)
        self.infos = deque(maxlen=8)
        self.arrived = {}
        self.clock_ns = None
        self.distance = 0.0
        self.discontinuity = False
        self.clearance = {"front": 0.0, "all": 0.0}
        self.mapped_stamp = None
        self.last_visual = 0.0
        self.subs = [
            node.create_subscription(typ, topics[key], cb, SENSOR_QOS)
            for key, typ, cb in [
                ("odom", Odometry, self.odom),
                ("scan", LaserScan, self.scan),
                ("clock", Clock, self.clock),
                ("camera_info", CameraInfo, self.info),
            ]
        ]

    def clock(self, msg):
        n = msg.clock.sec * 10**9 + msg.clock.nanosec
        if n != self.clock_ns:
            if self.clock_ns is not None and n < self.clock_ns:
                self.discontinuity = True
            self.clock_ns = n
            self.arrived["clock"] = time.monotonic()

    # 以源时间保存位姿和速度，检查回拨或异常跳变，后续查询才可以对应到曝光时刻。
    def odom(self, msg):
        ns = stamp_ns(msg.header)
        q = msg.pose.pose.orientation
        p = msg.pose.pose.position
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
        v, w = msg.twist.twist.linear.x, msg.twist.twist.angular.z
        if (
            msg.header.frame_id != "odom"
            or msg.child_frame_id != "base_link"
            or ns <= 0
            or not all(map(math.isfinite, (p.x, p.y, p.z, yaw, v, w)))
            or abs(q.x**2 + q.y**2 + q.z**2 + q.w**2 - 1) > 0.02
        ):
            return
        value = {
            "frame": "odom",
            "child": "base_link",
            "stamp_ns": ns,
            "xy": [p.x, p.y],
            "yaw": yaw,
            "v": v,
            "w": w,
        }
        with self.lock:
            if self.poses:
                old = self.poses[-1]
                dt = (ns - old["stamp_ns"]) * 1e-9
                if dt == 0:
                    return
                dist = math.dist(value["xy"], old["xy"])
                if dt < 0 or dist > 0.12 + max(dt, 0) * 0.8:
                    self.discontinuity = True
                else:
                    self.distance += dist
            self.poses.append(value)
            self.odom_buffer.set_transform(
                TransformStamped(
                    header=msg.header,
                    child_frame_id=msg.child_frame_id,
                    transform=Transform(translation=Vector3(x=p.x, y=p.y, z=p.z), rotation=q),
                ),
                "observed_odometry",
            )
            self.grid.mark_position(value["xy"])
            self.arrived["odom"] = time.monotonic()

    def scan(self, msg):
        if (
            not msg.header.frame_id
            or not len(msg.ranges)
            or not (0 < msg.range_min < msg.range_max)
        ):
            return
        with self.lock:
            self.scans.append(msg)
            self.clearance = scan_clearance(msg)
            self.arrived["scan"] = time.monotonic()

    def info(self, msg):
        if msg.k[0] > 0 and msg.k[4] > 0:
            with self.lock:
                self.infos.append(msg)

    # 在指定时刻查 TF，必要时把底盘静态外参与缓存的里程计变换组合起来。
    def tf(self, target, source, stamp):
        when = Time.from_msg(stamp)

        def lookup(buffer, to_frame, from_frame):
            x = buffer.lookup_transform(to_frame, from_frame, when).transform
            return rotation(x.rotation), np.array(
                [x.translation.x, x.translation.y, x.translation.z]
            )

        try:
            return lookup(self.buffer, target, source)
        except (TransformException, ValueError):
            pass
        # 仿真桥可能先送达里程计，再送达 TF。用带戳的里程计在请求时刻插值，
        # 超出历史范围时不能外推。
        try:
            if target == "odom":
                r1, t1 = lookup(self.odom_buffer, "odom", "base_link")
                r2, t2 = lookup(self.buffer, "base_link", source)
            elif source == "odom":
                r1, t1 = lookup(self.buffer, target, "base_link")
                r2, t2 = lookup(self.odom_buffer, "base_link", "odom")
            else:
                return None
            return r1 @ r2, r1 @ t2 + t1
        except (TransformException, ValueError):
            return None

    # 将新的扫描在激光采样时刻投到巡检栅格，避免在图像回调里重复投同一帧。
    def update_grid(self):
        with self.lock:
            for msg in reversed(self.scans):
                ns = stamp_ns(msg.header)
                if self.mapped_stamp is not None and ns <= self.mapped_stamp:
                    break
                x = self.tf("odom", msg.header.frame_id, msg.header.stamp)
                if x is not None:
                    self.grid.scan(x[1], x[0], msg, ns)
                    self.mapped_stamp = ns
                    break

    # 相机内参和曝光时的旋转共同确定旧轨迹在新画面中的位置。
    def tracking_camera(self, msg):
        ns = stamp_ns(msg.header)
        with self.lock:
            info = next(
                (
                    i
                    for i in reversed(self.infos)
                    if i.header.frame_id == msg.header.frame_id
                    and i.width == msg.width
                    and i.height == msg.height
                    and (stamp_ns(i.header) == 0 or abs(stamp_ns(i.header) - ns) < 150_000_000)
                ),
                None,
            )
            if info is None or max(map(abs, info.d), default=0.0) > 1e-5:
                return None
            camera = self.tf(msg.header.frame_id, "odom", msg.header.stamp)
            if camera is None:
                return None
            r, t = camera
            k = np.array(info.k).reshape(3, 3)
            if not np.isfinite(k).all() or abs(np.linalg.det(k)) < 1e-8:
                return None
            return k @ r, r.T @ np.linalg.inv(k), -r.T @ t

    # 从缓存中选与本帧相近的位姿、内参和激光，证据不足时仍可保留二维检测。
    def context(self, msg, detections):
        header = msg.header
        ns = stamp_ns(header)
        with self.lock:
            near = min(self.poses, key=lambda p: abs(p["stamp_ns"] - ns), default=None)
            pose = near if near and abs(near["stamp_ns"] - ns) <= 100_000_000 else None
            now = time.monotonic()
            lag = (
                (self.clock_ns - ns) * 1e-6
                if self.clock_ns is not None
                and now - self.arrived.get("clock", -1e9) < 0.4
                and self.clock_ns >= ns
                else None
            )
            infos = [
                i
                for i in self.infos
                if i.header.frame_id == header.frame_id
                and i.width == msg.width
                and i.height == msg.height
                and (stamp_ns(i.header) == 0 or abs(stamp_ns(i.header) - ns) < 150_000_000)
            ]
            scan = min(self.scans, key=lambda s: abs(stamp_ns(s.header) - ns), default=None)
            if not infos or scan is None or abs(stamp_ns(scan.header) - ns) > 80_000_000:
                return pose, lag
            info = infos[-1]
            if now - self.last_visual > 0.22:
                x = self.tf(header.frame_id, "odom", header.stamp)
                if x is not None:
                    self.grid.observe(ns, x, info)
                    self.last_visual = now
            # 两个变换分别采用各自传感器的采样时刻，补偿先后测量期间的底盘运动。
            camera = self.tf(header.frame_id, "odom", header.stamp)
            laser = self.tf("odom", scan.header.frame_id, scan.header.stamp)
            if (
                detections
                and camera is not None
                and laser is not None
                and max([abs(k) for k in info.d] or [0]) < 1e-5
            ):
                optical = (camera[0] @ laser[0], camera[0] @ laser[1] + camera[1])
                supports = laser_support(
                    scan, optical, laser, info, [d["bbox_xyxy"] for d in detections]
                )
                for d, support in zip(detections, supports):
                    d["laser_support"] = support
            return pose, lag
