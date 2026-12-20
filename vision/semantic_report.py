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
from PIL import Image, ImageDraw, ImageFont

from .semantic_fusion import fuse, stable_ids
from .semantic_grid import from_snapshot
from .semantic_history import Capture, combine, load_frames, load_yaml, session_window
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


# 只对实际采到的值求分位数，缺测时让报告保留空值。
def percentiles(values):
    if not values:
        return None
    return dict(zip(("median", "p95", "max"), np.round(np.percentile(values, [50, 95, 100]), 2).tolist()))


# 将逐帧检测、已定位实例、未决轨迹和硬件计时分开汇总，各自的分母不同。
def summarize(frames, segments, errors, summary, grid):
    objects, pending, boxes = fuse(frames, grid, slam=summary.get("map_source") == "slam_toolbox")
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
    from render_trajectory import PHASE_COLORS, completion_label, labels, room_layer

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
        snapshot, 12.0, 960, [o["map_xy_m"] for o in objects], route_width=4
    )
    body_h = max(1110, 480 + 56 * len(objects) + 45 * math.ceil(len(classes) / 3))
    im = Image.new("RGB", (1950, body_h + 245), "white")
    canvas = ImageDraw.Draw(im)

    def label(x, y, val, size=23, fill=INK, anchor="lt"):
        canvas.text((x, y), str(val), font=fonts[size], fill=fill, anchor=anchor)

    title = tr("物体定位与行驶轨迹", "Objects and route")
    details = ["SLAM Toolbox"] if meta.get("map_source") == "slam_toolbox" else []
    archived = data.get("review_of")
    if archived:
        details.append(tr("离线复核", "Reviewed"))
    label(50, 27, title, 44)
    if details:
        label(86 + canvas.textlength(title, font=fonts[44]), 39, "  ·  ".join(details), 26, MUTED)
    stamp = completion_label(Path(archived) if archived else snapshot, meta["state"], cn)
    if stamp:
        label(1668, 38, stamp, 26, MUTED, "rt")
        canvas.line((1695, 31, 1695, 68), fill=RULE, width=2)
    label(1900, 38, meta["state"], 29, "#18624f" if meta["state"] == "COMPLETED" else INK, "rt")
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
    reserved = [(x - 14, y - 14, x + 14, y + 14) for x, y in points]
    # 标签避开轨迹和障碍，引线可跨越轨迹但尽量避开墙体。
    pixels = np.asarray(room)
    solid = np.all(pixels == (39, 44, 49), axis=2)
    ink = ~np.all(pixels == (250, 250, 245), axis=2)
    leaders = []
    for obj, (x, y) in zip(objects, points):
        text = f"{name(obj['class'])}  {obj['map_label']}"
        w = math.ceil(canvas.textlength(text, font=fonts[23])) + 20

        def collision(a, b):
            return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

        boxes = []
        for dy in (-58, 22, -19, -100, 64, -142, 106):
            for left in (x + 21, x - w - 21, x - w / 2):
                left = min(max(left, ox + 2), ox + room.width - w - 2)
                top = min(max(y + dy, oy + 2), oy + room.height - 41)
                rect = (left, top, left + w, top + 38)
                u, v = int(left - ox), int(top - oy)
                hidden = np.count_nonzero(ink[v:v + 38, u:u + w])
                lx = min(max(x, rect[0]), rect[2])
                ly = min(max(y, rect[1]), rect[3])
                lead = (min(x, lx) - 2, min(y, ly) - 2, max(x, lx) + 2, max(y, ly) + 2)
                # 引线越过墙、文字或其他物体会造成错读。
                t = np.linspace(0, 1, 24)
                dx, dy_px = (lx - x) * t, (ly - y) * t
                ix, iy = (x - ox + dx).astype(int), (y - oy + dy_px).astype(int)
                inside = (ix >= 0) & (iy >= 0) & (ix < room.width) & (iy < room.height)
                walls = np.count_nonzero(solid[iy[inside], ix[inside]] & (np.hypot(dx, dy_px)[inside] > 37))
                boxes.append(
                    (
                        sum(collision(rect, b) for b in reserved + leaders)
                        + sum(collision(lead, b) for b in reserved[len(points):]),
                        math.hypot(left + w / 2 - x, top + 19 - y) + .45 * hidden + 24 * walls,
                        rect, lead,
                    )
                )
        rect, leader = min(boxes)[2:]
        reserved.append((rect[0] - 6, rect[1] - 6, rect[2] + 6, rect[3] + 6))
        leaders.append(leader)
        c = color[obj["class"]]
        canvas.line((x, y, min(max(x, rect[0]), rect[2]), min(max(y, rect[1]), rect[3])), fill=c, width=3)
        canvas.rounded_rectangle(rect, radius=5, fill="white", outline=c, width=2)
        label(rect[0] + 9, rect[1] + 6, text, 23, c)
    # 同一平面位置有高低两个物体时，用同心标记保留两种颜色，坐标不做偏移。
    for i, (obj, (x, y)) in enumerate(zip(objects, points)):
        r = 14 if any(math.dist((x, y), q) < 10 for q in points[i + 1:]) else 8
        canvas.ellipse((x - r, y - r, x + r, y + r), fill=color[obj["class"]], outline="white", width=2)
    x0, right = 1140, 1897
    frame = str(meta.get("fixed_frame", data["map_frame"]))
    label(x0, 139, tr("物体位置", "Object locations"), 36)
    label(right, 149, tr(f"坐标系  {frame}    /    米", f"{frame}   /   metres"), 23, MUTED, "rt")
    y = 202
    canvas.rounded_rectangle((x0, y, right, y + 48), 8, "#eaf0f4")
    cols = (x0 + 22, x0 + 115, x0 + 414, x0 + 550, right - 20)
    headers = (tr("编号", "ID"), tr("类别", "Category"), "X", "Y", tr("视点数", "Views"))
    for i, title in enumerate(headers):
        label(cols[i], y + 13, title, 23, MUTED, "lt" if i < 2 else "rt")
    y += 50
    for obj in sorted(objects, key=lambda o: (classes.index(o["class"]), o["map_label"])):
        c = color[obj["class"]]
        canvas.line((x0 + 2, y + 12, x0 + 2, y + 44), fill=c, width=6)
        label(cols[0], y + 16, obj["map_label"], 23, c)
        label(cols[1], y + 15, name(obj["class"]), 26 if cn else 21)
        for i, value in enumerate(obj["map_xy_m"]):
            label(cols[i + 2], y + 15, f"{value:.2f}", 26, INK, "rt")
        label(cols[4], y + 16, obj["geometric_views"], 23, MUTED, "rt")
        y += 56
        canvas.line((x0, y, right, y), fill=RULE, width=1)
    if not objects:
        msg = {"no_frames": tr("未取得视觉帧", "No visual frames received"),
               "no_localization": tr("缺少曝光时刻位姿", "Missing camera poses")}.get(
                   data["vision_status"], tr("暂无已确认位置", "No confirmed positions"))
        label(x0, y + 23, msg, 26, MUTED)
        y += 70
    y += 36
    label(x0, y, tr("分类计数", "Inventory"), 29)
    y += 52
    for i, cls in enumerate(classes):
        x = x0 + i % 3 * 252
        row = y + i // 3 * 45
        canvas.ellipse((x, row + 4, x + 18, row + 22), fill=color[cls])
        label(x + 30, row, name(cls), 23 if cn else 19)
        label(x + 212, row, data["per_class"][cls]["confirmed"], 26, INK, "rt")
    y += 45 * math.ceil(len(classes) / 3) + 12
    n = len(data.get("capture_sessions", [])) or 1
    scope = (tr("仅恢复后", "After recovery only") if data.get("scope") == "since_recovery"
             else tr("本次任务", "Mission"))
    label(x0, y, tr(f"{scope} · {n} 段相机记录，共 {data['frames']:,} 帧。仅统计已定位物体。",
                     f"{scope} · {n} sessions · {data['frames']:,} frames. Located objects only."), 21, MUTED)
    label(x0, y + 38, tr("同心圆表示不同高度的物体在平面上重叠。", "Concentric dots mark objects sharing XY."), 21, MUTED)
    y = body_h + 24
    route_names = labels(snapshot, meta["state"], resolution, None)[3]
    x = 78
    for phase, c in PHASE_COLORS.items():
        if phase in phases:
            canvas.line((x, y + 11, x + 35, y + 11), fill=c, width=5)
            label(x + 44, y, route_names[phase], 21)
            x += 65 + canvas.textlength(route_names[phase], font=fonts[21])
    if phases:
        canvas.ellipse((x, y + 2, x + 18, y + 20), outline="#1b4837", width=3)
        label(x + 26, y, tr("起点", "Start"), 21)
        x += 97
        for d in (-7, 7):
            canvas.line((x - 7, y + 11 - d, x + 7, y + 11 + d), fill="#bd4437", width=4)
        label(x + 17, y, tr("终点", "End"), 21)
    else:
        label(x, y, tr("无轨迹采样", "No route samples"), 21, MUTED)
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
        (tr("返航误差 · 定位", "Home error"), metric(meta["home_error_m"] * 100, "cm") if meta.get("home_error_m") is not None else "—"),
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
def export_report(snapshot, latest=False, *, previous=()):
    snapshot = Path(snapshot).resolve()
    summary = load_yaml(snapshot / "summary.yaml")
    sid = summary.get("semantic_session_id", "")
    if not re.fullmatch(r"[0-9]+-[0-9]+", sid):
        raise ValueError("快照缺少有效的语义任务编号")
    # 离线副本只从归档帧重建。禁止改写原相机会话的 ID 注册表。
    review = snapshot / "review.json"
    source = snapshot if review.exists() else snapshot.parent / ".semantic-sessions" / sid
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
        paths = sorted(source.glob("frames-*.jsonl"))
        sessions = [session_window(summary)]
        if not paths and (snapshot / "detections.jsonl").exists():
            paths = [snapshot / "detections.jsonl"]
            sessions = archived.get("sessions", sessions)
        frames, errors = load_frames(paths, sessions[0]["start_ns"], summary["semantic_cutoff_ns"])
        if not segfiles:
            errors.update(archived.get("errors", {}))
        scans = sorted(source.glob("scan-*.json"))
        if not scans and (snapshot / "first-lidar-scan.json").is_file():
            scans = [snapshot / "first-lidar-scan.json"]
        scan = min((json.loads(p.read_text()) for p in scans), key=lambda s: s["stamp_ns"], default=None)
        capture = Capture(sessions, segments, frames, errors, scan).validate(summary)
        sources = {}
        parent = summary.get("semantic_parent_snapshot")
        if previous:
            capture, sources = combine(snapshot, summary, capture, previous)
        elif parent and len(sessions) == 1:
            # 旧快照被迁走或验证失败时仍导出本段，但明确标注覆盖范围。
            try:
                if not isinstance(parent, str) or Path(parent).name != parent:
                    raise ValueError("恢复来源路径无效")
                capture, sources = combine(snapshot, summary, capture, [snapshot.parent / parent])
            except (OSError, KeyError, TypeError, ValueError) as error:
                errors["history_unavailable"] += 1
                print(f"历史观测未通过校验，保留当前时段。{error}", flush=True)
        frames, segments, errors, scan = capture.frames, capture.segments, capture.errors, capture.scan
        first = capture.sessions[0]
        summary.update(semantic_start_ns=first["start_ns"], semantic_recovered_segment=first["recovered"])
        if scan:
            atomic_json(tmp / "first-lidar-scan.json", scan)
        z = scan["origin"][2] if scan else archived.get("laser_height_m")
        grid = from_snapshot(snapshot, load_yaml(snapshot / "map.yaml"), z) if z is not None else None
        if summary.get("map_source") == "slam_toolbox":
            reproject(frames, read_vertices(snapshot / "anchors.csv"))
        data = summarize(frames, segments, errors, summary, grid)
        data["capture_sessions"] = capture.sessions
        if review.exists():
            data["review_of"] = json.loads(review.read_text())["review_of"]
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
                parent = sources.get(raw.name.split("-")[0])
                evidence = parent / dest if parent else source / raw
                if evidence.is_file() and not evidence.is_symlink():
                    (snapshot / "objects").mkdir(exist_ok=True)
                    shutil.copyfile(evidence, tmp / raw.name)
                    os.replace(tmp / raw.name, snapshot / dest)
                view["image"] = str(dest) if (snapshot / dest).is_file() else None
        atomic_json(
            tmp / "semantic-capture.json",
            {"sessions": capture.sessions, "segments": segments, "errors": dict(errors),
             "identities": registry, "laser_height_m": z},
        )
        atomic_json(tmp / "objects.json", data)
        render_summary(snapshot, data).save(tmp / "room-summary.png", dpi=(160, 160))
        if scan:
            os.replace(tmp / "first-lidar-scan.json", snapshot / "first-lidar-scan.json")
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
