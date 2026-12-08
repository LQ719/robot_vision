import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from nav_msgs.msg import OccupancyGrid
from sensor_msgs.msg import CameraInfo, CompressedImage, Image
from std_msgs.msg import Header

from training.dataset import mask_labels, prepare
from training.evaluate import class_metrics
from vision.detector import decode, letterbox
from vision.rosio import COMPRESSED, RAW, Latest, choose_camera, jpeg, pixels, rgb_image
from vision.scene import Recorder, Scene
from vision.settings import config, read_json
from vision.spatial import Coverage, Spatial, camera_point, surface_point


def detection(box=(0, 0, 12, 12), pos=None):
    return {
        "class": "chair",
        "confidence": 0.9,
        "bbox_xyxy": list(box),
        "map_position": pos,
        "track_id": None,
        "object_id": None,
    }


class ImageTests(unittest.TestCase):
    # 故意在行尾增加填充字节，确认还原到 RGB 的通道顺序与行步幅正确。
    def test_raw_channels_and_padding(self):
        image = Image(
            width=1, height=2, step=4, encoding="bgr8", data=bytes([2, 3, 4, 0, 6, 7, 8, 0])
        )
        self.assertEqual(rgb_image(image).tolist(), [[[4, 3, 2]], [[8, 7, 6]]])
        image.step = 2
        with self.assertRaises(ValueError):
            rgb_image(image)

    def test_depth_endian_and_rejection(self):
        image = Image(width=1, height=1, step=2, is_bigendian=1, encoding="16UC1", data=b"\x03\xe8")
        self.assertEqual(int(pixels(image, np.uint16, 1)[0, 0, 0]), 1000)
        with self.assertRaises(ValueError):
            rgb_image(image)
        with self.assertRaises(ValueError):
            rgb_image(CompressedImage(format="16UC1; compressedDepth png", data=b"png"))

    def test_jpeg_keeps_rgb(self):
        red = np.full((12, 20, 3), [220, 10, 20], np.uint8)
        rgb = rgb_image(CompressedImage(format="jpeg", data=jpeg(red, 95)))
        self.assertEqual(rgb.shape, red.shape)
        np.testing.assert_allclose(rgb[4, 4], red[4, 4], atol=3)

    def test_16bit_png_is_not_a_colour_image(self):
        ok, png = cv2.imencode(".png", np.full((3, 3), 2000, np.uint16))
        self.assertTrue(ok)
        with self.assertRaises(ValueError):
            rgb_image(CompressedImage(format="png", data=png.tobytes()))

    def test_camera_selection(self):
        found = {"/a": RAW, "/a/compressed": COMPRESSED, "/vision": COMPRESSED}
        self.assertEqual(choose_camera(found, None, {"/vision"}), ("/a/compressed", COMPRESSED))
        self.assertIsNone(choose_camera(found, None, set()))
        self.assertIsNone(choose_camera(found, "/missing", set()))
        self.assertEqual(choose_camera(found, "/a", set()), ("/a", RAW))

    def test_latest_drops_pending_and_wakes_on_close(self):
        s = Latest()
        s.put(1)
        s.put(2)
        self.assertEqual((s.take(), s.dropped), (2, 1))
        got = []
        thread = threading.Thread(target=lambda: got.append(s.take()))
        thread.start()
        s.close()
        thread.join(1)
        self.assertEqual(got, [None])

    # 在非正方形原图上同时检查 DFL 解码、NMS 和补边坐标还原。
    def test_dfl_nms_non_square_and_clipping(self):
        # 此处显式构造张量便于手算，传输回环另用真实权重和照片验证。
        frame = np.zeros((31, 64, 3), np.uint8)
        _, inverse = letterbox(frame, (64, 64), [0] * 3)
        heads = []
        for stride in (8, 16, 32):
            n = 64 // stride
            reg = np.full((1, 4, 16, n, n), -20, np.float32)
            reg[:, :, 2] = 20
            prob = np.zeros((1, 2, n, n), np.float32)
            heads.extend((reg.reshape(1, 64, n, n), prob))
        heads[1][0, 0, 3, 3:5] = [0.99, 0.8]
        heads[1][0, 1, 4, 3] = 0.75
        dets = decode(heads, ["a", "b"], (64, 64), inverse, frame.shape, 0.3, 0.45, 10)
        self.assertEqual([d["class"] for d in dets], ["a", "b"])
        np.testing.assert_allclose(dets[0]["bbox_xyxy"], [12, 0, 44, 28])
        with self.assertRaises(ValueError):
            decode(heads, ["wrong"], (64, 64), inverse, frame.shape, 0.3, 0.45, 10)


class TrackingTests(unittest.TestCase):
    def test_rgb_continuity_and_loss(self):
        scene = Scene(config())
        a = detection()
        scene.update([a], 100, 1, "cam")
        b = detection((1, 0, 13, 12))
        scene.update([b], 101, 1.2, "cam")
        self.assertEqual(a["object_id"], b["object_id"])
        c = detection()
        scene.update([c], 102, 4, "cam")
        self.assertNotEqual(c["object_id"], a["object_id"])
        self.assertIsNone(c["map_position"])
        self.assertEqual(scene.objects[a["object_id"]]["observations"], 2)

    def test_unique_spatial_match_and_rewind(self):
        s = Scene(config())
        a, b = detection(pos=[1, 0, 0]), detection((90, 20, 102, 32), [1.1, 0, 0])
        s.update([a], 10, 1, "cam")
        s.update([b], 20, 5, "cam")
        self.assertEqual(a["object_id"], b["object_id"])
        self.assertNotEqual(a["track_id"], b["track_id"])
        c = detection(pos=[1, 0, 0])
        s.update([c], 0, 5.1, "cam")
        self.assertNotEqual(b["object_id"], c["object_id"])

    # 给同一帧两个检测，检验二者不能同时占用同一个历史实例。
    def test_two_instances_cannot_claim_one_record(self):
        s = Scene(config())
        a = detection(pos=[1, 0, 0])
        s.update([a], 10, 1, "cam")
        b, c = detection(pos=[1.1, 0, 0]), detection((30, 0, 42, 12), [0.9, 0, 0])
        s.update([b, c], 20, 6, "cam")
        self.assertEqual(len({a["object_id"], b["object_id"], c["object_id"]}), 3)

    def test_close_preserves_inventory_and_sessions(self):
        cfg = config()
        s = Scene(cfg)
        d = detection()
        counts = s.update([d], 28, 1, "cam")
        with tempfile.TemporaryDirectory() as root:
            for _ in range(2):
                r = Recorder(root, {"backend": "unit"}, 1)
                r.append({"counts": counts, "stamp_ns": 28, "detections": [d]}, s, None)
                r.close(s, None)
                saved = read_json(r.directory / "scene.json")
                self.assertEqual(saved["objects"][0]["first_seen_ns"], 28)
                self.assertIsNone(saved["coverage"])
            self.assertEqual(len(list(Path(root).iterdir())), 2)

    def test_tracking_off(self):
        cfg = config()
        cfg["tracking"] = False
        s = Scene(cfg)
        d = detection()
        c = s.update([d], 4, 0, "cam")
        self.assertEqual(c["visible"], {"chair": 1})
        self.assertEqual(s.objects, {})
        self.assertIsNone(d["track_id"])


class GeometryTests(unittest.TestCase):
    def test_projection_and_invalid_depth(self):
        cfg = config()["spatial"]
        intr = (100, 100, 32, 24)
        np.testing.assert_allclose(camera_point(42, 24, 2, intr), [0.2, 0, 2])
        depth = np.full((48, 64), np.nan, np.float32)
        self.assertIsNone(surface_point([20, 10, 44, 38], depth, intr, cfg))

    # 用对齐与过期的深度样本对照，确保定位不会拿错曝光时刻。
    def test_aligned_depth_and_stamp_gate(self):
        s = Spatial.__new__(Spatial)
        s.cfg = config()["spatial"]
        s.lock = threading.Lock()
        hdr = Header(frame_id="optical")
        hdr.stamp.sec = 10
        info = CameraInfo(
            header=hdr,
            width=32,
            height=32,
            p=[100.0, 0.0, 16.0, 0.0, 0.0, 100.0, 16.0, 0.0, 0.0, 0.0, 1.0, 0.0],
        )
        depth = Image(
            header=hdr,
            width=32,
            height=32,
            encoding="16UC1",
            step=64,
            data=np.full((32, 32), 2000, "<u2").tobytes(),
        )
        s.depths, s.infos, s.grid = deque([depth]), deque([info]), None
        with patch.object(
            s, "transform", return_value=(np.eye(3), np.array([1, 2, 3]), [0, 0, 0, 1])
        ):
            d = detection((4, 4, 28, 28))
            s.locate(hdr, (32, 32, 3), [d])
            self.assertEqual(d["map_position"], [1, 2, 5])
            late = Header(frame_id="optical")
            late.stamp.sec = 11
            d = detection((4, 4, 28, 28))
            s.locate(late, (32, 32, 3), [d])
            self.assertIsNone(d["map_position"])

    def test_grid_observation_stops_at_wall(self):
        grid = OccupancyGrid()
        grid.header.frame_id = "area"
        grid.info.resolution = 1.0
        grid.info.width, grid.info.height = 6, 3
        grid.info.origin.orientation.w = 1.0
        arr = np.zeros((3, 6), np.int8)
        arr[:, 3] = 100
        grid.data = arr.ravel().tolist()
        cov = Coverage()
        mat = np.array([[0, 0, 1], [-1, 0, 0], [0, -1, 0]])
        cov.add(
            grid,
            np.full((8, 8), 5.0),
            (100, 100, 4, 4),
            mat,
            np.array([0.2, 1.5, 0.3]),
            config()["spatial"],
        )
        self.assertTrue(cov.seen[1, :3].all())
        self.assertFalse(cov.seen[:, 3:].any())
        self.assertTrue(cov.summary()["unobserved_free"])

    def test_localized_rgb_records_visited_cell(self):
        grid = OccupancyGrid()
        grid.header.frame_id = "area"
        grid.info.width = grid.info.height = 3
        grid.info.resolution = 1.0
        grid.info.origin.orientation.w = 1.0
        grid.data = [0] * 9
        cov = Coverage()
        cov.visit(grid, np.array([1.1, 1.2, 0.0]))
        state = cov.summary()
        self.assertEqual(state["visited_free"], [[4, 4]])
        self.assertIsNone(state["observed_free"])
        self.assertIsNone(state["unobserved_free"])


class DatasetTests(unittest.TestCase):
    def test_mask_visible_extent_and_unknown_id(self):
        mask = np.zeros((10, 20), np.uint16)
        mask[2:8, 4:16] = 800
        lab = mask_labels(mask, {"0": None, "800": "chair"}, ["chair"])
        np.testing.assert_allclose(list(map(float, lab.split())), [0, 0.5, 0.5, 0.6, 0.6])
        with self.assertRaises(ValueError):
            mask_labels(mask, {"800": "chair"}, ["chair"])

    # 跨训练和测试集合放入重复图片，检查分组及内容泄漏防线。
    def test_group_split_and_leak_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(3):
                group = root / "source" / str(i)
                (group / "images").mkdir(parents=True)
                (group / "labels").mkdir()
                cv2.imwrite(str(group / "images/view.png"), np.full((12, 12, 3), i * 20, np.uint8))
                (group / "labels/view.txt").write_text("0 .5 .5 .5 .5\n")
            prepare(root / "source", root / "out", ["chair"], 2)
            self.assertTrue(all(read_json(root / "out/splits.json")["groups"].values()))
            files = (root / "out/calibration_train.txt").read_text().splitlines()
            self.assertTrue(files and all(p.startswith("images/train/") for p in files))
            (root / "source/1/images/view.png").write_bytes(
                (root / "source/0/images/view.png").read_bytes()
            )
            with self.assertRaisesRegex(ValueError, "跨集合"):
                prepare(root / "source", root / "duplicate", ["chair"], 2)
            self.assertFalse((root / "duplicate").exists())
            (root / "source/0/labels/view.txt").unlink()
            with self.assertRaises(ValueError):
                prepare(root / "source", root / "unlabeled", ["chair"], 2)

    def test_metrics_empty_class_and_duplicate_prediction(self):
        box = [0, 0, 10, 10]
        m = class_metrics([(0.8, "a", box), (0.7, "a", box)], {"a": [box]}, 0.3)
        self.assertEqual(
            (m["tp"], m["fp"], m["precision"], m["recall"], m["ap50_95"]), (1, 1, 0.5, 1, 1)
        )
        self.assertIsNone(class_metrics([], {}, 0.3)["ap50"])


if __name__ == "__main__":
    unittest.main()
