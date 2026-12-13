import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from alerts import Detector, TYPES


class Alerts(unittest.TestCase):
    def test_transitions(self):
        rule = "queue_wait_high"
        d = Detector(
            dict(
                rules={
                    rule: dict(
                        threshold=3, consecutive=2, cooldown_ms=10, recovery=2, level="ERROR"
                    )
                }
            )
        )

        def check(v, t, key="x"):
            return d.observe((key,), "vision.queue_wait_ms", v, t)

        self.assertFalse(check(4, 1))
        self.assertFalse(check(4, 2, "other"))
        self.assertEqual(check(5, 2)[0]["level"], "ERROR")
        self.assertFalse(check(0, 0))
        for t in range(3, 6):
            self.assertFalse(check(10, t))
        self.assertFalse(check(1, 6))
        self.assertEqual(check(3, 7)[0]["type"], "latency_recovered")
        self.assertFalse(check(10, 8))
        self.assertFalse(check(10, 9))
        self.assertTrue(check(10, 12))
        for t in range(13, 1000):
            self.assertFalse(check(10, t))

    def test_window(self):
        for cfg, length in [
            (dict(mode="baseline", factor=2, window=10), 10),
            (dict(mode="p99", threshold=2, window=100), 100),
        ]:
            d = Detector(dict(rules=dict(inference_latency_high=cfg)))
            for i in range(length):
                self.assertFalse(d.observe(("k",), "vision.inference_ms", 1, i))
            events = [
                e
                for i in (length, length + 1)
                for e in d.observe(("k",), "vision.inference_ms", 5, i)
            ]
            self.assertEqual(len(events), 1)
        for key, (metric, _) in TYPES.items():
            d = Detector(dict(rules={key: dict(threshold=1)}))
            self.assertTrue(d.observe(("a",), metric, 2, 0))
        with self.assertRaises(ValueError):
            Detector(dict(rules={"vision_latency_spike": dict(mode="baseline")}))

    def test_sequence(self):
        s = dict(
            device_id="d",
            agent_instance="i",
            process_instance_id="p",
            pipeline="control",
            stage="execution",
            trace_id="t",
            span_id="s",
            duration_ns=123,
            end_ns=124,
            attributes={"deadline_miss": 1},
        )
        d = Detector()
        self.assertEqual(len(d.batch([s, s], 1, None)), 1)
        self.assertFalse(d.batch([s], 2, None))
        self.assertEqual(
            len(d.batch([dict(s, span_id="s2", attributes={"deadline_miss": 0})], 3, None)), 1
        )


if __name__ == "__main__":
    unittest.main()
