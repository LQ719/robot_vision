import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters/ros2"))
if importlib.util.find_spec("yaml"):
    from adapter import Observer, TYPES, atomic_snapshot


@unittest.skipUnless(importlib.util.find_spec("yaml"), "optional ROS adapter requires PyYAML")
class AdapterTests(unittest.TestCase):
    def test_intermediate_task_changes_arrive_once(self):
        observer = Observer(2)
        msg = NS(
            data='{"state":"IDLE","transition_epoch":123,"transitions":[[1,5,"IDLE","ERROR"],[2,6,"ERROR","IDLE"]]}'
        )
        observer.accept("/exploration/status", msg, 1)
        observer.accept("/exploration/status", msg, 2)
        self.assertEqual([e["type"] for e in observer.events], ["task_error", "task_transition"])

    def test_timeout_restore_rewind_and_bad_message(self):
        o = Observer(1)
        o.watched["/clock"] = 1
        o.snapshot(4)
        o.snapshot(5)
        o.accept("/clock", NS(clock=NS(sec=10, nanosec=0)), 6)
        o.accept("/clock", NS(clock=NS(sec=3, nanosec=0)), 7)
        o.accept("/exploration/status", NS(data="["), 7)
        self.assertEqual(
            [e["type"] for e in o.events],
            ["sensor_timeout", "sensor_restored", "clock_rewind", "ros_decode_error"],
        )
        self.assertEqual(o.snapshot(7)["rates"]["/clock"]["hz"], 1)
        self.assertTrue(all("Image" not in t for t in TYPES.values()))
        self.assertTrue({"/cmd_vel", "/sim/cmd_vel_safe"}.isdisjoint(TYPES))

    def test_calibrated_business_rules_require_continuity_and_recovery(self):
        from business_rules import BusinessRules

        rules = BusinessRules(
            [
                dict(
                    name="fixture",
                    topic="/test",
                    metric="queue_wait_ms",
                    direction="above",
                    trigger=8,
                    clear=5,
                    hold_s=2,
                    clear_s=2,
                    max_gap_s=1.5,
                )
            ]
        )
        events = []
        for t, v in (
            (1, 9),
            (2, 2),
            (3, 9),
            (7, 9),
            (8, 9),
            (9, 9),
            (10, 8),
            (11, 4),
            (12, 4),
            (13, 4),
        ):
            rules.observe(
                "/test", {"queue_wait_ms": v}, t, "fixture", lambda *e: events.append(e[0])
            )
        self.assertEqual(events, ["business_rule_active", "business_rule_recovered"])

    def test_unreadable_result_does_not_refresh_prior_business_measurement(self):
        o = Observer(2)
        topic = "/robot_vision/results"
        o.watched[topic] = 1
        o.accept(topic, NS(data='{"inference_ms":7}'), 1)
        o.accept(topic, NS(data="{"), 2)
        state = o.snapshot(2)
        self.assertEqual(state["rates"][topic]["received"], 2)
        self.assertTrue(state["rates"][topic]["decode_error"])
        self.assertNotIn(topic, state["vision"])
        o.accept(topic, NS(data='{"inference_ms":9}'), 3)
        self.assertIsNone(o.snapshot(3)["rates"][topic]["decode_error"])
        self.assertEqual(o.vision[topic]["inference_samples"], 1)

    def test_source_change_restarts_source_stamp_and_latency_window(self):
        import json

        o = Observer(2)
        topic = "/robot_vision/results"
        o.watched[topic] = 1
        for t, stamp, session, delay in [
            (1, 100, "old", 100),
            (2, 200, "old", 80),
            (3, 80, "new", 4),
            (7, 1000, "new", 7),
        ]:
            o.accept(
                topic,
                NS(
                    data=json.dumps(
                        dict(session=session, stamp_ns=stamp, metrics=dict(inference_ms=delay))
                    )
                ),
                t,
            )
        snap = o.snapshot(7)
        self.assertEqual(snap["vision"][topic]["inference_p95_ms"], 7)
        self.assertEqual(snap["rates"][topic]["source_stamp_ns"], "1000")
        self.assertIsNone(snap["rates"][topic]["header_hz"])
        self.assertIsNone(snap["rates"][topic]["hz"])
        self.assertIsNone(snap["rates"][topic]["dds_reported_lost"])

    def test_stop_evidence_quantiles_and_snapshot(self):
        o = Observer(2)
        for v in (1, 3, 8):
            o.accept("/vision/performance", NS(data='{"inference_ms":%d}' % v), v)
        self.assertEqual(o.vision["/vision/performance"]["inference_p95_ms"], 8)
        o.accept(
            "/vision/status",
            NS(data='{"state":"stopped","stop_requested":true,"stopped_verified":false}'),
            8,
        )
        self.assertEqual(o.events[-1]["type"], "stop_feedback_missing")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snapshot"
            atomic_snapshot(path, o.snapshot(10))
            saved = path.read_bytes()
            with self.assertRaises(ValueError):
                atomic_snapshot(path, {"bad": float("nan")})
            self.assertEqual(saved, path.read_bytes())


if __name__ == "__main__":
    unittest.main()
