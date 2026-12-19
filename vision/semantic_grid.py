"""Check visual hypotheses against occupied cells actually measured by exploration lidar."""

import math

import numpy as np


# 将地图原点、方向、分辨率与激光高度放在一起，使语义模块能在世界坐标下查询证据。
class OccupancySupport:
    def __init__(self, cells, origin, resolution, laser_height):
        self.cells, self.origin = np.asarray(cells), np.asarray(origin[:2])
        self.resolution, self.yaw, self.z = resolution, origin[2], laser_height
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        self.rotation = np.array([[c, -s], [s, c]])
        yy, xx = np.where(self.cells >= 65)
        self.occupied = self.origin + ((np.column_stack((xx, yy)) + 0.5) * resolution) @ self.rotation.T

    # 沿框的水平方向查询视线遇到的障碍，检查近处遮挡能否解释缺失的一侧轮廓。
    def occluded_box_edge(self, origin, projection, box, image_width):
        left, top, right, bottom = box
        margin = np.clip((right - left) * 0.13, 5.0, 25.0)
        pixels = np.array([
            left - 1.6 * margin, left - 0.6 * margin, left + margin,
            (2 * left + right) / 3, (left + 2 * right) / 3, right - margin,
            right + 0.6 * margin, right + 1.6 * margin,
        ])
        # 每个像素列对应一个竖直平面，将它与水平激光切片相交来检查遮挡。
        planes = projection[0] - pixels[:, None] * projection[2]
        normals = planes[:, :2]
        directions = np.column_stack([-normals[:, 1], normals[:, 0]])
        directions *= np.sign(directions @ projection[2, :2])[:, None]
        lengths = np.linalg.norm(directions, axis=1)
        if np.any(lengths < 1e-6):
            return False
        directions /= lengths[:, None]
        dz = self.z - origin[2]
        offsets = -(planes[:, 2] * dz / lengths**2)[:, None] * normals
        ranges = np.arange(0.12, 8.0, self.resolution * 0.7)
        xy = origin[:2] + offsets[:, None, :] + directions[:, None, :] * ranges[None, :, None]
        ij = np.floor(((xy - self.origin) @ self.rotation) / self.resolution).astype(int)
        bounds = np.array([self.cells.shape[1], self.cells.shape[0]])
        valid = ((ij >= 0) & (ij < bounds)).all(axis=2)
        ij = np.clip(ij, 0, bounds - 1)
        values = self.cells[ij[:, :, 1], ij[:, :, 0]]
        stop = ~valid | (values != 0)
        index = stop.argmax(axis=1)
        stopped = stop.any(axis=1)
        depth = np.where(stopped, ranges[index], 8.0)
        columns = np.arange(len(pixels))
        hit = stopped & valid[columns, index] & (values[columns, index] >= 65)
        inside = np.median(depth[2:6])
        # 核对实际扫描高度是否落在这个图像框所覆盖的高度范围内。
        xyz = np.array([*(offsets[3] + directions[3] * inside), dz])
        uvz = projection @ xyz
        if uvz[2] <= 0 or not top - 4 <= uvz[1] / uvz[2] <= bottom + 4:
            return False
        threshold = inside - 0.42 - 0.05 * inside
        return bool(
            (pixels[0] >= 0 and hit[:2].all() and depth[:2].max() < threshold)
            or (pixels[-1] < image_width and hit[-2:].all() and depth[-2:].max() < threshold)
        )

    def wall_tip_only(self, point, width, height):
        """A narrow, unranged silhouette at the end of a wall has ambiguous depth."""
        if not (0 < width <= 3 * self.resolution and height > 0 and
                abs(point[2] - self.z) <= .5 * height):
            return False
        # 用栅格单位估计局部墙的主轴，允许地图和墙任意旋转。存在独立截面、
        # 空隙或垂直延伸的占据格时，不把它判为单一墙端。
        offsets = (self.occupied - point[:2]) / self.resolution
        distance = np.linalg.norm(offsets, axis=1)
        local = offsets[distance <= 12]
        if len(local) < 8 or distance.min() > 2:
            return False
        _, _, axes = np.linalg.svd(local - local.mean(axis=0), full_matrices=False)
        along, across = (local @ axes.T).T
        return (np.ptp(along) >= 8 and np.ptp(across) <= 3 and
                np.diff(np.sort(along)).max() <= 1.5 and
                min(along.max(), -along.min()) <= 2)

    # 只有物体的高度范围与激光切片相交时，才能用这层栅格支持或质疑它的位置。
    def footprint(self, point, width, height):
        # 只有当物体跨过激光实际扫描高度时，水平切片才能提供位置证据。
        if not point[2] - 0.52 * height - 0.035 <= self.z <= point[2] + 0.52 * height + 0.035:
            return 1.0
        half = min(1.7, 0.64 * width + 0.12)
        x, y = np.floor(((point[:2] - self.origin) @ self.rotation) / self.resolution).astype(int)
        n = math.ceil(half / self.resolution)
        if not (n <= x < self.cells.shape[1] - n and n <= y < self.cells.shape[0] - n):
            return 1.0
        patch = self.cells[y - n : y + n + 1, x - n : x + n + 1]
        if np.mean(patch < 0) > 0.22:
            return 1.0
        diff = self.occupied - point[:2]
        nearby = diff[(np.abs(diff).max(axis=1) <= half)]
        nearby = nearby[np.linalg.norm(nearby, axis=1) <= half]
        if not len(nearby):
            return 0.0
        # 物体足迹多个方向都有实测回波时，给予更强的支撑分数。
        lo, hi = nearby.min(axis=0), nearby.max(axis=0)
        outside = np.linalg.norm(np.maximum(0, np.maximum(lo, -hi)))
        return 0.85 + 0.9 * max(0.0, 1.0 - outside / (half * 0.8))


# ROS 栅格与保存的地图图像上下方向不同，加载时统一行序及占据值。
def from_snapshot(snapshot, meta, z):
    from PIL import Image

    with Image.open(snapshot / meta["image"]) as im:
        gray = np.asarray(im.convert("L"))[::-1]
    cells = np.where(gray == 0, 100, np.where(gray == 254, 0, -1)).astype(np.int8)
    return OccupancySupport(cells, meta["origin"], meta["resolution"], z)
