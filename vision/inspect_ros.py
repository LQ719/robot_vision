import os
import platform
import time
from importlib.util import find_spec
from pathlib import Path

import cv2
import rclpy
from rclpy.action.graph import get_action_names_and_types

from .rosio import CameraSource, rgb_image, stamp_ns
from .settings import atomic_json


# 在给定时间窗发现发布者并采样，分别记录相机源时间和本机收到图像的时间。
def inspect_graph(cfg, seconds, output, image):
    rclpy.init()
    node = rclpy.create_node("robot_vision_inspect", start_parameter_services=False)
    samples = []
    last_image = None
    errors = set()

    def receive(item):
        nonlocal last_image
        msg, topic, generation, arrival = item
        try:
            rgb = rgb_image(msg)
            if image:
                last_image = rgb
            samples.append(
                (
                    topic,
                    generation,
                    arrival,
                    stamp_ns(msg.header),
                    list(reversed(rgb.shape[:2])),
                    getattr(msg, "encoding", getattr(msg, "format", "")),
                    msg.header.frame_id,
                )
            )
        except (ValueError, cv2.error) as e:
            errors.add(str(e))

    try:
        source = CameraSource(node, cfg, receive)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=0.1)
        graph = []
        for name, types in node.get_topic_names_and_types():
            publishers = node.get_publishers_info_by_topic(name)
            graph.append(
                {
                    "topic": name,
                    "types": types,
                    "publishers": [
                        {
                            "node": p.node_name,
                            "ns": p.node_namespace,
                            "reliability": p.qos_profile.reliability.name,
                            "durability": p.qos_profile.durability.name,
                        }
                        for p in publishers
                    ],
                }
            )
        camera = None
        if samples:
            topic, generation, _, _, size, encoding, frame = samples[-1]
            batch = [s for s in samples if s[:2] == (topic, generation)]

            # 同一批样本按两种时间轴分别求帧率，能看出消息产生节奏与到达节奏的差异。
            def rate(index):
                delta = batch[-1][index] - batch[0][index]
                return (
                    round((len(batch) - 1) / delta * (1e9 if index == 3 else 1), 2)
                    if delta > 0
                    else None
                )

            camera = {
                "topic": topic,
                "received_frames": len(batch),
                "size_wh": size,
                "encoding": encoding,
                "frame_id": frame,
                "arrival_fps": rate(2),
                "source_stamp_fps": rate(3),
                "last_stamp_ns": samples[-1][3],
            }
            if image:
                image.parent.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(image), cv2.cvtColor(last_image, cv2.COLOR_RGB2BGR)):
                    raise OSError(f"保存失败 {image}")
                camera["saved_image"] = str(image)

        def local_text(path):
            p = Path(path)
            return p.read_text().rstrip("\x00\n") if p.is_file() else None

        report = {
            "board": local_text("/proc/device-tree/model"),
            "kernel": platform.release(),
            "python": platform.python_version(),
            "npu_driver": local_text("/sys/module/rknpu/version"),
            "domain_id": int(os.getenv("ROS_DOMAIN_ID", "0")),
            "rmw": rclpy.get_rmw_implementation_identifier(),
            "ros_distro": os.getenv("ROS_DISTRO"),
            "discovery_s": seconds,
            "nodes": node.get_node_names_and_namespaces(),
            "topics": graph,
            "actions": get_action_names_and_types(node),
            "camera": camera,
            "camera_errors": sorted(errors),
            "image_candidates": list(source.last_status[1]) if source.last_status else [],
            "modules": {k: find_spec(k) is not None for k in ("onnxruntime", "rknnlite", "cv2")},
        }
        if output:
            atomic_json(output, report)
        return report
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
