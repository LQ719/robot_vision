"""Check visual hypotheses against occupied cells actually measured by exploration lidar."""

import math

import numpy as np


class OccupancySupport:
    def __init__(self, cells, origin, resolution, laser_height):
        self.cells, self.origin = np.asarray(cells), np.asarray(origin[:2])
        self.resolution, self.yaw, self.z = resolution, origin[2], laser_height
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        self.rotation = np.array([[c, -s], [s, c]])
        yy, xx = np.where(self.cells >= 65)
        self.occupied = self.origin + ((np.column_stack((xx, yy)) + 0.5) * resolution) @ self.rotation.T

    def occluded_box_edge(self, origin, projection, box, image_width):
        left, top, right, bottom = box
        margin = np.clip((right - left) * 0.13, 5.0, 25.0)
        pixels = np.array([
            left - 1.6 * margin, left - 0.6 * margin, left + margin,
            (2 * left + right) / 3, (left + 2 * right) / 3, right - margin,
            right + 0.6 * margin, right + 1.6 * margin,
        ])
        # At each pixel column intersect its vertical image plane with the horizontal scan.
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
        # Check that this is the height range actually covered by the image detection.
        xyz = np.array([*(offsets[3] + directions[3] * inside), dz])
        uvz = projection @ xyz
        if uvz[2] <= 0 or not top - 4 <= uvz[1] / uvz[2] <= bottom + 4:
            return False
        threshold = inside - 0.42 - 0.05 * inside
        return bool(
            (pixels[0] >= 0 and hit[:2].all() and depth[:2].max() < threshold)
            or (pixels[-1] < image_width and hit[-2:].all() and depth[-2:].max() < threshold)
        )

    def footprint(self, point, width, height):
        # The horizontal slice gives evidence only for boxes spanning the measured scan height.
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
        # More support for an object whose footprint encloses returns on multiple sides.
        lo, hi = nearby.min(axis=0), nearby.max(axis=0)
        outside = np.linalg.norm(np.maximum(0, np.maximum(lo, -hi)))
        return 0.85 + 0.9 * max(0.0, 1.0 - outside / (half * 0.8))


def from_snapshot(snapshot, meta, z):
    from PIL import Image

    with Image.open(snapshot / meta["image"]) as im:
        gray = np.asarray(im.convert("L"))[::-1]
    cells = np.where(gray == 0, 100, np.where(gray == 254, 0, -1)).astype(np.int8)
    return OccupancySupport(cells, meta["origin"], meta["resolution"], z)
