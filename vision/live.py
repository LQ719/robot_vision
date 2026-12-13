import json
import logging
import signal
import threading
import time
from collections import deque
from datetime import datetime, timezone

import cv2
import psutil
import rclpy
from rclpy.duration import Duration
from rclpy.executors import ExternalShutdownException
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import String

from .detector import Detector
from .frame_trace import FrameTrace, publisher, quality
from robotscope.clock_quality import stamp as clock_stamp
from .render import preview
from .rosio import CameraSource, Latest, SCENE_QOS, SENSOR_QOS, jpeg, rgb_image, stamp_ns
from .scene import Recorder, Scene
from .spatial import Coverage, Spatial


# 这个通用入口连接图像、检测、跟踪、记录和预览。独立巡检通过子类扩充每帧记录。
class DetectionService:
    def __init__(self, node, cfg, recorder_factory=Recorder):
        self.node, self.cfg = node, cfg
        self.detector = Detector(cfg)
        self.scene = Scene(cfg)
        self.spatial = Spatial(node, cfg["spatial"]) if cfg["spatial"]["map_frame"] else None
        self.results = node.create_publisher(String, cfg["results_topic"], 1)
        self.inventory = node.create_publisher(String, cfg["scene_topic"], SCENE_QOS)
        self.previews = node.create_publisher(CompressedImage, cfg["preview_topic"], SENSOR_QOS)
        self.done_times = deque(maxlen=30)
        self.process = psutil.Process()
        self.process.cpu_percent()
        self.seq = 0
        self.identity = None
        self.input_metrics = {}
        self.frame_trace = None
        self.previous_output = {}
        self.recorder = recorder_factory(
            cfg["session_root"],
            {
                "model": self.detector.spec["name"],
                "model_sha256": self.detector.sha,
                "backend": self.detector.backend,
                "map_frame": cfg["spatial"]["map_frame"],
                "tracking": cfg["tracking"],
                "model_io": self.detector.io,
            },
            cfg["snapshot_interval_s"],
        )
        node.get_logger().info(f"后端 {self.detector.backend}，场景记录 {self.recorder.directory}")

    # 同一个曝光戳串联检测框、轨迹、几何位置和 JPEG 预览，可据此在不同话题间对帧。
    def consume(self, msg, topic, gen, arrival, rgb, dropped):
        stamp = stamp_ns(msg.header)
        identity = (topic, gen, msg.header.frame_id, rgb.shape[:2])
        rewind = self.scene.previous is not None and stamp < self.scene.previous
        if self.identity != identity or rewind:
            self.done_times.clear()
            self.previous_output.clear()
            if self.spatial:
                self.spatial.coverage = Coverage()
                if rewind:
                    self.spatial.reset_clock()
            self.identity = identity
        detections, metrics = self.detector.detect(rgb)
        trace = self.frame_trace
        if trace:
            trace.detector(self.detector.stage_ns)
        pose = None
        if self.spatial:
            try:
                pose = self.spatial.locate(msg.header, rgb.shape, detections)
            except (ValueError, ArithmeticError) as e:
                self.node.get_logger().warning(f"几何数据无效 {e}", throttle_duration_sec=5)
        camera = self.tracking_camera(msg)
        track_start = time.monotonic_ns()
        counts = self.scene.update(detections, stamp, arrival, identity, camera)
        if trace:
            trace.add("tracking", track_start, time.monotonic_ns())
        self.seq += 1
        now = time.monotonic()
        self.done_times.append(now)
        fps = (
            (len(self.done_times) - 1) / (now - self.done_times[0])
            if len(self.done_times) > 1
            else None
        )
        metrics.update(
            **self.input_metrics,
            **self.previous_output,
            detection_fps=round(fps, 2) if fps is not None else None,
            process_cpu_percent=self.process.cpu_percent(),
            process_rss_mib=round(self.process.memory_info().rss / 1048576, 2),
            local_arrival_to_result_ms=round((now - arrival) * 1000, 2),
            local_dropped=dropped,
        )
        frame = {
            "schema": 1,
            "session": self.recorder.directory.name,
            "sequence": self.seq,
            "stamp_ns": stamp,
            "stamp_clock": "ros_header",
            "stamp_status": "source_zero" if stamp == 0 else "valid",
            "epoch": self.scene.epoch,
            "recorded_utc": datetime.now(timezone.utc).isoformat(),
            "frame_id": msg.header.frame_id,
            "image_topic": topic,
            "image_size": [rgb.shape[1], rgb.shape[0]],
            "model": self.detector.spec["name"],
            "backend": self.detector.backend,
            "map_frame": self.cfg["spatial"]["map_frame"],
            "robot_pose": pose,
            "metrics": metrics,
            "counts": counts,
            "detections": detections,
        }
        if trace:
            trace.context["run"] = f"{self.recorder.directory.name}/{gen}/{self.scene.epoch}"
            trace.link(frame)
        self.prepare_record(frame, msg, rgb)
        snapshot = self.recorder.append(
            frame, self.scene, self.spatial.coverage if self.spatial else None
        )
        if snapshot is not None:
            self.inventory.publish(
                String(data=json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
            )
        if trace:
            frame["trace_clock"] = clock_stamp(quality)
        serial = time.monotonic_ns()
        result_message = String(data=json.dumps(frame, ensure_ascii=False, allow_nan=False))
        publish_start = time.monotonic_ns()
        self.results.publish(result_message)
        end = time.monotonic_ns()
        if trace:
            trace.add("serialization", serial, publish_start)
            trace.add("publish", publish_start, end)
            trace.emit(end, dropped, self.overwrites, self.input_metrics.get("queue_length"), fps)
        self.previous_output = {
            "previous_output_sequence": self.seq,
            "previous_result_publish_ms": (end - publish_start) / 1e6,
        }
        if self.previews.get_subscription_count():
            rendered = preview(rgb, frame)
            encode_start = time.monotonic_ns()
            encoded = jpeg(rendered, self.cfg["jpeg_quality"])
            encoded_at = time.monotonic_ns()
            self.previous_output["previous_preview_encode_ms"] = (encoded_at - encode_start) / 1e6
            self.previews.publish(
                CompressedImage(
                    header=msg.header,
                    format="jpeg",
                    data=encoded,
                )
            )
            if trace:
                trace.preview("jpeg", encode_start, encoded_at)
                trace.preview("preview_publish", encoded_at, time.monotonic_ns())
        if self.seq == 1 or self.seq % 100 == 0:
            self.node.get_logger().info(f"已处理 {self.seq} 帧，{self.detector.backend}，{metrics}")

    def prepare_record(self, frame, msg, rgb):
        """Optional application-specific metadata and snapshots before publishing."""

    def tracking_camera(self, msg):
        return None

    def close(self):
        try:
            snapshot = self.recorder.close(
                self.scene, self.spatial.coverage if self.spatial else None
            )
            if rclpy.ok():
                self.inventory.publish(
                    String(data=json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
                )
                if self.inventory.get_subscription_count():
                    self.inventory.wait_for_all_acked(Duration(seconds=0.5))
        finally:
            self.detector.close()


# 图像中继在 CPU 上压缩收到的 RGB，供另一端以较低带宽订阅。
class Relay:
    def __init__(self, node, cfg):
        self.pub = node.create_publisher(CompressedImage, cfg["relay_topic"], SENSOR_QOS)
        self.quality = cfg["jpeg_quality"]

    def consume(self, msg, topic, gen, arrival, rgb, dropped):
        if self.pub.get_subscription_count():
            self.pub.publish(
                CompressedImage(header=msg.header, format="jpeg", data=jpeg(rgb, self.quality))
            )

    def close(self):
        pass


# ROS 回调只提交最近帧。后台线程按帧率预算解码和推理，收尾时先唤醒再回收线程。
def run_camera(cfg, make_handler, node_name, excluded=(), max_frames=0, stop_event=None):
    from rclpy.signals import SignalHandlerOptions

    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node(node_name)
    stop = stop_event if stop_event is not None else threading.Event()
    old = {s: signal.signal(s, lambda *_: stop.set()) for s in (signal.SIGINT, signal.SIGTERM)}
    slot = Latest()
    handler = worker = None
    errors = []
    try:
        handler = make_handler(node, cfg)
        source = CameraSource(node, cfg, slot.put, excluded)

        def process():
            next_at = 0
            done = stale = 0
            try:
                while not stop.is_set():
                    item = slot.take(next_at)
                    if item is None:
                        return
                    msg, topic, gen, arrival = item
                    if source.generation != gen or time.monotonic() - arrival > cfg["max_age_s"]:
                        stale += 1
                        continue
                    next_at = time.monotonic() + 1 / cfg["max_fps"]
                    try:
                        decode_start = time.monotonic_ns()
                        rgb = rgb_image(msg)
                        decoded = time.monotonic_ns()
                        if isinstance(handler, DetectionService):
                            if publisher.enabled:
                                handler.overwrites = slot.dropped
                                handler.frame_trace = FrameTrace(
                                    handler.seq+1, arrival, decode_start, decoded, handler.detector.sha,
                                    handler.detector.backend, topic, stamp_ns(msg.header),
                                    handler.recorder.directory.name)

                            handler.input_metrics = dict(
                                decode_ms=(decoded - decode_start) / 1e6,
                                queue_wait_ms=(decode_start - round(arrival*1e9)) / 1e6,
                                **slot.metrics(),
                            )
                    except (ValueError, cv2.error) as e:
                        node.get_logger().warning(f"跳过无法解码的帧 {e}", throttle_duration_sec=3)
                        continue
                    handler.consume(msg, topic, gen, arrival, rgb, slot.dropped + stale)
                    done += 1
                    if max_frames and done >= max_frames:
                        stop.set()
            except Exception as exc:
                logging.exception("视觉工作线程退出")
                errors.append(exc)
                stop.set()

        worker = threading.Thread(target=process, name="vision_worker")
        worker.start()
        while rclpy.ok() and not stop.is_set():
            rclpy.spin_once(node, timeout_sec=0.15)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        stop.set()
        slot.close()
        if worker:
            worker.join()
        try:
            if handler:
                handler.close()
        finally:
            node.destroy_node()
            rclpy.try_shutdown()
            for s, previous in old.items():
                signal.signal(s, previous)
    if errors:
        raise RuntimeError("视觉服务停止") from errors[0]
