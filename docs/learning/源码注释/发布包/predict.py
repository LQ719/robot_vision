#!/usr/bin/env python3
"""对同一目录的真实 RGB 文件运行一个后端，输出逐图预测、摘要及耗时，跨环境可对照。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time

import cv2
import numpy as np
from detector import CUSTOM_PAD, MIN_BOX_SIDE, decode_heads, decode_pt, draw_predictions, letterbox, postprocess, tensor


def check_code(code, stage):
    if code:
        raise RuntimeError(f"{stage} 失败，返回码 {code}")


# 各后端共用同一批图像与输出结构，但输入布局、设备初始化和资源释放方式不同。
def backend(args):
    if args.backend == "pt":
        # 第一次导入 Ultralytics 会生成配置。独立调用也将这些文件放在本次输出目录。
        settings = Path(os.environ.setdefault("YOLO_CONFIG_DIR", str(args.output.resolve().parent/".ultralytics")))
        settings.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("MPLCONFIGDIR", str(settings/"mpl"))
        os.environ.setdefault("XDG_CACHE_HOME", str(settings/"cache"))
        import torch
        from ultralytics import YOLO
        model = YOLO(args.model).model.fuse(verbose=False).eval().cpu()
        if len(model.names) != args.nc:
            raise ValueError("权重类别数与 --nc 不一致")
        torch.set_num_threads(3)
        @torch.inference_mode()
        def infer(image):
            out = model(torch.from_numpy(tensor(image)))
            return (out[0] if isinstance(out, (tuple, list)) else out).numpy()
        return infer, lambda: None
    if args.backend == "onnx":
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        session = ort.InferenceSession(str(args.model), options, providers=["CPUExecutionProvider"])
        key = session.get_inputs()[0].name
        return lambda im: session.run(None, {key:tensor(im)}), lambda: None
    if args.backend == "board":
        from rknnlite.api import RKNNLite
        runtime = RKNNLite()
        check_code(runtime.load_rknn(str(args.model)), "加载 RKNN")
        check_code(runtime.init_runtime(), "初始化 NPU")
    else:
        from rknn.api import RKNN
        if not args.calibration or args.model.suffix != ".onnx":
            raise ValueError("主机模拟器需要 ONNX 和原校准清单")
        runtime = RKNN(verbose=False)
        check_code(runtime.config(mean_values=[[0, 0, 0]], std_values=[[255, 255, 255]], target_platform="rk3576"), "归一化")
        check_code(runtime.load_onnx(model=str(args.model)), "加载 ONNX")
        check_code(runtime.build(do_quantization=True, dataset=str(args.calibration.resolve())), "INT8 构建")
        if args.export_rknn:
            check_code(runtime.export_rknn(str(args.export_rknn)), "导出 RKNN")
        check_code(runtime.init_runtime(), "初始化 Toolkit2 模拟器")
    return lambda im: runtime.inference(inputs=[im[None]], data_format=["nhwc"]), runtime.release


# 按文件遍历固定输入，记录每张图的框和耗时，便于跨后端逐图对照。
def infer_directory(args, infer, images, destination, previews):
    backend_title = {"pt":"PyTorch PC", "onnx":"ONNX PC", "sim":"RKNN Toolkit2 host simulator", "board":"RK3576 NPU"}[args.backend]
    names = None
    if previews:
        if not args.classes:
            raise ValueError("--previews 需要配套 --classes，每行一个类别")
        names = args.classes.read_text().splitlines()
        if len(names) != args.nc:
            raise ValueError("类别文件长度错误")
        previews.mkdir(parents=True, exist_ok=True)
    data = {}
    paths = sorted(images.glob("*.png"))
    if not paths:
        raise ValueError("图像目录为空")
    for path in paths:
        rgb = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
        square, transform = letterbox(rgb, args.pad)
        start = time.perf_counter()
        output = infer(square)
        elapsed = (time.perf_counter()-start)*1000
        rows = decode_pt(output, args.nc, args.conf) if args.backend == "pt" else decode_heads(output, args.nc, args.conf)
        final = postprocess(rows, transform, args.iou, args.min_side)
        if names is not None:
            preview = draw_predictions(rgb, final[final[:, 4] >= 0.25], names, f"{backend_title}   {path.stem}")
            if not cv2.imwrite(str(previews/(path.stem+".jpg")), preview):
                raise IOError("预览写入失败")
        data[path.stem] = dict(input_sha256=hashlib.sha256(square).hexdigest(), ms=elapsed, detections=final.tolist())
    report = dict(backend=args.backend, model_sha256=hashlib.sha256(args.model.read_bytes()).hexdigest(),
                  calibration_sha256=hashlib.sha256(args.calibration.read_bytes()).hexdigest() if args.calibration else None,
                  nc=args.nc, pad=args.pad, min_side=args.min_side, conf=args.conf, iou=args.iou, frames=data)
    if args.backend == "sim" and args.export_rknn:
        report["compiled_rknn_sha256"] = hashlib.sha256(args.export_rknn.read_bytes()).hexdigest()
    if args.backend == "board":
        report["compiled_rknn_sha256"] = report["model_sha256"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, allow_nan=False))
    print(f"{len(data)} 张，{destination}")


# 从发布约定确定补边和后处理参数，结束时释放选中运行时占用的资源。
def predict(args):
    if not 0 < args.conf <= 1 or not 0 < args.iou <= 1:
        raise ValueError("置信度与 NMS IoU 须在 (0,1] 内")
    # COCO 复用原 Model Zoo 约定，自定义模型使用与此次发布包一致的配置。
    contract_path = args.model.parent/"model.json"
    contract = json.loads(contract_path.read_text()) if contract_path.is_file() else {}
    if contract.get("nc") != args.nc:
        contract = {}
    if args.pad is None:
        args.pad = contract.get("pad", 0 if args.nc == 80 else CUSTOM_PAD)
    if args.min_side is None:
        args.min_side = contract.get("min_side", 0 if args.nc == 80 else MIN_BOX_SIDE)
    infer, release = backend(args)
    try:
        infer_directory(args, infer, args.images, args.output, args.previews)
        for images, destination in args.also:
            infer_directory(args, infer, images, destination, None)
    finally:
        release()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("backend", choices=["pt", "onnx", "sim", "board"])
    p.add_argument("model", type=Path)
    p.add_argument("images", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--nc", type=int, required=True)
    p.add_argument("--previews", type=Path)
    p.add_argument("--classes", type=Path)
    p.add_argument("--calibration", type=Path)
    p.add_argument("--export-rknn", type=Path)
    p.add_argument("--pad", type=int, choices=[0, 114])
    p.add_argument("--min-side", type=int, choices=[0, 3])
    p.add_argument("--also", nargs=2, action="append", default=[], type=Path, metavar=("图像目录", "结果JSON"),
                   help="同一推理会话继续处理另一组 RGB，可以重复使用")
    p.add_argument("--conf", type=float, default=0.01)
    p.add_argument("--iou", type=float, default=0.45)
    args = p.parse_args()
    args.model = args.model.resolve()
    predict(args)
