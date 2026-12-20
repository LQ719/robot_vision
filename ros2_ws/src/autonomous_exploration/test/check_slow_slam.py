"""Isolated integration check for the optional Humble overlay. No motion commands."""
import time
import unittest

import rclpy

from test_ros_slam import Modes, PoseWithCovarianceStamped


class SlowSimulation(Modes):
    def test_backlog_slam(self):
        # Stale scans have valid historical TF. They must not occupy another
        # matching cycle or refresh a pose while the latest scan is waiting.
        matches, delayed = [], set()

        def observe(msg):
            matches.append(rclpy.time.Time.from_msg(msg.header.stamp).nanoseconds)

        self.bridge.create_subscription(PoseWithCovarianceStamped, "/pose", observe, 10)
        self.wait_for(lambda: len(matches) >= 3, timeout=18)
        publish = self.scan_pub

        class Backlog:
            def publish(self, scan):
                stamp = rclpy.time.Time.from_msg(scan.header.stamp).nanoseconds - 800000000
                delayed.add(stamp)
                scan.header.stamp = rclpy.time.Time(nanoseconds=stamp).to_msg()
                publish.publish(scan)

        self.scan_pub = Backlog()
        self.wait_for(lambda: len(delayed) >= 26)
        self.scan_pub = publish
        count = len(matches)
        self.wait_for(lambda: len(matches) >= count + 2)
        self.assertFalse(delayed.intersection(matches))
        self.assertGreater(matches[-1], max(delayed))
        self.assertFalse(any(self.commands))

    def test_heartbeat_slam(self):
        self.sim_rate, self.scan_period = .25, 16  # 10 Hz simulated, 2.5 Hz wall
        matches = []

        def observe(msg):
            stamp = msg.header.stamp
            matches.append((time.monotonic(), stamp.sec * 10**9 + stamp.nanosec))

        self.bridge.create_subscription(PoseWithCovarianceStamped, "/pose", observe, 10)
        # Discard start-up and the Toolbox's first-scan warm-up.
        self.wait_for(lambda: len(matches) >= 2, timeout=18)
        self.wait_for(lambda: len(matches) >= 7, timeout=16)
        gaps = [b[0] - a[0] for a, b in zip(matches[1:], matches[2:])]
        print("Quarter-speed /pose gaps (s)", [round(d, 3) for d in gaps])
        self.assertLess(max(gaps), 1.6)
        self.assertTrue(all(a[1] < b[1] for a, b in zip(matches, matches[1:])))

        # Repeating the same sensor time must not generate a wall-clock heartbeat.
        # The clock publisher may already be a tick ahead by the time the pose
        # callback runs. Replay exactly the accepted stamp without rewinding /clock.
        accepted = matches[-1][1]
        publish = self.scan_pub

        class Repeat:
            def publish(self, scan):
                scan.header.stamp = rclpy.time.Time(nanoseconds=accepted).to_msg()
                publish.publish(scan)

        self.scan_pub = Repeat()
        self.frozen = True
        now = time.monotonic()
        self.wait_for(lambda: time.monotonic() - now > .5)
        count = len(matches)
        self.wait_for(lambda: time.monotonic() - now > 2.)
        self.assertEqual(len(matches), count)
        self.assertFalse(any(self.commands))


if __name__ == "__main__":
    suite = unittest.TestSuite(SlowSimulation(name) for name in ("test_backlog_slam", "test_heartbeat_slam"))
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
