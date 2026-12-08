"""Score actual CPU/NPU predictions against a held-out YOLO split."""

import argparse
from pathlib import Path

import cv2
import numpy as np
import yaml

from vision.detector import Detector, iou_one
from vision.settings import DEFAULT_CONFIG, atomic_json, config
from .dataset import images, label_rows


# 将同类预测按置信度排序。每个 IoU 门限单独做一对一匹配，一个真值只计一次。
def class_metrics(predictions, truth, operating_conf):
    total = sum(map(len, truth.values()))
    predictions = sorted(predictions, key=lambda row: -row[0])
    at_conf = sum(p[0] >= operating_conf for p in predictions)
    tp_at_conf = 0
    aps = []
    for level, threshold in enumerate(np.linspace(0.50, 0.95, 10)):
        used = set()
        flags = np.zeros(len(predictions))
        for i, (_, image, box) in enumerate(predictions):
            gt = truth.get(image, [])
            if not len(gt):
                continue
            overlap = iou_one(np.array(box), np.array(gt))
            for j in np.argsort(-overlap):
                if overlap[j] < threshold:
                    break
                if (image, j) not in used:
                    used.add((image, j))
                    flags[i] = 1
                    break
        if level == 0:
            tp_at_conf = int(flags[:at_conf].sum())
        if total:
            tp = np.cumsum(flags)
            precision = tp / np.arange(1, len(flags) + 1)
            recall = tp / total
            aps.append(
                float(
                    np.mean(
                        [np.max(precision[recall >= r], initial=0) for r in np.linspace(0, 1, 101)]
                    )
                )
            )
    return {
        "ground_truth": total,
        "tp": tp_at_conf,
        "fp": at_conf - tp_at_conf,
        "fn": total - tp_at_conf,
        "precision": tp_at_conf / at_conf if at_conf else None,
        "recall": tp_at_conf / total if total else None,
        "ap50": aps[0] if aps else None,
        "ap50_95": float(np.mean(aps)) if aps else None,
    }


# 先以较低分数收集 PR 曲线所需候选，再用实际工作阈值汇报 TP、FP 和 FN。
def evaluate(cfg, dataset, split, out):
    operating = cfg["confidence"]
    cfg = {**cfg, "confidence": 0.001}
    model = Detector(cfg)
    try:
        data = yaml.safe_load((dataset / "data.yaml").read_text())
        if data["names"] != model.labels:
            raise ValueError("测试集的类别名称与顺序必须与模型完全一致")
        predictions, truth = {n: [] for n in model.labels}, {n: {} for n in model.labels}
        files = images(dataset / "images" / split)
        if not files:
            raise ValueError("测试集没有图像")
        for p in files:
            bgr = cv2.imread(str(p))
            if bgr is None:
                raise ValueError(f"无法解码 {p}")
            h, w = bgr.shape[:2]
            for cid, x, y, bw, bh in label_rows(
                dataset / "labels" / split / (p.stem + ".txt"), len(model.labels)
            ):
                truth[model.labels[cid]].setdefault(p.name, []).append(
                    [(x - bw / 2) * w, (y - bh / 2) * h, (x + bw / 2) * w, (y + bh / 2) * h]
                )
            dets, _ = model.detect(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            for d in dets:
                predictions[d["class"]].append((d["confidence"], p.name, d["bbox_xyxy"]))
        scores = {n: class_metrics(predictions[n], truth[n], operating) for n in model.labels}
        supported = [s for s in scores.values() if s["ground_truth"]]
        report = {
            "backend": model.backend,
            "model_sha256": model.sha,
            "images": len(files),
            "split": split,
            "pr_conf": operating,
            "pr_iou": 0.5,
            "ap_conf_floor": 0.001,
            "nms_iou": cfg["nms_iou"],
            "max_detections": cfg["max_detections"],
            "per_class": scores,
        }
        for key, metric in [("map50", "ap50"), ("map50_95", "ap50_95")]:
            report[key] = float(np.mean([s[metric] for s in supported])) if supported else None
        atomic_json(out, report)
    finally:
        model.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("dataset", type=Path)
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--backend", choices=["cpu", "npu"], required=True)
    p.add_argument("--split", choices=["val", "test"], default="test")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    cfg = config(a.config)
    cfg.update(backend=a.backend, manifest=a.manifest.resolve())
    evaluate(cfg, a.dataset, a.split, a.out)
