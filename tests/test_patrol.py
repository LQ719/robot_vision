import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from vision.patrol_grid import SurveyGrid
from vision.patrol_log import Landmarks
from vision.patrol_model import ordered_names
from vision.patrol_motion import PatrolMotion
from vision.patrol_sensors import PatrolSensors, laser_support, scan_clearance
from vision.patrol_survey import merge_surfaces
from vision.scene import Scene


# 构造可控的 LaserScan 夹具，针对无效距离、盲区和正前方障碍分别验证。
def scan_fixture(ranges):
    return SimpleNamespace(
        ranges=ranges,
        range_min=0.12,
        range_max=8.0,
        angle_min=-math.pi,
        angle_increment=2 * math.pi / len(ranges),
    )


class PatrolTests(unittest.TestCase):
    # 两个相近物体竞争同一个跨任务表面匹配时，应保留歧义。
    def test_cross_session_landmarks_reject_competing_surface_matches(self):
        def item(label, x):
            return {
                "class": "cardboard_box",
                "xyz_odom": [x, 0.0, 0.23],
                "observations": 4,
                "first_seen_ns": 1,
                "last_seen_ns": 2,
                "confidence_sum": 3.6,
                "confidence_samples": 4,
                "sources": [label],
                "ambiguous": False,
            }

        groups = [item("first", 1.0)]
        merge_surfaces(groups, [item("second", 1.12)])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["observations"], 8)
        self.assertEqual(groups[0]["sources"], ["first", "second"])
        merge_surfaces(groups, [item("a", 1.1), item("b", 1.3)])
        self.assertTrue(all(g["ambiguous"] for g in groups))

    def test_rotating_camera_keeps_small_object_id(self):
        tracker = Scene(
            dict(tracking=True, track_gap_s=1.2, track_iou=0.32, spatial={"association_m": 0.45})
        )
        k = np.array([[520.0, 0, 320], [0, 520.0, 240], [0, 0, 1.0]])

        def camera(angle):
            c, s = math.cos(angle), math.sin(angle)
            r = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
            return k @ r, r.T @ np.linalg.inv(k), np.zeros(3)

        def bottle(x):
            return {
                "class": "bottle",
                "bbox_xyxy": [x, 230, x + 7, 250],
                "confidence": 0.9,
                "map_position": None,
            }

        first, second = bottle(320.0), bottle(351.3)
        tracker.update([first], 1, 0.1, "rgb", camera(0))
        tracker.update([second], 2, 0.2, "rgb", camera(0.06))
        self.assertEqual(first["track_id"], second["track_id"])

    def test_delayed_dynamic_tf_uses_stamped_odometry_without_extrapolation(self):
        from geometry_msgs.msg import TransformStamped
        from rclpy.time import Time
        from tf2_ros import Buffer

        s = PatrolSensors.__new__(PatrolSensors)
        s.buffer, s.odom_buffer = Buffer(), Buffer()

        def transform(parent, child, sec, x):
            t = TransformStamped()
            t.header.frame_id, t.child_frame_id = parent, child
            t.header.stamp = Time(seconds=sec).to_msg()
            t.transform.rotation.w = 1.0
            t.transform.translation.x = x
            return t

        s.buffer.set_transform_static(transform("base_link", "laser", 0, 0.2), "rig")
        for sec in (1, 2):
            s.odom_buffer.set_transform(transform("odom", "base_link", sec, float(sec)), "odom")
        when = Time(seconds=1.5).to_msg()
        self.assertAlmostEqual(s.tf("odom", "laser", when)[1][0], 1.7)
        self.assertAlmostEqual(s.tf("laser", "odom", when)[1][0], -1.7)
        self.assertIsNone(s.tf("odom", "laser", Time(seconds=3).to_msg()))

    # 只有上次停车与当前姿态、时间连续时，历史覆盖图才能接着用。
    def test_continue_coverage_requires_same_stopped_pose(self):
        old = SurveyGrid(0.15, 81)
        old.scan(np.array([0.0, 0.0, 0.2]), np.eye(3), scan_fixture(np.full(360, 3.0)), 1000)
        old.mark_position((0, 0))
        pose = {"frame": "odom", "stamp_ns": 1000, "xy": [0.0, 0.0], "yaw": 0.0}
        mission = {
            "gazebo_verified": True,
            "stopped_verified": True,
            "coverage": old.summary(),
            "final_pose": pose,
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "plots").mkdir()
            old.save(path)
            grid = SurveyGrid(0.15, 81)
            with self.assertRaises(ValueError):
                grid.restore(path, mission, {**pose, "xy": [1.0, 0.0]})
            grid.restore(path, mission, {**pose, "stamp_ns": 2000})
            np.testing.assert_array_equal(old.odds, grid.odds)
            np.testing.assert_array_equal(old.visited, grid.visited)

    def test_label_indices_not_alphabetical(self):
        names = ["bottle", "chair", "table", "cabinet", "cardboard_box"]
        self.assertEqual(
            ordered_names({str(i): s for i, s in reversed(list(enumerate(names)))}), names
        )
        with self.assertRaises(ValueError):
            ordered_names({**dict(enumerate(names)), 7: "extra"})

    def test_sensor_clearance_invalid_blind_arc_and_obstacle(self):
        ranges = np.full(360, 5.0)
        ranges[181] = 0.35
        self.assertAlmostEqual(scan_clearance(scan_fixture(ranges))["front"], 0.35)
        ranges[179] = np.nan
        self.assertEqual(scan_clearance(scan_fixture(ranges))["front"], 0)
        partial = scan_fixture(np.full(360, np.inf))
        partial.angle_increment /= 2
        self.assertEqual(scan_clearance(partial)["all"], 0)

    # 把未知区和墙放在目标附近，核对规划路线的每一步仍有足够净空。
    def test_inflated_route_never_crosses_unknown_or_wall(self):
        grid = SurveyGrid(0.1, 81)
        grid.origin = np.array([-4.0, -4.0])
        grid.odds[30:52, 15:67] = -5
        grid.odds[30:46, 42] = 8
        start = grid.world((30, 40))
        grid.mark_position(start)
        path, _ = grid.plan(start, 0.32)
        self.assertTrue(path)
        walkable = grid.walkable(0.32)
        pixels = [grid.cell(p) for p in path]
        self.assertTrue(all(walkable[y, x] for x, y in pixels))
        self.assertTrue(
            all(abs(x - u) + abs(y - v) == 1 for (x, y), (u, v) in zip(pixels, pixels[1:]))
        )
        self.assertIsNone(grid.summary()["whole_room_coverage_fraction"])

    def test_scan_coverage_requires_actual_camera_observation(self):
        grid = SurveyGrid(0.15, 101)
        scan = scan_fixture(np.full(360, 3.0))
        grid.scan(np.array([0.0, 0.0, 0.2]), np.eye(3), scan, 1000)
        grid.mark_position((0, 0))
        self.assertGreater(grid.summary()["laser_known_free_m2"], 1)
        self.assertIsNone(grid.summary()["camera_seen_free_m2"])
        optical = np.array([[0, -1, 0], [0, 0, -1], [1, 0, 0]])
        info = SimpleNamespace(k=[554.0, 0, 320, 0, 554.0, 240, 0, 0, 1], width=640, height=480)
        grid.observe(100_000_002_000, (optical, np.array([0.0, 0.2, 0.0])), info)
        self.assertIsNone(grid.summary()["camera_seen_free_m2"])
        grid.observe(1000, (optical, np.array([0.0, 0.2, 0.0])), info)
        self.assertGreater(grid.summary()["camera_seen_free_m2"], 0)
        self.assertGreater(grid.summary()["known_free_not_seen_m2"], 0)

    def test_laser_does_not_attribute_wall_or_overlapping_boxes(self):
        info = SimpleNamespace(p=[554, 0, 320, 0, 0, 554, 240, 0, 0, 0, 1, 0])
        optical = (np.array([[0, -1, 0], [0, 0, -1], [1, 0, 0]]), np.zeros(3))
        odom = (np.eye(3), np.zeros(3))
        box = [260, 200, 380, 280]
        self.assertEqual(
            laser_support(scan_fixture(np.full(360, 4.0)), optical, odom, info, [box]), [None]
        )
        r = np.full(360, 4.0)
        r[175:186] = 2.0
        self.assertIsNotNone(laser_support(scan_fixture(r), optical, odom, info, [box])[0])
        self.assertEqual(
            laser_support(scan_fixture(r), optical, odom, info, [box, box]), [None, None]
        )

    # 改变相机基线与激光归属，区分可定位实例和只有检测框的候选。
    def test_multiview_estimates_need_baseline_and_unique_support(self):
        landmarks = Landmarks()

        def add(track, x, yaw=0.0):
            d = {
                "class": "chair",
                "track_id": track,
                "laser_support": {"xyz_odom": [2.0, 1.0, 0.23]},
            }
            landmarks.update(
                {
                    "robot_pose": {"xy": [x, 0.0], "yaw": yaw},
                    "epoch": 1,
                    "stamp_ns": track,
                    "detections": [d],
                }
            )
            return d["landmark_candidate_id"]

        first = add(1, 0.0)
        self.assertEqual(add(1, 0.0, 0.8), first)
        self.assertEqual(add(1, 0.0, 1.0), first)
        self.assertFalse(landmarks.confirmed())
        self.assertEqual(add(2, 0.35), first)
        self.assertEqual(len(landmarks.confirmed()), 1)

    # 伪造额外速度发布者或错误桥接端点，检验独立巡检的控制权判定。
    def test_velocity_requires_exclusive_simulator_chain(self):
        p = PatrolMotion.__new__(PatrolMotion)
        p.node = Mock()
        p.node.get_name.return_value = "indoor_patrol"
        p.nav = None
        p.cfg = {
            "bridge": "sim_bridge",
            "guard": "control_guard",
            "command": "/cmd_vel",
            "guarded": "/sim/cmd_vel_safe",
        }
        graph = {
            (t, "pub"): {"sim_bridge"} for t in ("/clock", "/scan", "/odom", "/camera/image_raw")
        }
        graph.update(
            {
                ("/cmd_vel", "pub"): set(),
                ("/cmd_vel", "sub"): {"control_guard"},
                ("/sim/cmd_vel_safe", "pub"): {"control_guard"},
                ("/sim/cmd_vel_safe", "sub"): {"sim_bridge", "indoor_patrol"},
            }
        )
        p.endpoints = lambda t, k: graph[t, k]
        self.assertTrue(p.graph_ok())
        graph["/cmd_vel", "pub"] = {"teleop"}
        self.assertFalse(p.graph_ok())
        graph["/cmd_vel", "pub"] = set()
        graph["/sim/cmd_vel_safe", "sub"].add("physical_driver")
        self.assertFalse(p.graph_ok())
