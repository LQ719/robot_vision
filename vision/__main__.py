import argparse
import hashlib
import json
import time
from pathlib import Path

import cv2
import numpy as np
import psutil

from .detector import Detector
from .settings import DEFAULT_CONFIG, atomic_json, config


# 对同一张静态图预热和重复计时。这个入口适合先独立验证模型与后处理。
def one(cfg, args):
    bgr = cv2.imread(str(args.image))
    if bgr is None:
        raise ValueError(f"无法读取 {args.image}")
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    engine = Detector(cfg)
    try:
        for _ in range(args.warmup):
            engine.detect(rgb)
        process = psutil.Process()
        process.cpu_percent()
        start = time.perf_counter()
        times, pipeline = [], []
        for _ in range(args.repeat):
            dets, m = engine.detect(rgb)
            times.append(m["inference_ms"])
            pipeline.append(m["detection_ms"])
        elapsed = time.perf_counter() - start
        for d in dets:
            d["stamp_ns"] = None
        result = {
            "source": "image_file",
            "image": str(args.image),
            "image_size": list(rgb.shape[1::-1]),
            "image_sha256": hashlib.sha256(args.image.read_bytes()).hexdigest(),
            "stamp_ns": None,
            "backend": engine.backend,
            "model": engine.spec["name"],
            "model_sha256": engine.sha,
            "model_io": engine.io,
            "repetitions": args.repeat,
            "warmup": args.warmup,
            "detections": dets,
            "metrics": {
                "inference_ms": float(np.median(times)),
                "inference_p95_ms": float(np.percentile(times, 95)),
                "detection_ms": float(np.median(pipeline)),
                "detection_fps": round(args.repeat / elapsed, 2) if args.repeat > 1 else None,
                "process_cpu_percent": process.cpu_percent(),
                "process_rss_mib": round(process.memory_info().rss / 1048576, 2),
            },
        }
        if args.annotated:
            from .render import preview

            args.annotated.parent.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(
                str(args.annotated), cv2.cvtColor(preview(rgb, result), cv2.COLOR_RGB2BGR)
            ):
                raise OSError(f"写入失败 {args.annotated}")
        if args.json:
            atomic_json(args.json, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        engine.close()


# 子命令在这里分流到静态推理、在线服务、相机探测或预览，各自有不同输入来源。
def main():
    parser = argparse.ArgumentParser(description="鲁班猫 ROS 2 视觉工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    common.add_argument("--camera", help="已核实的绝对图像话题，省略时仅选择唯一候选")
    model = argparse.ArgumentParser(add_help=False, parents=[common])
    model.add_argument("--backend", choices=("npu", "cpu"))
    model.add_argument("--manifest", type=Path)
    p = sub.add_parser("inspect", parents=[common])
    p.add_argument("--seconds", type=float, default=6)
    p.add_argument("--output", type=Path)
    p.add_argument("--image", type=Path)
    p = sub.add_parser("one", parents=[model])
    p.add_argument("image", type=Path)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--warmup", type=int, default=0)
    p.add_argument("--json", type=Path)
    p.add_argument("--annotated", type=Path)
    p = sub.add_parser("serve", parents=[model])
    p.add_argument("--frames", type=int, default=0)
    p.add_argument("--sessions", type=Path)
    p.add_argument("--no-tracking", action="store_true")
    p = sub.add_parser("relay", parents=[common])
    p = sub.add_parser("capture", parents=[common])
    p.add_argument("--group", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--hz", type=float, default=1)
    p.add_argument("--frames", type=int, default=0)
    p = sub.add_parser("view", parents=[common])
    p.add_argument("--headless", action="store_true")
    p.add_argument("--save", type=Path)
    p.add_argument("--scene-json", type=Path, help="在仿真电脑保存板端返回的完整清单")
    p.add_argument("--frames", type=int, default=0)
    args = parser.parse_args()
    cfg = config(args.config)
    if args.camera:
        if not args.camera.startswith("/") or args.camera in (
            cfg["results_topic"],
            cfg["preview_topic"],
            cfg["scene_topic"],
        ):
            parser.error("请选择实际摄像头的绝对话题名")
        cfg["camera_topic"] = args.camera
    if getattr(args, "manifest", None):
        cfg["manifest"] = args.manifest.resolve()
    if getattr(args, "backend", None):
        cfg["backend"] = args.backend
    if getattr(args, "frames", 0) < 0:
        parser.error("--frames 不能是负数")
    if args.cmd == "one":
        if args.repeat < 1 or args.warmup < 0:
            parser.error("repeat 必须为正，warmup 不能是负数")
        one(cfg, args)
    elif args.cmd == "inspect":
        from .inspect_ros import inspect_graph

        print(
            json.dumps(
                inspect_graph(cfg, args.seconds, args.output, args.image),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.cmd == "view":
        from .viewer import view

        view(cfg, args.headless, args.save, args.frames, args.scene_json)
    else:
        from .live import DetectionService, Relay, run_camera

        if args.cmd == "serve":
            if args.sessions:
                cfg["session_root"] = args.sessions.resolve()
            if args.no_tracking:
                cfg["tracking"] = False
            run_camera(cfg, DetectionService, "robot_vision_detector", max_frames=args.frames)
        elif args.cmd == "relay":
            if cfg["camera_topic"] == cfg["relay_topic"]:
                parser.error("转发源与目标话题相同")
            run_camera(cfg, Relay, "robot_vision_relay", excluded=[cfg["relay_topic"]])
        elif args.cmd == "capture":
            from .capture import Capture

            if not 0 < args.hz <= 120:
                parser.error("--hz 范围为 (0,120]")
            cfg["max_fps"] = args.hz
            run_camera(
                cfg,
                lambda n, c: Capture(n, c, args.out, args.group),
                "robot_vision_capture",
                max_frames=args.frames,
            )


if __name__ == "__main__":
    main()
