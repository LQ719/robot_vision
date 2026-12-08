#!/usr/bin/env python3
"""板端 RGB 检测验收。仅读取 ROS 图像做识别，可订阅轮里程计证明采样期间底盘在移动。"""
import argparse
from collections import Counter
import hashlib
from importlib import metadata
import json
import math
import os
from pathlib import Path
import platform
import socket
import time

import cv2
import numpy as np

from detector import decode_heads, draw_predictions, letterbox, postprocess


# 从 ROS Image 的每行提取有效 RGB 字节，跳过 step 包含的填充。
def rgb_pixels(msg):
    if msg.encoding != "rgb8" or msg.step < msg.width*3 or len(msg.data) != msg.height*msg.step:
        raise ValueError(f"图像布局或编码错误 {msg.encoding} {msg.width}x{msg.height} step={msg.step}")
    return np.frombuffer(msg.data, np.uint8).reshape(msg.height, msg.step)[:, :msg.width*3].reshape(msg.height, msg.width, 3)


def stamp(msg):
    return msg.header.stamp.sec + msg.header.stamp.nanosec*1e-9


# 先核对发布清单、目标芯片和模型摘要，再建立接收图像与里程计的 ROS 节点。
def run(args):
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.parameter import Parameter
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import Image
    from rknnlite.api import RKNNLite
    folder = Path(__file__).resolve().parent
    config = json.loads((folder/"model.json").read_text())
    names = config["classes"]
    model = folder/"best.rknn"
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    if config["target"] != "rk3576" or digest != config["rknn_sha256"] or len(names) != config["nc"]:
        raise ValueError("发布包硬件、哈希或类别配置错误")
    if args.frames < 2 or args.timeout <= 0:
        raise ValueError("至少需要两帧和正的时限")
    args.output.mkdir(parents=True)
    os.environ.setdefault("ROS_DOMAIN_ID", "20")
    rclpy.init()
    node = rclpy.create_node("gazebo_yolov8n_acceptance", parameter_overrides=[Parameter("use_sim_time", value=True)])
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    engine = RKNNLite()
    stats, seen = [], Counter()
    latest_odom = None
    best = {}
    first_wall = last_wall = previous_active = None
    active_seconds = 0.0
    intervals = 0

    # 里程计提供是否确实出现运动的独立观测，与识别框数量分开汇报。
    def odom(msg):
        nonlocal latest_odom
        vel = msg.twist.twist
        latest_odom = (stamp(msg), math.hypot(vel.linear.x, vel.linear.y), abs(vel.angular.z))

    # 按图像自身时间戳处理，记录图像、预测框和板端模型调用耗时。
    def callback(msg):
        nonlocal first_wall, last_wall, previous_active, active_seconds, intervals
        received = time.monotonic()
        rgb = rgb_pixels(msg)
        now = stamp(msg)
        if args.moving and (latest_odom is None or abs(latest_odom[0]-now) > 0.30 or
                            (latest_odom[1] < 0.02 and latest_odom[2] < 0.04)):
            previous_active = None
            return
        if previous_active is not None:
            active_seconds += received-previous_active
            intervals += 1
        previous_active = received
        square, transform = letterbox(rgb, config["pad"])
        start = time.perf_counter()
        # 传给 RKNNLite 的是 NHWC 的 uint8 图像，预处理约定要与这份发布权重配套。
        heads = engine.inference(inputs=[square[None]], data_format=["nhwc"])
        milliseconds = (time.perf_counter()-start)*1000
        det = postprocess(decode_heads(heads, len(names), config["conf"]), transform, config["nms_iou"], config["min_side"])
        first_wall = received if first_wall is None else first_wall
        last_wall = received
        detected = {names[int(row[5])] for row in det}
        seen.update(detected)
        stats.append(dict(stamp_ns=msg.header.stamp.sec*10**9+msg.header.stamp.nanosec, inference_ms=milliseconds,
                          elapsed=received-first_wall, odom=latest_odom, detections=det.tolist()))
        # 每类保存置信度最高的一帧。无检出时也保留首帧，便于核对图像来源。
        save = ["first"] if len(stats) == 1 else []
        for name in detected:
            score = float(max(row[4] for row in det if names[int(row[5])] == name))
            if score > best.get(name, 0):
                best[name] = score
                save.append(name)
        for key in save:
            caption = f"{socket.gethostname()}  {now:.3f}  RKNN {milliseconds:.1f} ms"
            img = draw_predictions(rgb, det, names, caption)
            if not cv2.imwrite(str(args.output/(key+".jpg")), img):
                raise IOError("截图写入失败")

    try:
        if engine.load_rknn(str(model)) or engine.init_runtime():
            raise RuntimeError("RKNNLite 加载或 NPU 初始化失败")
        if args.moving:
            node.create_subscription(Odometry, "/odom", odom, qos)
        node.create_subscription(Image, "/camera/image_raw", callback, qos)
        deadline = time.monotonic()+args.timeout
        while len(stats) < args.frames and time.monotonic() < deadline and rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.25)
    finally:
        engine.release()
        node.destroy_node()
        rclpy.shutdown()
        elapsed = (last_wall-first_wall) if len(stats) > 1 else 0
        compatible = Path("/proc/device-tree/compatible")
        try:
            lite_version = metadata.version("rknn-toolkit-lite2")
        except metadata.PackageNotFoundError:
            lite_version = None
        report = dict(host=socket.gethostname(), architecture=platform.machine(), kernel=platform.release(),
                      compatible=compatible.read_bytes().decode(errors="replace").strip("\x00").split("\x00") if compatible.is_file() else [],
                      toolkit_lite_version=lite_version, model_sha256=digest, source="/camera/image_raw", require_motion=args.moving,
                      frames=len(stats), completed=len(stats) == args.frames, per_class_frames=seen,
                      fps=intervals/active_seconds if active_seconds else None,
                      overall_fps=(len(stats)-1)/elapsed if elapsed else None,
                      median_runtime_ms=float(np.median([s["inference_ms"] for s in stats])) if stats else None,
                      samples=stats)
        (args.output/"live.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    if not report["completed"]:
        raise SystemExit("等待新 RGB 或运动里程计超时，已保存实际完成部分")
    fps_text = f"{report['fps']:.2f}" if report["fps"] is not None else "连续运动间隔不足"
    print(f"{len(stats)} 帧，{fps_text} FPS，RKNN 调用中位 {report['median_runtime_ms']:.2f} ms")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--frames", type=int, default=180)
    p.add_argument("--timeout", type=float, default=90)
    p.add_argument("--moving", action="store_true")
    run(p.parse_args())
