"""Portable, atomic room report generated from an exploration snapshot and its sensor journal."""

import fcntl
import filecmp
import json
import math
import os
import re
import shutil
import tempfile
import time
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

from .semantic_fusion import fuse, stable_ids
from .semantic_grid import from_snapshot
from .slam_anchors import read_vertices, reproject
from .settings import atomic_json

NAMES = {
    "table": "桌子",
    "dining table": "餐桌",
    "chair": "椅子",
    "cardboard_box": "纸箱",
    "cabinet": "柜子",
    "bottle": "瓶子",
    "couch": "沙发",
    "bed": "床",
    "tv": "电视",
    "laptop": "笔记本电脑",
    "potted plant": "盆栽",
    "refrigerator": "冰箱",
    "microwave": "微波炉",
    "oven": "烤箱",
    "sink": "水槽",
    "toilet": "马桶",
    "bench": "长椅",
    "suitcase": "行李箱",
    "keyboard": "键盘",
    "clock": "时钟",
    "vase": "花瓶",
}
COLORS = [
    "#aa431b",
    "#0c6875",
    "#a47508",
    "#684986",
    "#b33257",
    "#345aa4",
    "#36734e",
    "#b95881",
    "#77512e",
    "#7468a0",
    "#4d646a",
    "#ae681f",
    "#933849",
    "#19748e",
    "#597431",
    "#89567f",
    "#48688b",
    "#7d6647",
]
INK, MUTED, RULE = "#20313d", "#526572", "#d4dce0"


def load_yaml(path):
    with path.open(encoding="utf-8") as f:
        return yaml.load(f, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))


# 只对实际采到的值求分位数，缺测时让报告保留空值。
def percentiles(values):
    if not values:
        return None
    return dict(zip(("median", "p95", "max"), np.round(np.percentile(values, [50, 95, 100]), 2).tolist()))


# 视觉进程可能在一趟任务中重启。按时间窗合并分段文件并去掉相同曝光戳。
def load_frames(files, start, end):
    frames, errors = {}, Counter()
    for path in files:
        with path.open() as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    errors["incomplete_json_line"] += 1
                    continue
                if not start <= row["stamp_ns"] <= end:
                    continue
                if "error" in row:
                    errors[row["error"]] += 1
                else:
                    # 订阅者重启后可能再次收到同一曝光帧，按时间戳消重。
                    frames.setdefault(row["stamp_ns"], row)
    return sorted(frames.values(), key=lambda r: r["stamp_ns"]), errors


# 将逐帧检测、已定位实例、未决轨迹和硬件计时分开汇总，各自的分母不同。
def summarize(frames, segments, errors, summary, grid):
    objects, pending, boxes = fuse(frames, grid)
    counts = Counter(o["class"] for o in objects)
    labels = list(dict.fromkeys(k for seg in segments for k in seg["model"]["classes"]))
    labels += sorted(set(boxes) - set(labels))
    performance = {
        k: percentiles([f["metrics"][k] for f in frames if f["metrics"].get(k) is not None])
        for k in (
            "inference_ms",
            "full_inference_ms",
            "detail_inference_ms",
            "detection_ms",
            "cpu_percent",
            "rss_mib",
            "npu_load_percent",
        )
    }
    spans = []
    for seg in segments:
        times = [f["metrics"]["wall_s"] for f in frames if f["segment"] == seg["segment"]]
        if len(times) > 1:
            spans.append((len(times) - 1, max(times) - min(times)))
    total_wall = sum(s for _, s in spans)
    performance["processed_wall_fps"] = (
        round(sum(n for n, _ in spans) / total_wall, 2) if total_wall > 0 else None
    )
    geometry = Counter(f["geometry"] for f in frames)
    state = (
        "no_frames"
        if not frames
        else "no_localization"
        if not any(f["origin"] is not None for f in frames)
        else "observed"
    )
    return dict(
        schema_version=1,
        mission_id=summary["semantic_session_id"],
        map_frame=summary["fixed_frame"],
        units="metres",
        position_reference="visible box centre, isolated lidar surface, or centre of measured furniture supports according to method",
        uncertainty_basis="geometric error scale in metres. Occlusion, calibration bias and odometry drift can add error.",
        scope="since_recovery" if summary.get("semantic_recovered_segment") else "current_exploration",
        navigation={
            k: summary.get(k)
            for k in (
                "state",
                "returned_home",
                "distance_m",
                "elapsed_sim_s",
                "home_error_m",
                "reason",
                "visual_stations_completed",
                "visual_stations_skipped",
                "visual_distance_m",
            )
        },
        vision_status=state,
        models=[s["model"] for s in segments],
        frames=len(frames),
        sensor_stamp_ns=[frames[0]["stamp_ns"], frames[-1]["stamp_ns"]] if frames else [],
        sampling_gaps_s=(
            {
                "start_to_first": round((frames[0]["stamp_ns"] - summary["semantic_start_ns"]) * 1e-9, 3),
                "last_to_end": round((summary["semantic_cutoff_ns"] - frames[-1]["stamp_ns"]) * 1e-9, 3),
                "largest_between_frames": round(
                    max((b["stamp_ns"] - a["stamp_ns"] for a, b in zip(frames, frames[1:])), default=0)
                    * 1e-9,
                    3,
                ),
            }
            if frames
            else None
        ),
        geometry_frames=dict(geometry),
        errors=dict(errors),
        detector_errors=[s["error"] for s in segments if s.get("error")],
        performance=performance,
        confirmed_total=len(objects),
        confirmed_classes=len(counts),
        per_class={k: {"detections_2d": boxes.get(k, 0), "confirmed": counts[k]} for k in labels},
        objects=objects,
        unlocalized_tracks=pending,
        detections_file="detections.jsonl",
    )


# 把导航快照、轨迹与语义坐标投在同一张房间图上，标签布局另行计算以减少遮挡。
def render_summary(snapshot, data):
    from render_trajectory import PHASE_COLORS, completion_label, room_layer

    try:
        font = next(name for name in ("wqy-zenhei.ttc", "NotoSansCJK-Regular.ttc") if _font_available(name))
        cn = True
    except StopIteration:
        font, cn = "DejaVuSans.ttf", False

    def tr(zh, en):
        return zh if cn else en

    def name(key):
        return NAMES.get(key, key) if cn else key

    fonts = {s: ImageFont.truetype(font, s) for s in (19, 21, 23, 26, 29, 36, 44)}
    objects, classes = data["objects"], list(data["per_class"])
    color = {k: COLORS[i % len(COLORS)] for i, k in enumerate(classes)}
    room, project, axes, yaw, resolution, phases, meta = room_layer(
        snapshot, 12.0, 960, [o["map_xy_m"] for o in objects]
    )
    body_h = max(1090, 420 + len(classes) * 66)
    im = Image.new("RGB", (1950, body_h + 245), "white")
    canvas = ImageDraw.Draw(im)

    def label(x, y, val, size=23, fill=INK, anchor="lt"):
        canvas.text((x, y), str(val), font=fonts[size], fill=fill, anchor=anchor)

    label(50, 27, tr("房间探索与物体统计", "Room exploration and object inventory"), 44)
    stamp = completion_label(snapshot, meta["state"], cn)
    if stamp:
        label(1668, 47, stamp, 29, MUTED, "rt")
        canvas.line((1695, 40, 1695, 77), fill=RULE, width=2)
    label(1900, 49, meta["state"], 29, "#18624f" if meta["state"] == "COMPLETED" else INK, "rt")
    canvas.line((48, 92, 1902, 92), fill=RULE, width=2)
    ox = 78 + (1010 - room.width) // 2
    oy = 127 + (960 - room.height) // 2
    im.paste(room, (ox, oy))
    if abs(yaw) < 1.0e-8:
        xmin, ymax, px, py = axes
        power = 10 ** math.floor(math.log10(88 / min(px, py)))
        step = next(v * power for v in (1, 2, 5, 10) if v * power * min(px, py) >= 88)
        for i in range(math.ceil(xmin / step), math.floor((xmin + room.width / px) / step) + 1):
            x, y = ox + (i * step - xmin) * px, oy + room.height
            canvas.line((x, y, x, y + 5), fill=MUTED)
            label(x, y + 8, f"{i * step:g}", 19, MUTED, "mt")
        for i in range(math.ceil((ymax - room.height / py) / step), math.floor(ymax / step) + 1):
            x, y = ox, oy + (ymax - i * step) * py
            canvas.line((x - 5, y, x, y), fill=MUTED)
            label(x - 8, y, f"{i * step:g}", 19, MUTED, "rm")
        label(ox + room.width + 9, oy + room.height + 8, "m", 19, MUTED)
    # 在相邻物体旁错开标签，再用引线连回实测位置。
    points = [tuple(np.array(project(*o["map_xy_m"])) + [ox, oy]) for o in objects]
    reserved = [(x - 11, y - 11, x + 11, y + 11) for x, y in points]
    for obj, (x, y) in zip(objects, points):
        text = f"{name(obj['class'])}  {obj['map_label']}"
        w = math.ceil(canvas.textlength(text, font=fonts[21])) + 18

        def collision(a, b):
            return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

        boxes = []
        for dy in (-41, 13, -78, 49, -112, 83):
            for left in (x + 13, x - w - 13, x - w / 2):
                left = min(max(left, ox + 2), ox + room.width - w - 2)
                top = min(max(y + dy, oy + 2), oy + room.height - 35)
                rect = (left, top, left + w, top + 32)
                boxes.append(
                    (
                        sum(collision(rect, b) for b in reserved),
                        math.hypot(left + w / 2 - x, top + 16 - y),
                        rect,
                    )
                )
        rect = min(boxes)[2]
        reserved.append(rect)
        c = color[obj["class"]]
        canvas.line((x, y, min(max(x, rect[0]), rect[2]), min(max(y, rect[1]), rect[3])), fill=c, width=3)
        canvas.rounded_rectangle(rect, radius=5, fill="white", outline=c, width=2)
        label(rect[0] + 8, rect[1] + 4, text, 21)
        canvas.ellipse((x - 8, y - 8, x + 8, y + 8), fill=c, outline="white", width=2)
    x0, right = 1160, 1895
    label(x0, 124, tr("物体分类统计", "Inventory by class"), 36)
    y = 191
    label(x0, y, tr("类别", "Class"), 23, MUTED)
    label(1640, y, tr("二维检测框", "2D boxes"), 23, MUTED, "rt")
    label(right, y, tr("已定位物体", "Mapped objects"), 23, MUTED, "rt")
    for k, v in data["per_class"].items():
        y += 35
        c = color[k]
        canvas.ellipse((x0, y + 3, x0 + 17, y + 20), fill=c)
        label(x0 + 31, y, name(k))
        label(1640, y, v["detections_2d"], 23, INK, "rt")
        label(right, y, v["confirmed"], 23, INK, "rt")
    y += 67
    label(x0, y, tr("已定位物体数量", "Mapped object counts"), 29)
    y += 55
    maximum = max([1] + [v["confirmed"] for v in data["per_class"].values()])
    for k, v in data["per_class"].items():
        n = v["confirmed"]
        label(x0, y, name(k), 21)
        bx = x0 + 161
        canvas.rectangle((bx, y + 4, bx + 495, y + 16), fill="#e9eef0")
        if n:
            canvas.rectangle((bx, y + 4, bx + 495 * n / maximum, y + 16), fill=color[k])
        label(right, y, n, 21, INK, "rt")
        y += 31
    y += 28
    extra = len(data["unlocalized_tracks"])
    label(
        x0,
        y,
        tr(f"待定位或待确认的二维轨迹片段  {extra}", f"Unconfirmed image tracklets   {extra}"),
        21,
        MUTED,
    )
    status = {
        "no_frames": tr("未取得有效视觉帧", "No visual frames received"),
        "no_localization": tr("缺少定位数据", "Localization unavailable"),
        "observed": tr(f"相机已处理 {data['frames']} 帧", f"{data['frames']} camera frames processed"),
    }
    label(x0, y + 34, status[data["vision_status"]], 21, MUTED)
    y = body_h + 24
    phase_names = dict(
        DFS=tr("探索", "DFS"),
        BACKTRACK=tr("回溯", "Backtrack"),
        FRONTIER=tr("前沿补查", "Frontier"),
        VISUAL=tr("视觉补查", "Survey"),
        HOME=tr("返航", "Home"),
        UNKNOWN=tr("里程计", "Odometry"),
    )
    x = 53
    legend_phases = ["DFS", "BACKTRACK", "FRONTIER", "HOME"]
    legend_phases.extend(p for p in ("VISUAL", "UNKNOWN") if p in phases)
    for phase in legend_phases:
        canvas.line((x, y + 11, x + 39, y + 11), fill=PHASE_COLORS[phase], width=5)
        label(x + 47, y, phase_names[phase], 21)
        x += 61 + canvas.textlength(phase_names[phase], font=fonts[21])
    label(x + 10, y, tr("○ 起点    × 末次位置", "○ Start    × Last pose"), 21)
    x = 1160
    for k, c in (
        (tr("自由", "Free"), "#fafaf5"),
        (tr("障碍", "Occupied"), "#272c31"),
        (tr("未知", "Unknown"), "#b2bac2"),
    ):
        canvas.rectangle((x, y + 1, x + 22, y + 22), fill=c, outline=MUTED)
        label(x + 32, y, k, 21)
        x += 62 + canvas.textlength(k, font=fonts[21])
    label(1894, y, f"{resolution:g} m / cell", 19, MUTED, "rt")
    y += 64
    canvas.line((48, y - 19, 1902, y - 19), fill=RULE, width=2)

    def metric(value, unit):
        return "—" if value is None else f"{value:.2f} {unit}"

    stats = [
        (tr("探索总距离", "Distance"), metric(meta.get("distance_m"), "m")),
        (tr("探索耗时 · 仿真", "Elapsed · sim"), metric(meta.get("elapsed_sim_s"), "s")),
        (tr("已定位物体", "Mapped objects"), len(objects)),
        (tr("已定位类别", "Classes"), data["confirmed_classes"]),
        (tr("探索状态", "Status"), meta["state"]),
        (tr("返航误差 · 定位", "Home error · odom"), metric(meta.get("home_error_m"), "m")),
    ]
    for i, (key, value) in enumerate(stats):
        x = 54 + 308 * i
        label(x, y + 9, key, 23, MUTED)
        label(x, y + 50, value, 29)
    return im


def _font_available(name):
    try:
        ImageFont.truetype(name, 19)
        return True
    except OSError:
        return False


# 重新导出时先锁住快照，核对任务 ID 与坐标系，再从分段或归档副本重建结果。
def export_report(snapshot, latest=False):
    snapshot = Path(snapshot).resolve()
    summary = load_yaml(snapshot / "summary.yaml")
    sid = summary.get("semantic_session_id", "")
    if not re.fullmatch(r"[0-9]+-[0-9]+", sid):
        raise ValueError("快照缺少有效的语义任务编号")
    source = snapshot.parent / ".semantic-sessions" / sid
    with (
        (snapshot / ".semantic-export.lock").open("a") as lock,
        tempfile.TemporaryDirectory(dir=snapshot) as tmp,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX)
        tmp = Path(tmp)
        segfiles = sorted(source.glob("segment-*.json"))
        if (
            segfiles
            and summary["state"] in ("COMPLETED", "INCOMPLETE", "ERROR")
            and not snapshot.name.startswith("manual-")
        ):
            deadline = time.monotonic() + 1.4
            while time.monotonic() < deadline and len(list(source.glob("closed-*.json"))) < len(segfiles):
                time.sleep(0.06)
        portable = snapshot / "semantic-capture.json"
        archived = json.loads(portable.read_text()) if portable.is_file() else {}
        segments = [json.loads(p.read_text()) for p in segfiles] or archived.get("segments", [])
        if any(s["id"] != sid or s["frame"] != summary["fixed_frame"] for s in segments):
            raise ValueError("视觉日志与探索任务或坐标系不符")
        paths = sorted(source.glob("frames-*.jsonl"))
        if not paths and (snapshot / "detections.jsonl").exists():
            paths = [snapshot / "detections.jsonl"]
        frames, errors = load_frames(paths, summary["semantic_start_ns"], summary["semantic_cutoff_ns"])
        for frame in frames:
            if (
                frame.setdefault("mission_id", sid) != sid
                or frame.setdefault("map_frame", summary["fixed_frame"]) != summary["fixed_frame"]
            ):
                raise ValueError("逐帧记录属于其他任务或地图坐标系")
        if not segfiles:
            errors.update(archived.get("errors", {}))
        scans = sorted(source.glob("scan-*.json"))
        scan = min((json.loads(p.read_text()) for p in scans), key=lambda s: s["stamp_ns"], default=None)
        if scan:
            atomic_json(tmp / "first-lidar-scan.json", scan)
            os.replace(tmp / "first-lidar-scan.json", snapshot / "first-lidar-scan.json")
        z = scan["origin"][2] if scan else archived.get("laser_height_m")
        grid = from_snapshot(snapshot, load_yaml(snapshot / "map.yaml"), z) if z is not None else None
        if summary.get("map_source") == "slam_toolbox":
            reproject(frames, read_vertices(snapshot / "anchors.csv"))
        data = summarize(frames, segments, errors, summary, grid)
        registry = stable_ids(
            data["objects"],
            source if segments and source.is_dir() else snapshot,
            frames[-1]["stamp_ns"] if frames else summary["semantic_start_ns"],
            archived.get("identities"),
        )
        instance_by_track = {track: o["id"] for o in data["objects"] for track in o["track_ids"]}
        with (tmp / "detections.jsonl").open("w") as f:
            for frame in frames:
                for det in frame["detections"]:
                    det["object_id"] = instance_by_track.get(f"{frame['segment']}/{det['track_id']}")
                f.write(json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
        for obj in data["objects"]:
            view = obj["best_view"]
            if view:
                raw = Path(view["source"])
                if raw.parent != Path("images") or raw.suffix != ".jpg":
                    raise ValueError("图像来源路径无效")
                dest = Path("objects") / raw.name
                if (source / raw).is_file():
                    (snapshot / "objects").mkdir(exist_ok=True)
                    shutil.copyfile(source / raw, tmp / raw.name)
                    os.replace(tmp / raw.name, snapshot / dest)
                view["image"] = str(dest) if (snapshot / dest).is_file() else None
        atomic_json(
            tmp / "semantic-capture.json",
            {"segments": segments, "errors": dict(errors), "identities": registry, "laser_height_m": z},
        )
        atomic_json(tmp / "objects.json", data)
        render_summary(snapshot, data).save(tmp / "room-summary.png", dpi=(160, 160))
        for name in ("detections.jsonl", "semantic-capture.json", "objects.json", "room-summary.png"):
            os.replace(tmp / name, snapshot / name)
        gallery = {o["best_view"]["image"] for o in data["objects"] if o["best_view"]}
        for photo in (snapshot / "objects").glob("*.jpg"):
            original = source / "images" / photo.name
            if (
                str(photo.relative_to(snapshot)) not in gallery
                and original.is_file()
                and re.fullmatch(r"[0-9a-f]{12}-[0-9]+-[0-9]+\.jpg", photo.name)
                and filecmp.cmp(photo, original, shallow=False)
            ):
                photo.unlink()
        if latest:
            from render_trajectory import publish_latest

            publish_latest(snapshot / "room-summary.png", "latest-room-summary.png", tmp)
    return snapshot / "room-summary.png"
