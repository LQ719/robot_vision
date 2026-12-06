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
