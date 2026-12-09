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
