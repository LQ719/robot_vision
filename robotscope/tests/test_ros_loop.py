"""Optional isolated Humble integration. No actuator topic is published or subscribed."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(175 + os.getpid() % 28))
try:
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
    from rosgraph_msgs.msg import Clock
    from std_msgs.msg import String
    from sensor_msgs.msg import Image, LaserScan
except ImportError:
    print("ROS environment is not sourced")
    sys.exit(77)

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ros.json"
        worker = subprocess.Popen(
            [
                sys.executable,
                ROOT / "adapters/ros2/adapter.py",
                "--output",
                path,
                "--timeout",
                "0.7",
                "--camera-topic",
                "/robotscope_test/image",
            ]
        )
        rclpy.init()
        node = rclpy.create_node("robotscope_readonly_fixture")
        try:
            clock = node.create_publisher(Clock, "/clock", qos_profile_sensor_data)
            laser = node.create_publisher(LaserScan, "/scan", qos_profile_sensor_data)
            scan = LaserScan(
                angle_min=-1.8,
                angle_increment=0.01,
                range_min=0.1,
                range_max=8.0,
                ranges=[2.0] * 360,
            )
            scan.header.frame_id = "fixture_laser"
            camera = node.create_publisher(Image, "/robotscope_test/image", qos_profile_sensor_data)
            incompatible = node.create_subscription(
                Image,
                "/robotscope_test/image",
                lambda msg: None,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE),
            )
            pix = Image(width=1, height=1, encoding="mono8", step=1, data=[16])
            pix.header.frame_id = "fixture_optical"
            status = node.create_publisher(String, "/exploration/status", 1)

            def wait(predicate, send=True):
                until = time.monotonic() + 10
                while time.monotonic() < until:
                    if send:
                        msg = Clock()
                        msg.clock.sec = 12
                        clock.publish(msg)
                        laser.publish(scan)
                        pix.header.stamp = node.get_clock().now().to_msg()
                        camera.publish(pix)
                        status.publish(String(data="state: PLANNING\nplans: 3"))
                    rclpy.spin_once(node, timeout_sec=0.04)
                    if path.is_file():
                        d = json.loads(path.read_bytes())
                        if predicate(d):
                            return d
                    if worker.poll() is not None:
                        raise RuntimeError("adapter exited")
                raise AssertionError("no matching ROS snapshot")

            data = wait(
                lambda d: (
                    d["rates"].get("/clock", {}).get("hz")
                    and d["rates"].get("/robotscope_test/image", {}).get("header_hz")
                    and d.get("scan")
                    and d["scan"]["frame"] == "fixture_laser"
                    and d["values"].get("/exploration/status", {}).get("plans") == 3
                )
            )
            assert data["scan"]["beams"] == 360 and 0 < len(data["scan"]["points"]) <= 96
            assert data["rates"]["/scan"]["received"] > 0
            im = data["rates"]["/robotscope_test/image"]
            assert (
                im["frame"] == "fixture_optical"
                and im["received"] >= 2
                and im["hz"] > 0
                and int(im["source_stamp_ns"]) > 0
            )
            assert any(
                x["node"] == "/robotscope_readonly_fixture"
                for x in data["graph"]["topics"]["/clock"]["publishers"]
            )

            def event_seen(snapshot, kind):
                return any(
                    e["type"] == kind and "/robotscope_test/image" in e["detail"]
                    for e in snapshot["events"]
                )

            wait(lambda d: event_seen(d, "qos_incompatible"))
            node.destroy_subscription(incompatible)
            wait(lambda d: event_seen(d, "qos_pair_changed"))
            wait(lambda d: event_seen(d, "sensor_timeout"), False)
            wait(lambda d: event_seen(d, "sensor_restored"))
            assert node.count_publishers("/cmd_vel") == node.count_subscribers("/cmd_vel") == 0
            assert (
                node.count_publishers("/sim/cmd_vel_safe")
                == node.count_subscribers("/sim/cmd_vel_safe")
                == 0
            )
        finally:
            worker.send_signal(signal.SIGINT)
            worker.wait(5)
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == "__main__":
    main()
