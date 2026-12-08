"""Import the uploaded INT8 release without modifying the COCO deployment."""

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import yaml

from .settings import ROOT, atomic_json

EXPECTED = {"table", "chair", "cardboard_box", "cabinet", "bottle"}


# YOLO 类别下标取决于训练时的排列。读取字典标签时按数值索引整理。
def ordered_names(names):
    if isinstance(names, dict):
        values = {int(k): v for k, v in names.items()}
        if sorted(values) != list(range(len(values))):
            raise ValueError("data.yaml 的类别索引不连续")
        names = [values[i] for i in range(len(values))]
    if not isinstance(names, list) or len(names) != 5 or set(names) != EXPECTED:
        raise ValueError("训练类别必须精确包含五个目标类")
    return names


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# 将权重、类别顺序和解码约定一起装入清单，先核对发布摘要再让新文件可见。
def install(weights, data=None, release=None, pc_sha=None, pad=None, nms=None):
    weights = weights.resolve()
    meta = json.loads(release.read_text()) if release else {}
    sha = digest(weights)
    expected = pc_sha or meta.get("rknn_sha256")
    if any(h and h.lower() != sha for h in (pc_sha, meta.get("rknn_sha256"))):
        raise ValueError("电脑或发布清单的 SHA256 与板端权重不一致")
    names = ordered_names(yaml.safe_load(data.read_text())["names"]) if data else None
    release_names = meta.get("classes", meta.get("labels", meta.get("names")))
    if release_names is not None:
        release_names = ordered_names(release_names)
        if names and release_names != names:
            raise ValueError("训练 YAML 与发布清单的类别顺序不同")
        names = names or release_names
    size = meta.get("input_size", [meta.get("size", 640)] * 2)
    if size != [640, 640] or meta.get("contract", "yolov8-dfl-v1") != "yolov8-dfl-v1":
        raise ValueError("发布配置与板端已验证的 640×640 DFL 接口不符")
    pad_rgb = [pad] * 3 if pad is not None else meta.get("pad_rgb", [meta.get("pad", 114)] * 3)
    iou = nms if nms is not None else meta.get("nms_iou", 0.45)
    if (
        len(pad_rgb) != 3
        or any(type(x) is not int or not 0 <= x <= 255 for x in pad_rgb)
        or not 0 < iou <= 1
    ):
        raise ValueError("填充色或 NMS 阈值无效")
    dest = ROOT / "models" / "indoor-rk3576"
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / (sha + ".rknn")
    if not target.exists() or digest(target) != sha:
        with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
            with weights.open("rb") as stream:
                shutil.copyfileobj(stream, tmp)
        try:
            if digest(Path(tmp.name)) != sha:
                raise ValueError("复制时权重发生变化")
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    spec = {
        "name": "Gazebo indoor YOLOv8n INT8",
        "contract": "yolov8-dfl-v1",
        "target": "rk3576",
        "precision": "int8",
        "input_size": size,
        "pad_rgb": pad_rgb,
        "rknn": target.name,
        "rknn_sha256": sha,
        "labels": names or [f"class_{i}" for i in range(5)],
        "class_order_source": str(data or release) if names else None,
        "training_yaml_sha256": digest(data) if data else None,
        "pc_or_release_sha256": expected,
        "host_hash_matched": True if expected else None,
        "pad_source": "release"
        if pad is not None or "pad_rgb" in meta or "pad" in meta
        else "project_custom_export_default",
        "nms_iou": iou,
        "nms_source": "release"
        if nms is not None or "nms_iou" in meta
        else "existing_board_default",
    }
    if "outputs" in meta:
        shapes = [[1, c, g, g] for g in (80, 40, 20) for c in (64, 5, 1)]
        if (
            meta["outputs"]["shapes"] != shapes
            or meta.get("nc") != 5
            or meta.get("target") != "rk3576"
            or meta.get("input") != "RGB uint8 NHWC"
        ):
            raise ValueError("发布包的输入、芯片、类别数或输出张量不符")
        # 发布版后处理也属于模型协议。按原始 SHA256SUMS 确认来源，再生成带内容摘要的文件名。
        source = weights.parent / "detector.py"
        checksum_file = weights.parent / "SHA256SUMS"
        if not source.is_file() and release:
            source = release.parent / "detector.py"
            checksum_file = release.parent / "SHA256SUMS"
        checks = {
            line.split(None, 1)[1].strip().lstrip("*"): line.split()[0]
            for line in checksum_file.read_text().splitlines()
            if line.strip()
        }
        decoder_hash = digest(source)
        if checks.get("detector.py") != decoder_hash or checks.get("best.rknn") != sha:
            raise ValueError("发布版解码器或权重未通过原始 SHA256SUMS")
        filename = "release_decoder_" + decoder_hash + ".py"
        if not (dest / filename).is_file() or digest(dest / filename) != decoder_hash:
            with tempfile.NamedTemporaryFile(dir=dest, delete=False) as handle:
                handle.write(source.read_bytes())
            os.replace(handle.name, dest / filename)
        spec.update(
            release_decoder=filename,
            release_decoder_sha256=decoder_hash,
            min_side=meta["min_side"],
            expected_outputs=shapes,
            confidence=meta["conf"],
            output_names=meta["outputs"]["names"],
        )
    atomic_json(dest / "model.json", spec)
    return spec


def main():
    parser = argparse.ArgumentParser(description="导入已上传的模型及电脑端训练/发布元数据")
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--release", type=Path, help="转换发布的 model.json")
    parser.add_argument("--pc-sha256")
    parser.add_argument("--pad", type=int)
    parser.add_argument("--nms-iou", type=float)
    a = parser.parse_args()
    weights = a.weights
    if not weights:
        candidates = sorted(
            p
            for p in ROOT.rglob("best.rknn")
            if not any(c.startswith(".") for c in p.relative_to(ROOT).parts)
        )
        if len(candidates) != 1:
            parser.error(f"请用 --weights 选择已上传的权重，找到 {candidates}")
        weights = candidates[0]
    def companion(name):
        path = weights.parent / name
        return path if path.is_file() else None

    spec = install(
        weights,
        a.data or companion("data.yaml"),
        a.release or companion("model.json"),
        a.pc_sha256,
        a.pad,
        a.nms_iou,
    )
    print(json.dumps(spec, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
