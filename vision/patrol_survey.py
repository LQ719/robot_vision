"""汇总同一次 Gazebo 任务中已核实里程计连续的巡检段。"""

import argparse
import csv
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .patrol_report import metric, stats
from .settings import ROOT, atomic_json, read_json


# 按原始运行记录生成多段巡检报告，列出各段的开始结束、停止依据和可用指标。
def write_report(out, runs, summary):
    parts = summary["segments"]

    def local(value):
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S")

    lines = [
        "# Gazebo 室内巡检实测",
        "",
        f"从 {local(parts[0]['started_utc'])} 到 {local(parts[-1]['ended_utc'])}，{len(parts)} 段自动巡检的里程计累计 **{summary['distance_m']:.2f} 米**，处理 **{summary['frames']:,} 帧**，输出 **{summary['total_detections']:,} 个检测框**。分段时长包含启动及停车复核时间，检测帧率按实际检测窗口加权。",
        "",
        "| 运行编号和中文报告 | 运行秒数 | 里程计 m | 帧 | FPS | 结束原因 | 停车反馈 |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for directory, part in zip(runs, parts):
        link = os.path.relpath(directory / "report.md", out)
        lines.append(
            f"| [{part['run_id']}]({link}) | {part['duration_wall_s']:.1f} | {part['distance_m']:.2f} | {part['frames']} | {metric(part['average_fps'])} | {part['reason']} | {'已验证' if part['stopped_verified'] else '无确认'} |"
        )
    lines += [
        "",
        "## 实时识别与局部位置",
        "",
        "| 类别 | 检测次数 | 各段局部轨迹数之和 | 平均置信度 | 多视角支持的激光地标估计 |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, values in summary["per_class"].items():
        lines.append(
            f"| {name} | {values['detections']} | {values['local_tracks']} | {metric(values['mean_confidence'], 4)} | {values['supported_laser_surface_groups']} |"
        )
    cov = summary["coverage"]
    p = summary["performance"]
    m = p["inference_ms"]
    delay = p["local_arrival_to_result_ms"]
    clock = p.get("sim_header_to_result_ms", {})
    lines += [
        "",
        f"局部 odom 栅格中，激光已知自由面积 {cov['laser_known_free_m2']} m²，落入相机视场的自由地面投影 {cov['camera_seen_free_m2']} m²，已知自由但未观察 {cov['known_free_not_seen_m2']} m²。采样外接矩形内未知 {cov['unknown_in_sampled_rectangle_m2']} m²。全房覆盖比例和全房各类独立总数为 null。",
        "",
        "[局部语义图](semantic-odom.png) · [地标表面坐标与来源](landmarks-odom.csv) · [统计 JSON](survey-summary.json)",
        "",
        "激光只能测到与扫描平面相交的部分。表中地标用同帧独占回波、机器人平移后的重复观测以及同一 odom 坐标系中的一致位置筛选。轮式里程计漂移可让同一目标在局部图上分离，地标数和面积仅描述该里程计栅格。未取得绝对定位或闭环校正。各段 objects.csv 同时保留缺少定位支持的二维轨迹。",
        "",
        "## 板端性能",
        "",
        f"实际平均 {summary['average_active_fps']} FPS。RK3576 NPU 调用平均 {m['mean']} ms，中位 {m['median']} ms，P95 {m['p95']} ms。原 COCO 基准为 9.51 FPS 和中位 32.21 ms。当前模型和自动巡检的计算与记录负载均有变化。",
        "",
        f"板端收到图像到出结果中位/P95 为 {delay['median']}/{delay['p95']} ms。按仿真时钟计算的图像 header 到结果中位/P95 为 {metric(clock.get('median'))}/{metric(clock.get('p95'))} ms。",
        "",
        f"进程 CPU 中位 {p['process_cpu_percent']['median']}%（100% 为一核），峰值 RSS {p['process_rss_mib']['max']} MiB。最高 SoC/NPU 温度 {p['cpu_temp_c']['max']}/{p['npu_temp_c']['max']} °C。各段以 performance.csv 记录 CPU、内存、NPU 核负载和各阶段耗时。",
        "",
        "## 现场样例与精度",
        "",
    ]
    for directory in runs:
        review = directory / "field-review.md"
        if review.is_file():
            lines.append(
                f"- [{directory.name} 现场原图、带框图与误差复核]({os.path.relpath(review, out)})"
            )
    for filename, title in (
        ("held-out-rk3576.json", "正式独立 test 集"),
        ("current-review-metrics.json", "本次巡检目视标注选样"),
        ("review-metrics.json", "已有复核选样"),
    ):
        source = ROOT / "validation/patrol" / filename
        if not source.exists():
            continue
        ev = read_json(source)
        if ev.get("model_sha256") != summary["weights_sha256"]:
            continue
        per = ev.get("per_class", ev.get("metrics_by_class", {}))
        lines += [
            "",
            f"**{title}**。RK3576 对 {ev['images']} 张图实测。有真值类别的 mAP50 为 {metric(ev['map50'], 4)}，mAP50–95 为 {metric(ev['map50_95'], 4)}。[明细]({os.path.relpath(source, out)})",
            "",
            "| 类别 | 真值框 | TP / FP / FN | Precision | Recall | AP50 |",
            "|---|---:|---|---:|---:|---:|",
        ]
        for name, value in per.items():
            lines.append(
                f"| {name} | {value['ground_truth']} | {value['tp']} / {value['fp']} / {value['fn']} | {metric(value['precision'], 4)} | {metric(value['recall'], 4)} | {metric(value['ap50'], 4)} |"
            )
    lines += [
        "",
        "用户提供的正式独立集 mAP50 为 PyTorch 0.9938、主机 RKNN INT8 模拟器 0.9879。在线帧没有逐帧真值。",
    ]
    notes = out / "field-validation.md"
    if notes.is_file():
        lines += ["", "[实测图片、传感器、停车记录与独立场景核查](field-validation.md)"]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# 跨段合并同类表面时要求匹配无歧义，互相竞争的近邻应留作不同候选。
def merge_surfaces(groups, observations):
    # 每段巡检里的候选只能唯一并入一个历史组。范围较宽且存在歧义的匹配
    # 会保留供复核，汇总有支撑的地标数时单独排除。
    proposals = []
    for item in observations:
        near = [
            (math.dist(item["xyz_odom"], g["xyz_odom"]), i)
            for i, g in enumerate(groups)
            if g["class"] == item["class"]
        ]
        proposals.append([i for distance, i in near if distance <= 0.70])
    requests = Counter(idx for options in proposals for idx in options)
    for item, options in zip(observations, proposals):
        match = options[0] if len(options) == 1 else None
        if (
            match is not None
            and requests[match] == 1
            and math.dist(groups[match]["xyz_odom"], item["xyz_odom"]) <= 0.35
        ):
            g = groups[match]
            n = g["observations"]
            m = item["observations"]
            g["xyz_odom"] = (
                ((np.array(g["xyz_odom"]) * n + np.array(item["xyz_odom"]) * m) / (n + m))
                .round(3)
                .tolist()
            )
            g["observations"] += m
            g["last_seen_ns"] = max(g["last_seen_ns"], item["last_seen_ns"])
            g["confidence_sum"] += item["confidence_sum"]
            g["confidence_samples"] += item["confidence_samples"]
            g["sources"].extend(item["sources"])
        else:
            if options:
                item["ambiguous"] = True
                for idx in options:
                    groups[idx]["ambiguous"] = True
            groups.append(item)


# 将合并后的地标放回覆盖栅格，位置和图例共享同一米制投影。
def map_plot(grid_file, groups, path):
    with np.load(grid_file, allow_pickle=False) as grid:
        odds = grid["log_odds"]
        seen = grid["visually_observed"].astype(bool)
        visited = grid["visited_centers"].astype(bool)
        origin = grid["origin_xy"]
        res = float(grid["resolution"])
    if origin.shape != (2,) or not (odds != 0).any():
        return
    im = np.full((*odds.shape, 3), 118, np.uint8)
    im[odds < 0] = [225, 225, 225]
    im[(odds < 0) & seen] = [176, 219, 180]
    im[odds >= 2] = [32, 32, 32]
    im[visited] = [191, 101, 33]
    x, y, w, h = cv2.boundingRect(((odds != 0) | visited).astype(np.uint8))
    zoom = 5
    im = cv2.resize(
        np.flipud(im[y : y + h, x : x + w]), None, fx=zoom, fy=zoom, interpolation=cv2.INTER_NEAREST
    )
    for i, g in enumerate(groups, 1):
        col, row = np.floor((np.asarray(g["xyz_odom"][:2]) - origin) / res).astype(int)
        pt = (int((col - x + 0.5) * zoom), int((y + h - 1 - row + 0.5) * zoom))
        colour = (0, 95, 164) if g["ambiguous"] else (86, 33, 156)
        cv2.circle(im, pt, 4, colour, -1)
        cv2.putText(
            im,
            str(i),
            (pt[0] + 4, pt[1] - 3),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.43,
            colour,
            1,
            cv2.LINE_AA,
        )
    canvas = cv2.copyMakeBorder(im, 0, 31, 0, 0, cv2.BORDER_CONSTANT, value=(250, 250, 250))
    cv2.putText(
        canvas,
        f"odom   {res:.2f} m/cell   +Y up   +X right   numbers: landmarks-odom.csv",
        (7, canvas.shape[0] - 11),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.44,
        (40, 40, 40),
        1,
        cv2.LINE_AA,
    )
    cv2.imwrite(str(path), canvas)


# 合并前核对模型摘要与覆盖图继承关系，再按各段真实活动时长累计帧率。
def summarize(runs, out):
    out.mkdir(parents=True, exist_ok=True)
    totals = Counter()
    scores = Counter()
    tracks = Counter()
    perf = defaultdict(list)
    segments = []
    groups = []
    frames = 0
    intervals = 0
    span = 0
    distance = 0
    previous = None
    sha = None
    for run in runs:
        data = read_json(run / "summary.json")
        if not data["gazebo_verified"] or data["distance_m"] is None:
            raise ValueError(f"无真实仿真里程计 {run}")
        if previous is not None and (
            (data.get("inherited_coverage") or {}).get("run") != previous
            or data["model_sha256"] != sha
        ):
            raise ValueError(f"里程计覆盖图或模型不连续 {run}")
        sha = data["model_sha256"]
        previous = run.name
        labels = list(data["per_class"])
        distance += data["distance_m"]
        frames += data["frames"]
        intervals += max(0, data["frames"] - 1)
        span += data["detection_span_wall_s"]
        landmark_scores = defaultdict(list)
        for name, metrics in data["per_class"].items():
            tracks[name] += metrics["continuous_tracks"]
        with (run / "detections.jsonl").open() as source:
            for line in source:
                frame = json.loads(line)
                for d in frame["detections"]:
                    totals[d["class"]] += 1
                    scores[d["class"]] += d["confidence"]
                    if d.get("landmark_candidate_id"):
                        landmark_scores[d["landmark_candidate_id"]].append(d["confidence"])
                for key in data["performance"]:
                    value = frame["metrics"].get(key)
                    if value is not None:
                        perf[key].append(value)
        anchors = []
        for a in read_json(run / "objects.json")["laser_landmarks"]:
            if not a["distinct_view"] or a["observations"] < 3 or a["ambiguous"]:
                continue
            values = landmark_scores[a["id"]]
            anchors.append(
                dict(
                    sources=[run.name + "/" + a["id"]],
                    **{"class": a["class"]},
                    xyz_odom=a["xyz"],
                    observations=a["observations"],
                    first_seen_ns=a["first_seen_ns"],
                    last_seen_ns=a["last_seen_ns"],
                    ambiguous=False,
                    confidence_sum=sum(values),
                    confidence_samples=len(values),
                )
            )
        merge_surfaces(groups, anchors)
        segments.append(
            {
                k: data[k]
                for k in (
                    "run_id",
                    "started_utc",
                    "ended_utc",
                    "reason",
                    "stopped_verified",
                    "frames",
                    "total_detections",
                    "distance_m",
                    "average_fps",
                    "snapshot_count",
                    "duration_wall_s",
                )
            }
        )
    supported = Counter(g["class"] for g in groups if not g["ambiguous"])
    with (out / "landmarks-odom.csv").open("w", newline="") as file:
        w = csv.writer(file)
        w.writerow(
            [
                "landmark_id",
                "class",
                "odom_surface_x",
                "odom_surface_y",
                "odom_surface_z",
                "observations",
                "mean_confidence",
                "first_seen_ns",
                "last_seen_ns",
                "ambiguous",
                "sources",
            ]
        )
        for i, g in enumerate(groups, 1):
            g["id"] = i
            values = g.pop("confidence_samples")
            total = g.pop("confidence_sum")
            g["mean_confidence"] = round(total / values, 5) if values else None
            w.writerow(
                [
                    i,
                    g["class"],
                    *g["xyz_odom"],
                    g["observations"],
                    g["mean_confidence"],
                    g["first_seen_ns"],
                    g["last_seen_ns"],
                    g["ambiguous"],
                    json.dumps(g["sources"]),
                ]
            )
    summary = dict(
        segments=segments,
        weights_sha256=sha,
        frames=frames,
        total_detections=sum(totals.values()),
        distance_m=round(distance, 3),
        average_active_fps=round(intervals / span, 3) if span else None,
        active_frame_span_s=round(span, 3),
        coverage=data["coverage"],
        unique_whole_room_counts=None,
        per_class={
            n: dict(
                detections=totals[n],
                mean_confidence=round(scores[n] / totals[n], 5) if totals[n] else None,
                local_tracks=tracks[n],
                supported_laser_surface_groups=supported[n],
                all_unique_objects=None,
            )
            for n in labels
        },
        performance={key: stats(vals) for key, vals in perf.items()},
        surface_groups=groups,
    )
    atomic_json(out / "survey-summary.json", summary)
    map_plot(runs[-1] / "coverage.npz", groups, out / "semantic-odom.png")
    write_report(out, runs, summary)
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runs", nargs="+", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    summarize(a.runs, a.out)
