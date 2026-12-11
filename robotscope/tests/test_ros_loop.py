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
    from rclpy.qos import qos_profile_sensor_data
    from rosgraph_msgs.msg import Clock
    from std_msgs.msg import String
    from sensor_msgs.msg import LaserScan
except ImportError:
    print("ROS environment is not sourced")
    sys.exit(77)

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ros.json"
        worker = subprocess.Popen(
            [sys.executable, ROOT / "adapters/ros2/adapter.py", "--output", path, "--timeout", "0.7"]
        )
        rclpy.init()
        node = rclpy.create_node("robotscope_readonly_fixture")
        try:
            clock = node.create_publisher(Clock, "/clock", qos_profile_sensor_data)
            laser = node.create_publisher(LaserScan, "/scan", qos_profile_sensor_data)
            scan = LaserScan(
                angle_min=-1.8, angle_increment=0.01, range_min=0.1, range_max=8.0, ranges=[2.0] * 360
            )
            scan.header.frame_id = "fixture_laser"
            status = node.create_publisher(String, "/exploration/status", 1)

            def wait(predicate, send=True):
                until = time.monotonic() + 10
                while time.monotonic() < until:
                    if send:
                        msg = Clock()
                        msg.clock.sec = 12
                        clock.publish(msg)
                        laser.publish(scan)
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
                    and d.get("scan")
                    and d["scan"]["frame"] == "fixture_laser"
                    and d["values"].get("/exploration/status", {}).get("plans") == 3
                )
            )
            assert data["scan"]["beams"] == 360 and 0 < len(data["scan"]["points"]) <= 96
            assert data["rates"]["/scan"]["received"] > 0
            assert any(
                x["node"] == "/robotscope_readonly_fixture"
                for x in data["graph"]["topics"]["/clock"]["publishers"]
            )
            wait(lambda d: any(e["type"] == "sensor_timeout" for e in d["events"]), False)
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
