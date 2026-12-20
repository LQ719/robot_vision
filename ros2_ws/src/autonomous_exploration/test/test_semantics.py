#!/usr/bin/env python3
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import yaml
from PIL import Image

pkg = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(pkg / "scripts"), str(pkg.parents[2])]
from render_trajectory import completion_label, publish_latest, room_layer  # noqa: E402
from vision.semantic_footprints import measured_shapes  # noqa: E402
from vision.semantic_fusion import fuse, stable_ids  # noqa: E402
from vision.semantic_grid import OccupancySupport  # noqa: E402
from vision.semantic_report import export_report, load_frames  # noqa: E402


# 合成带标定的多视角曝光，独立控制物体位置、相机位姿和轮廓遮挡。
def exposures(objects, positions, start=1, ids=None, score=0.91):
    frames = []
    for i, y in enumerate(positions):
        camera = np.array([0.0, y, 0.2])
        boxes = []
        for j, target in enumerate(objects):
            delta = np.asarray(target) - camera
            r = np.linalg.norm(delta)
            pixel = 500 * 0.45 / r
            boxes.append(
                {
                    "track_id": (ids or list(range(1, len(objects) + 1)))[j],
                    "class": "chair",
                    "confidence": score,
                    "bbox_xyxy": [140.0, 140.0, 140.0 + pixel, 140.0 + pixel * 1.6],
                    "angular_width": 0.45 / r,
                    "ray": (delta / r).tolist(),
                    "clipped": False,
                }
            )
        frames.append(
            dict(
                stamp_ns=start + i,
                segment="abc",
                detections=boxes,
                origin=camera.tolist(),
                geometry="ok",
                metrics={"wall_s": i * 0.2},
            )
        )
    return frames


class MeasuredFurniture(unittest.TestCase):
    # 只有几何一致的腿部回波才支持椅子，借此区分杂散激光点。
    def test_chair_requires_four_consistent_short_legs(self):
        parts = [np.array([[x, y]]) for x in (0.3, 0.66) for y in (1.0, 1.34)]
        shapes = list(measured_shapes(parts, "chair", 0.05))
        self.assertEqual(len(shapes), 1)
        np.testing.assert_allclose(shapes[0][0], [0.48, 1.17])
        self.assertFalse(list(measured_shapes(parts[:3], "chair", 0.05)))
        too_long = [np.array([[x, y]]) for x in (0.3, 1.45) for y in (1.0, 1.34)]
        self.assertFalse(list(measured_shapes(too_long, "chair", 0.05)))

    def test_fragmented_cabinet_needs_both_ends_even_when_rotated(self):
        a = 0.62
        rotation = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
        centre = np.array([-1.3, 2.2])
        face = np.column_stack([np.linspace(-0.55, 0.55, 23), np.zeros(23)])
        parts = [face, np.array([[-0.55, 0.30], [-0.55, 0.48]]), np.array([[0.55, 0.28], [0.55, 0.52]])]
        parts = [p @ rotation.T + centre for p in parts]
        shapes = list(measured_shapes(parts, "cabinet", 0.05))
        self.assertEqual(len(shapes), 1)
        np.testing.assert_allclose(shapes[0][0], rotation @ [0, 0.25] + centre)
        self.assertFalse(list(measured_shapes(parts[:2], "cabinet", 0.05)))


class SlamSemantics(unittest.TestCase):
    def test_reexport_does_not_reject_a_corrected_short_baseline(self):
        from vision.slam_anchors import reproject
        frame = exposures([[2., .1, .2]], [.1])[0]
        frame["slam_anchors"] = [[1, 0., 0.], [2, .21, 0.]]
        graph = {1: (.1, .2), 2: (.1, .399)}
        reproject([frame], graph)
        self.assertEqual(frame["geometry"], "ok")
        stored = json.dumps(frame)
        reproject([frame], graph)
        self.assertEqual(json.dumps(frame), stored)
        reproject([frame], {1: (.1, .2), 2: (.1, .31)})
        self.assertIsNone(frame["origin"])

    def test_compact_vertices_validate_before_reprojection(self):
        from vision.slam_anchors import decode_anchors
        valid = dict(stamp_ns=12654321000, frame="map", vertices=[[0, -.5, 3.25], [7, 1, 2]])
        self.assertEqual(decode_anchors(json.dumps(valid)), (12654321000, {0: (-.5, 3.25), 7: (1, 2)}))
        for bad in [dict(frame="odom"), dict(stamp_ns=0), dict(vertices=[[1, 0, 1], [1, 2, 3]]),
                    dict(vertices=[[0, 0, float("nan")]]), dict(vertices=[])]:
            self.assertIsNone(decode_anchors(json.dumps(dict(valid, **bad))))

    def test_per_exposure_anchors_and_fused_yolo_positions(self):
        from vision.slam_anchors import anchor_for, reproject
        frames = exposures([[2., .1, .2]], [-.4, -.2, 0., .2, .4])
        before = {0: (0., -.4), 1: (0., 0.), 2: (0., .4)}
        for frame in frames:
            frame["slam_anchors"] = anchor_for(frame["origin"], before)
            frame["detections"][0]["laser_xyz_m"] = [2., .1, .2]
            frame["calibration"] = {"rotation_map_from_optical": np.eye(3).ravel().tolist()}
        rotated = {k: (1.-p[1], -1.) for k,p in before.items()}
        reproject(frames, rotated)
        objects, _, _ = fuse(frames)
        self.assertEqual(len(objects), 1)
        np.testing.assert_allclose(objects[0]["map_xy_m"], [.9, 1.], atol=.05)
        reproject(frames, rotated)
        np.testing.assert_allclose(frames[0]["detections"][0]["laser_xyz_m"], [.9, 1., .2])
        reproject(frames, {})
        self.assertTrue(all(f["origin"] is None for f in frames))


class Association(unittest.TestCase):
    # 把瓶子裁到画面上沿，检查算法仅使用仍完整的水平观测约束。
    def test_top_cropped_bottle_uses_only_intact_horizontal_bearing(self):
        target = np.array([2.4, 0.5, 0.90])
        optical = np.array([[0, -1, 0], [0, 0, -1], [1, 0, 0]])

        def capture(position, track, start):
            origin = np.array(position)
            frames = []
            for i, cx in enumerate((250, 280, 310, 340, 370)):
                k = np.array([[500, 0, cx], [0, 500, 240], [0, 0, 1]])
                ray = target - origin
                p = k @ optical @ ray
                u, v = p[:2] / p[2]
                w, h = 500 * 0.09 / p[2], 500 * 0.18 / p[2]
                bounds = [max(0, u - w / 2), max(0, v - h / 2), min(640, u + w / 2), min(480, v + h / 2)]
                det = dict(track_id=track, **{"class": "bottle"}, confidence=0.92, bbox_xyxy=bounds,
                           clipped=bounds[1] == 0, ray=(ray / np.linalg.norm(ray)).tolist(), angular_width=w / 500)
                frames.append(dict(segment="test", stamp_ns=start+i, width=640, height=480,
                                   origin=origin.tolist(), detections=[det], calibration={
                                       "K": k.ravel().tolist(),
                                       "rotation_map_from_optical": optical.T.ravel().tolist()}))
            return frames

        full = capture([0, 0, 0.2], 1, 1)
        partial = capture([1, 1, 0.2], 2, 20)
        self.assertFalse(fuse(full)[0])
        self.assertFalse(fuse(partial)[0])
        objects = fuse(full + partial)[0]
        self.assertEqual(len(objects), 1)
        self.assertEqual(objects[0]["method"], "multiview_image_columns")
        np.testing.assert_allclose(objects[0]["map_xy_m"], target[:2], atol=0.02)
        for f in partial:
            f["detections"][0]["bbox_xyxy"][0] = 0
        self.assertFalse(fuse(full + partial)[0])

    # 窄轮廓与宽轮廓只能在共享实测箱体截面时合并，保护靠近的不同实例。
    def test_partial_carton_only_merges_with_one_shared_measured_outline(self):
        centre = np.array([2.6, 0.0, 0.24])
        edge = centre + [0, 0.22, 0]
        positions = np.linspace(-1, 1, 15)
        whole = exposures([centre], positions)
        partial = exposures([edge], positions[::-1], 70, [2])
        for frames, target, width in ((whole, centre, 0.50), (partial, edge, 0.16)):
            for f in frames:
                det = f["detections"][0]
                det["class"] = "cardboard_box"
                det["angular_width"] = width / np.linalg.norm(target - f["origin"])
        cells = np.zeros((80, 100), dtype=np.int8)
        cells[36:45, 48] = cells[36:45, 56] = 100
        cells[36, 48:57] = cells[44, 48:57] = 100
        grid = OccupancySupport(cells, [-0.025, -2.025, 0.0], 0.05, 0.24)
        self.assertEqual(len(fuse(whole + partial)[0]), 2)
        items = fuse(whole + partial, grid)[0]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["observations"], 30)
        # 同一曝光中分别可见的两个箱子即使投到同一片激光轮廓，
        # 仍应保留两个实例。
        for a, b in zip(whole, reversed(partial)):
            a["detections"].extend(b["detections"])
        self.assertEqual(len(fuse(whole, grid)[0]), 2)

    def test_final_triangulated_point_must_agree_with_measured_laser_slice(self):
        target = np.array([2.90, 0.0, 0.24])
        frames = exposures([target], np.linspace(-0.7, 0.7, 12))
        for f in frames:
            d = f["detections"][0]
            d["class"] = "cardboard_box"
            d["angular_width"] = 0.08 / np.linalg.norm(target - f["origin"])
        cells = np.zeros((80, 100), dtype=np.int8)
        cells[40, 52] = 100
        grid = OccupancySupport(cells, [0.0, -2.025, 0.0], 0.05, 0.24)
        seed = np.array([2.75, 0.0, 0.24])
        self.assertGreater(grid.footprint(seed, 0.08, 0.13), 0)
        self.assertEqual(grid.footprint(target, 0.08, 0.13), 0)
        with patch("vision.semantic_fusion.ray_seeds", return_value=[seed]):
            self.assertEqual(len(fuse(frames)[0]), 1)
            found, pending, _ = fuse(frames, grid)
            self.assertFalse(found)
            self.assertIsNone(pending[0]["map_xy_m"])

    def test_revisits_and_identical_neighbors(self):
        obj = [(2.7, 0.0, 0.45), (2.7, 0.31, 0.45)]
        a = exposures(obj, np.linspace(-1, 1, 14))
        b = exposures(obj, np.linspace(1.1, -0.9, 14), 55, [45, 46])
        found, unknown, raw = fuse(a + b)
        self.assertEqual(raw, {"chair": 56})
        self.assertEqual(len(found), 2)
        self.assertFalse(unknown)
        self.assertEqual(sorted(o["observations"] for o in found), [28, 28])
        self.assertEqual(len({o["id"] for o in found}), 2)
        self.assertTrue(all(min(math.dist(o["map_xy_m"], p[:2]) for p in obj) < 0.035 for o in found))
        with tempfile.TemporaryDirectory() as root:
            earlier = fuse(a)[0]
            stable_ids(earlier, Path(root), 14)
            stable_ids(found, Path(root), 68)
            self.assertEqual([o["id"] for o in earlier], [o["id"] for o in found])

    # 只提供单帧或无平移基线的观测，核对无法定位时的输出。
    def test_unobservable_and_single_frame(self):
        still = exposures([(3.0, 1.0, 0.5)], [0.0] * 12)
        self.assertFalse(fuse(still)[0])
        self.assertIsNone(fuse(still)[1][0]["map_xy_m"])
        rays = exposures([(3.0, 1.0, 0.5)], np.linspace(-1.0, 1.0, 10))
        for frame in rays:
            frame["origin"] = None
        self.assertFalse(fuse(rays)[0])
        self.assertFalse(fuse(exposures([(3.0, 0, 0.45)], [0.0]))[0])
        self.assertFalse(fuse(exposures([(3.0, 0, 0.45)], [-1, -0.5, 0, 0.5, 1], score=0.38))[0])

    def test_separately_observed_same_class(self):
        a = exposures([(2.4, 0.0, 0.45)], np.linspace(-0.8, 0.9, 12))
        b = exposures([(2.4, 0.34, 0.45)], np.linspace(-0.9, 1.0, 12), 55, [6])
        objects, _, _ = fuse(a + b)
        self.assertEqual(len(objects), 2)
        self.assertTrue(all(o["observations"] == 12 for o in objects))

    def test_lidar_surface(self):
        frames = exposures([(2.0, 0, 0.3)], np.linspace(-0.3, 0.3, 9))
        for frame in frames:
            d = frame["detections"][0]
            d["clipped"], d["laser_xyz_m"] = True, [1.88, 0, 0.24]
        objects, _, _ = fuse(frames)
        self.assertEqual(len(objects), 1)
        self.assertEqual(objects[0]["method"], "laser_surface")
        self.assertEqual(objects[0]["map_xy_m"], [1.88, 0])

    def test_timestamp_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "f.jsonl"
            frames = exposures([(2.0, 0, 0.3)], [0, 0.3, 0.5])
            path.write_text("".join(json.dumps(f) + "\n" for f in frames) + '{"stamp')
            valid, errors = load_frames([path, path], 2, 3)
            self.assertEqual([f["stamp_ns"] for f in valid], [2, 3])
            self.assertEqual(errors["incomplete_json_line"], 2)


class Consistency(unittest.TestCase):
    def test_wall_tip_is_not_a_measured_carton(self):
        from vision.semantic_fusion import Track, _verify_groups
        cells = np.zeros((80, 100), dtype=np.int8)
        cells[38:41, 15:46] = 100
        origin = [-2.2, -1.9, .63]
        grid = OccupancySupport(cells, origin, .05, .24)
        centre = grid.origin + grid.rotation @ np.array([46, 41]) * grid.resolution
        point = np.r_[centre, .21]
        self.assertTrue(grid.wall_tip_only(point, .08, .25))
        self.assertFalse(grid.wall_tip_only(np.r_[centre, .78], .08, .25))
        self.assertFalse(grid.wall_tip_only(point, .38, .25))
        ts = [Track(("seg", k), "cardboard_box") for k in range(2)]
        estimate = dict(method="multiview_bearings", views=5, parallax=1., width=.08, height=.25, point=point)
        groups = [dict(tracks=ts, estimate=estimate)]
        self.assertEqual(_verify_groups(groups, [], [], grid), ([], set(ts)))
        ts[0].hits.append((0, point))
        self.assertEqual(_verify_groups(groups, [], [], grid), (groups, set()))
        cells[43:46, 46:48] = 100
        self.assertFalse(OccupancySupport(cells, origin, .05, .24).wall_tip_only(point, .08, .25))
        cells[:, :46] = 0
        self.assertFalse(OccupancySupport(cells, origin, .05, .24).wall_tip_only(point, .08, .25))

    def test_carton_requires_one_enclosing_contour(self):
        from vision.semantic_footprints import carton_contour, measured_components
        cells = np.zeros((80, 100), dtype=np.int8)
        cells[36:45, 48] = cells[36:45, 56] = 100
        cells[36, 48:57] = cells[44, 48:57] = 100
        grid = OccupancySupport(cells, [-.025, -2.025, 0.], .05, .24)
        parts = measured_components(grid)
        est = dict(point=np.array([2.50, .02, .22]), width=.5, height=.44)
        np.testing.assert_allclose(carton_contour(est, parts, grid)[0], [2.6, 0.], atol=.001)
        self.assertIsNone(carton_contour(est, parts * 2, grid))
        self.assertIsNone(carton_contour(est, [parts[0][parts[0][:, 0] < 2.55]], grid))
        est["point"][2] = .95
        self.assertIsNone(carton_contour(est, parts, grid))

    def test_carton_centre_requires_closed_contour_and_independent_agreement(self):
        from vision.semantic_fusion import Track, _verify_groups
        grid = OccupancySupport(np.zeros((80, 100)), [-.025, -2.025, 0.], .05, .24)
        edge = np.linspace(-.2, .2, 9)
        side = np.ones_like(edge) * .2
        loop = np.vstack([np.c_[edge, side], np.c_[edge, -side], np.c_[side, edge],
                          np.c_[-side, edge]]) + [2., 0.]
        tr = Track(("abc", 1), "cardboard_box")
        for f in exposures([[2., .0, .22]], np.linspace(-1., 1., 13)):
            tr.add(f, f["detections"][0])
        est = dict(point=np.array([2.07, 0., .22]), width=.45, height=.44, views=12,
                   parallax=.9, uncertainty=.07, method="multiview_bearings")
        group = dict(tracks=[tr], estimate=est)
        tr.hits = [(np.array([0., y, .2]), [1.1, 0., .24]) for y in edge]
        _verify_groups([group], [], [loop], grid)
        self.assertEqual(est["method"], "multiview_bearings")
        tr.hits = [(np.array([0., 5*y, .2]), [1.8, y, .24]) for y in edge]
        with patch("vision.semantic_fusion._supported_bottles", return_value=set()) as support:
            _verify_groups([group], [], [loop[loop[:, 1] > -.2]], grid)
            self.assertEqual(support.call_args.args[2], [group])
            self.assertEqual(est["point"][0], 2.07)
        tr.hits.clear()
        _verify_groups([group], [], [loop], grid)
        self.assertEqual(est["method"], "multiview_lidar_contour")
        np.testing.assert_allclose(est["point"][:2], [2., 0.])

    def test_shared_support_preserves_simultaneous_bottles(self):
        from vision.semantic_fusion import Track, _supported_bottles, _relative_position
        grid = OccupancySupport(np.zeros((50, 50)), [-1., -1., 0.], .05, .25)
        def group(label, number, views, x, height):
            tr = Track(("a", number), label)
            tr.seen = set(range(views))
            return dict(tracks=[tr], estimate=dict(point=np.array([x, .0, height]), views=views,
                        height=.48 if number == 1 else .24, width=.5 if number == 1 else .09,
                        uncertainty=.09, method="multiview_bearings"))
        box = group("cardboard_box", 1, 20, 0., .24)
        top = group("bottle", 2, 15, .02, .60)
        weak = group("bottle", 3, 2, .14, .60)
        frames = []
        for i, angle in enumerate(np.linspace(-1., 1., 15)):
            o = np.array([2 * math.cos(angle), 2 * math.sin(angle), .18])
            ds = []
            for tid, x in [(1, 0.), (2, -.04), (3, .14)]:
                if tid == 3 and i > 1:
                    continue
                ds.append(dict(track_id=tid, confidence=.9, ray=([x, 0., .5] - o).tolist()))
            frames.append(dict(segment="a", stamp_ns=i, origin=o.tolist(), detections=ds))
        self.assertFalse(_supported_bottles([top, weak], frames, [box], grid))
        self.assertAlmostEqual(top["estimate"]["point"][0], -.04, places=3)
        # 固定在一个视点重复观测时不得计算平面偏移。
        self.assertIsNone(_relative_position([(np.zeros(3), [1, 0], [1, .1])] * 15, np.ones(2), .5))

    def test_room_map_projects_route_and_inventory_together(self):
        from render_trajectory import PHASE_COLORS
        from vision.semantic_report import render_summary
        from PIL import ImageColor
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            (path / "map.yaml").write_text(yaml.safe_dump(dict(
                image="map.pgm", origin=[-1., -1., .0], resolution=.05)))
            (path / "summary.yaml").write_text("state: COMPLETED\n")
            Image.new("L", (80, 65), 254).save(path / "map.pgm")
            (path / "trajectory_modes.csv").write_text("x_m,y_m,phase\n0,0,DFS\n1,0,VISUAL\n")
            route, project, *_ = room_layer(path)
            clean, project2, *_ = room_layer(path, show_route=False)
            self.assertEqual(project(.5, .0), project2(.5, .0))
            self.assertEqual(len(clean.getcolors()), 1)
            self.assertGreater(len(route.getcolors()), 1)
            data = dict(objects=[], per_class={}, frames=0, map_frame="map",
                        vision_status="no_frames", confirmed_classes=0)
            report = render_summary(path, data)
            layer, project, *_ = room_layer(path, 12., 960)
            x, y = project(.5, .0)
            self.assertEqual(report.getpixel((78 + (1010-layer.width)//2 + int(x),
                                               127 + (960-layer.height)//2 + int(y))),
                             ImageColor.getrgb(PHASE_COLORS["VISUAL"]))


class Report(unittest.TestCase):
    def test_verified_recovery_is_portable_and_rejects_different_histories(self):
        import slam_snapshot
        from vision.semantic_history import prior_table_views, verified_capture
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / "manual-1797226327325544288-7"
            new = root / "completed-1797226347325544288-8"
            for step, snapshot in enumerate((old, new)):
                snapshot.mkdir()
                for name in slam_snapshot.FILES:
                    (snapshot / name).write_text("test\n")
                start = 1 + step * 20
                sid, segment = f"100-{step}", f"seg{step}"
                meta = dict(state="COMPLETED" if step else "PAUSED", snapshot_version=2,
                            semantic_session_id=sid, semantic_start_ns=start, semantic_cutoff_ns=start + 8,
                            semantic_recovered_segment=bool(step), fixed_frame="map", base_frame="base_link",
                            odom_frame="odom", map_revision=1, correction_pending=False,
                            map_source="slam_toolbox", robot_pose=dict(x=0., y=0., yaw=0.))
                if step:
                    meta["semantic_parent_snapshot"] = old.name
                (snapshot / "summary.yaml").write_text(yaml.safe_dump(meta))
                (snapshot / "map.yaml").write_text(yaml.safe_dump(dict(
                    image="map.pgm", origin=[-1., -2., 0.], resolution=.05)))
                Image.new("L", (100, 80), 254).save(snapshot / "map.pgm")
                (snapshot / "anchors.csv").write_text("id,x_m,y_m\n1,0,0\n2,1,0\n")
                (snapshot / "trajectory_modes.csv").write_text("x_m,y_m,phase\n0,0,DFS\n1,0,HOME\n")
                for key in ("trajectory_time.csv", "anchor_epochs.csv"):
                    (snapshot / key).write_text("id,t\n0,1\n" + ("1,21\n" if step else ""))
                (snapshot / "slam_manifest.json").write_text(json.dumps(slam_snapshot.manifest(snapshot)))
                session = root / ".semantic-sessions" / sid
                session.mkdir(parents=True)
                (session / "segment-abc.json").write_text(json.dumps(dict(
                    id=sid, frame="map", segment=segment, model={"classes": ["table"]})))
                (session / "closed-abc.json").write_text("{}")
                frames = exposures([(2., 0., .5)], np.linspace(-1, 1, 10), start=start)
                for f in frames:
                    f.update(segment=segment, slam_anchors=[[1, 0., 0.], [2, 1., 0.]])
                    f["detections"][0]["class"] = "table"
                (session / "frames-abc.jsonl").write_text("".join(json.dumps(f) + "\n" for f in frames))
                export_report(snapshot)
            data = json.loads((new / "objects.json").read_text())
            self.assertEqual((data["frames"], data["confirmed_total"], data["scope"]),
                             (18, 1, "current_exploration"))
            event = dict(frame="map", id="100-1", start_ns=21, parent_snapshot=old.name)
            self.assertEqual(len(prior_table_views(root, event)), 9)
            with self.assertRaises(ValueError):
                prior_table_views(root, dict(event, start_ns=9))
            with self.assertRaises(ValueError):
                verified_capture(root, "../" + old.name)
            (new / "anchor_epochs.csv").write_text("id,t\n0,91\n")
            with self.assertRaisesRegex(ValueError, "前缀"):
                verified_capture(root, old.name, child=new)
            (new / "anchor_epochs.csv").write_text("id,t\n0,1\n1,21\n")
            (root / ".semantic-sessions").rename(root / "unavailable")
            old.rename(root / "unavailable-parent")
            export_report(new)
            self.assertEqual(json.loads((new / "objects.json").read_text()), data)

    def test_slam_review_publishes_a_verified_copy_only(self):
        import render_semantic
        import slam_snapshot
        with tempfile.TemporaryDirectory() as root:
            src = Path(root) / "completed-1797226327325544288-126038"
            src.mkdir()
            for name in (*slam_snapshot.FILES, "trajectory-map.png", "room-summary.png",
                         "semantic-capture.json", "detections.jsonl"):
                (src / name).write_bytes(b"original")
            (src / "summary.yaml").write_text(yaml.safe_dump(dict(
                state="COMPLETED", snapshot_version=2, map_source="slam_toolbox", fixed_frame="map",
                base_frame="base_link", odom_frame="odom", map_revision=2, correction_pending=False,
                robot_pose=dict(x=.1, y=.2, yaw=.3))))
            (src / "slam_manifest.json").write_text(json.dumps(slam_snapshot.manifest(src)))
            def render(stage):
                self.assertEqual(json.loads((stage / "review.json").read_text())["review_of"], src.name)
                (stage / "room-summary.png").write_bytes(b"reviewed")
            with patch.object(render_semantic, "export_report", render):
                result = render_semantic.review_slam(src, latest=True)
            self.assertEqual((src / "room-summary.png").read_bytes(), b"original")
            self.assertFalse((src / "review.json").exists())
            self.assertEqual(result.read_bytes(), b"reviewed")
            self.assertEqual((Path(root) / "latest-trajectory.png").resolve(), result.parent / "trajectory-map.png")
            (src / "slam.data").write_bytes(b"damaged")
            with self.assertRaises(ValueError):
                render_semantic.review_slam(src, latest=True)
            self.assertEqual((Path(root) / "latest-room-summary.png").resolve(), result)
            self.assertEqual(len(list(Path(root).glob("completed-*"))), 2)

    def test_completion_label_uses_final_snapshot_clock(self):
        snapshot = Path("completed-1797226327325544288-126038")
        self.assertEqual(
            completion_label(snapshot, "COMPLETED", True),
            "完成时间  2026-12-14 13:32:07（北京时间）",
        )
        # 整数纳秒截到秒，避免浮点舍入把跨日之前的时刻算入次日。
        self.assertEqual(
            completion_label(Path("completed-1797263999999999999-1"), "COMPLETED", False),
            "Completed  2026-12-14 23:59:59 (UTC+8)",
        )
        for state in ("INCOMPLETE", "ERROR", "BACKTRACKING"):
            self.assertIsNone(completion_label(snapshot, state, True))
        for name in ("failure-1797226327325544288-1", "manual-1797226327325544288-1",
                     "completed-105-7", "renamed", snapshot.name + ".partial"):
            self.assertIsNone(completion_label(Path(name), "COMPLETED", True))

    def test_two_camera_confirmed_lidar_footprints(self):
        centre_y = [-0.85, 0.85]
        grid_origin = np.array([-0.5, -3.0])
        cells = np.zeros((130, 130), dtype=np.int8)
        intrinsics = np.array([[330.0, 0.0, 320.0], [0.0, 330.0, 240.0], [0.0, 0.0, 1.0]])
        rotation = np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]])
        matrix = intrinsics @ rotation.T
        footprints = []
        for y in centre_y:
            xy = np.array([[2.5 + x, y + dy] for x in (-0.48, 0.48) for dy in (-0.32, 0.32)])
            footprints.append(xy)
            for x_cell, y_cell in np.floor((xy - grid_origin) / 0.05).astype(int):
                cells[y_cell, x_cell] = 100
        grid = OccupancySupport(cells, [*grid_origin, 0.0], 0.05, 0.24)
        frames = exposures([(2.5, y, 0.41) for y in centre_y], np.linspace(-0.65, 0.65, 15))
        for f in frames:
            origin = np.array(f["origin"])
            f.update(
                width=640,
                height=480,
                calibration={
                    "K": intrinsics.ravel().tolist(),
                    "rotation_map_from_optical": rotation.ravel().tolist(),
                },
            )
            for det, xy in zip(f["detections"], footprints):
                box3d = np.array([[x, y, z] for x, y in xy for z in (0.0, 0.82)])
                uvz = (box3d - origin) @ matrix.T
                uv = uvz[:, :2] / uvz[:, 2, None]
                det["class"] = "table"
                det["bbox_xyxy"] = np.r_[uv.min(axis=0), uv.max(axis=0)].tolist()
                det["angular_width"] = np.ptp(uv[:, 0]) / 330.0
        objects, _, _ = fuse(frames, grid)
        self.assertEqual(len(objects), 2)
        for obj in objects:
            self.assertEqual(obj["method"], "multiview_lidar_footprint")
            self.assertTrue(any(math.dist(obj["map_xy_m"], [2.5, y]) < 0.06 for y in centre_y))
        self.assertEqual(fuse([], grid)[0], [])

        # 将第一张桌子在每次已标定曝光里的左侧都裁掉。
        # 剩余桌腿依然落在框内，但这侧宽度缺乏实测。
        # 仅凭部分回波组成的矩形不能再生成一个独立编号。
        for f in frames:
            det = f["detections"][0]
            left, top, right, bottom = det["bbox_xyxy"]
            cut = int(left + 0.25 * (right - left))
            f["width"] -= cut
            f["calibration"]["K"][2] -= cut
            det["bbox_xyxy"] = [0, top, right - cut, bottom]
            det["clipped"] = True
            f["detections"] = [det]
        found, pending, _ = fuse(frames, grid)
        self.assertFalse(found)
        self.assertIsNone(pending[0]["map_xy_m"])

    def test_lidar_slice_only_constrains_observed_height(self):
        cells = np.zeros((60, 60), dtype=np.int8)
        cells[20, 20] = 100
        grid = OccupancySupport(cells, [0.0, 0.0, 0.0], 0.05, 0.24)
        self.assertGreater(grid.footprint(np.array([1.02, 1.02, 0.25]), 0.4, 0.5), 0)
        self.assertEqual(grid.footprint(np.array([2.0, 2.0, 0.25]), 0.4, 0.5), 0)
        self.assertEqual(grid.footprint(np.array([2.0, 2.0, 0.85]), 0.1, 0.2), 1)

    def test_doorway_edge_can_hide_part_of_a_complete_image_box(self):
        cells = np.zeros((160, 160), dtype=np.int8)
        cells[:, 110] = 100  # 后墙位于 x = 4 米
        cells[:75, 35] = 100  # 右门柱位于 x = 1 米
        grid = OccupancySupport(cells, [-0.4, -3.0, 0], 0.04, 0.24)
        camera = np.array([0.0, 0.0, 0.2])
        optical = np.array([[0, -1, 0], [0, 0, -1], [1, 0, 0]])
        matrix = np.array([[550, 0, 320], [0, 550, 240], [0, 0, 1]]) @ optical
        self.assertTrue(grid.occluded_box_edge(camera, matrix, [200, 120, 320, 360], 640))
        self.assertFalse(grid.occluded_box_edge(camera, matrix, [100, 120, 200, 360], 640))
        self.assertFalse(grid.occluded_box_edge(camera, matrix, [200, 10, 320, 55], 640))
        grid.cells[:75, 35] = -1
        self.assertFalse(grid.occluded_box_edge(camera, matrix, [200, 120, 320, 360], 640))

    # 先后导出不同时间的快照，较早的手动导出不应覆盖较新的完成报告。
    def test_earlier_manual_report_cannot_replace_a_later_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            early, late = root / "manual-89-7", root / "completed-100-7"
            for folder in (early, late):
                folder.mkdir()
                (folder / "room-summary.png").touch()
            latest = "latest-room-summary.png"
            publish_latest(late / "room-summary.png", latest, late)
            publish_latest(early / "room-summary.png", latest, early)
            self.assertEqual((root / latest).resolve(), late / "room-summary.png")

    def test_unavailable_stop_and_portable_reexport(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            snapshot = root / "failure-105-7"
            snapshot.mkdir()
            meta = dict(
                semantic_session_id="100-7",
                fixed_frame="exploration_imu_odom_abc",
                semantic_start_ns=1,
                semantic_cutoff_ns=30,
                state="INCOMPLETE",
                distance_m=2.0,
            )
            (snapshot / "summary.yaml").write_text(yaml.safe_dump(meta))
            (snapshot / "map.yaml").write_text(
                yaml.safe_dump(dict(image="map.pgm", origin=[-1.0, -2.0, 0.5], resolution=0.05))
            )
            Image.new("L", (145, 145), 254).save(snapshot / "map.pgm")
            (snapshot / "trajectory_modes.csv").write_text("x_m,y_m,phase\n0,0,DFS\n.4,.5,HOME\n")
            _, project, axes, yaw, *rest = room_layer(snapshot)
            a, b = project(0.0, 0.0), project(math.cos(yaw), math.sin(yaw))
            self.assertAlmostEqual(a[1], b[1])
            self.assertAlmostEqual(b[0] - a[0], axes[2])
            out = export_report(snapshot, True)
            with Image.open(out) as image:
                self.assertGreaterEqual(image.width, 1920)
            self.assertTrue((root / "latest-room-summary.png").samefile(out))
            self.assertEqual(
                json.loads((snapshot / "objects.json").read_text())["vision_status"], "no_frames"
            )
            # 可移植报告从随快照归档的原始检测和清单重新生成。
            frames = exposures([(2.0, 0, 0.5)], np.linspace(-1, 1, 9))
            session = root / ".semantic-sessions" / "100-7"
            session.mkdir(parents=True)
            (session / "segment-abc.json").write_text(
                json.dumps(
                    dict(
                        id="100-7",
                        frame=meta["fixed_frame"],
                        segment="abc",
                        model={"classes": ["chair"]},
                        error=None,
                    )
                )
            )
            (session / "closed-abc.json").write_text("{}")
            (session / "frames-abc.jsonl").write_text("".join(json.dumps(f) + "\n" for f in frames))
            export_report(snapshot)
            first = json.loads((snapshot / "objects.json").read_text())
            self.assertEqual(first["confirmed_total"], 1)
            raw = snapshot / "detections.jsonl"
            rows = [json.loads(line) for line in raw.read_text().splitlines()]
            self.assertTrue(
                all(
                    (f["mission_id"], f["map_frame"]) == (first["mission_id"], first["map_frame"])
                    for f in rows
                )
            )
            session.rename(root / "archived-session")
            export_report(snapshot)
            self.assertEqual(json.loads((snapshot / "objects.json").read_text()), first)
            rows[0]["map_frame"] = "another_room"
            raw.write_text("".join(json.dumps(f) + "\n" for f in rows))
            with self.assertRaisesRegex(ValueError, "地图坐标系"):
                export_report(snapshot)


if __name__ == "__main__":
    unittest.main()
