import argparse
import fcntl
import json
import math
import os
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import cv2
import rclpy
from rcl_interfaces.msg import SetParametersResult
from std_msgs.msg import String
from std_srvs.srv import Trigger

from .live import DetectionService, run_camera
from .patrol_grid import SurveyGrid
from .patrol_log import Journal, SystemStats, logger, utc
from .patrol_motion import PatrolMotion
from .patrol_sensors import PatrolSensors
from .rosio import SCENE_QOS
from .settings import ROOT, atomic_json, config, read_json


# 这一入口把通用图像检测接到独立巡检状态机。巡检目录内的传感器、速度和逐帧日志属于同一趟任务。
class PatrolVision(DetectionService):
    def __init__(self, node, cfg, directory, log, stop, options):
        self.directory, self.log, self.stop, self.options = directory, log, stop, options
        spec = read_json(cfg["manifest"])

        def recorder(_, metadata, interval):
            metadata.update(
                labels=spec["labels"],
                class_order_source=spec.get("class_order_source"),
                host_hash_matched=spec.get("host_hash_matched"),
                tracking_method="calibrated_camera_rotation_and_short_term_class_iou",
            )
            return Journal(directory, metadata, interval, spec["labels"], log)

        super().__init__(node, cfg, recorder)
        self.grid = SurveyGrid(cfg["motion"]["grid_m"], cfg["motion"]["grid_cells"])
        self.previous = options.resume_coverage
        self.inherited_coverage = None
        self.sensors = PatrolSensors(node, cfg["sensors"], self.grid)
        self.motion = PatrolMotion(node, cfg["motion"], self.sensors, options.mode)
        self.stats = SystemStats()
        self.status = node.create_publisher(String, cfg["status_topic"], SCENE_QOS)
        self.performance_pub = node.create_publisher(String, cfg["performance_topic"], 2)
        self.display_log = self.recorder.csv(
            "display_latency.csv", ["stamp_ns", "frame_id", "sim_header_to_tk_submit_ms"]
        )
        self.display_stamps = set()
        self.display_samples = []
        self.display_sub = node.create_subscription(
            String, cfg["display_latency_topic"], self.display_sample, 4
        )
        self.stop_srv = node.create_service(Trigger, "/vision/stop", self.stop_cb)
        self.reason = None
        self.began = time.monotonic()
        self.first_image = None
        self.last_image = -1e9
        self.last_status = -1e9
        self.last_state = None
        self.last_shot = -1e9
        available_slots = max(1, cfg["logging"]["max_snapshots"] - len(spec["labels"]) - 2)
        self.shot_interval = max(
            cfg["logging"]["snapshot_interval_s"], options.duration / available_slots
        )
        self.seen = set()
        self.requested = (cfg["confidence"], cfg["nms_iou"])
        self.frame_thresholds = self.requested
        for k in ("confidence", "nms_iou"):
            node.declare_parameter(k, cfg[k])
        self.parameter_cb = node.add_on_set_parameters_callback(self.parameters)
        self.small_centered = False
        self.closing = False
        self.timer = node.create_timer(0.1, self.tick)
        self.last_disk = 0.0
        self.log.info(
            "模型 %s SHA256=%s 类别来源=%s mode=%s",
            spec["name"],
            self.detector.sha,
            spec.get("class_order_source"),
            options.mode,
        )
        atomic_json(directory / "model.json", spec)
        self.send_status("waiting_for_camera")

    # 动态更新阈值前检查范围，后续按帧保存实际使用的阈值，以便离线复现。
    def parameters(self, params):
        values = dict(zip(("confidence", "nms_iou"), self.requested))
        for p in params:
            if p.name in values:
                if type(p.value) is not float or not math.isfinite(p.value) or not 0 < p.value <= 1:
                    return SetParametersResult(
                        successful=False, reason="阈值必须是 (0,1] 内的浮点数"
                    )
                values[p.name] = p.value
        self.requested = values["confidence"], values["nms_iou"]
        return SetParametersResult(successful=True)

    # 将显示端回报的图像戳与本次已发出的帧匹配，防止用无关画面计算时延。
    def display_sample(self, msg):
        if self.closing or self.recorder.last is None:
            return
        try:
            value = json.loads(msg.data)
            ns = value["stamp_ns"]
            lag = float(value["sim_header_to_tk_submit_ms"])
            if (
                ns not in self.display_stamps
                or not math.isfinite(lag)
                or lag < 0
                or value["frame_id"] != self.recorder.last["frame_id"]
            ):
                return
            self.display_log.writerow([ns, value["frame_id"], lag])
            self.display_samples.append(lag)
        except (TypeError, KeyError, ValueError):
            return

    def send_status(self, state, stopped_verified=None):
        self.status.publish(
            String(
                data=json.dumps(
                    {
                        "run": self.directory.name,
                        "mode": self.options.mode,
                        "state": state,
                        "backend": self.detector.backend,
                        "frames": self.seq,
                        "last_image_age_s": round(time.monotonic() - self.last_image, 3)
                        if self.first_image is not None
                        else None,
                        "control_armed": self.motion.active,
                        "stop_requested": state == "stopped" and self.motion.active,
                        "stopped_verified": stopped_verified,
                        "class_order_source": self.detector.spec.get("class_order_source"),
                        "reason": self.reason,
                        "thresholds": self.requested,
                        "time": utc(),
                    }
                )
            )
        )

    # 记录第一项终止原因并通知运动层停车，随后的反馈单独核实。
    def end(self, reason):
        if not self.reason:
            self.reason = reason
            self.log.log(
                20
                if reason
                in ("time_limit", "operator_stop", "reachable_frontiers_exhausted", "manual_signal")
                else 30,
                "结束原因 %s",
                reason,
            )
            self.motion.halt(reason)
            self.stop.set()

    def stop_cb(self, _, response):
        self.end("operator_stop")
        response.success = True
        response.message = "已请求停止本次巡检"
        return response

    # 巡检调度定时器检查任务期限、输入新鲜度和运动阶段；图像处理走独立的消费路径。
    def tick(self):
        if self.closing or self.stop.is_set():
            return
        now = time.monotonic()
        try:
            if self.previous and self.sensors.poses:
                m = read_json(self.previous / "mission.json")
                with self.sensors.lock:
                    self.grid.restore(self.previous, m, self.sensors.poses[-1])
                    self.sensors.mapped_stamp = None
                self.inherited_coverage = {"run": self.previous.name, "coverage": m["coverage"]}
                self.log.info("已核实停车位姿并接续局部覆盖图 %s", self.previous)
                self.previous = None
            if self.first_image is None and now - self.began >= self.options.wait_input:
                self.end("camera_input_timeout")
                return
            if self.first_image is not None and now - self.first_image >= self.options.duration:
                self.end("time_limit")
                return
            if self.first_image is not None and now - self.last_image > self.options.wait_input:
                self.end("camera_stream_lost")
                return
            self.motion.tick(self.last_image, self.small_centered)
            if self.motion.halt_reason:
                self.end(self.motion.halt_reason)
                return
            if (
                self.options.mode == "auto"
                and self.first_image is not None
                and not self.motion.active
                and now - self.first_image > self.options.wait_input
            ):
                self.end("simulation_guard_or_navigation_preflight_unavailable")
                return
            if self.motion.state != self.last_state or now - self.last_status >= 1:
                self.send_status(self.motion.state)
                if self.motion.state != self.last_state:
                    self.log.info("运动状态 %s", self.motion.state)
                self.last_state, self.last_status = self.motion.state, now
            if now - self.last_disk > 2:
                size = 0
                for path in self.directory.rglob("*"):
                    try:
                        size += path.stat().st_size
                    except FileNotFoundError:
                        pass
                if (
                    size >= self.cfg["logging"]["max_mib"] * 1048576
                    or shutil.disk_usage(self.directory).free < 64 * 1048576
                ):
                    self.end("storage_limit")
                self.last_disk = now
        except Exception:
            self.log.exception("运动或状态回调异常")
            self.end("controller_error")

    def consume(self, msg, topic, gen, arrival, rgb, dropped):
        self.frame_thresholds = self.requested
        self.cfg["confidence"], self.cfg["nms_iou"] = self.frame_thresholds
        super().consume(msg, topic, gen, arrival, rgb, dropped)

    def tracking_camera(self, msg):
        camera = self.sensors.tracking_camera(msg)
        self.track_reference = "odometry_rotation_and_iou" if camera is not None else "image_iou"
        return camera

    # 给曝光时刻的检测追加位姿、控制状态和耗时，诊断时可区分采样延迟与推理耗时。
    def prepare_record(self, f, msg, rgb):
        now = time.monotonic()
        pose, lag = self.sensors.context(msg, f["detections"])
        f["robot_pose_global"] = f["robot_pose"]
        f["robot_pose"] = pose
        f["source_kind"] = "live_robot_camera"
        f["tracking_reference"] = self.track_reference
        if self.options.mode == "auto":
            f["motion"] = {
                "state": self.motion.state,
                "requested_v_w": list(self.motion.desired) if self.motion.active else None,
                "guarded_v_w": list(self.motion.safe)
                if time.monotonic() - self.motion.safe_time < 0.75
                else None,
                "laser_clearance_m": self.sensors.clearance if self.sensors.scans else None,
            }
        self.display_stamps.add(f["stamp_ns"])
        if len(self.display_stamps) > 320:
            self.display_stamps = {
                s for s in self.display_stamps if s >= f["stamp_ns"] - 15_000_000_000
            }
        f["operating_thresholds"] = dict(zip(("confidence", "nms_iou"), self.frame_thresholds))
        f["metrics"].update(
            self.stats.sample(),
            sim_header_to_result_ms=round(lag, 2) if lag is not None else None,
            remote_capture_to_display_wall_ms=None,
        )
        self.recorder.landmarks.update(f)
        names = {d["class"] for d in f["detections"]}
        self.small_centered = any(
            d["class"] == "bottle"
            and 4 < d["bbox_xyxy"][2] - d["bbox_xyxy"][0] < 48
            and abs((d["bbox_xyxy"][2] + d["bbox_xyxy"][0]) / 2 - rgb.shape[1] / 2)
            < rgb.shape[1] * 0.11
            for d in f["detections"]
        )
        if (
            names - self.seen or now - self.last_shot >= self.shot_interval
        ) and self.recorder.snapshots_offered < self.cfg["logging"]["max_snapshots"]:
            self.recorder.snapshot_rgb = rgb
            self.last_shot = now
            self.seen.update(names)
        self.performance_pub.publish(
            String(
                data=json.dumps(
                    {
                        "sequence": f["sequence"],
                        "stamp_ns": f["stamp_ns"],
                        "backend": "npu",
                        **f["metrics"],
                    }
                )
            )
        )
        self.last_image = now
        if self.first_image is None:
            self.first_image = now

    # 关停时短暂处理反馈以核实是否已停车，日志会区分发过零速和见到停车证据。
    def close(self):
        self.closing = True
        self.reason = self.reason or "manual_signal"
        self.motion.halt(self.reason)
        stopped = None
        if self.motion.active:
            stopped = False
            stopping_at = time.monotonic()
            until = stopping_at + 1.2
            next_zero = 0.0
            while rclpy.ok() and time.monotonic() < until:
                if time.monotonic() >= next_zero:
                    self.motion.send()
                    next_zero = time.monotonic() + 0.08
                rclpy.spin_once(self.node, timeout_sec=0.025)
                s = self.sensors
                if (
                    s.poses
                    and s.arrived["odom"] > stopping_at
                    and self.motion.safe_time > stopping_at
                    and time.monotonic() - s.arrived["odom"] < 0.35
                    and time.monotonic() - self.motion.safe_time < 0.35
                ):
                    stopped = (
                        abs(s.poses[-1]["v"]) < 0.025
                        and abs(s.poses[-1]["w"]) < 0.045
                        and max(map(abs, self.motion.safe)) < 0.01
                    )
            if not stopped:
                self.log.warning("未取得停止后的一致里程计和保护输出")
        self.send_status("stopped", stopped)
        self.grid.save(self.directory)
        atomic_json(
            self.directory / "mission.json",
            {
                "started_utc": self.recorder.start,
                "ended_utc": utc(),
                "reason": self.reason,
                "mode": self.options.mode,
                "control_armed": self.motion.active,
                "stopped_verified": stopped,
                "distance_m": self.sensors.distance if self.sensors.poses else None,
                "final_pose": self.sensors.poses[-1] if self.sensors.poses else None,
                "coverage": self.grid.summary(),
                "inherited_coverage": self.inherited_coverage,
                "navigation": "nav2"
                if self.motion.nav
                else "guarded_laser_frontier"
                if self.motion.active
                else None,
                "events": self.motion.events,
                "gazebo_verified": self.motion.gazebo_verified,
                "display_sim_ms": self.display_samples,
                "frames": self.seq,
                "runtime_sdk": self.detector.io,
                "endpoints": dict(self.node.get_topic_names_and_types()),
            },
        )
        super().close()


def main():
    parser = argparse.ArgumentParser(description="Gazebo 真机 NPU 巡检（自动或手动驾驶）")
    parser.add_argument("--config", type=Path, default=ROOT / "config/patrol.json")
    parser.add_argument("--mode", choices=("auto", "manual"), default="manual")
    parser.add_argument("--duration", type=float, default=240)
    parser.add_argument("--wait-input", type=float, default=25)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--resume-coverage", type=Path, help="接续同一仿真里程计下刚停妥的巡检覆盖图"
    )
    a = parser.parse_args()
    if not all(math.isfinite(v) and v > 0 for v in (a.duration, a.wait_input)):
        parser.error("时限必须为有限正数")
    cfg = config(a.config)
    spec = read_json(cfg["manifest"])
    cfg["nms_iou"] = spec.get("nms_iou", cfg["nms_iou"])
    run_base = a.out or cfg["session_root"]
    lock_dir = Path(os.environ.get("XDG_RUNTIME_DIR", str(cfg["session_root"])))
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock = (
        lock_dir / ("robot-vision-patrol-" + os.environ.get("ROS_DOMAIN_ID", "0") + ".lock")
    ).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("本机同一 ROS 域已有巡检进程")
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%z")
    directory = run_base / (stamp + "-" + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    for child in ("snapshots", "videos", "plots"):
        (directory / child).mkdir()
    log = logger(directory)
    print(directory, flush=True)
    started = utc()
    stop = threading.Event()
    cv2.setNumThreads(2)
    try:
        run_camera(
            cfg,
            lambda n, c: PatrolVision(n, c, directory, log, stop, a),
            "indoor_patrol",
            stop_event=stop,
        )
    except Exception as exc:
        log.exception("巡检运行异常")
        path = directory / "mission.json"
        mission = (
            read_json(path)
            if path.exists()
            else {"started_utc": started, "mode": a.mode, "control_armed": False}
        )
        mission.update(ended_utc=utc(), reason="runtime_error", error=str(exc))
        atomic_json(path, mission)
    from .patrol_report import make_report

    summary = make_report(directory)
    print(
        json.dumps(
            {"run": str(directory), "reason": summary["reason"], "frames": summary["frames"]},
            ensure_ascii=False,
        ),
        flush=True,
    )
    return (
        0
        if summary["frames"]
        and summary["reason"]
        in ("time_limit", "operator_stop", "manual_signal", "reachable_frontiers_exhausted")
        else 2
    )


if __name__ == "__main__":
    sys.exit(main())
