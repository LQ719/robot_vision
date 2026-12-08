#!/usr/bin/env python3
"""Start one already launched Gazebo exploration and verify its own automatic exports."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

import rclpy
import yaml
from PIL import Image
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from std_msgs.msg import String
from std_srvs.srv import Trigger


# 这是主动驱动仿真探索的集成入口，会等待输入、调用启动服务并检查返航后的语义产物。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=1800, help="wall seconds")
    parser.add_argument(
        "--stop-after-frames", type=int, default=0, help="after N live frames verify a service stop"
    )
    args = parser.parse_args()
    if args.timeout <= 0 or args.stop_after_frames < 0:
        parser.error("超时必须为正，提前结束的帧数不能为负")
    rclpy.init()
    node = rclpy.create_node("semantic_room_validation")
    events = []
    status = {}
    qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    node.create_subscription(
        String, "/exploration/semantic_mission", lambda msg: events.append(yaml.safe_load(msg.data)), qos
    )

    # 保存状态消息用于追踪任务阶段，和最后的房间图、任务摘要共同判断是否完成。
    def record_status(msg):
        current = yaml.safe_load(msg.data)
        if current.get("state") != status.get("state"):
            print(current.get("state"), current.get("reason", ""), flush=True)
        status.clear()
        status.update(current)

    node.create_subscription(String, "/exploration/status", record_status, qos)
    start = node.create_client(Trigger, "/exploration/start")
    stop = node.create_client(Trigger, "/exploration/stop")
    received = Counter()
    if args.stop_after_frames:

        def frame(msg):
            received[json.loads(msg.data)["mission_id"]] += 1

        node.create_subscription(String, "/exploration/semantic_detections", frame, qos_profile_sensor_data)
    own = None
    stopping = None
    try:
        if not start.wait_for_service(timeout_sec=10):
            raise RuntimeError("探索服务未就绪")
        # 接管新任务前先消费保留下来的旧状态消息。
        until = time.monotonic() + 1.0
        while time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=0.1)
        until = time.monotonic() + 20.0
        while not status.get("input_ready") and time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=0.2)
        if not status.get("input_ready"):
            raise RuntimeError(f"导航输入未就绪 {status.get('input_reason', '')}")
        prior = {e["id"] for e in events}
        future = start.call_async(Trigger.Request())
        rclpy.spin_until_future_complete(node, future, timeout_sec=10)
        if not future.done() or not future.result().success:
            raise RuntimeError(f"启动失败 {future.result() if future.done() else 'timeout'}")
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.35)
            if not own:
                own = next((e for e in events if e["id"] not in prior and e["active"]), None)
            if (
                own
                and args.stop_after_frames
                and stopping is None
                and received[own["id"]] >= args.stop_after_frames
            ):
                stopping = stop.call_async(Trigger.Request())
            if not own or not any(e["id"] == own["id"] and not e["active"] for e in events):
                continue
            root = Path(own["directory"]).parents[1]
            for marker in [*root.glob("completed-*/objects.json"), *root.glob("failure-*/objects.json")]:
                report = json.loads(marker.read_text())
                if report["mission_id"] != own["id"]:
                    continue
                picture = marker.with_name("room-summary.png")
                if not picture.exists():
                    continue
                with Image.open(picture) as im:
                    assert im.width >= 1920
                    im.verify()
                objects = report["objects"]
                assert len(objects) == len(set(o["id"] for o in objects)) == report["confirmed_total"]
                assert report["frames"] > 0 and report["map_frame"] == own["frame"]
                nav = report["navigation"]
                if args.stop_after_frames:
                    assert stopping is not None and nav["state"] == "INCOMPLETE", nav
                    assert report["frames"] >= args.stop_after_frames
                else:
                    assert nav["state"] == "COMPLETED" and nav["returned_home"], nav
                for obj in objects:
                    if obj["best_view"] and obj["best_view"]["image"]:
                        assert (marker.parent / obj["best_view"]["image"]).is_file()
                print(marker.parent, flush=True)
                return
        raise TimeoutError("等待该任务返航并生成报告超时")
    finally:
        if own and events and events[-1]["id"] == own["id"] and events[-1]["active"] and rclpy.ok():
            if stop.wait_for_service(timeout_sec=2):
                rclpy.spin_until_future_complete(node, stop.call_async(Trigger.Request()), timeout_sec=8)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
