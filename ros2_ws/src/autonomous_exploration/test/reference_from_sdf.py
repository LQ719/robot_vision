#!/usr/bin/env python3
"""根据原 Fortress SDF 生成离线真值栅格，仅用于实验评价。"""

import argparse
import json
import math
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image
import yaml


def pose(element):
    text = element.findtext("pose", "0 0 0 0 0 0")
    if element.find("pose") is not None and element.find("pose").get("relative_to"):
        raise ValueError("该评价器需要显式展开 relative_to 变换")
    values = [float(value) for value in text.split()]
    if len(values) != 6 or abs(values[3]) > 1e-9 or abs(values[4]) > 1e-9:
        raise ValueError("只支持平面偏航的 SDF 位姿")
    return values[0], values[1], values[2], values[5]


# 沿模型、连杆和几何体的层级组合平移和偏航，把每个障碍统一到世界系。
def compose(parent, child):
    x, y, z, yaw = parent
    a, b, c, turn = child
    return (x + math.cos(yaw) * a - math.sin(yaw) * b,
            y + math.sin(yaw) * a + math.cos(yaw) * b, z + c, yaw + turn)


def geometries(model, parent, kind):
    model_pose = compose(parent, pose(model))
    for link in model.findall("link"):
        link_pose = compose(model_pose, pose(link))
        for element in link.findall(kind):
            shape = element.find("geometry")
            if shape is None or len(shape) != 1:
                raise ValueError("缺少几何体")
            geometry = shape[0]
            if geometry.tag == "box":
                size = tuple(map(float, geometry.findtext("size").split()))
            elif geometry.tag == "cylinder":
                size = (float(geometry.findtext("radius")), float(geometry.findtext("length")))
            else:
                raise ValueError("未支持的几何体 " + geometry.tag)
            yield link.get("name"), geometry.tag, size, compose(link_pose, pose(element))


# 将栅格采样点变换到几何体局部坐标，判断是否落入矩形或圆形截面。
def mask(shape, size, p, xs, ys):
    x, y, _, yaw = p
    dx, dy = xs - x, ys - y
    u = math.cos(yaw) * dx + math.sin(yaw) * dy
    v = -math.sin(yaw) * dx + math.cos(yaw) * dy
    if shape == "box":
        return (np.abs(u) <= size[0] / 2) & (np.abs(v) <= size[1] / 2)
    return u * u + v * v <= size[0] * size[0]


def vertical(shape, size, p):
    height = size[2] if shape == "box" else size[1]
    return p[2] - height / 2, p[2] + height / 2


def write_map(path, free, occupied, resolution, origin):
    result = np.full(free.shape, 205, dtype=np.uint8)
    result[free] = 254
    result[occupied & free] = 0
    Image.fromarray(result[::-1]).save(path.with_suffix(".pgm"))
    metadata = {"image": path.with_suffix(".pgm").name, "mode": "trinary",
                "resolution": resolution, "origin": [*origin, 0],
                "negate": 0, "occupied_thresh": 0.65, "free_thresh": 0.196}
    path.with_suffix(".yaml").write_text(yaml.safe_dump(metadata, sort_keys=False))


# 从归档读取静态模型，按高度分别生成底盘碰撞平面和激光扫描平面的参考图。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--resolution", type=float, default=0.05)
    parser.add_argument("--laser-height", type=float, default=0.241)
    parser.add_argument("--body-bottom", type=float, default=0.003)
    parser.add_argument("--body-top", type=float, default=0.256)
    args = parser.parse_args()
    if args.resolution <= 0 or args.body_bottom >= args.body_top:
        parser.error("栅格分辨率或机器人高度无效")
    with tarfile.open(args.archive, "r:gz") as archive:
        root = ET.fromstring(archive.extractfile("runtime/worlds/indoor_lab.sdf").read())
        world = root.find("world")
        architecture = world.find("./model[@name='architecture']")
        floors = [g for g in geometries(architecture, (0, 0, 0, 0), "collision")
                  if g[0] == "floor" and g[1] == "box"]
        if len(floors) != 1:
            raise ValueError("无法确定唯一的房间地面")
        floor = floors[0]
        if abs(floor[3][3]) > 1e-9:
            raise ValueError("地面旋转时需显式指定评价栅格范围")
        minx = floor[3][0] - floor[2][0] / 2
        miny = floor[3][1] - floor[2][1] / 2
        width = math.ceil(floor[2][0] / args.resolution)
        height = math.ceil(floor[2][1] / args.resolution)
        xs, ys = np.meshgrid(minx + (np.arange(width) + .5) * args.resolution,
                             miny + (np.arange(height) + .5) * args.resolution)
        domain = mask(*floor[1:], xs, ys)
        world_models = [(architecture, (0, 0, 0, 0))]
        for include in world.findall("include"):
            uri = include.findtext("uri", "")
            if not uri.startswith("model://") or "/" in uri[len("model://"):]:
                raise ValueError("无法解析模型引用 " + uri)
            name = uri[len("model://"):]
            model = ET.fromstring(archive.extractfile("runtime/models/" + name + "/model.sdf").read()).find("model")
            if model is None or model.findtext("static") != "true":
                raise ValueError("评价器仅接受静态模型 " + name)
            world_models.append((model, pose(include)))
        lidar = np.zeros_like(domain)
        body = np.zeros_like(domain)
        used = {"visual": [], "collision": []}
        for model, placement in world_models:
            for kind, target in (("visual", lidar), ("collision", body)):
                for name, shape, size, p in geometries(model, placement, kind):
                    bottom, top = vertical(shape, size, p)
                    intersects = (bottom <= args.laser_height <= top if kind == "visual"
                                  else top > args.body_bottom and bottom < args.body_top)
                    if name == "floor" or not intersects:
                        continue
                    target |= mask(shape, size, p, xs, ys)
                    used[kind].append(model.get("name") + "/" + name)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_map(args.output_dir / "lidar_truth", domain, lidar, args.resolution, (minx, miny))
    write_map(args.output_dir / "body_truth", domain, body, args.resolution, (minx, miny))
    meta = {"world": "runtime/worlds/indoor_lab.sdf", "source_archive": str(args.archive),
            "resolution_m": args.resolution, "origin": [minx, miny], "size_cells": [width, height],
            "laser_height_m": args.laser_height, "body_vertical_interval_m": [args.body_bottom, args.body_top],
            "pixel_rule": "cell center inside primitive", "static_models": True,
            "selected_geometry": used}
    (args.output_dir / "reference_metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    print("参考栅格尺寸", width, "×", height, "激光障碍格", int((lidar & domain).sum()),
          "底盘障碍格", int((body & domain).sum()))


if __name__ == "__main__":
    main()
