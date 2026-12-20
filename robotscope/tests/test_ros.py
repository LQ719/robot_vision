import importlib.util
import json
import os
import subprocess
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
    def test_lite_task_refresh_budget(self):
        # 在子进程内生成真实配置，避免测试本身继承 Agent 的 nice 和 IO 优先级。
        root = Path(__file__).parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            def config(*args):
                subprocess.run(
                    [sys.executable, "-B", "-c",
                     "import manage,sys; manage.edge('remote',sys.argv[1:])", *args],
                    cwd=root / "scripts", env=dict(os.environ, RS_RUNTIME=tmp),
                    stdout=subprocess.DEVNULL, check=True,
                )
                return json.loads((Path(tmp) / "remote-config.json").read_text())

            base, ros = config(), config("--ros")
            observer = json.loads((root / "config/ros-lite.json").read_text())
            self.assertLess(1000 + observer["snapshot_ms"] + ros["interval_ms"], 2000)
            for key in ("process_every", "disk_every", "network_every", "thermal_every"):
                self.assertEqual(base[key] * base["interval_ms"], ros[key] * ros["interval_ms"])
            self.assertEqual(config("--ros", "--npu")["hardware_every"], 1)
            custom = config("--ros", "--config", str((root / "config/lite.json").resolve()))
            self.assertEqual(custom["interval_ms"], base["interval_ms"])

    def test_grid_preview_is_bounded_and_preserves_row_order(self):
        import base64
        from array import array
        from adapter import grid_preview

        origin = NS(position=NS(x=-1., y=-2.), orientation=NS(x=0., y=0., z=0., w=1.))
        info = NS(width=3, height=2, origin=origin, resolution=.05)
        msg = NS(header=NS(frame_id="map"), info=info, data=array("b", [-1, 0, 0, 100, 100, 100]))
        preview = grid_preview(msg)
        self.assertEqual(preview["origin"], [-1., -2., 0.])
        self.assertEqual(list(base64.b64decode(preview["rle"])), [0, 65, 130])
        info.width = 4
        with self.assertRaises(ValueError):
            grid_preview(msg)
        info.width = info.height = 128
        msg.data = array("b", [0, 100] * 8192)
        self.assertIsNone(grid_preview(msg))
        info.width, info.height = 513, 1
        msg.data = array("b", [0] * 513)
        self.assertIsNone(grid_preview(msg))

    def test_slam_pose_path_and_timeouts(self):
        from adapter import BUSINESS_TYPES
        from subscriptions import Policy
        lite = Policy(Path(__file__).parents[1] / "config/ros-lite.json", set(TYPES) | set(BUSINESS_TYPES))
        for name in ["/pose", "/exploration/trajectory", "/exploration/global_path", "/exploration/map", "/odom"]:
            self.assertTrue(lite.enabled(name, limited=True))
        self.assertFalse(lite.enabled("/tf", limited=False))
        o = Observer(2)
        o.watched["/pose"] = 0
        h = NS(frame_id="map", stamp=NS(sec=1, nanosec=0))
        p = NS(position=NS(x=-1., y=4., z=0.), orientation=NS(x=0., y=0., z=0., w=1.))
        m = NS(header=h, pose=NS(pose=p, covariance=[0.] * 36))
        o.accept("/pose", m, 1)
        self.assertEqual(o.snapshot(1)["values"]["/pose"], dict(frame="map", x=-1., y=4., yaw=0.))
        self.assertNotIn("/pose", o.snapshot(3.1)["values"])
        for frame, stamp, var in [("odom", 3, 0.), ("map", 0, 0.), ("map", 2, float("nan"))]:
            m.header.frame_id, m.header.stamp.sec, m.pose.covariance[35] = frame, stamp, var
            o.accept("/pose", m, 4)
            self.assertNotIn("/pose", o.values)
        route = NS(header=h, poses=[NS(header=h, pose=p)] * 502)
        o.accept("/exploration/trajectory", route, 5)
        trail = o.values["/exploration/trajectory"]
        self.assertEqual(trail["count"], 502)
        self.assertLessEqual(len(trail["xy"]), 97)
        self.assertEqual(trail["xy"][-1], [-1., 4.])
        route.poses[-1] = NS(header=NS(frame_id="odom"), pose=p)
        o.accept("/exploration/trajectory", route, 6)
        self.assertNotIn("/exploration/trajectory", o.values)

    def test_path_preview_preserves_corners_and_return_on_same_line(self):
        from adapter import path_points
        line = [[i, 0] for i in range(201)]
        vertical = [[200, i] for i in range(1, 120)]
        route = line + vertical
        self.assertEqual(path_points(route), [line[0], line[-1], vertical[-1]])
        self.assertEqual(path_points(route + route[-2::-1]),
                         [line[0], line[-1], vertical[-1], line[-1], line[0]])
        zigzag = [[i, i % 2] for i in range(1000)]
        preview = path_points(zigzag)
        self.assertLessEqual(len(preview), 97)
        self.assertEqual(preview[0], zigzag[0])
        self.assertEqual(preview[-1], zigzag[-1])
        self.assertEqual(preview, sorted(preview))

    def test_trajectory_cdr_preview_and_rejection(self):
        import struct
        from adapter import trajectory_preview

        def cdr(order="<", count=501, frame=b"map", bad=None, nan=None):
            body = bytearray()

            def header(name):
                body.extend(struct.pack(order+"iII", 2, 400, len(name)+1) + name + b"\0")

            header(frame)
            body.extend(bytes(-len(body) % 4))
            body.extend(struct.pack(order+"I", count))
            for i in range(count):
                header(b"odom" if i == bad else frame if i % 2 else b"")
                body.extend(bytes(-len(body) % 8))
                body.extend(struct.pack(order+"7d", i, float("nan") if i == nan else -i,
                                        0., 0., 0., 0., 1.))
            return bytes([0, int(order == "<"), 0, 0]) + body

        topic = "/exploration/trajectory"
        observer = Observer(2)
        for endian in (">", "<"):
            for frame in (b"map", b"floor_01", b"robot/base_link"):
                raw = cdr(endian, frame=frame)
                observer.accept(topic, raw, 1.)
                result = observer.values[topic]
                self.assertEqual(result["frame"], frame.decode())
                self.assertEqual(observer.headers[topic][1][-1], 2_000_000_400)
                self.assertEqual(result["count"], 501)
                self.assertEqual(result["xy"], [[i, -i] for i in range(0, 501, 6)] + [[500, -500]])
        self.assertEqual(trajectory_preview(cdr(count=0))[1]["xy"], [])
        cache = []
        _, first = trajectory_preview(raw, cache)
        _, duplicate = trajectory_preview(raw, cache)
        self.assertIs(first["xy"], duplicate["xy"])
        changed = bytearray(raw)
        struct.pack_into("<d", changed, len(changed)-56, 99.)
        self.assertEqual(trajectory_preview(changed, cache)[1]["xy"][-1], [99., -500.])
        with self.assertRaises(ValueError):
            trajectory_preview(cdr(bad=1), cache)
        for malformed in (raw[:20], raw[:-1], raw+b"!", b"\0\3"+raw[2:], cdr(bad=1),
                          cdr(nan=1), cdr(frame=b""), raw[:12]+b"\xff"*4+raw[16:]):
            observer.accept(topic, malformed, 2.)
            self.assertNotIn(topic, observer.values)
            self.assertIn(topic, observer.decode_errors)

    def test_semantic_fps_preserves_source_and_mission(self):
        t = "/exploration/semantic_detections"
        o = Observer(2)
        for at in (1., 1.5):
            o.accept(t, NS(data='{"mission_id":"m","detections":[],"metrics":{"inference_ms":57.7}}'), at)
        self.assertEqual(o.vision[t]["fps_source"], "observer")
        self.assertEqual(o.vision[t]["detection_fps"], 2.)
        self.assertNotIn("input_fps", o.vision[t])
        o.accept(t, NS(data='{"mission_id":"next","metrics":{}}'), 2.)
        self.assertNotIn("detection_fps", o.vision[t])
        o.accept(t, NS(data='{"mission_id":"next","metrics":{"input_fps":9,"detection_fps":3}}'), 2.1)
        self.assertEqual(o.vision[t]["detection_fps"], 3)
        self.assertNotIn("fps_source", o.vision[t])

    def test_survey_progress_is_replaced_on_final_export(self):
        o = Observer(2)
        topic = "/exploration/status"
        o.accept(topic, NS(data='{"state":"VISUAL_SURVEY","visual_stations_completed":35,'
                                '"visual_stations_queued":0,"visual_stations_skipped":0,'
                                '"visual_turning":true,"visual_turn_percent":72}'), 1.)
        status = o.values[topic]
        self.assertEqual(status["visual_stations_completed"], 35)
        self.assertEqual(status["visual_stations_queued"], 0)
        self.assertEqual(status["visual_turn_percent"], 72)
        self.assertIs(status["visual_turning"], True)
        o.accept(topic, NS(data='{"state":"SAVING","archive_state":"SAVING"}'), 2.)
        self.assertEqual(o.values[topic]["archive_state"], "SAVING")
        self.assertNotIn("visual_turning", o.values[topic])
        self.assertNotIn("visual_turn_percent", o.values[topic])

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
