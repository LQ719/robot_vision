"""Isolated live DDS and native rosbag2 acceptance, including an explicitly labelled fixture."""

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capture.bags import verify, messages
from capture.session import read

try:
    import rclpy
    import rosbag2_py
    from rclpy.qos import QoSProfile, DurabilityPolicy, qos_profile_sensor_data
    from sensor_msgs.msg import LaserScan
    from std_msgs.msg import String
    from rosgraph_msgs.msg import Clock
except ImportError:
    sys.exit(77)


def exercise(root):
    assert "sqlite3" in rosbag2_py.get_registered_writers()
    os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(100 + os.getpid() % 38))
    rclpy.init()
    node = rclpy.create_node("collection_fixture")
    scan = node.create_publisher(LaserScan, "/scan", qos_profile_sensor_data)
    model = node.create_publisher(
        String, "/robot_description", QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    )
    model.publish(String(data="<robot name='fixture'/>"))
    node.create_publisher(String, "/tf", 1)
    clock = node.create_publisher(Clock, "/clock", qos_profile_sensor_data)
    # A volatile map cannot satisfy a late-joining transient-local reader.
    from nav_msgs.msg import OccupancyGrid

    node.create_publisher(OccupancyGrid, "/exploration/map", 1)
    dest = root / "fixture/test"
    rec = subprocess.Popen(
        [
            ROOT / "scripts/run",
            "collection",
            "record",
            "--root",
            root,
            "--robot",
            "fixture",
            "--session",
            "test",
            "--labels",
            "isolated_fixture",
            "--mode",
            "full",
            "--segment-seconds",
            "2",
            "--free-mib",
            "1",
        ]
    )
    try:

        def until(fn, limit=10):
            end = time.monotonic() + limit
            while time.monotonic() < end:
                if rec.poll() is not None:
                    raise RuntimeError("recorder exited")
                if fn():
                    return
                rclpy.spin_once(node, timeout_sec=0.03)
            raise AssertionError("deadline expired")

        until(lambda: scan.get_subscription_count() > 0 and clock.get_subscription_count() > 0)
        assert node.count_subscribers("/cmd_vel") == node.count_subscribers("/sim/cmd_vel_safe") == 0
        msg = LaserScan(
            angle_min=-3.14, angle_increment=0.01745, range_min=0.12, range_max=8.0, ranges=[1.5] * 360
        )
        for i in range(35):
            c = Clock()
            c.clock.sec = 20 if i < 22 else 3
            c.clock.nanosec = 0
            clock.publish(c)
            msg.header.stamp = c.clock
            msg.header.frame_id = "laser_link"
            scan.publish(msg)
            time.sleep(0.10)
        until(
            lambda: (
                (dest / "recording.json").exists() and read(dest / "recording.json")["clock_epoch"] == 1
            )
        )
        rec.send_signal(signal.SIGINT)
        assert rec.wait(15) == 0
        report = verify(dest)
        assert (
            report["ok"]
            and report["topics"]["/scan"]["count"] > 25
            and report["topics"]["/robot_description"]["count"] > 0
        )
        status = read(dest / "recording.json")
        assert status["graph"]["/tf"]["state"] == "type_mismatch"
        assert status["graph"]["/exploration/map"]["state"] == "qos_mismatch"
        assert any(e["kind"] == "clock_stalled" for e in status["events"])
        assert len(report["files"]) >= 2
        from rclpy.serialization import deserialize_message

        laser = next(messages(dest / "sensor_bag", {"/scan"}))
        assert list(deserialize_message(laser[1], LaserScan).ranges) == [1.5] * 360
        # Mutate a disposable copy while keeping SQLite and message counts valid.
        import shutil, sqlite3

        with tempfile.TemporaryDirectory() as other:
            clone = Path(other) / "copy"
            shutil.copytree(dest, clone)
            with sqlite3.connect(next((clone / "sensor_bag").glob("*.db3"))) as db:
                db.execute(
                    "UPDATE messages SET data=zeroblob(length(data)) WHERE id=(SELECT min(id) FROM messages)"
                )
            assert not verify(clone)["ok"] and read(clone / "reports/integrity.json")["ok"]
        print("raw DDS fixture", report["total"], len(report["files"]), "segments", flush=True)
    finally:
        if rec.poll() is None:
            rec.terminate()
            rec.wait(10)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        exercise(Path(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory() as root:
            exercise(Path(root))
