#!/usr/bin/env python3
"""Passive Gazebo / board RGB inference. The navigation process owns the mission and motion."""

import argparse
import json
import os
import threading
import time
from collections import deque
from pathlib import Path
import uuid

import cv2
import numpy as np
import psutil
import rclpy
import yaml
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, CompressedImage, Image, LaserScan
from std_msgs.msg import String
from vision.slam_anchors import anchor_for, decode_anchors
from tf2_ros import Buffer, TransformException, TransformListener

from vision.frame_trace import FrameTrace, publisher, quality
from robotscope.clock_quality import stamp as clock_stamp
from vision.detector import Detector, iou_one
from vision.patrol_log import SystemStats
from vision.patrol_sensors import laser_support
from vision.rosio import Latest, SCENE_QOS, SENSOR_QOS, jpeg, rgb_image, stamp_ns
from vision.scene import Scene
from vision.settings import atomic_json
from vision.spatial import rotation


# 标定信息要与本帧尺寸、坐标系和曝光时间相符，原始像素与矫正像素使用不同投影模型。
def calibrated(info, msg, width, height, tolerance, rectified=False):
    if info is None or (info.width, info.height, info.header.frame_id) != (
        width,
        height,
        msg.header.frame_id,
    ):
        return False
    t = stamp_ns(info.header)
    k = np.asarray(info.k).reshape(3, 3)
    p = np.asarray(info.p).reshape(3, 4)
    rotation_rect = np.asarray(info.r).reshape(3, 3)
    valid = (
        (t == 0 or abs(t - stamp_ns(msg.header)) <= tolerance)
        and np.isfinite(k).all()
        and k[0, 0] > 0
        and k[1, 1] > 0
        and np.allclose(k[2], [0, 0, 1])
        and np.isfinite(p).all()
        and p[0, 0] > 0
        and p[1, 1] > 0
        and np.allclose([p[0, 1], p[1, 0]], 0)
        and np.allclose(p[2], [0, 0, 1, 0])
        and np.allclose(p[:, 3], 0)
    )
    if not valid:
        return False
    if rectified:
        return np.allclose(rotation_rect.T @ rotation_rect, np.eye(3), atol=1e-5) and np.isclose(
            np.linalg.det(rotation_rect), 1.0, atol=1e-5
        )
    return np.allclose(k, p[:, :3]) and np.allclose(info.d, 0) and np.allclose(rotation_rect, np.eye(3))


# 先在整帧找物体，再用局部放大补充小物体。局部框必须加回裁剪窗口偏移后才能与整图去重。
def detect_room(engine, rgb, detail_classes, number, trace=None):
    found, metrics = engine.detect(rgb)
    if trace:
        trace.detector(engine.stage_ns)
    if not detail_classes:
        return found, metrics
    height, width = rgb.shape[:2]
    # 局部窗口相互重叠，随着小车移动轮流检查整幅图的各个区域。
    tw, th = max(1, round(width * 0.63)), max(1, round(height * 0.68))
    x = (number % 2) * (width - tw)
    y = (number // 2 % 2) * (height - th)
    region = "image"
    # 相机位置较低时，桌面小物体常出现在桌子检测框上边缘附近。
    # 用已经检出的桌子安排一次局部推理，同时保留周期性的全图覆盖。
    tables = [
        d["bbox_xyxy"]
        for d in found
        if d["class"] in ("table", "dining table") and d["confidence"] >= 0.70 and d["bbox_xyxy"][1] >= 12
    ]
    if "bottle" in detail_classes and number % 3 == 2 and tables:
        left, top, right, _ = tables[(number // 3) % len(tables)]
        tw = min(tw, max(144, round(1.14 * (right - left) + 16)))
        th = min(height, max(96, round(tw * 0.78)))
        x = min(width - tw, max(0, round((left + right - tw) / 2)))
        y = min(height - th, max(0, round(top - th * 0.63)))
        region = "detected_table"
    extra, timings = engine.detect(np.ascontiguousarray(rgb[y : y + th, x : x + tw]))
    if trace:
        trace.detector(engine.stage_ns)
    base_ms = metrics["inference_ms"]
    for key in timings:
        metrics[key] = round(metrics[key] + timings[key], 2)
    metrics.update(
        full_inference_ms=base_ms,
        detail_inference_ms=timings["inference_ms"],
        detail_tile=[x, y, tw, th],
        detail_region=region,
    )
    candidates = []
    for d in extra:
        if d["class"] not in detail_classes:
            continue
        left, top, right, bottom = d["bbox_xyxy"]
        if (
            (x and left < 3)
            or (y and top < 3)
            or (x + tw < width and right > tw - 3)
            or (y + th < height and bottom > th - 3)
        ):
            continue
        d["bbox_xyxy"] = [round(left + x, 2), round(top + y, 2), round(right + x, 2), round(bottom + y, 2)]
        d["source_view"] = "detail"
        candidates.append(d)
    kept = []
    for d in sorted(found + candidates, key=lambda item: -item["confidence"]):
        if d["class"] in detail_classes:
            same = [old["bbox_xyxy"] for old in kept if old["class"] == d["class"]]
            if same and np.any(iou_one(np.array(d["bbox_xyxy"]), np.array(same)) >= 0.35):
                continue
        kept.append(d)
    return kept[: engine.cfg["max_detections"]], metrics


# 不同类别的误检分布不同，按类别门槛筛选，再交给跟踪和定位。
def accepted_boxes(found, classes, thresholds, default):
    return [
        d for d in found if d["class"] in classes and d["confidence"] >= thresholds.get(d["class"], default)
    ]


# 一次导航任务可含多次相机进程启动，每次写自己的分段文件，按任务 ID 归并。
class Mission:
    def __init__(self, event, model, config, error):
        self.event = event
        self.path = Path(event["directory"])
        self.path.mkdir(parents=True, exist_ok=True)
        # 进程中途重启时使用新的轨迹编号前缀与只追加的分段日志。
        self.segment = uuid.uuid4().hex[:12]
        self.log = (self.path / ("frames-" + self.segment + ".jsonl")).open("x", buffering=1)
        self.metadata = dict(event, segment=self.segment, model=model, error=error)
        atomic_json(self.path / ("segment-" + self.segment + ".json"), self.metadata)
        self.scene = Scene(
            dict(tracking=True, track_iou=0.24, track_gap_s=1.05, spatial={"association_m": 0.45})
        )
        self.best = {}
        self.last_stamp = event["start_ns"] - 1
        self.reference_saved = False
        self.save_images = config["save_images"]
        self.measurements = 0
        self.completions = deque(maxlen=32)
        self.review_interval = int(config.get("review_interval_s", 0) * 1e9)
        self.last_review = None

    def review_image(self, rgb, stamp):
        if self.review_interval <= 0 or (
            self.last_review is not None and stamp - self.last_review < self.review_interval
        ):
            return None
        folder = self.path / "raw"
        folder.mkdir(exist_ok=True)
        path = folder / f"{self.segment}-{stamp}.jpg"
        path.write_bytes(jpeg(rgb, 93))
        self.last_review = stamp
        return str(path.relative_to(self.path))

    # 为同一轨迹挑证据图，用副本绘框以保留原始像素。
    def photo(self, image, d, stamp):
        track, score = d["track_id"], d["confidence"]
        previous = self.best.get(track, 0.0)
        priority = score + (0.10 if d.get("clipped") is False else 0.0)
        if not self.save_images or priority <= previous or (previous and priority < previous + 0.035):
            return
        folder = self.path / "images"
        folder.mkdir(exist_ok=True)
        name = f"images/{self.segment}-{track}-{stamp}.jpg"
        marked = image.copy()
        x1, y1, x2, y2 = map(round, d["bbox_xyxy"])
        cv2.rectangle(marked, (x1, y1), (x2, y2), (25, 226, 140), 2)
        cv2.putText(
            marked,
            f"{d['class']} {score:.2f}",
            (max(0, x1), max(17, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (25, 226, 140),
            2,
            cv2.LINE_AA,
        )
        (self.path / name).write_bytes(jpeg(marked, 86))
        d["evidence"] = name
        self.best[track] = priority

    def close(self):
        self.log.close()
        atomic_json(
            self.path / ("closed-" + self.segment + ".json"),
            {"frames": self.measurements, "last_stamp_ns": self.last_stamp},
        )


# 图像回调与推理线程通过最近帧槽交接，ROS 收包不必等候 NPU。
class SemanticCamera(Node):
    def __init__(self, args, cfg):
        super().__init__("exploration_semantic_camera")
        self.cfg, self.args = cfg, args
        self.rectified = cfg.get("camera_pixels", "raw") == "rectified"
        self.tolerance = int(cfg["sync_tolerance_ms"] * 1e6)
        self.tf = Buffer()
        self.pose_tf = Buffer()
        self.pose_stamps = deque(maxlen=110)
        self.listener = TransformListener(self.tf, self)
        self.slot = Latest()
        self.desired = None
        self.infos, self.scans = deque(maxlen=40), deque(maxlen=30)
        self.lock = threading.Lock()
        self.scan_arrival = 0.0
        self.output = self.create_publisher(String, "/exploration/semantic_detections", 1)
        self.create_subscription(
            CameraInfo, cfg["info_topic"], lambda m: self.remember(self.infos, m), SENSOR_QOS
        )
        self.create_subscription(LaserScan, args.scan, lambda m: self.remember(self.scans, m), SENSOR_QOS)
        self.graphs = deque(maxlen=5)
        if args.slam:
            self.create_subscription(String, "/exploration/slam_anchors", self.graph, 1)
        else:
            self.create_subscription(Odometry, args.odom, self.odometry, SENSOR_QOS)
        image_type = {"raw": Image, "compressed": CompressedImage}[cfg.get("camera_transport", "raw")]
        self.create_subscription(image_type, cfg["camera_topic"], self.image, SENSOR_QOS)
        self.create_subscription(String, "/exploration/semantic_mission", self.mission, SCENE_QOS)
        self.worker = threading.Thread(target=self.run, name="semantic-inference")
        self.worker.start()

    def graph(self, msg):
        sample = decode_anchors(msg.data)
        if sample:
            with self.lock:
                if not self.graphs or sample[0] > self.graphs[-1][0]:
                    self.graphs.append(sample)

    def remember(self, history, msg):
        with self.lock:
            history.append(msg)
            if history is self.scans:
                self.scan_arrival = time.monotonic()

    # 导航节点广播任务开始或结束，唤醒推理线程以切换本次证据写入目录。
    def mission(self, msg):
        event = yaml.safe_load(msg.data)
        self.desired = event if event["active"] else None
        self.slot.put((self.desired, None, 0.0), reset_arrivals=True)

    # 只缓存当前任务坐标系下有时戳的车体位姿，供曝光时刻的几何查询使用。
    def odometry(self, msg):
        if (
            not self.desired
            or msg.header.frame_id != self.desired["frame"]
            or msg.child_frame_id != self.args.base
        ):
            return
        p = msg.pose.pose
        trans = TransformStamped(header=msg.header, child_frame_id=msg.child_frame_id)
        trans.transform.rotation = p.orientation
        trans.transform.translation.x, trans.transform.translation.y, trans.transform.translation.z = (
            p.position.x,
            p.position.y,
            p.position.z,
        )
        self.pose_tf.set_transform(trans, "exploration_odometry")
        with self.lock:
            self.pose_stamps.append(stamp_ns(msg.header))

    def image(self, msg):
        event = self.desired
        if event and stamp_ns(msg.header) >= event["start_ns"]:
            self.slot.put((event, msg, time.monotonic()))

    # 优先按曝光时间从 TF 查询，不足时用带戳底盘位姿和传感器外参拼接。
    def transform(self, frame, header):
        if stamp_ns(header) <= 0:
            return None
        when = Time.from_msg(header.stamp)

        def lookup(buffer, target, source):
            t = buffer.lookup_transform(target, source, when).transform
            return rotation(t.rotation), np.array([t.translation.x, t.translation.y, t.translation.z])

        try:
            r, pos = lookup(self.tf, frame, header.frame_id)
            if np.isfinite(pos).all():
                return r, pos
        except (TransformException, ValueError):
            pass
        # 图像偶尔早于对应的桥接 TF 到达。可以使用导航节点自己的里程计插值，
        # 前提是曝光时刻前后都有位姿测量。
        if frame == "map":
            return None
        with self.lock:
            stamps = tuple(self.pose_stamps)
        ns = when.nanoseconds
        if any(0 <= ns - t <= 100_000_000 for t in stamps) and any(
            0 <= t - ns <= 100_000_000 for t in stamps
        ):
            try:
                r, p = lookup(self.pose_tf, frame, self.args.base)
                s, q = lookup(self.tf, self.args.base, header.frame_id)
                pos = r @ q + p
                if np.isfinite(pos).all():
                    return r @ s, pos
            except (TransformException, ValueError):
                pass
        return None

    # 同一检测同时需要像素标定、曝光时位姿和附近的扫描。缺哪项就在本帧记录相应原因。
    def geometry(self, state, msg, found, width, height):
        ns = stamp_ns(msg.header)
        with self.lock:
            infos, scans = list(self.infos), list(self.scans)
        info = next(
            (
                i
                for i in sorted(infos, key=lambda i: abs(stamp_ns(i.header) - ns))
                if calibrated(i, msg, width, height, self.tolerance, self.rectified)
            ),
            None,
        )
        if info is None:
            return None, None, "no_synchronized_rectified_camera_info", {}
        frame = state.event["frame"]
        camera = self.transform(frame, msg.header)
        if camera is None:
            return None, None, "no_camera_tf_at_image_stamp", {}
        r, origin = camera
        k = np.asarray(info.p).reshape(3, 4)[:, :3] if self.rectified else np.asarray(info.k).reshape(3, 3)
        if self.rectified:
            # CameraInfo.R 将物理光学系的方向旋转到矫正图像使用的坐标系。
            r = r @ np.asarray(info.r).reshape(3, 3).T
        kinv = np.linalg.inv(k)
        scan = min(scans, key=lambda s: abs(stamp_ns(s.header) - ns), default=None)
        laser = (
            self.transform(frame, scan.header)
            if scan is not None and abs(stamp_ns(scan.header) - ns) <= self.tolerance
            else None
        )
        if laser is not None:
            lr, lo = laser
            optical = (r.T @ lr, r.T @ (lo - origin))
            support = laser_support(scan, optical, laser, info, [d["bbox_xyxy"] for d in found])
            for d, hit in zip(found, support):
                if hit:
                    d["laser_xyz_m"] = hit["xyz_odom"]
                    d["laser_beams"] = hit["beams"]
            if not state.reference_saved:
                # 单独留存一帧实测扫描供离线房间配准，在线轨迹关联不使用这份归档。
                ranges = np.asarray(scan.ranges)
                angles = scan.angle_min + np.arange(len(ranges)) * scan.angle_increment
                keep = np.isfinite(ranges) & (ranges >= scan.range_min) & (ranges < scan.range_max - 0.001)
                points = np.column_stack(
                    (
                        ranges[keep] * np.cos(angles[keep]),
                        ranges[keep] * np.sin(angles[keep]),
                        np.zeros(np.count_nonzero(keep)),
                    )
                )
                atomic_json(
                    state.path / ("scan-" + state.segment + ".json"),
                    dict(
                        frame=frame,
                        stamp_ns=stamp_ns(scan.header),
                        origin=lo.tolist(),
                        xy=(points @ lr.T + lo)[:, :2].round(4).tolist(),
                    ),
                )
                state.reference_saved = True
        for d in found:
            x1, y1, x2, y2 = d["bbox_xyxy"]
            ray = r @ kinv @ np.array([(x1 + x2) * 0.5, (y1 + y2) * 0.5, 1.0])
            d["ray"] = (ray / np.linalg.norm(ray)).round(7).tolist()
            d["clipped"] = min(x1, y1, width - x2, height - y2) < 4
            d["angular_width"] = round((x2 - x1) / k[0, 0], 5)
        calibration = {
            "K": k.ravel().tolist(),
            "rotation_map_from_optical": r.round(7).ravel().tolist(),
            "camera_pixels": "rectified" if self.rectified else "raw",
            "info_stamp_ns": stamp_ns(info.header),
            "laser_stamp_ns": stamp_ns(scan.header) if laser else None,
        }
        status = "ok" if laser else "no_synchronized_laser_tf"
        return (k @ r.T, r @ kinv, origin), origin.round(6).tolist(), status, calibration

    # 这一线程负责模型生命周期、取帧、检测、更新轨迹和写盘，异常也要结束当前分段。
    def run(self):
        engine, state, error = None, None, None
        cfg, args = self.cfg, self.args
        spec = cfg["profiles"][args.profile]
        manifest = (args.config.resolve().parent / spec["manifest"]).resolve()
        model = {
            "profile": args.profile,
            "backend": args.backend,
            "classes": [],
            "confidence_threshold": cfg["confidence"],
            "min_confidence_by_class": spec.get("min_confidence_by_class", {}),
            "detail_classes": spec.get("detail_classes", []),
        }
        try:
            if args.backend == "cpu" and "onnx" not in json.loads(manifest.read_text()):
                raise ValueError(f"{args.profile} 发布包只含 RKNN，CPU 可选 coco")
            engine = Detector(dict(cfg, backend=args.backend, manifest=manifest))
            classes = spec.get("classes", engine.labels)
            if set(classes) - set(engine.labels):
                raise ValueError("配置类别与模型清单不一致")
            model.update(
                name=engine.spec["name"], sha256=engine.sha, classes=classes, runtime=engine.io["runtime"]
            )
            self.get_logger().info(f"{model['name']} ({args.backend}) ready")
        except Exception as exc:
            error = str(exc)
            if engine is not None:
                engine.close()
                engine = None
            self.get_logger().error(f"视觉模型不可用: {exc}")
        process, system = psutil.Process(), SystemStats()
        process.cpu_percent()
        next_frame = 0.0
        try:
            while True:
                item = self.slot.take(next_frame)
                if item is None:
                    break
                event, msg, arrival = item
                if state and (event is None or event["id"] != state.event["id"]):
                    state.close()
                    state = None
                if event and state is None:
                    state = Mission(event, model, cfg, error)
                    initial_drops = self.slot.dropped
                if state is None or msg is None or error:
                    continue
                # 后续投影和记录都以消息的曝光戳为准，到达本机的时刻另用于性能统计。
                ns = stamp_ns(msg.header)
                now = time.monotonic()
                with self.lock:
                    scan_stamp = (
                        stamp_ns(self.scans[-1].header)
                        if self.scans and now - self.scan_arrival < 0.6
                        else None
                    )
                # 相机与导航扫描共享传感器时间，直接对比它们的采样戳，
                # 可以省去 Python 推理进程订阅每一次仿真物理时钟更新的开销。
                if (
                    ns <= state.last_stamp
                    or now - arrival > 0.6
                    or (scan_stamp is not None and abs(scan_stamp - ns) > 600_000_000)
                ):
                    continue
                state.last_stamp = ns
                next_frame = time.monotonic() + 1 / cfg["max_fps"]
                try:
                    start_decode = time.monotonic_ns()
                    rgb = rgb_image(msg)
                    trace = None
                    if publisher.enabled:
                        trace = FrameTrace(state.measurements+1, arrival, start_decode, time.monotonic_ns(),
                            engine.sha, engine.backend, self.get_name(), ns, state.event["id"])

                    found, metrics = detect_room(
                        engine, rgb, spec.get("detail_classes", []), state.measurements, trace
                    )
                    found = accepted_boxes(
                        found, model["classes"], model["min_confidence_by_class"], cfg["confidence"]
                    )
                    # 留出有限等待窗口，让曝光前后的轮里程计、IMU 与激光样本有机会到齐。
                    wait_start = time.monotonic_ns()
                    time.sleep(max(0.0, 0.12 - (time.monotonic() - arrival)))
                    if args.slam and ns > 0:
                        # 只在推理线程等本次曝光的 TF，最多等到收图后 280 ms。
                        when = Time.from_msg(msg.header.stamp)
                        while (time.monotonic() - arrival < 0.28 and rclpy.ok()
                               and not self.tf.can_transform("map", msg.header.frame_id, when)):
                            time.sleep(0.01)
                    if trace:
                        trace.add("sensor_wait", wait_start, time.monotonic_ns())
                    camera, origin, status, calibration = self.geometry(
                        state, msg, found, rgb.shape[1], rgb.shape[0]
                    )
                    tracking = time.monotonic_ns()
                    state.scene.update(found, ns, arrival, state.segment, camera)
                    if trace:
                        trace.add("tracking", tracking, time.monotonic_ns())
                    for d in found:
                        state.photo(rgb, d, ns)
                        for unused in ("object_id", "map_position", "stamp_ns"):
                            d.pop(unused, None)
                    metrics.update(
                        wall_s=round(arrival, 6),
                        rss_mib=round(process.memory_info().rss / 1048576, 2),
                        cpu_percent=process.cpu_percent(),
                        npu_load_percent=system.sample()["npu_load_percent"],
                    )
                    frame = dict(
                        stamp_ns=ns,
                        segment=state.segment,
                        mission_id=state.event["id"],
                        map_frame=state.event["frame"],
                        image_topic=cfg["camera_topic"],
                        backend=args.backend,
                        model=model["name"],
                        optical_frame=msg.header.frame_id,
                        width=rgb.shape[1],
                        height=rgb.shape[0],
                        origin=origin,
                        geometry=status,
                        calibration=calibration,
                        detections=found,
                        metrics=metrics,
                    )
                    if args.slam:
                        with self.lock:
                            graph = next((g for t, g in reversed(self.graphs)
                                          if 0 <= ns - t <= 2_000_000_000), None)
                        frame["slam_anchors"] = anchor_for(origin, graph)
                    review = state.review_image(rgb, ns)
                    if review:
                        frame["raw_image"] = review
                    done = time.monotonic()
                    completed = state.completions
                    completed.append(done)
                    span = completed[-1] - completed[0]
                    metrics.update(
                        **self.slot.metrics(),
                        detection_fps=(len(completed) - 1) / span if span > 0 else None,
                        local_arrival_to_result_ms=round((done - arrival) * 1000, 2),
                        local_dropped=self.slot.dropped - initial_drops,
                    )
                    if trace:
                        trace.link(frame)
                    if trace:
                        frame["trace_clock"] = clock_stamp(quality)
                    serial = time.monotonic_ns()
                    data = json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    encoded = time.monotonic_ns()
                    state.log.write(data + "\n")
                    state.measurements += 1
                    if rclpy.ok():
                        pub = time.monotonic_ns()
                        self.output.publish(String(data=data))
                        if trace:
                            end = time.monotonic_ns()
                            trace.add("serialization", serial, encoded)
                            trace.add("publish", pub, end)
                            overwritten = self.slot.dropped - initial_drops
                            trace.emit(end, overwritten, overwritten, self.slot.metrics()["queue_length"])
                except Exception as exc:
                    state.log.write(json.dumps({"stamp_ns": ns, "error": str(exc)}) + "\n")
                    self.get_logger().error(str(exc), throttle_duration_sec=3)
        finally:
            if state:
                state.close()
            if engine:
                engine.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--backend", choices=["npu", "cpu"], required=True)
    parser.add_argument("--scan", default="/scan")
    parser.add_argument("--slam", action="store_true")
    parser.add_argument("--odom", default="/odom")
    parser.add_argument("--base", default="base_link")
    args, ros_args = parser.parse_known_args()
    cfg = yaml.safe_load(args.config.read_text())
    if cfg["max_fps"] <= 0 or cfg["sync_tolerance_ms"] <= 0:
        parser.error("采样频率和同步窗口必须为正")
    if cfg.get("camera_pixels", "raw") not in ("raw", "rectified"):
        parser.error("camera_pixels 应为 raw 或 rectified")
    cv2.setNumThreads(1)
    os.nice(3)
    rclpy.init(args=ros_args)
    node = SemanticCamera(args, cfg)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.slot.close()
        node.worker.join()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
