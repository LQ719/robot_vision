"""Optional geometry for a registered rectified RGB-D optical camera."""

import math
import threading
from collections import deque

import numpy as np
from nav_msgs.msg import OccupancyGrid
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, Image
from tf2_ros import Buffer, TransformException, TransformListener

from .rosio import SENSOR_QOS, pixels, stamp_ns


def rotation(q):
    v = np.array([q.x, q.y, q.z, q.w])
    norm = np.linalg.norm(v)
    if not np.isfinite(norm) or abs(norm - 1) > 0.02:
        raise ValueError("无效的 TF 四元数")
    x, y, z, w = v / norm
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


# 由像素、相机内参和光轴深度反投影为相机坐标下的三维点，长度单位与深度一致。
def camera_point(u, v, z, projection):
    fx, fy, cx, cy = projection
    return np.array([(u - cx) * z / fx, (v - cy) * z / fy, z])


# 在框内部取有效的深度样本，减少边界像素混入背景的机会。
def surface_point(box, depth, projection, cfg):
    x1, y1, x2, y2 = box
    u, v = int((x1 + x2) / 2), int((y1 + y2) / 2)
    dx, dy = max(1, int((x2 - x1) * 0.1)), max(1, int((y2 - y1) * 0.1))
    region = depth[max(0, v - dy) : v + dy + 1, max(0, u - dx) : u + dx + 1]
    valid = region[np.isfinite(region) & (region >= cfg["near_m"]) & (region <= cfg["far_m"])]
    if len(valid) < max(5, region.size * 0.6):
        return None
    z = float(np.median(valid))
    q10, q90 = np.percentile(valid, [10, 90])
    if q90 - q10 > max(0.15, z * 0.12):
        return None
    return camera_point(u, v, z, projection)


def runs(values):
    values = np.flatnonzero(values)
    groups = np.split(values, np.where(np.diff(values) != 1)[0] + 1)
    return [[int(g[0]), int(g[-1])] for g in groups if len(g)]


class Coverage:
    def __init__(self):
        self.key = self.grid = self.seen = self.visited = None
        self.had_depth = False

    # 接受新地图时核对坐标系和几何，已访问位置只有在几何兼容时才能沿用。
    def use_grid(self, msg):
        meta = msg.info
        if (
            not np.isfinite(meta.resolution)
            or meta.resolution <= 0
            or len(msg.data) != meta.width * meta.height
        ):
            return False
        pose = meta.origin
        key = (
            msg.header.frame_id,
            meta.width,
            meta.height,
            meta.resolution,
            pose.position.x,
            pose.position.y,
            pose.orientation.z,
            pose.orientation.w,
        )
        if abs(pose.orientation.x) + abs(pose.orientation.y) > 1e-4:
            return False
        if key != self.key:
            self.to_grid = rotation(pose.orientation)[:2, :2].T / meta.resolution
            self.origin_xy = np.array(key[4:6])
            self.seen = np.zeros((meta.height, meta.width), dtype=bool)
            self.visited = np.zeros_like(self.seen)
            self.had_depth = False
            self.key = key
        self.grid = np.frombuffer(msg.data, dtype=np.int8).reshape(self.seen.shape)
        return True

    def visit(self, msg, base_position):
        if self.use_grid(msg):
            x, y = np.floor(self.to_grid @ (base_position[:2] - self.origin_xy)).astype(int)
            if 0 <= x < msg.info.width and 0 <= y < msg.info.height and self.grid[y, x] == 0:
                self.visited[y, x] = True

    # 沿深度可见范围标记已观测格，访问格与相机看过的格分别统计。
    def add(self, msg, depth, projection, matrix, origin, cfg):
        if not self.use_grid(msg):
            return
        meta = msg.info
        start = self.to_grid @ (origin[:2] - self.origin_xy)
        height, width = depth.shape
        for v in range(height // 4, 3 * height // 4 + 1, max(1, height // 4)):
            for u in range(0, width, max(1, width // 32)):
                z = depth[v, u]
                if not cfg["near_m"] <= z <= cfg["far_m"]:
                    continue
                self.had_depth = True
                point = matrix @ camera_point(u, v, z, projection) + origin
                end = self.to_grid @ (point[:2] - self.origin_xy)
                length = np.max(np.abs(end - start))
                for x, y in np.floor(
                    np.linspace(start, end, max(2, math.ceil(2 * length) + 1))
                ).astype(int):
                    if not (0 <= x < meta.width and 0 <= y < meta.height and self.grid[y, x] == 0):
                        break
                    self.seen[y, x] = True

    def summary(self):
        if self.key is None:
            return None
        free = self.grid == 0
        return {
            "method": "registered_depth_rays_projected_onto_free_grid"
            if self.had_depth
            else "robot_visits_only",
            "frame": self.key[0],
            "width": self.key[1],
            "height": self.key[2],
            "resolution_m": self.key[3],
            "origin_xy_qz_qw": self.key[4:],
            "indexing": "inclusive row-major runs; index=y*width+x",
            "visited_free": runs(self.visited & free),
            "observed_free": runs(self.seen & free) if self.had_depth else None,
            "unobserved_free": runs(~self.seen & free) if self.had_depth else None,
        }


class Spatial:
    def __init__(self, node, cfg):
        self.cfg = cfg
        self.buffer = Buffer()
        self.listener = TransformListener(self.buffer, node)
        self.lock = threading.Lock()
        self.depths, self.infos = deque(maxlen=5), deque(maxlen=6)
        self.grid = None
        self.coverage = Coverage()
        self.subscriptions = []
        if bool(cfg["registered_rectified_depth_topic"]) != bool(cfg["camera_info_topic"]):
            raise ValueError("配准深度与 CameraInfo 需成对配置")
        for topic, typ, buf in [
            (cfg["registered_rectified_depth_topic"], Image, self.depths),
            (cfg["camera_info_topic"], CameraInfo, self.infos),
        ]:
            if topic:

                def append(msg, target=buf):
                    with self.lock:
                        target.append(msg)

                self.subscriptions.append(node.create_subscription(typ, topic, append, SENSOR_QOS))
                if typ is CameraInfo:
                    latched = QoSProfile(
                        depth=1,
                        reliability=ReliabilityPolicy.BEST_EFFORT,
                        durability=DurabilityPolicy.TRANSIENT_LOCAL,
                    )
                    self.subscriptions.append(node.create_subscription(typ, topic, append, latched))
        if cfg["occupancy_topic"]:

            def set_grid(msg):
                with self.lock:
                    self.grid = msg

            # 同时处理为晚加入订阅者保留的静态图和定期重新发布的易失地图。
            for durability in (DurabilityPolicy.TRANSIENT_LOCAL, DurabilityPolicy.VOLATILE):
                qos = QoSProfile(
                    depth=1, reliability=ReliabilityPolicy.BEST_EFFORT, durability=durability
                )
                self.subscriptions.append(
                    node.create_subscription(OccupancyGrid, cfg["occupancy_topic"], set_grid, qos)
                )

    # 仿真时钟回拨后清理带时间的历史，避免上一时间段的数据被当成本帧观测。
    def reset_clock(self):
        # 时间回拨后清理带戳的变换与深度缓存，防止意外匹配到上一轮仿真数据。
        self.buffer.clear()
        with self.lock:
            self.depths.clear()
            static_info = [m for m in self.infos if stamp_ns(m.header) == 0]
            self.infos.clear()
            self.infos.extend(static_info)
            if self.grid is not None and stamp_ns(self.grid.header) != 0:
                self.grid = None

    def transform(self, frame, stamp):
        if not frame or stamp.sec == stamp.nanosec == 0:
            return None
        try:
            tf = self.buffer.lookup_transform(
                self.cfg["map_frame"], frame, Time.from_msg(stamp)
            ).transform
            pos = np.array([tf.translation.x, tf.translation.y, tf.translation.z])
            if np.isfinite(pos).all():
                return (
                    rotation(tf.rotation),
                    pos,
                    [tf.rotation.x, tf.rotation.y, tf.rotation.z, tf.rotation.w],
                )
        except (TransformException, ValueError):
            pass
        return None

    # 围绕图像曝光戳匹配深度和标定，再用同一时刻的 TF 把表面点换算到目标坐标系。
    def locate(self, header, shape, detections):
        base = self.transform(self.cfg["base_frame"], header.stamp)
        pose = {"xyz": base[1].tolist(), "quaternion_xyzw": base[2]} if base else None
        with self.lock:
            grid = self.grid
        if grid is not None and grid.header.frame_id != self.cfg["map_frame"]:
            grid = None
        if base and grid is not None:
            self.coverage.visit(grid, base[1])
        camera = self.transform(header.frame_id, header.stamp)
        if not camera:
            return pose
        stamp = stamp_ns(header)
        tolerance = self.cfg["sync_tolerance_ms"] * 1e6

        def closest(items, static=False):
            candidates = [m for m in items if m.header.frame_id == header.frame_id]
            valid = [m for m in candidates if abs(stamp_ns(m.header) - stamp) <= tolerance]
            if valid:
                return min(valid, key=lambda m: abs(stamp_ns(m.header) - stamp))
            if static:
                return next((m for m in reversed(candidates) if stamp_ns(m.header) == 0), None)
            return None

        with self.lock:
            depth, info = closest(self.depths), closest(self.infos, True)
        if depth is None or info is None or (depth.height, depth.width) != shape[:2]:
            return pose
        if (info.height, info.width) != shape[:2] or info.binning_x > 1 or info.binning_y > 1:
            return pose
        if (
            info.roi.x_offset
            or info.roi.y_offset
            or info.roi.width not in (0, info.width)
            or info.roi.height not in (0, info.height)
        ):
            return pose
        p = info.p
        if (
            not np.isfinite(p).all()
            or min(p[0], p[5]) <= 0
            or not np.allclose([p[i] for i in (1, 3, 4, 7, 8, 9, 10, 11)], [0, 0, 0, 0, 0, 0, 1, 0])
        ):
            return pose
        units = {"16UC1": (np.uint16, 0.001), "32FC1": (np.float32, 1)}
        if depth.encoding not in units:
            return pose
        dtype, scale = units[depth.encoding]
        values = pixels(depth, dtype, 1)[:, :, 0].astype(np.float32) * scale
        projection = (p[0], p[5], p[2], p[6])
        mat, origin, _ = camera
        for d in detections:
            point = surface_point(d["bbox_xyxy"], values, projection, self.cfg)
            if point is not None:
                d["map_position"] = (mat @ point + origin).round(4).tolist()
        if grid is not None:
            self.coverage.add(grid, values, projection, mat, origin, self.cfg)
        return pose
