"""Check the camera contract and persisted evidence with the deployed board vision environment."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
from sensor_msgs.msg import CameraInfo, CompressedImage
from std_msgs.msg import Header

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ros2_ws/src/autonomous_exploration/scripts"))
from semantic_camera import Mission, SemanticCamera, accepted_boxes, calibrated, detect_room  # noqa: E402
from vision.rosio import jpeg, rgb_image  # noqa: E402


class CameraContract(unittest.TestCase):
    # 用可控的检测器返回局部框，检查偏移还原、裁剪边缘与重复框抑制。
    def test_detail_tile_remaps_boxes_drops_cut_edges_and_deduplicates(self):
        # 100×100 的输入图中，右下裁剪窗口的左上角是 (37, 32)。
        def box(label, score, bounds):
            return {"class": label, "confidence": score, "bbox_xyxy": bounds}

        def detect(rgb):
            if rgb.shape[:2] == (100, 100):
                return [box("bottle", 0.80, [50, 45, 60, 70])], {"inference_ms": 12.0}
            self.assertEqual(rgb.shape[:2], (68, 63))
            return [
                box("bottle", 0.93, [13, 13, 23, 38]),
                box("bottle", 0.78, [50, 10, 59, 25]),
                box("bottle", 0.85, [0, 15, 12, 32]),
                box("chair", 0.99, [11, 18, 25, 45]),
            ], {"inference_ms": 9.0}

        engine = SimpleNamespace(detect=detect, cfg={"max_detections": 12})
        found, metrics = detect_room(engine, np.zeros((100, 100, 3), np.uint8), ["bottle"], 3)
        self.assertEqual([d["bbox_xyxy"] for d in found], [[50, 45, 60, 70], [87, 42, 96, 57]])
        self.assertEqual(metrics["inference_ms"], 21.0)
        self.assertEqual(metrics["detail_tile"], [37, 32, 63, 68])
        full, _ = detect_room(engine, np.zeros((100, 100, 3), np.uint8), [], 3)
        self.assertEqual(len(full), 1)
        self.assertEqual(full[0]["confidence"], 0.80)

    def test_operating_floors_are_class_specific(self):
        found = [
            {"class": label, "confidence": conf}
            for label, conf in [("chair", 0.72), ("chair", 0.75), ("bottle", 0.48), ("tv", 0.99)]
        ]
        self.assertEqual(accepted_boxes(found, ["chair", "bottle"], {"chair": 0.75}, 0.35), found[1:3])

    def test_table_observation_only_selects_pixels_for_another_inference(self):
        class Engine:
            cfg = {"max_detections": 10}

            def detect(self, rgb):
                boxes = []
                if rgb.shape[:2] == (480, 640):
                    boxes.append({"class": "table", "confidence": 0.93, "bbox_xyxy": [180, 200, 300, 330]})
                return boxes, {"inference_ms": 1.0}

        found, metrics = detect_room(Engine(), np.zeros((480, 640, 3), np.uint8), ["bottle"], 2)
        self.assertEqual(metrics["detail_region"], "detected_table")
        x, y, w, h = metrics["detail_tile"]
        self.assertTrue(x < 240 < x + w and y < 180 < y + h and w < 200)
        self.assertEqual([d["class"] for d in found], ["table"])

    # 让压缩图的尺寸、时间或畸变与标定不一致，检查二维检测和几何可用性各自的判定。
    def test_compressed_dimensions_time_and_distortion(self):
        header = Header(frame_id="optical")
        header.stamp.sec = 10
        raw = np.zeros((24, 32, 3), np.uint8)
        msg = CompressedImage(header=header, format="jpeg", data=jpeg(raw, 85))
        height, width = rgb_image(msg).shape[:2]
        k = np.array([[21.0, 0.0, 16.0], [0.0, 21.0, 12.0], [0.0, 0.0, 1.0]])
        info = CameraInfo(
            header=header,
            width=width,
            height=height,
            k=k.ravel().tolist(),
            r=np.eye(3).ravel().tolist(),
            p=np.c_[k, np.zeros(3)].ravel().tolist(),
            d=[0.0] * 5,
        )
        self.assertTrue(calibrated(info, msg, width, height, 80_000_000))
        self.assertFalse(calibrated(info, msg, width - 1, height, 80_000_000))
        info.d[0] = 0.1
        self.assertFalse(calibrated(info, msg, width, height, 80_000_000))
        info.d[0] = 0.0
        info.header = Header(frame_id="optical")
        info.header.stamp.sec = 8
        self.assertFalse(calibrated(info, msg, width, height, 80_000_000))

    def test_rectified_pixels_use_projection_and_rectification_rotation(self):
        header = Header(frame_id="camera_optical")
        header.stamp.sec = 3
        msg = CompressedImage(header=header)
        k = np.array([[60.0, 0, 36], [0, 60, 26], [0, 0, 1]])
        projected = np.array([[50.0, 0, 32], [0, 52, 24], [0, 0, 1]])
        a = 0.08
        rotation = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
        info = CameraInfo(
            header=header,
            width=64,
            height=48,
            k=k.ravel().tolist(),
            r=rotation.ravel().tolist(),
            p=np.c_[projected, np.zeros(3)].ravel().tolist(),
            d=[0.17, -0.05, 0.0, 0.0, 0.0],
        )
        node = SimpleNamespace(
            lock=threading.Lock(),
            infos=[info],
            scans=[],
            tolerance=80_000_000,
            rectified=True,
            transform=lambda *args: (np.eye(3), np.zeros(3)),
        )
        detection = {"bbox_xyxy": [28.0, 20.0, 36.0, 28.0]}
        _, _, status, calibration = SemanticCamera.geometry(
            node, SimpleNamespace(event={"frame": "map"}), msg, [detection], 64, 48
        )
        self.assertEqual(status, "no_synchronized_laser_tf")
        np.testing.assert_allclose(detection["ray"], rotation.T @ [0, 0, 1], atol=1e-6)
        np.testing.assert_allclose(calibration["K"], projected.ravel())
        self.assertFalse(calibrated(info, msg, 64, 48, node.tolerance))
        info.p[3] = -5.0
        self.assertFalse(calibrated(info, msg, 64, 48, node.tolerance, rectified=True))

    # 重启后应建立新的分段，同时保留同一任务已写出的证据图。
    def test_restart_evidence_and_screenshot(self):
        with tempfile.TemporaryDirectory() as directory:
            event = {"id": "100-2", "start_ns": 5, "frame": "map", "directory": directory}
            first = Mission(event, {}, {"save_images": True}, None)
            box = dict(
                track_id=1, confidence=0.95, clipped=False, bbox_xyxy=[3, 4, 25, 20], **{"class": "chair"}
            )
            first.photo(np.zeros((24, 32, 3), np.uint8), box, 6)
            self.assertTrue((Path(directory) / box["evidence"]).is_file())
            first.close()
            second = Mission(event, {}, {"save_images": False}, None)
            self.assertNotEqual(first.segment, second.segment)
            self.assertEqual(second.last_stamp, 4)
            self.assertEqual(json.loads(next(Path(directory).glob("closed-*.json")).read_text())["frames"], 0)
            second.close()
