"""Exercise the installed semantic camera with one real COCO JPEG and no range or pose."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import rclpy
import yaml
from ament_index_python.packages import get_package_prefix, get_package_share_directory
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import String

from vision.rosio import SCENE_QOS, SENSOR_QOS

ROOT = Path(__file__).resolve().parents[1]


def main():
    # A separate localhost-only graph exercises inference without a motion or simulator node.
    os.environ["ROS_DOMAIN_ID"] = str(80 + os.getpid() % 24)
    os.environ["ROS_LOCALHOST_ONLY"] = "1"
    rclpy.init()
    node = rclpy.create_node("semantic_jpeg_test")
    camera = node.create_publisher(CompressedImage, "/test/jpeg", SENSOR_QOS)
    mission = node.create_publisher(String, "/exploration/semantic_mission", SCENE_QOS)
    received = []
    node.create_subscription(
        String, "/exploration/semantic_detections", lambda msg: received.append(json.loads(msg.data)), 1
    )
    share = Path(get_package_share_directory("autonomous_exploration"))
    script = (
        Path(get_package_prefix("autonomous_exploration")) / "lib/autonomous_exploration/semantic_camera.py"
    )
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        cfg = yaml.safe_load((share / "config/semantics.yaml").read_text())
        cfg.update(camera_topic="/test/jpeg", camera_transport="compressed", cpu_threads=1, save_images=False)
        cfg["profiles"]["coco"]["manifest"] = str(share / "models/coco.json")
        config = path / "semantics.yaml"
        config.write_text(yaml.safe_dump(cfg))
        with (path / "node.log").open("w") as output:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(script),
                    "--config",
                    str(config),
                    "--profile",
                    "coco",
                    "--backend",
                    "cpu",
                ],
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            try:
                event = dict(
                    id="10-20", start_ns=1, frame="test_map", directory=str(path / "capture"), active=True
                )
                mission.publish(String(data=yaml.safe_dump(event)))
                data = (ROOT / "assets/meeting.jpg").read_bytes()
                deadline = time.monotonic() + 25
                tick = 0
                while not received and time.monotonic() < deadline and proc.poll() is None:
                    if camera.get_subscription_count() and time.monotonic() - tick > 0.5:
                        tick = time.monotonic()
                        msg = CompressedImage(format="jpeg", data=data)
                        msg.header.frame_id = "optical"
                        msg.header.stamp = node.get_clock().now().to_msg()
                        camera.publish(msg)
                    rclpy.spin_once(node, timeout_sec=0.15)
                if not received:
                    raise AssertionError((path / "node.log").read_text())
                result = received[0]
                assert (result["width"], result["height"]) == (500, 375)
                assert (
                    result["origin"] is None and result["geometry"] == "no_synchronized_rectified_camera_info"
                )
                assert any(d["class"] == "laptop" for d in result["detections"])
                assert all("laser_xyz_m" not in d and "ray" not in d for d in result["detections"])
                event["active"] = False
                mission.publish(String(data=yaml.safe_dump(event)))
                limit = time.monotonic() + 4.0
                while not list((path / "capture").glob("closed-*.json")) and time.monotonic() < limit:
                    rclpy.spin_once(node, timeout_sec=0.15)
                assert list((path / "capture").glob("closed-*.json"))
                print(result["geometry"], [d["class"] for d in result["detections"]])
            finally:
                proc.send_signal(2)
                proc.wait(timeout=12)
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == "__main__":
    main()
