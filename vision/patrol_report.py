import argparse
import json
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .settings import ROOT, atomic_json, read_json


def write_plot(path, title, series, unit, bar=False):
    # 板端已安装 Pillow，绘图留到停车之后，以免与实时推理争用资源。
    img = Image.new("RGB", (820, 310), "white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 12), title, fill="#213547")
    groups = list(series)
    values = [v for _, v in groups if v is not None]
    if not values:
        draw.text((60, 130), "No measured samples", fill="#555555")
    else:
        left, bottom, width, height = 62, 250, 730, 195
        maximum = max(max(values), 1)
        for i in range(5):
            y = bottom - i * height / 4
            draw.line((left, y, left + width, y), fill="#dce2e5")
            draw.text((8, y - 5), f"{maximum * i / 4:.1f}", fill="#334455")
        draw.text((8, 31), unit, fill="#334455")
        if bar:
            for i, (name, val) in enumerate(groups):
                x = left + (i + 0.12) * width / len(groups)
                y = bottom - (val or 0) / maximum * height
                draw.rectangle((x, y, x + 0.65 * width / len(groups), bottom), fill="#25806e")
                draw.text((x, bottom + 8), name, fill="#222222")
                draw.text((x, y - 14), str(val), fill="#222222")
        else:
            line = []
            for i, (_, v) in enumerate(groups):
                if v is None:
                    continue
                x = left + width * i / max(1, len(groups) - 1)
                line.append((x, bottom - height * v / maximum))
            if len(line) > 1:
                draw.line(line, fill="#2667a6", width=2)
            elif line:
                draw.ellipse(
                    (line[0][0] - 2, line[0][1] - 2, line[0][0] + 2, line[0][1] + 2), fill="#2667a6"
                )
            draw.text((left, bottom + 8), "frame 1", fill="#334455")
            draw.text((left + width - 88, bottom + 8), f"frame {len(groups)}", fill="#334455")
    img.save(path)


# 统计仅使用已取得的样本。没有样本时保留空值，以区分缺测与实际数值零。
def stats(values):
    if not values:
        return {"mean": None, "median": None, "p95": None, "min": None, "max": None, "samples": 0}
    a = np.asarray(values, float)
    return {
        "mean": round(float(a.mean()), 3),
        "median": round(float(np.median(a)), 3),
        "p95": round(float(np.percentile(a, 95)), 3),
        "min": round(float(a.min()), 3),
        "max": round(float(a.max()), 3),
        "samples": len(a),
    }


def show(value):
    return "不可用" if value is None else str(value)


def metric(value, digits=3):
    return show(round(value, digits) if value is not None else None)


# 从同一目录的任务元数据、逐帧文件与证据图重建报告，分别展示检测计数、运行速度和停车反馈。
def make_report(root):
    root = Path(root)
    mission = read_json(root / "mission.json")
    spec = read_json(root / "model.json") if (root / "model.json").is_file() else {}
    name_set = spec.get("labels", [])
    scene = read_json(root / "objects.json") if (root / "objects.json").is_file() else {}
    frames_path = root / "detections.jsonl"
    if not frames_path.exists():
        frames_path.touch()
    values = {}
    counts = Counter()
    confidences = Counter()
    tracks = {n: set() for n in name_set}
    first, last = {}, {}
    received = []
    fps_line = []
    infer_line = []
    first_wall = last_wall = None
    frames = 0
    with frames_path.open() as file:
        for line in file:
            f = json.loads(line)
            frames += 1
            wall = datetime.fromisoformat(f["recorded_utc"])
            if first_wall is None:
                first_wall = wall
            last_wall = wall
            if f["robot_pose"] is not None:
                received.append(f["sequence"])
            for k, v in f["metrics"].items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    values.setdefault(k, []).append(v)
            fps_line.append((frames, f["metrics"]["detection_fps"]))
            infer_line.append((frames, f["metrics"]["inference_ms"]))
            for d in f["detections"]:
                n = d["class"]
                counts[n] += 1
                confidences[n] += d["confidence"]
                tracks.setdefault(n, set()).add(d["track_id"])
                first.setdefault(n, f["stamp_ns"])
                last[n] = f["stamp_ns"]
    end = datetime.fromisoformat(mission["ended_utc"])
    start = datetime.fromisoformat(mission["started_utc"])
    span = (last_wall - first_wall).total_seconds() if frames > 1 else 0
    operating_fps = round((frames - 1) / span, 3) if span > 0 else None
    supported = [
        x
        for x in scene.get("laser_landmarks", [])
        if x["distinct_view"] and x["observations"] >= 3 and not x["ambiguous"]
    ]
    by_class = {}
    for n in name_set:
        anchors = [x for x in supported if x["class"] == n]
        anchored_tracks = {t for x in anchors for t in x["tracks"]}
        by_class[n] = {
            "detections": counts[n],
            "continuous_tracks": len(tracks.get(n, set())),
            "mean_confidence": round(confidences[n] / counts[n], 5) if counts[n] else None,
            "first_seen_ns": first.get(n),
            "last_seen_ns": last.get(n),
            "supported_multiview_landmarks": len(anchors),
            "independent_observed_estimate": len(anchors)
            if anchors and tracks[n] <= anchored_tracks
            else None,
        }
    performance = {
        k: stats(values.get(k, []))
        for k in (
            "inference_ms",
            "preprocess_ms",
            "postprocess_ms",
            "detection_ms",
            "local_arrival_to_result_ms",
            "sim_header_to_result_ms",
            "process_cpu_percent",
            "process_rss_mib",
            "system_cpu_percent",
            "available_memory_mib",
            "system_memory_percent",
            "cpu_temp_c",
            "npu_temp_c",
            "npu_load_percent",
        )
    }
    performance["camera_to_pc_tk_sim_ms"] = stats(mission.get("display_sim_ms", []))
    for filename, headers in (
        ("detections.csv", "sequence,stamp_ns,class_id,class,confidence,x1,y1,x2,y2,track_id"),
        ("objects.csv", "object_id,class,track_ids,first_seen_ns,last_seen_ns,observations"),
        (
            "performance.csv",
            "sequence,stamp_ns,inference_ms,preprocess_ms,postprocess_ms,detection_fps",
        ),
    ):
        if not (root / filename).exists():
            (root / filename).write_text(headers + "\n")
    snapshots = sorted((root / "snapshots").glob("*-annotated.jpg"))
    write_plot(root / "plots/fps.png", "Completed detection frequency", fps_line, "FPS")
    write_plot(root / "plots/npu-ms.png", "RK3576 model call", infer_line, "ms")
    write_plot(
        root / "plots/classes.png",
        "Detections by class",
        list(counts.items()) if not name_set else [(n, counts[n]) for n in name_set],
        "boxes",
        True,
    )
    evalfile = ROOT / "validation/patrol/review-metrics.json"
    eval_data = read_json(evalfile) if evalfile.exists() else None
    if eval_data and eval_data.get("model_sha256") != spec.get("rknn_sha256"):
        eval_data = None
    if eval_data:
        atomic_json(root / "offline-review.json", eval_data)
    testfile = ROOT / "validation/patrol/held-out-rk3576.json"
    held_out = read_json(testfile) if testfile.is_file() else None
    if held_out and not (
        held_out.get("model_sha256") == spec.get("rknn_sha256")
        and held_out.get("split") == "test"
        and held_out.get("backend") == "npu"
    ):
        held_out = None
    if held_out:
        atomic_json(root / "offline-held-out.json", held_out)
    error_rows = (
        (root / "errors.log").read_text().splitlines() if (root / "errors.log").exists() else []
    )
    summary = {
        **mission,
        "frames": frames,
        "run_id": root.name,
        "duration_wall_s": round((end - start).total_seconds(), 3),
        "detection_span_wall_s": round(span, 3),
        "average_fps": operating_fps,
        "total_detections": sum(counts.values()),
        "per_class": by_class,
        "frames_with_robot_pose": len(received),
        "performance": performance,
        "snapshot_count": len(snapshots),
        "warning_or_error_records": sum(
            len(line) > 10 and line[:4].isdigit() and line[4] == "-" for line in error_rows
        ),
        "model_sha256": spec.get("rknn_sha256"),
        "host_hash_matched": spec.get("host_hash_matched"),
        "class_order_source": spec.get("class_order_source"),
        "offline_review": eval_data,
        "offline_independent_test": held_out,
        "user_supplied_independent_map50": {"pytorch": 0.9938, "host_rknn_simulator": 0.9879},
        "prior_coco": {"fps": 9.51, "median_inference_ms": 32.21},
        "unique_whole_room_counts": None,
    }
    atomic_json(root / "summary.json", summary)
    ms = performance["inference_ms"]
    src = performance["sim_header_to_result_ms"]
    local = performance["local_arrival_to_result_ms"]
    report = [
        f"# 室内机器人巡检 {root.name}",
        "",
        f"开始 {start.astimezone().isoformat(timespec='seconds')}，结束 {end.astimezone().isoformat(timespec='seconds')}，共 {summary['duration_wall_s']} 秒。模式 {mission['mode']}，结束原因 `{mission['reason']}`。",
        "",
        f"处理 {frames} 个实时相机帧，检出 {sum(counts.values())} 次。里程计累计移动 {metric(mission.get('distance_m'))} 米。停车反馈 { {True: '已验证', False: '未取得', None: '无反馈'}.get(mission.get('stopped_verified')) }，控制接管状态为 { {True: '已接管', False: '未接管'}.get(mission.get('control_armed'), '未知') }。",
        "",
        f"模型 SHA256 为 `{spec.get('rknn_sha256')}`。电脑摘要核验 {show(spec.get('host_hash_matched'))}。类别顺序来源 {show(spec.get('class_order_source'))}。",
        "",
        "| 类别 | 检测次数 | 连续轨迹 | 多视角支持的地标 | 已观察独立估计 | 平均置信度 | 首次 / 最后仿真时间 (ns) |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for n, k in by_class.items():
        report.append(
            f"| {n} | {k['detections']} | {k['continuous_tracks']} | {k['supported_multiview_landmarks']} | {show(k['independent_observed_estimate'])} | {show(k['mean_confidence'])} | {show(k['first_seen_ns'])} / {show(k['last_seen_ns'])} |"
        )
    coverage = mission.get("coverage", {})
    report.extend(
        [
            "",
            "## 性能与覆盖",
            "",
            f"实际平均 {show(operating_fps)} FPS。NPU 调用平均、中位与 P95 分别为 {show(ms['mean'])}、{show(ms['median'])}、{show(ms['p95'])} ms。原 COCO 运动窗口实测 9.51 FPS，中位 32.21 ms。",
            "",
            f"板端收图至结果中位/P95 为 {show(local['median'])}/{show(local['p95'])} ms。按近期 /clock 与相机 header 差估计的仿真时钟延迟为 {show(src['median'])}/{show(src['p95'])} ms。跨机物理采集到 PC 显示的墙钟延迟缺少两端同步回执。",
            "",
            f"进程 CPU 中位 {show(performance['process_cpu_percent']['median'])}% 单核，峰值 RSS {show(performance['process_rss_mib']['max'])} MiB。SoC/NPU 最高温度 {show(performance['cpu_temp_c']['max'])}/{show(performance['npu_temp_c']['max'])} °C，NPU 负载中位 {show(performance['npu_load_percent']['median'])}%。警告或错误 {summary['warning_or_error_records']} 条。[运行记录](runtime.log) · [异常记录](errors.log)",
            "",
            f"odom 局部栅格已知可通行面积 {show(coverage.get('laser_known_free_m2'))} m²，RGB 视场内对应激光自由地面投影 {show(coverage.get('camera_seen_free_m2'))} m²，已知自由但尚未观察 {show(coverage.get('known_free_not_seen_m2'))} m²。整个场景面积和全房物体总数不可用。",
            "",
            "[FPS](plots/fps.png) · [NPU 耗时](plots/npu-ms.png) · [类别统计](plots/classes.png)",
        ]
    )
    if (root / "plots/coverage.png").exists():
        report.append(
            "\n[覆盖图](plots/coverage.png)，灰色未知，深色障碍，浅色已知自由，绿色为相机方向观测，蓝色为机器人轨迹。"
        )
    inherited = mission.get("inherited_coverage")
    if inherited:
        report.append(
            f"\n覆盖图接续运行 `{inherited['run']}`，接续时已观察自由地面投影 {show(inherited['coverage'].get('camera_seen_free_m2'))} m²。里程、性能与检测次数均从本次启动起计。"
        )
    if performance["system_memory_percent"]["samples"]:
        report.append(
            f"\n板端系统内存使用率中位 {show(performance['system_memory_percent']['median'])}%，最低可用内存 {show(performance['available_memory_mib']['min'])} MiB。"
        )
    report += [
        "",
        "## 图像与误差复核",
        "",
        f"本次保存 {len(snapshots)} 组原图、标注图和逐帧 JSON。[逐帧结果](detections.jsonl) · [物体清单](objects.csv) · [性能明细](performance.csv)",
    ]
    display = performance["camera_to_pc_tk_sim_ms"]
    report.append(
        f"\n同时间戳的 PC 图形窗口回执 {display['samples']} 个，相机至提交窗口的仿真时钟延迟中位 {show(display['median'])} ms。"
    )
    for snap in snapshots[:5]:
        report.append(f"\n[帧 {snap.name.split('-')[0]}](snapshots/{snap.name})")
    report.append(
        "\n巡检帧没有逐帧真值，现场漏检和误检须对照原图复核。用户提供的独立测试 mAP50 为 PyTorch 0.9938、主机 RKNN 模拟器 0.9879。"
    )
    if eval_data:
        raw = eval_data["class_agnostic_localization"]
        report.append(
            f"\n另外在板端用 {eval_data['images']} 张人工复核图进行离线运行。统计口径为 {eval_data['scope']}。仅按框位置匹配的 Precision、Recall、AP50 为 {show(raw['precision'])}、{show(raw['recall'])}、{show(raw['ap50'])}。按真实类别的 mAP50 为 {show(eval_data['map50'])}。[板端逐类评估](offline-review.json)"
        )
        if eval_data["failure_images"]:
            folder = root / "offline-review-samples"
            folder.mkdir(exist_ok=True)
            for item in eval_data["failure_images"][:4]:
                stem = Path(item["file"]).stem
                annotated = evalfile.parent / eval_data["examples_directory"] / (stem + "-npu.jpg")
                if annotated.is_file():
                    shutil.copyfile(annotated, folder / annotated.name)
                    report.append(
                        f"\n[离线误差样例 {stem}](offline-review-samples/{annotated.name})，FP {len(item['false_positives'])}，FN {len(item['false_negatives'])}。"
                    )
    if held_out:
        report += [
            "",
            "## 板端独立测试集",
            "",
            f"在 {held_out['images']} 张 test 图上，有真值类别的板端 mAP50 为 {metric(held_out['map50'], 4)}，mAP50–95 为 {metric(held_out['map50_95'], 4)}。Precision 和 Recall 采用阈值 {held_out['pr_conf']}，匹配 IoU 为 {held_out['pr_iou']}。[完整结果](offline-held-out.json)",
            "",
            "| 类别 | 真值框 | Precision | Recall | AP50 |",
            "|---|---:|---:|---:|---:|",
        ]
        for name, vals in held_out["per_class"].items():
            report.append(
                "| "
                + " | ".join(
                    [
                        name,
                        str(vals["ground_truth"]),
                        *(metric(vals[k], 4) for k in ("precision", "recall", "ap50")),
                    ]
                )
                + " |"
            )
    review_page = root / "field-review.md"
    if review_page.is_file():
        report.append("\n[本次现场原图、带框图与逐例复核](field-review.md)")
    (root / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run", type=Path)
    make_report(ap.parse_args().run)
