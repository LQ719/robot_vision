#!/usr/bin/env python3
"""Render a saved exploration map and its measured trajectory without a display."""
import argparse
import csv
import fcntl
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont


PHASE_COLORS = {"DFS": "#216da8", "BACKTRACK": "#db8728", "FRONTIER": "#a147a7",
                "HOME": "#198979", "VISUAL": "#a67523", "UNKNOWN": "#526079"}


def completion_label(snapshot, state, chinese):
    """完成快照目录中的 Unix 纳秒来自 saveSnapshot 的系统时钟，重绘时保持不变。"""
    match = re.fullmatch(r"completed-([1-9][0-9]{18})-[1-9][0-9]*", snapshot.name)
    if state != "COMPLETED" or not match:
        return None
    seconds = int(match[1]) // 1_000_000_000
    completed = datetime.fromtimestamp(seconds, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    if chinese:
        return f"完成时间  {completed}（北京时间）"
    return f"Completed  {completed} (UTC+8)"


def labels(snapshot, state, resolution, distance):
    suffix = f"    {distance:.1f} m" if isinstance(distance, (int, float)) else ""
    for name in ("wqy-zenhei.ttc", "NotoSansCJK-Regular.ttc"):
        try:
            title = ImageFont.truetype(name, 23)
            legend = ImageFont.truetype(name, 17)
        except OSError:
            continue
        return (title, legend, f"房间探索轨迹  ·  {state}{suffix}",
                {"DFS": "探索", "BACKTRACK": "回溯", "FRONTIER": "前沿补查", "HOME": "返航",
                 "VISUAL": "视觉补查", "UNKNOWN": "里程计"}, "圆圈为起点，叉号为末次位置。",
                f"白色为已观测自由空间，黑色为障碍格，灰色为未知。每格 {resolution:g} 米。",
                completion_label(snapshot, state, True))
    try:
        title = ImageFont.truetype("DejaVuSans.ttf", 23)
        legend = ImageFont.truetype("DejaVuSans.ttf", 17)
    except OSError:
        title = legend = ImageFont.load_default()
    return (title, legend, f"Room exploration  ·  {state}{suffix}",
            {"DFS": "DFS", "BACKTRACK": "Backtrack", "FRONTIER": "Frontier", "HOME": "Home",
             "VISUAL": "Survey", "UNKNOWN": "Odometry"}, "Circle = start, cross = last pose.",
            f"White: observed free space. Black: obstacle. Gray: unknown. Cell: {resolution:g} m.",
            completion_label(snapshot, state, False))


# 用地图 YAML 的原点、朝向和分辨率把世界坐标转成图像坐标，统一裁剪地图和轨迹。
def room_layer(snapshot, max_scale=3., max_edge=930, extra_xy=(), *, show_route=True, route_width=2):
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    meta = yaml.load((snapshot / "map.yaml").read_text(encoding="utf-8"), Loader=loader)
    report = yaml.load((snapshot / "summary.yaml").read_text(encoding="utf-8"), Loader=loader)
    resolution = meta["resolution"]
    ox, oy, yaw = meta["origin"]
    cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)
    with Image.open(snapshot / meta["image"]) as source:
        grid = source.convert("L")
    def cell(x, y):
        dx, dy = x - ox, y - oy
        return ((cos_yaw * dx + sin_yaw * dy) / resolution,
                grid.height - (-sin_yaw * dx + cos_yaw * dy) / resolution)

    points, phases = [], []
    track_file = snapshot / "trajectory_modes.csv"
    if not track_file.exists():
        track_file = snapshot / "trajectory.csv"
    with track_file.open(newline="") as stream:
        for row in csv.DictReader(stream):
            points.append(cell(float(row["x_m"]), float(row["y_m"])))
            phase = row.get("phase")
            phases.append(phase if phase in PHASE_COLORS else "UNKNOWN")

    # 按已观测格和车辆轨迹裁图，边缘多留七格供辨认周围环境。
    mask = grid.point([0 if value == 205 else 255 for value in range(256)])
    bounds = ImageDraw.Draw(mask)
    if points:
        bounds.point(points, fill=255)
    for xy in extra_xy:
        bounds.point(cell(*xy), fill=255)
    left, top, right, bottom = mask.getbbox() or (0, 0, grid.width, grid.height)
    left, top = max(0, left - 7), max(0, top - 7)
    crop = grid.crop((left, top, min(grid.width, right + 7), min(grid.height, bottom + 7)))
    colors = {0: (39, 44, 49), 254: (250, 250, 245)}
    crop.putpalette([c for value in range(256) for c in colors.get(value, (178, 186, 194))])
    scale = min(max_scale, max_edge / max(crop.size))
    size = tuple(max(1, round(axis * scale)) for axis in crop.size)
    room = crop.resize(size, Image.NEAREST).convert("RGB")
    track = [((x - left) * room.width / crop.width, (y - top) * room.height / crop.height)
             for x, y in points]
    draw = ImageDraw.Draw(room)
    if show_route:
        # 每个采样点记录的是通向该点的上一段行程所属阶段。
        for i in range(1, len(track)):
            draw.line((track[i - 1], track[i]), fill=PHASE_COLORS[phases[i]], width=route_width)
        if track:
            x, y = track[0]
            r = 4 * route_width
            draw.ellipse((x - r, y - r, x + r, y + r), outline="#1b4837", width=route_width + 1)
            x, y = track[-1]
            r = 2 * route_width
            for sign in (-1, 1):
                draw.line((x - r, y - sign * r, x + r, y + sign * r),
                          fill="#bd4437", width=route_width + 1)

    px, py = room.width / (crop.width * resolution), room.height / (crop.height * resolution)
    def project(x, y):
        u, v = cell(x, y)
        return (u - left) * px * resolution, (v - top) * py * resolution

    axes = (ox + left * resolution, oy + (grid.height - top) * resolution, px, py)
    return room, project, axes, yaw, resolution, phases, report


# 在同一投影上绘出不同运动阶段，回溯和返航的路程可以单独辨认。
def render(snapshot):
    room, _, axes, yaw, resolution, phases, report = room_layer(snapshot)
    title, legend, heading, names, marks, map_key, stamp = labels(
        snapshot, report["state"], resolution, report.get("distance_m"))
    header = 76 if stamp else 52
    result = Image.new("RGB", (max(685, room.width + 66), room.height + header + 106), "white")
    x0, y0 = 46 + (result.width - room.width - 66) // 2, header
    result.paste(room, (x0, y0))
    draw = ImageDraw.Draw(result)
    draw.text((14, 10), heading, font=title, fill="#233240")
    if stamp:
        draw.text((14, 41), stamp, font=legend, fill="#526679")
    if abs(yaw) < 1e-9:
        # 图上的米制刻度由已存地图的原点和像素比例推算。
        xmin, ymax, px, py = axes
        unit = 10 ** math.floor(math.log10(65 / min(px, py)))
        step = next(n * unit for n in (1, 2, 5, 10) if n * unit * min(px, py) >= 65)
        for i in range(math.ceil(xmin / step), math.floor((xmin + room.width / px) / step) + 1):
            x = x0 + round((i * step - xmin) * px)
            y = y0 + room.height
            draw.line((x, y, x, y + 4), fill="#37424b")
            draw.text((x, y + 5), f"{i * step:g}", font=legend, anchor="mt", fill="#37424b")
        for i in range(math.ceil((ymax - room.height / py) / step), math.floor(ymax / step) + 1):
            y = y0 + round((ymax - i * step) * py)
            draw.line((x0 - 4, y, x0, y), fill="#37424b")
            draw.text((x0 - 6, y), f"{i * step:g}", font=legend, anchor="rm", fill="#37424b")
        draw.text((x0 + room.width + 3, y0 + room.height + 4), "m", font=legend, fill="#37424b")
    x, y = 14, y0 + room.height + 34
    for phase in PHASE_COLORS:
        if phase in phases:
            draw.line((x, y + 10, x + 23, y + 10), fill=PHASE_COLORS[phase], width=3)
            draw.text((x + 29, y), names[phase], font=legend, fill="#233240")
            x += 45 + round(draw.textlength(names[phase], font=legend))
    draw.text((14, y + 23), marks, font=legend, fill="#233240")
    draw.text((14, y + 46), map_key, font=legend, fill="#233240")
    return result


# 更新“最新轨迹”链接时检查已有结果的顺序，避免较早的导出抢占新结果。
def publish_latest(output, link_name, tmp):
    snapshot = output.parent
    link = snapshot.parent / link_name
    root = os.open(snapshot.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(root, fcntl.LOCK_EX)
        if link.exists() and not link.is_symlink():
            print(f"已有同名文件，保留 {link}", file=sys.stderr)
            return
        if link.is_symlink() and link.exists():
            pattern = r"(?:manual|failure|completed)-(\d+)-\d+"
            current = re.fullmatch(pattern, link.readlink().parent.name)
            incoming = re.fullmatch(pattern, snapshot.name)
            if current and incoming and int(current[1]) > int(incoming[1]):
                return
        staged = Path(tmp) / link_name
        staged.symlink_to(Path(snapshot.name) / output.name)
        staged.replace(link)
    finally:
        os.close(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="directory containing map.yaml and trajectory.csv")
    parser.add_argument("--latest", action="store_true", help="also update the latest-trajectory.png link")
    args = parser.parse_args()
    snapshot = args.snapshot.resolve()
    output = snapshot / "trajectory-map.png"
    with tempfile.TemporaryDirectory(dir=snapshot, prefix=".trajectory-") as tmp:
        rendered = Path(tmp) / output.name
        render(snapshot).save(rendered, format="PNG")
        rendered.replace(output)
        if args.latest:
            latest = snapshot.parent / "latest-trajectory.png"
            try:
                publish_latest(output, latest.name, tmp)
            except OSError as error:
                print(f"最近轨迹图链接更新失败 ({latest}): {error}", file=sys.stderr)
    print(f"轨迹图已保存到 {output}", flush=True)
    with (snapshot / "summary.yaml").open(encoding="utf-8") as stream:
        meta = yaml.load(stream, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    if meta.get("semantic_session_id"):
        try:
            from vision.semantic_report import export_report
            print(f"房间语义总结已保存到 {export_report(snapshot, args.latest)}", flush=True)
        except Exception as error:
            print(f"语义报告导出失败，可用 render_semantic.py 重试: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
