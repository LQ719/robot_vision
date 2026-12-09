"""Replay in a private localhost domain with a real native player and changed rate."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import LaserScan
except ImportError:
    sys.exit(77)
from capture import replay
from capture.session import read
from test_collection_ros import exercise


def check(folder):
    orig = read(folder / "manifest.json")["dds_domain"]
    domain = 200 + os.getpid() % 24
    if domain == orig:
        domain -= 30
    sender = dict(os.environ, ROS_DOMAIN_ID=str(orig), ROS_LOCALHOST_ONLY="1")
    os.environ.update(replay.isolated(domain, orig, orig))
    rclpy.init()
    n = rclpy.create_node("replay_observer")
    seen = []
    n.create_subscription(
        LaserScan, "/scan", lambda s: seen.append(s.ranges[0]), qos_profile_sensor_data
    )
    command = [
        ROOT / "scripts/run",
        "collection",
        "replay",
        folder,
        "--domain",
        str(domain),
        "--paused",
        "--role",
        "scan",
    ]
    child = subprocess.Popen(command, env=sender)
    try:

        def wait(predicate, sec=8):
            end = time.monotonic() + sec
            while time.monotonic() < end and child.poll() is None:
                rclpy.spin_once(n, timeout_sec=0.06)
                if predicate():
                    return
            raise AssertionError("native player did not reach expected state")

        wait(lambda: n.count_publishers("/scan") == 1)
        assert (
            not seen
            and not n.count_publishers("/cmd_vel")
            and not n.count_publishers("/sim/cmd_vel_safe")
        )
        for op, args in [("pause", []), ("rate", ["--rate", "0.8"]), ("resume", [])]:
            subprocess.run(
                [
                    ROOT / "scripts/run",
                    "collection",
                    "replay-control",
                    folder,
                    "--domain",
                    str(domain),
                    op,
                    *args,
                ],
                env=sender,
                check=True,
                timeout=14,
                stdout=subprocess.DEVNULL,
            )
        wait(lambda: len(seen) >= 3)
        assert all(abs(v - 1.5) < 1e-6 for v in seen)
        child.terminate()
        assert child.wait(8) == 0
        guard = rclpy.create_node("control_guard")
        try:
            refused = subprocess.run(command, env=sender, timeout=8, capture_output=True, text=True)
            assert refused.returncode != 0 and "actuator or bridge" in refused.stderr
        finally:
            guard.destroy_node()
        with unittest.TestCase().assertRaises(ValueError):
            replay.isolated(orig, orig, orig)
        with unittest.TestCase().assertRaises(ValueError):
            replay.selected(folder, "navigation", ["requested"])
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(8)
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        check(Path(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory() as root:
            exercise(Path(root))
            check(Path(root) / "fixture/test")
