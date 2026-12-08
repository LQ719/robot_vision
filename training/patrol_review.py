"""Score the deployed NPU model against explicit offline YOLO ground truth."""

import argparse
import json
import shutil
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import yaml

from training.dataset import images, label_rows
from training.evaluate import class_metrics
from vision.detector import Detector, iou_one
from vision.render import preview
from vision.patrol_model import EXPECTED
from vision.patrol_report import stats
from vision.settings import ROOT, atomic_json, config, read_json


# 用人工复核的小组图像分别核对类别、框的位置及误报，保留每张图的配对依据。
def evaluate_review(group, truth_names, out, scope):
    cfg = config(ROOT / "config/patrol.json")
    spec = read_json(cfg["manifest"])
    cfg.update(confidence=0.001, nms_iou=spec["nms_iou"])
    model = Detector(cfg)
    named = bool(spec.get("class_order_source"))
    if (
        named
        and set(truth_names) != set(model.labels)
        and not set(model.labels) <= set(truth_names)
    ):
        raise ValueError("标注类别缺少模型类别")
    preds = defaultdict(list)
    truths = defaultdict(dict)
    failures = []
    sample_results = []
    sample_dir = out.parent / (out.stem + "-examples")
    sample_dir.mkdir(parents=True, exist_ok=True)
    samples = [
        p for p in images(group / "images") if (group / "labels" / (p.stem + ".txt")).exists()
    ]
    if not samples:
        raise ValueError("没有带完整 YOLO 标注的图像")
    try:
        for image in samples:
            rgb = cv2.cvtColor(cv2.imread(str(image)), cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            gt = []
            for idx, x, y, bw, bh in label_rows(
                group / "labels" / (image.stem + ".txt"), len(truth_names)
            ):
                box = [(x - bw / 2) * w, (y - bh / 2) * h, (x + bw / 2) * w, (y + bh / 2) * h]
                label = truth_names[idx]
                if label not in EXPECTED:
                    continue
                gt.append((label, box))
                truths["all"].setdefault(image.name, []).append(box)
                if named:
                    truths[label].setdefault(image.name, []).append(box)
            ds, times = model.detect(rgb)
            for d in ds:
                p = (d["confidence"], image.name, d["bbox_xyxy"])
                preds["all"].append(p)
                if named:
                    preds[d["class"]].append(p)
            actual = [d for d in ds if d["confidence"] >= 0.25]
            matched = set()
            false = []
            for d in actual:
                choices = [
                    j
                    for j, (label, _) in enumerate(gt)
                    if j not in matched and (not named or label == d["class"])
                ]
                if choices:
                    ious = iou_one(np.array(d["bbox_xyxy"]), np.array([gt[j][1] for j in choices]))
                    i = int(np.argmax(ious))
                    if ious[i] >= 0.5:
                        matched.add(choices[i])
                        continue
                false.append(d)
            missed = [v for j, v in enumerate(gt) if j not in matched]
            stem = image.stem
            record = {
                "source": "image_file",
                "source_kind": "offline_annotated_camera_sample",
                "image": str(image),
                "backend": "npu",
                "metrics": dict(times, detection_fps=None),
                "detections": actual,
                "ground_truth": gt,
                "false_positives": false,
                "false_negatives": missed,
            }
            sample_results.append(record)
            if false or missed:
                failures.append(
                    {"file": image.name, "false_positives": false, "false_negatives": missed}
                )
            if ((false or missed) and len(failures) <= 8) or (len(sample_results) <= 8):
                shutil.copyfile(image, sample_dir / (stem + "-raw" + image.suffix))
                im = preview(rgb, record)
                cv2.imwrite(
                    str(sample_dir / (stem + "-npu.jpg")), cv2.cvtColor(im, cv2.COLOR_RGB2BGR)
                )
                atomic_json(sample_dir / (stem + ".json"), record)
    finally:
        model.close()
    metrics = {
        name: class_metrics(preds[name], truths[name], 0.25)
        for name in (model.labels if named else [])
    }
    support = [r for r in metrics.values() if r["ground_truth"]]
    result = {
        "scope": scope,
        "images": len(samples),
        "model_sha256": model.sha,
        "backend": "RK3576 NPU",
        "labels_verified": named,
        "class_order_source": spec.get("class_order_source"),
        "nms_iou": cfg["nms_iou"],
        "confidence": 0.25,
        "ap_floor": 0.001,
        "metrics_by_class": metrics,
        "map50": float(np.mean([r["ap50"] for r in support])) if support else None,
        "map50_95": float(np.mean([r["ap50_95"] for r in support])) if support else None,
        "class_agnostic_localization": class_metrics(preds["all"], truths["all"], 0.25),
        "failure_images": failures,
        "examples_directory": sample_dir.name,
    }
    result["offline_timing_ms"] = {
        k: stats([r["metrics"][k] for r in sample_results])
        for k in ("preprocess_ms", "inference_ms", "postprocess_ms", "detection_ms")
    }
    atomic_json(out, result)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="板端离线标注评估，训练/巡检均不调用此程序")
    ap.add_argument("--group", type=Path, required=True, help="含 images 和 labels 的已复核组")
    ap.add_argument("--classes", type=Path, required=True, help="复核类别 JSON 或训练 data.yaml")
    ap.add_argument("--out", type=Path, default=ROOT / "validation/patrol/review-metrics.json")
    ap.add_argument("--scope", default="人工复核子集，未验证与训练集的图像独立性")
    a = ap.parse_args()
    if a.classes.suffix == ".json":
        names = read_json(a.classes)
    else:
        raw = yaml.safe_load(a.classes.read_text())["names"]
        names = (
            raw
            if isinstance(raw, list)
            else [v for _, v in sorted(raw.items(), key=lambda pair: int(pair[0]))]
        )
    evaluate_review(a.group, names, a.out, a.scope)
