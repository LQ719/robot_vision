#!/usr/bin/env python3
"""Compare full-frame inference and the deployed room detector on labeled RGB frames."""

import argparse
import json
import sys
from pathlib import Path

import cv2
import yaml

pkg = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(pkg / "scripts"), str(pkg.parents[2])]
from semantic_camera import accepted_boxes, detect_room  # noqa: E402
from training.dataset import images, label_rows  # noqa: E402
from training.evaluate import class_metrics  # noqa: E402
from vision.detector import Detector  # noqa: E402
from vision.settings import atomic_json  # noqa: E402


# 按原图曝光戳索引逐帧检测，缺失或重复时无法同手工标注逐张配对。
def recorded_boxes(path, images):
    """Bind labels to the original exposure, independent of JPEG encoding or crop order."""
    stamps = {int(p.stem.rsplit("-", 1)[-1]): p.name for p in images}
    if len(stamps) != len(images):
        raise ValueError("复核照片的时间戳重复")
    found = {}
    with path.open() as journal:
        for line in journal:
            if not line.endswith("\n"):
                continue
            f = json.loads(line)
            stamp = f["stamp_ns"]
            if stamp in stamps and "detections" in f:
                found.setdefault(stamps[stamp], f)
    missing = sorted(set(stamps.values()) - set(found))
    if missing:
        raise ValueError(f"逐帧日志缺少 {len(missing)} 张复核照片的检测记录，首张为 {missing[0]}")
    return found


# 同一张图分别走整图和部署检测流程，必要时再与当场日志对齐，隔离裁剪与类别门槛的影响。
def compare(model, cfg, profile, group, journal=None):
    all_files = images(group / "images")
    files = [p for p in all_files if (group / "labels" / (p.stem + ".txt")).is_file()]
    if not files:
        raise ValueError(f"没有已标注的相机图像 {group}")
    classes = profile.get("classes", model.labels)
    truth = {label: {} for label in classes}
    predictions = {mode: {label: [] for label in classes} for mode in ("full_frame", "deployed")}
    if journal:
        recorded = recorded_boxes(journal, files)
        predictions["live"] = {label: [] for label in classes}
    for number, path in enumerate(files):
        bgr = cv2.imread(str(path))
        if bgr is None:
            raise ValueError(f"无法解码 {path}")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        if journal:
            f = recorded[path.name]
            if (f["height"], f["width"]) != (height, width):
                raise ValueError(f"复核照片尺寸和帧日志不符 {path.name}")
            for d in f["detections"]:
                if d["class"] in classes:
                    predictions["live"][d["class"]].append((d["confidence"], path.name, d["bbox_xyxy"]))
        for cid, x, y, w, h in label_rows(group / "labels" / (path.stem + ".txt"), len(model.labels)):
            label = model.labels[cid]
            if label in truth:
                truth[label].setdefault(path.name, []).append(
                    [
                        (x - w / 2) * width,
                        (y - h / 2) * height,
                        (x + w / 2) * width,
                        (y + h / 2) * height,
                    ]
                )
        full, _ = model.detect(rgb)
        detail, _ = detect_room(model, rgb, profile.get("detail_classes", []), number)
        for mode, boxes, floors in (
            ("full_frame", full, {}),
            ("deployed", detail, profile.get("min_confidence_by_class", {})),
        ):
            for d in accepted_boxes(boxes, classes, floors, cfg["confidence"]):
                predictions[mode][d["class"]].append((d["confidence"], path.name, d["bbox_xyxy"]))
    result = {"images": len(files), "unlabelled_images_excluded": len(all_files) - len(files)}
    for mode, per_class in predictions.items():
        rows = {}
        for label, predicted in per_class.items():
            scores = class_metrics(predicted, truth[label], cfg["confidence"])
            rows[label] = {k: scores[k] for k in ("tp", "fp", "fn")}
        result[mode] = {
            "per_class": rows,
            **{k: sum(r[k] for r in rows.values()) for k in ("tp", "fp", "fn")},
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups", type=Path, nargs="+", help="each group contains images/ and YOLO labels/")
    parser.add_argument("--config", type=Path, default=pkg / "config/semantics.yaml")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--profile", default="indoor")
    parser.add_argument("--backend", choices=["cpu", "npu"], default="npu")
    parser.add_argument("--recorded-frames", type=Path, help="同趟 detections.jsonl。照片文件名以采集时间戳的纳秒数结尾")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cfg = yaml.safe_load(args.config.read_text())
    cv2.setNumThreads(1)
    model = Detector(dict(cfg, backend=args.backend, manifest=args.manifest.resolve()))
    try:
        report = {
            "backend": model.backend,
            "model_sha256": model.sha,
            "match_iou": 0.5,
            "confidence": cfg["confidence"],
            "profile": args.profile,
            "groups": {
                str(g): compare(model, cfg, cfg["profiles"][args.profile], g, args.recorded_frames)
                for g in args.groups
            },
        }
        atomic_json(args.output, report)
    finally:
        model.close()


if __name__ == "__main__":
    main()
