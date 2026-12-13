import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root.parent), str(root / "adapters/ros2")]
from adapter import Observer
from robotscope.clock_quality import Simulation, latency, Quality
from unittest.mock import patch


class Clocks(unittest.TestCase):
    def test_source(self):
        a = dict(boot="a", mono=50, wall=1000000, synced=True, offset_ms=1, error_ms=2)
        b = dict(a, boot="b", mono=10, wall=11000000, offset_ms=2)
        self.assertEqual(latency(a, b)["ms"], 11)
        self.assertEqual(latency(a, b)["error_ms"], 4)
        self.assertIsNone(latency(a, dict(b, synced=False))["ms"])
        self.assertIsNone(latency(a, dict(b, boot="a"))["ms"])
        self.assertEqual(latency(a, dict(b, boot="a", mono=1000050))["ms"], 1)

    def test_jump(self):
        q = Quality()
        q.last = dict(mono=0, wall=0, synced=True)
        with (
            patch("time.monotonic_ns", return_value=1),
            patch("time.time_ns", return_value=5000000),
        ):
            self.assertFalse(q.snapshot()["synced"])
        s = Simulation()
        for ns, t, age in [(1, 1, None), (2000001, 1.001, 2), (2000001, 2, None), (0, 3, None)]:
            s.update(ns, t)
            self.assertEqual(s.age(1, t, 0.5), age)

    def test_messages(self):
        o = Observer(2)
        topic = "/robot_vision/results"
        o.watched[topic] = 0
        for t, n in enumerate([1, 3, 2, 4]):
            o.accept(topic, NS(data='{"sequence":%d,"session":"a"}' % n), t)
            r = o.snapshot(t)["rates"][topic]
            self.assertEqual(r["sequence_gap"], [None, 1, None, 0][t])
            self.assertIsNone(r["callback_wait_ms"])
            self.assertGreater(r["callback_ms"], 0)


if __name__ == "__main__":
    unittest.main()
