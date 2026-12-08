import argparse
import hashlib
import os
import random
import shutil
import tempfile
from pathlib import Path
from types import MethodType

import cv2
import numpy as np
import yaml

from vision.detector import letterbox
from vision.settings import ROOT, atomic_json, read_json


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# 将训练模型固定到推理模式，导出三个尺度的原始检测分支，再用同一图像比较 PyTorch 与 ONNX。
def export(weights, dest, size, check_image):
    import onnx
    import onnxruntime as ort
    import torch
    from ultralytics import YOLO
    from ultralytics.nn.modules.head import Detect

    if size <= 0 or size % 32:
        raise ValueError("输入边长需要是 32 的正整数倍")
    model = YOLO(str(weights)).model.cpu().float().eval()
    head = model.model[-1]
    if type(head) is not Detect or head.reg_max != 16 or head.nl != 3:
        raise ValueError("导出器支持三尺度 YOLOv8 Detect")
    names = [model.names[i] for i in range(head.nc)]

    # 每一尺度依次导出四边距离分布、已做 sigmoid 的分类分数和截断的概率和。
    def branches(self, features):
        values = []
        for level in range(self.nl):
            logits = self.cv2[level](features[level])
            scores = self.cv3[level](features[level]).sigmoid()
            values.extend((logits, scores, scores.sum(dim=1, keepdim=True).clamp(max=1)))
        return tuple(values)

    head.forward = MethodType(branches, head)
    bgr = cv2.imread(str(check_image))
    if bgr is None:
        raise ValueError(f"无法读取对照图片 {check_image}")
    rgb, _ = letterbox(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), (size, size), [114] * 3)
    tensor = torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])).float() / 255
    path = dest / "detector.onnx"
    out_names = [f"{kind}_s{stride}" for stride in (8, 16, 32) for kind in ("dfl", "cls", "sum")]
    with torch.inference_mode():
        reference = model(tensor)
        torch.onnx.export(
            model,
            tensor,
            str(path),
            opset_version=12,
            input_names=["images"],
            output_names=out_names,
            do_constant_folding=True,
        )
    # 图结构检查通过后，还需比对九个张量的数值，才能发现输出顺序、布局或归一化错误。
    onnx.checker.check_model(str(path))
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    outputs = session.run(out_names, {"images": tensor.numpy()})
    errors = []
    for a, b in zip(reference, outputs):
        a = a.detach().numpy()
        np.testing.assert_allclose(a, b, rtol=0.002, atol=0.0004)
        errors.append(float(np.max(np.abs(a - b))))
    atomic_json(
        dest / "model.json",
        {
            "name": weights.stem,
            "contract": "yolov8-dfl-v1",
            "input_size": [size, size],
            "pad_rgb": [114] * 3,
            "labels": names,
            "onnx": path.name,
            "onnx_sha256": digest(path),
            "rknn": "detector-rk3576.rknn",
            "pt_sha256": digest(weights),
        },
    )
    atomic_json(
        dest / "export_check.json",
        {
            "image": str(check_image),
            "output_names": out_names,
            "output_shapes": [list(x.shape) for x in outputs],
            "max_abs_error": errors,
        },
    )


# 先验证 ONNX 清单与摘要，随后按目标芯片配置转换器。INT8 分支需要能代表部署输入的校准图。
def convert(manifest, dest, calibration, count, precision):
    from rknn.api import RKNN

    spec = read_json(manifest)
    model = manifest.parent / spec["onnx"]
    model_hash = digest(model)
    if spec["contract"] != "yolov8-dfl-v1" or spec.get("onnx_sha256", model_hash) != model_hash:
        raise ValueError("ONNX 协议或校验值不符")
    if precision == "int8" and not calibration:
        raise ValueError("INT8 转换需要训练集校准列表")
    rk = RKNN(verbose=False)

    def check(status, step):
        if status != 0:
            raise RuntimeError(f"{step} 失败，返回值 {status}")

    try:
        with tempfile.TemporaryDirectory(prefix="vision-cal-") as td:
            listing = None
            hashes = []
            if precision == "int8":
                paths = sorted(
                    {
                        (calibration.parent / p.strip()).resolve()
                        for p in calibration.read_text().splitlines()
                        if p.strip()
                    }
                )
                if not paths or count < 1:
                    raise ValueError("校准集为空")
                random.Random(3576).shuffle(paths)
                files = []
                for i, p in enumerate(paths[:count]):
                    bgr = cv2.imread(str(p))
                    if bgr is None:
                        raise ValueError(f"校准图读取失败 {p}")
                    # 校准输入采用部署时相同的缩放和补边，保持像素分布与运行时一致。
                    rgb, _ = letterbox(
                        cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), spec["input_size"], spec["pad_rgb"]
                    )
                    packed = Path(td) / f"{i}.png"
                    if not cv2.imwrite(str(packed), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)):
                        raise OSError(packed)
                    files.append(str(packed))
                    hashes.append(digest(p))
                listing = Path(td) / "images.txt"
                listing.write_text("\n".join(files) + "\n")
            check(
                rk.config(
                    target_platform="rk3576", mean_values=[[0, 0, 0]], std_values=[[255, 255, 255]]
                ),
                "config",
            )
            check(rk.load_onnx(model=str(model)), "load_onnx")
            check(
                rk.build(
                    do_quantization=precision == "int8", dataset=str(listing) if listing else None
                ),
                "build",
            )
            out = dest / "detector-rk3576.rknn"
            check(rk.export_rknn(str(out)), "export_rknn")
    finally:
        rk.release()
    shutil.copyfile(model, dest / "detector.onnx")
    spec.update(
        onnx="detector.onnx",
        onnx_sha256=model_hash,
        rknn=out.name,
        rknn_sha256=digest(out),
        target="rk3576",
        precision=precision,
    )
    atomic_json(dest / "model.json", spec)
    atomic_json(
        dest / "conversion.json",
        {"target": "rk3576", "precision": precision, "calibration_sha256": hashes},
    )


# 从预训练权重微调，取训练器选出的 best 权重在独立 test 划分计算逐类指标。
def train(args):
    from ultralytics import YOLO

    if not args.data.is_file():
        raise FileNotFoundError(args.data)
    model = YOLO(str(args.weights))
    model.train(
        data=str(args.data.resolve()),
        epochs=args.epochs,
        batch=args.batch,
        imgsz=args.size,
        device=args.device,
        workers=args.workers,
        project=str(args.out.resolve()),
        name="train",
        seed=3576,
        plots=True,
    )
    best = Path(model.trainer.best)
    trained = YOLO(str(best))
    result = trained.val(
        data=str(args.data.resolve()),
        split="test",
        imgsz=args.size,
        device=args.device,
        workers=args.workers,
        project=str(args.out.resolve()),
        name="test",
    )
    names = yaml.safe_load(args.data.read_text())["names"]
    per_class = {n: None for n in names}
    for i, cid in enumerate(result.box.ap_class_index):
        per_class[names[int(cid)]] = {
            "precision": float(result.box.p[i]),
            "recall": float(result.box.r[i]),
            "ap50": float(result.box.ap50[i]),
            "ap50_95": float(result.box.ap[i]),
        }
    supported = len(result.box.ap_class_index) > 0
    atomic_json(
        best.parent.parent / "test_metrics.json",
        {
            "weights": str(best),
            "split": "test",
            "per_class": per_class,
            "map50": float(result.box.map50) if supported else None,
            "map50_95": float(result.box.map) if supported else None,
        },
    )


# 训练、导出、转换各有入口，后两步先写临时目录，所有产物齐备后再提交到指定位置。
def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("train")
    a.add_argument("--data", type=Path, required=True)
    a.add_argument("--weights", default="yolov8n.pt")
    a.add_argument("--epochs", type=int, default=80)
    a.add_argument("--batch", type=int, default=8)
    a.add_argument("--size", type=int, default=640)
    a.add_argument("--device", default="cpu")
    a.add_argument("--workers", type=int, default=2)
    a.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("export")
    b.add_argument("weights", type=Path)
    b.add_argument("--size", type=int, default=640)
    b.add_argument("--check-image", type=Path, default=ROOT / "assets/bus.jpg")
    c = sub.add_parser("convert")
    c.add_argument("manifest", type=Path)
    c.add_argument("--precision", choices=("int8", "fp16"), default="int8")
    c.add_argument("--calibration", type=Path)
    c.add_argument("--count", type=int, default=128)
    for cmd in (b, c):
        cmd.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.cmd == "train":
        return train(args)
    if args.out.exists():
        raise FileExistsError(args.out)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as td:
        staging = Path(td) / "model"
        staging.mkdir()
        if args.cmd == "export":
            export(args.weights, staging, args.size, args.check_image)
        else:
            convert(args.manifest, staging, args.calibration, args.count, args.precision)
        os.rename(staging, args.out)


if __name__ == "__main__":
    main()
