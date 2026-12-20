#!/usr/bin/env python3
"""Low-bandwidth ROS 2 observer. No actuator publishers, action clients or service calls."""

import argparse
import base64
import collections
import heapq
import json
import math
import os
import re
import struct
import sys
import tempfile
import time
import uuid
from pathlib import Path

import yaml
from business_rules import BusinessRules
from subscriptions import Policy, limited

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from metrics import quantiles

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from robotscope.clock_quality import Quality, Simulation, stamp, latency
from robotscope.tracing import publisher, new_id

SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
SENSORS = {"/scan", "/odom", "/imu", "/clock", "/tf", "/exploration/imu_odom"}
VISUAL = {"/vision/performance", "/robot_vision/results", "/exploration/semantic_detections"}
TYPES = {
    "/scan": "sensor_msgs/msg/LaserScan",
    "/odom": "nav_msgs/msg/Odometry",
    "/pose": "geometry_msgs/msg/PoseWithCovarianceStamped",
    "/exploration/imu_odom": "nav_msgs/msg/Odometry",
    "/imu": "sensor_msgs/msg/Imu",
    "/clock": "rosgraph_msgs/msg/Clock",
    "/tf": "tf2_msgs/msg/TFMessage",
    "/tf_static": "tf2_msgs/msg/TFMessage",
    "/rosout": "rcl_interfaces/msg/Log",
    **{
        topic: "std_msgs/msg/String" for topic in VISUAL | {"/vision/status", "/exploration/status"}
    },
}


BUSINESS_TYPES = {
    "/cmd_vel": "geometry_msgs/msg/Twist",
    "/sim/cmd_vel_safe": "geometry_msgs/msg/Twist",
    "/exploration/target": "geometry_msgs/msg/PoseStamped",
    "/exploration/global_path": "nav_msgs/msg/Path",
    "/exploration/trajectory": "nav_msgs/msg/Path",
    "/exploration/map": "nav_msgs/msg/OccupancyGrid",
    "/joint_states": "sensor_msgs/msg/JointState",
}


# 每字节高两位是未知、空闲或占据，低六位存连续格数减一。仅作显示，禁止回送规划。
_CELL_COLORS = bytes(1 if x == 0 else 2 if x == 100 else 0 for x in range(256))
_RUNS = re.compile(rb"(.)\1{0,63}", re.DOTALL)


def grid_preview(msg):
    info, frame = msg.info, msg.header.frame_id
    w, h = info.width, info.height
    p, q = info.origin.position, info.origin.orientation
    if (not frame or min(w, h) < 1 or w * h != len(msg.data)
            or not all(map(math.isfinite, (p.x, p.y, info.resolution))) or info.resolution <= 0
            or not abs(q.x) + abs(q.y) < 1e-4 or not abs(q.z*q.z + q.w*q.w - 1) < .001):
        raise ValueError("invalid occupancy grid geometry")
    # 限定单帧内存、运行时间和带宽。大地图仍有轨迹、规划和原始 RViz 接口。
    if w > 512 or h > 512:
        return None
    runs = bytearray()
    for run in _RUNS.finditer(bytes(msg.data).translate(_CELL_COLORS)):
        if len(runs) >= 12 * 1024:
            return None
        runs.append((run[1][0] << 6) | (run.end() - run.start() - 1))
    return dict(frame=frame, width=w, height=h, resolution=info.resolution,
                origin=[p.x, p.y, math.atan2(2*q.w*q.z, 1-2*q.z*q.z)],
                rle=base64.b64encode(runs).decode("ascii"))


# Keep the wire limit unchanged. Bound the geometry pass separately from CDR validation.
_PREVIEW_SEGMENTS = 96
_CANDIDATES = 16 * _PREVIEW_SEGMENTS


def path_points(xy):
    """Split the segment with the largest deviation first, preserving turns and reversals."""
    if len(xy) <= _PREVIEW_SEGMENTS + 1:
        return xy
    pending = []

    def split(a, b):
        x, y = xy[a]
        dx, dy = xy[b][0]-x, xy[b][1]-y
        span = dx*dx + dy*dy
        # Sub-millimetre deviations are immaterial to the display. Measure to
        # the finite segment so travelling out and back on one line is retained.
        largest = 1e-6
        pivot = None
        for i in range(a+1, b):
            u, v = xy[i][0]-x, xy[i][1]-y
            dot = u*dx + v*dy
            if dot >= span:
                u, v = u-dx, v-dy
            elif dot > 0:
                scale = dot/span
                u, v = u-scale*dx, v-scale*dy
            error = u*u + v*v
            if error > largest:
                largest, pivot = error, i
        if pivot is not None:
            heapq.heappush(pending, (-largest, pivot, a, b))

    last = len(xy)-1
    split(0, last)
    if not pending:
        # Keep the existing regular spacing for straight segments.
        stride = math.ceil(len(xy) / _PREVIEW_SEGMENTS)
        return xy[::stride] + ([xy[-1]] if last % stride else [])
    keep = [0, last]
    while pending and len(keep) <= _PREVIEW_SEGMENTS:
        _, i, a, b = heapq.heappop(pending)
        keep.append(i)
        split(a, i)
        split(i, b)
    return [xy[i] for i in sorted(keep)]


def trajectory_preview(raw, cache=None):
    """Decode the Humble Fast DDS CDR1 nav_msgs/Path for display only."""
    # rclpy normally constructs every nested PoseStamped before the callback.
    # Retain a bounded set of candidates while validating every pose.
    if len(raw) < 24 or len(raw) > 16 * 1024 * 1024 or raw[:2] not in (b"\0\0", b"\0\1"):
        raise ValueError("invalid trajectory size or CDR encoding")
    endian = "<" if raw[1] else ">"
    header, length, coords = (struct.Struct(endian + fmt) for fmt in ("iII", "I", "dd"))
    data = memoryview(raw)[4:]  # CDR alignment starts after the encapsulation.

    def read_header(pos):
        if pos + header.size > len(data):
            raise ValueError("truncated path header")
        sec, ns, size = header.unpack_from(data, pos)
        pos += header.size
        end = pos + size
        if not 1 <= size <= 1024 or ns >= 10**9 or end > len(data) or data[end - 1]:
            raise ValueError("invalid path header")
        return end, data[pos:end - 1], sec * 10**9 + ns

    pos, name, stamp_ns = read_header(0)
    frame = bytes(name).decode("utf-8")
    pos = (pos + 3) & ~3
    if not frame or "\0" in frame or pos + length.size > len(data):
        raise ValueError("invalid path frame")
    count, = length.unpack_from(data, pos)
    pos += length.size
    if count > 100_000 or count * 69 > len(data) - pos:
        raise ValueError("invalid path size")
    xy = []
    stride = max(1, math.ceil(count / _CANDIDATES))
    for i in range(count):
        pos, child, _ = read_header(pos)
        pos = (pos + 7) & ~7
        if pos + 7 * 8 > len(data) or (child and child != name):
            raise ValueError("invalid path pose or frame")
        x, y = coords.unpack_from(data, pos)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("invalid path coordinates")
        if i % stride == 0 or i == count - 1:
            xy.append([x, y])
        pos += 7 * 8
    if pos != len(data):
        raise ValueError("trailing path data")
    # A parked controller republishes the same path with fresh headers. Reuse
    # only the geometry, after verifying every header and coordinate above.
    if cache and xy == cache[0]:
        points = cache[1]
    else:
        points = path_points(xy)
        if cache is not None:
            cache[:] = [xy, points]
    return stamp_ns, dict(frame=frame, count=count, xy=points)


class Observer:
    def __init__(
        self, timeout, rules=(), camera_topics=(), compact_callbacks=False, remote_stats=False
    ):
        self.timeout = timeout
        self.remote_stats = remote_stats
        self.callback_ns = collections.Counter()
        self.compact_callbacks = compact_callbacks
        self.camera_topics = set(camera_topics)
        self.business_rules = BusinessRules(rules)
        self.adapter_id = uuid.uuid4().hex
        self.arrivals = collections.defaultdict(lambda: collections.deque(maxlen=32))
        self.watched = {}
        self.received = collections.Counter()
        self.headers = {}
        self.dds_lost = {}
        self.dds_delta = collections.Counter()
        self.decode_errors = {}
        self.scan = None
        self.timed_out = set()
        self.values = {}
        self.trajectory_cache = []
        self.vision = {}
        self.vision_sources = {}
        self.latencies = collections.defaultdict(lambda: collections.deque(maxlen=120))
        self.events = collections.deque(maxlen=64)
        self.serial = 0
        self.quality = Quality()
        self.sim = Simulation()
        self.header_clock = "unknown"
        self.details = {}
        self.last_sequence = {}
        self.link = None
        self.transition_epoch = None
        self.transition_sequence = 0

    def log(self, kind, level, detail):
        self.serial += 1
        self.events.append(
            dict(
                n=self.serial,
                type=kind,
                level=level,
                detail=str(detail)[:600],
                wall_ms=time.time_ns() // 1_000_000,
            )
        )

    def lost(self, topic, event):
        # DDS can report one event per lost message. Keep exact middleware
        # counters without pushing task transitions out of the event ring.
        self.dds_lost[topic] = int(event.total_count)
        self.dds_delta[topic] += int(event.total_count_change)

    def accept(self, topic, msg, now):
        start = time.monotonic_ns()
        arrival = stamp(self.quality) if topic in VISUAL else None
        self.link = None
        self._accept(topic, msg, now)
        end = time.monotonic_ns()
        self.callback_ns[topic] += end - start
        times = self.arrivals[topic]
        interval = (times[-1] - times[-2]) * 1000 if len(times) > 1 else None
        jitter = (
            interval - (times[-1] - times[0]) * 1000 / (len(times) - 1) if len(times) > 2 else None
        )
        details = dict(
            callback_ms=(end - start) / 1e6,
            jitter_ms=jitter,
            data_age_ms=None,
            callback_wait_ms=None,
            backlog=None,
            sequence_gap=None,
            prepare_to_callback_ms=None,
            delay_method="Latency unavailable",
            error_ms=None,
        )
        if topic == "/clock":
            self.sim.update(self.values[topic], now)
        if topic in self.headers and self.header_clock == "simulation":
            details["data_age_ms"] = self.sim.age(self.headers[topic][1][-1], now, self.timeout)
        trace = parent = None
        if self.link:
            obj = self.link
            trace = obj.get("trace_id")
            parent = obj.get("parent_span_id")
            if not (
                isinstance(trace, str)
                and len(trace) == 32
                and isinstance(parent, str)
                and len(parent) == 32
            ):
                trace = parent = None
            if trace and isinstance(obj.get("trace_clock"), dict):
                try:
                    result = latency(obj["trace_clock"], arrival)
                    details.update(
                        prepare_to_callback_ms=result["ms"],
                        prepare_ns=obj["trace_clock"]["mono"],
                        delay_method=result["method"],
                        error_ms=result["error_ms"],
                    )
                except (KeyError, TypeError, ValueError, OverflowError):
                    details["delay_method"] = "invalid source clock"
            seq = obj.get("sequence")
            key = (obj.get("session"), obj.get("epoch"))
            if type(seq) is int and 0 <= seq < 2**63 and key[0]:
                oldkey, last = self.last_sequence.get(topic, (None, None))
                if key == oldkey and last is not None:
                    if seq > last:
                        details["sequence_gap"] = seq - last - 1
                    else:
                        details["out_of_order"] = True
                if not details.get("out_of_order"):
                    self.last_sequence[topic] = (key, seq)
        self.details[topic] = details
        self.link = None
        if publisher.enabled:
            if (
                self.compact_callbacks
                and not trace
                and (topic in SENSORS or topic == "/joint_states")
            ):
                publisher.callback(
                    topic,
                    self.received[topic],
                    start,
                    end,
                    interval,
                    jitter,
                    details["data_age_ms"],
                    self.header_clock,
                )
                return
            attrs = dict(details, topic=topic, interval_ms=interval, header_clock=self.header_clock)
            publisher.record(
                trace or new_id(),
                "ros",
                "callback",
                self.received[topic],
                start,
                end,
                attrs,
                parent,
            )

    def _accept(self, topic, msg, now):
        if self.arrivals[topic] and now - self.arrivals[topic][-1] > self.timeout:
            self.arrivals[topic].clear()
            self.headers.pop(topic, None)
            self.latencies.pop(topic, None)
        self.arrivals[topic].append(now)
        self.received[topic] += 1
        header = getattr(msg, "header", None)
        stamp = getattr(header, "stamp", None)
        if stamp is not None:
            self.header(topic, stamp.sec * 1000000000 + stamp.nanosec, header.frame_id)
        if topic in self.timed_out:
            self.timed_out.remove(topic)
            self.log("sensor_restored", "INFO", topic)
        try:
            self.message(topic, msg)
            self.decode_errors.pop(topic, None)
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OverflowError,
            yaml.YAMLError,
        ) as e:
            error = str(e)[:300]
            self.values.pop(topic, None)
            self.vision.pop(topic, None)
            self.latencies.pop(topic, None)
            self.headers.pop(topic, None)
            self.business_rules.observe(topic, {}, now, None, self.log)
            if topic == "/scan":
                self.scan = None
            if self.decode_errors.get(topic) != error:
                self.log("ros_decode_error", "WARN", topic + " " + error)
            self.decode_errors[topic] = error

    def header(self, topic, stamp, frame):
        if not isinstance(stamp, int) or stamp < 0:
            return
        frame = str(frame or "")[:160]
        last_frame, stamps = self.headers.get(topic, (None, None))
        if frame != last_frame or stamps is None or stamps and stamp <= stamps[-1]:
            stamps = collections.deque(maxlen=32)
        stamps.append(stamp)
        self.headers[topic] = frame, stamps

    def message(self, topic, msg):
        if topic in VISUAL or topic in {"/vision/status", "/exploration/status"}:
            if len(msg.data) > 512 * 1024:
                raise ValueError("message exceeds observation limit")
            d = (
                yaml.load(msg.data, Loader=SAFE_LOADER)
                if topic == "/exploration/status"
                else json.loads(msg.data)
            )
            if not isinstance(d, dict):
                raise ValueError("expected a mapping")
            if topic in VISUAL:
                metrics = d.get("metrics", d)
                fields = {
                    k: v
                    for k, v in metrics.items()
                    if isinstance(v, (float, int)) and math.isfinite(v)
                }
                if isinstance(d.get("detections"), list):
                    fields["detection_count"] = len(d["detections"])
                source = (
                    d.get("session", d.get("mission_id")),
                    d.get("model"),
                    d.get("backend"),
                    d.get("epoch", d.get("segment")),
                )
                if source != self.vision_sources.get(topic):
                    self.vision_sources[topic] = source
                    times = self.arrivals[topic]
                    if times:
                        self.arrivals[topic] = collections.deque([times[-1]], maxlen=32)
                    self.headers.pop(topic, None)
                    self.latencies.pop(topic, None)
                if topic == "/exploration/semantic_detections" and "detection_fps" not in metrics:
                    # 老版相机未上报完成率。只估计本地收到的结果频率，并显式记录来源。
                    times = self.arrivals[topic]
                    if len(times) > 1 and times[-1] > times[0]:
                        fields["detection_fps"] = (len(times) - 1) / (times[-1] - times[0])
                        fields["fps_source"] = "observer"
                self.header(topic, d.get("stamp_ns"), d.get("frame_id") or d.get("optical_frame"))
                for key in ("image_topic", "frame_id", "model", "backend", "session", "mission_id"):
                    if isinstance(d.get(key), str):
                        fields[key] = d[key][:160]
                if isinstance(d.get("image_size"), list):
                    fields["image_size"] = d["image_size"][:2]
                latency = fields.get("inference_ms")
                if latency is not None:
                    window = self.latencies[topic]
                    window.append(latency)
                    if not self.remote_stats:
                        for p, v in quantiles(sorted(window)).items():
                            fields[f"inference_p{p}_ms"] = v
                        fields["inference_samples"] = len(window)
                self.business_rules.observe(
                    topic, fields, self.arrivals[topic][-1], source, self.log
                )
                self.link = d
                self.vision[topic] = fields
                return
            previous = self.values.get(topic, {})
            fields = {
                k: d[k]
                for k in (
                    "state",
                    "previous_state",
                    "reason",
                    "last_error",
                    "plan_attempts",
                    "decision_episode",
                    "current_node",
                    "active_path_id",
                    "last_scan_pose_x",
                    "last_scan_pose_y",
                    "last_scan_pose_yaw",
                    "last_scan_stamp",
                    "fixed_frame",
                    "current_motion",
                    "archive_state",
                    "visual_stations_completed",
                    "visual_stations_skipped",
                    "visual_stations_queued",
                    "visual_turning",
                    "visual_turn_percent",
                    "map_source",
                    "map_revision",
                    "slam_corrections",
                    "transition_epoch",
                    "completed_paths",
                    "elapsed_sim_s",
                    "plans",
                    "planning_failures",
                    "planning_successes",
                    "last_plan_ms",
                    "control_period_ms",
                    "deadline_miss",
                    "input_ready",
                    "input_reason",
                    "home_error_m",
                    "stop_requested",
                    "stopped_verified",
                    "stop_feedback",
                    "commands_published",
                    "control_armed",
                    "distance_m",
                )
                if k in d
                and (
                    d[k] is None
                    or isinstance(d[k], (str, bool, int))
                    or isinstance(d[k], float)
                    and math.isfinite(d[k])
                )
            }
            if isinstance(d.get("commands_published"), int):
                tick = self.arrivals[topic][-1]
                prev_tick = previous.get("arrival_s")
                before = previous.get("commands_published")
                if (
                    prev_tick is not None
                    and tick > prev_tick
                    and before is not None
                    and d["commands_published"] >= before
                ):
                    fields["command_hz"] = (d["commands_published"] - before) / (tick - prev_tick)
                fields["arrival_s"] = tick
            if topic == "/exploration/status" and isinstance(d.get("transitions"), list):
                if d.get("transition_epoch") != self.transition_epoch:
                    self.transition_epoch = d.get("transition_epoch")
                    self.transition_sequence = 0
                for sequence, source_ns, old, new in d["transitions"][-32:]:
                    if sequence <= self.transition_sequence:
                        continue
                    if sequence > self.transition_sequence + 1:
                        self.log("transition_gap", "WARN", f"missing transitions before {sequence}")
                    error = new in ("ERROR", "EMERGENCY_STOP")
                    self.log(
                        "task_error" if error else "task_transition",
                        "WARN" if error else "INFO",
                        f"{topic} {old} → {new} · seq={sequence} · source_mono_ns={source_ns}",
                    )
                    self.transition_sequence = sequence
            elif fields.get("state") != previous.get("state"):
                self.log(
                    "task_error"
                    if d.get("state") in ("ERROR", "EMERGENCY_STOP")
                    else "task_transition",
                    "WARN" if d.get("state") in ("ERROR", "EMERGENCY_STOP") else "INFO",
                    f"{topic} {previous.get('state')} → {d.get('state')} {d.get('reason', '')}",
                )
            if (
                d.get("stop_requested")
                and d.get("stopped_verified") is False
                and previous.get("stopped_verified") is not False
            ):
                self.log("stop_feedback_missing", "WARN", topic + " stop verification failed")
            self.values[topic] = fields
        elif topic == "/imu":
            self.values[topic] = {
                k: [getattr(getattr(msg, k), axis) for axis in "xyz"]
                for k in ("linear_acceleration", "angular_velocity")
            }
        elif topic in ("/cmd_vel", "/sim/cmd_vel_safe"):
            self.values[topic] = dict(linear=msg.linear.x, angular=msg.angular.z)
        elif topic == "/joint_states":
            self.values[topic] = dict(
                names=list(msg.name[:24]),
                positions=list(msg.position[:24]),
                velocities=list(msg.velocity[:24]),
            )
        elif topic == "/exploration/map":
            preview = grid_preview(msg)
            if preview is None:
                self.values.pop(topic, None)
            else:
                self.values[topic] = preview
        elif topic == "/exploration/trajectory" and isinstance(msg, bytes):
            stamp_ns, preview = trajectory_preview(msg, self.trajectory_cache)
            self.header(topic, stamp_ns, preview["frame"])
            self.values[topic] = preview
        elif topic in ("/exploration/global_path", "/exploration/trajectory"):
            poses = msg.poses
            stride = max(1, math.ceil(len(poses) / _CANDIDATES))
            selected = list(poses[::stride])
            if poses and (len(poses) - 1) % stride:
                selected.append(poses[-1])
            xy = []
            for p in selected:
                x, y = p.pose.position.x, p.pose.position.y
                if (not msg.header.frame_id or p.header.frame_id not in ("", msg.header.frame_id)
                        or not math.isfinite(x) or not math.isfinite(y)):
                    raise ValueError("invalid path frame or coordinates")
                xy.append([x, y])
            self.values[topic] = dict(frame=msg.header.frame_id, count=len(poses), xy=path_points(xy))
        elif topic == "/exploration/target":
            self.values[topic] = dict(
                frame=msg.header.frame_id, x=msg.pose.position.x, y=msg.pose.position.y
            )
        elif topic == "/scan":
            self.scan = msg if 0 < len(msg.ranges) <= 32768 else None
        elif topic == "/clock":
            ns = msg.clock.sec * 1_000_000_000 + msg.clock.nanosec
            if ns < self.values.get(topic, ns):
                self.log("clock_rewind", "WARN", str(ns))
            self.values[topic] = ns
        elif topic == "/pose":
            # SLAM Toolbox 的成功匹配位姿，不含速度，不能伪装成轮式里程计。
            p, q = msg.pose.pose.position, msg.pose.pose.orientation
            stamp = msg.header.stamp
            cov = msg.pose.covariance
            if (msg.header.frame_id != "map" or stamp.sec < 0 or not 0 <= stamp.nanosec < 10**9
                    or not (stamp.sec or stamp.nanosec) or not all(map(math.isfinite, (p.x, p.y, p.z)))
                    or not abs(q.x) + abs(q.y) < 1e-4 or not abs(q.z*q.z + q.w*q.w - 1) < .001
                    or len(cov) != 36 or any(not 0 <= cov[i] <= 1 for i in (0, 7, 35))):
                raise ValueError("invalid SLAM pose, frame, stamp or covariance")
            self.values[topic] = dict(frame=msg.header.frame_id, x=p.x, y=p.y,
                                      yaw=math.atan2(2*q.w*q.z, 1-2*q.z*q.z))
        elif topic in ("/odom", "/exploration/imu_odom"):
            p, v = msg.pose.pose.position, msg.twist.twist
            pose = dict(x=p.x, y=p.y, linear=v.linear.x, angular=v.angular.z)
            if not all(math.isfinite(value) for value in pose.values()):
                self.values[topic] = None
                raise ValueError("non-finite odometry")
            q = getattr(msg.pose.pose, "orientation", None)
            if q and all(math.isfinite(n) for n in (q.x, q.y, q.z, q.w)):
                pose["yaw"] = math.atan2(
                    2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)
                )
            pose["frame"] = msg.header.frame_id
            self.values[topic] = pose
        elif topic in ("/tf", "/tf_static"):
            self.values[topic] = [
                [t.header.frame_id, t.child_frame_id] for t in msg.transforms[:32]
            ]
        elif topic == "/rosout":
            level = {10: "DEBUG", 20: "INFO", 30: "WARN", 40: "ERROR", 50: "FATAL"}.get(
                msg.level, "INFO"
            )
            inference = msg.level >= 40 and any(
                s in msg.msg.lower() for s in ("npu", "rknn", "推理")
            )
            self.log("inference_error" if inference else "rosout", level, f"{msg.name} {msg.msg}")

    def snapshot(self, now):
        for topic, delta in self.dds_delta.items():
            self.log(
                "dds_message_lost",
                "WARN",
                f"{topic} · middleware total={self.dds_lost[topic]} delta={delta}",
            )
        self.dds_delta.clear()
        rates = {}
        for topic, start in self.watched.items():
            times = self.arrivals[topic]
            age = now - (times[-1] if times else start)
            continuous = (
                topic in self.camera_topics
                or topic in SENSORS or topic == "/pose"
                or (topic in ("/robot_vision/results", "/vision/performance") and bool(times))
            )
            if continuous and age > self.timeout and topic not in self.timed_out:
                self.log(
                    "sensor_timeout"
                    if topic in SENSORS or topic == "/pose" or topic in self.camera_topics
                    else "vision_result_timeout",
                    "WARN",
                    topic,
                )
                self.timed_out.add(topic)
            span = times[-1] - times[0] if len(times) > 1 else 0
            frame, stamps = self.headers.get(topic, (None, []))
            rates[topic] = dict(
                **self.details.get(topic, {}),
                decode_error=self.decode_errors.get(topic),
                source_stamp_ns=str(stamps[-1]) if stamps else None,
                frame=frame,
                continuous=continuous,
                header_hz=(len(stamps) - 1) * 1e9 / (stamps[-1] - stamps[0])
                if len(stamps) > 1 and age <= self.timeout
                else None,
                dds_reported_lost=self.dds_lost.get(topic),
                hz=(len(times) - 1) / span if span and age <= self.timeout else None,
                interval_ms=(times[-1] - times[-2]) * 1000 if len(times) > 1 else None,
                age_s=round(age, 3),
                received=self.received[topic],
                processing_ms_total=self.callback_ns[topic] / 1e6,
                last_rx_mono_ms=round(times[-1] * 1000) if times else None,
                timeout=topic in self.timed_out,
            )
        scan = None
        msg = self.scan
        if msg is not None and "/scan" not in self.timed_out:
            points = []
            stride = max(1, math.ceil(len(msg.ranges) / 96))
            for i in range(0, len(msg.ranges), stride):
                r, angle = msg.ranges[i], msg.angle_min + i * msg.angle_increment
                if (
                    math.isfinite(r)
                    and math.isfinite(angle)
                    and msg.range_min <= r <= msg.range_max
                ):
                    points.append([round(r * math.cos(angle), 3), round(r * math.sin(angle), 3)])
            scan = dict(points=points, frame=msg.header.frame_id, beams=len(msg.ranges))
        return dict(
            clock_quality=dict(
                **self.quality.snapshot(),
                header_domain=self.header_clock,
                simulation="stale"
                if self.sim.at is not None and now - self.sim.at > self.timeout
                else self.sim.state,
            ),
            rules=self.business_rules.rules,
            timeout_s=self.timeout,
            domain=os.environ.get("ROS_DOMAIN_ID", "0"),
            scan=scan,
            adapter_id=self.adapter_id,
            mono_ms=int(now * 1000),
            rates=rates,
            values={k: v for k, v in self.values.items() if not rates.get(k, {}).get("timeout")},
            vision={
                k: dict(v, inference_window_ms=list(self.latencies[k]))
                if self.remote_stats and k in self.latencies
                else v
                for k, v in self.vision.items()
            },
            events=list(self.events),
        )


def atomic_snapshot(path, data):
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, delete=False, encoding="utf-8"
    ) as f:
        name = f.name
        try:
            f.write(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
            f.flush()
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)


def main():
    import rclpy
    from rclpy.action.graph import get_action_names_and_types
    from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from rosidl_runtime_py.utilities import get_message

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--subscriptions", type=Path, help="topic/QoS JSON, reloaded on replacement")
    p.add_argument(
        "--agent-status", type=Path, help="pause nonessential subscriptions under pressure"
    )
    p.add_argument(
        "--remote-stats",
        action="store_true",
        help="send bounded inference window for Server quantiles",
    )
    p.add_argument("--timeout", type=float, default=2)
    p.add_argument(
        "--compact-callbacks",
        action="store_true",
        help="无损压缩传感器回调字段，需要支持紧凑回调批次的 RobotScope 服务端",
    )
    p.add_argument(
        "--rules",
        type=Path,
        help="local JSON array of workload-calibrated sustained business alert rules",
    )
    p.add_argument(
        "--business-topics",
        action="store_true",
        help="observe low-bandwidth control, plan, goal and joint messages",
    )
    p.add_argument(
        "--camera-topic",
        action="append",
        default=[],
        help="opt in to direct Image/CompressedImage arrival and header measurements on this topic (max two)",
    )
    p.add_argument("--header-clock", choices=["unknown", "simulation"], default="unknown")
    args, ros_args = p.parse_known_args()
    if len(args.camera_topic) > 2 or any(
        not t.startswith("/") or len(t) > 200 for t in args.camera_topic
    ):
        p.error("--camera-topic requires up to two absolute topic names")
    cameras = set(args.camera_topic)
    observed_types = {**TYPES, **(BUSINESS_TYPES if args.business_topics else {})}
    known = set(observed_types) | cameras
    try:
        policy = Policy(args.subscriptions, known)
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    restricted = limited(args.agent_status)
    version = args.subscriptions.stat().st_mtime_ns if args.subscriptions else None
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        p.error("timeout must be positive")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rclpy.init(args=ros_args)
    node = rclpy.create_node(
        "robotscope_observer", enable_rosout=False, start_parameter_services=False
    )
    rules = []
    if args.rules:
        if args.rules.stat().st_size > 65536:
            p.error("rules file exceeds 64 KiB")
        rules = json.loads(args.rules.read_text())
    observer = Observer(args.timeout, rules, cameras, args.compact_callbacks, args.remote_stats)
    observer.header_clock = args.header_clock
    observer.quality.start()
    subs, previous = {}, {}
    graph = {}
    incompatible = set()

    def describe(endpoint):
        q = endpoint.qos_profile
        return dict(
            node=(endpoint.node_namespace.rstrip("/") + "/" + endpoint.node_name),
            reliability=q.reliability.name,
            durability=q.durability.name,
            history=q.history.name,
            depth=q.depth,
        )

    def drop(name):
        node.destroy_subscription(subs.pop(name))
        observer.timed_out.discard(name)
        for store in (
            observer.watched,
            observer.arrivals,
            observer.values,
            observer.vision,
            observer.headers,
            observer.latencies,
            observer.details,
            observer.dds_lost,
            observer.decode_errors,
            observer.last_sequence,
        ):
            store.pop(name, None)
        if name == "/scan":
            observer.scan = None

    def discover():
        started = time.monotonic()
        topics = {}
        names = node.get_topic_names_and_types()
        names.sort(key=lambda item: (item[0] not in policy.allow, item[0]))
        for name, types in names[:128]:
            if (policy.selected or restricted) and not policy.enabled(name, restricted):
                continue
            pubs = node.get_publishers_info_by_topic(name)
            sinks = node.get_subscriptions_info_by_topic(name)
            info = dict(
                types=types,
                publishers=[describe(e) for e in pubs[:8]],
                subscribers=[describe(e) for e in sinks[:8]],
                publisher_count=len(pubs),
                subscriber_count=len(sinks),
            )
            mismatch = {
                (a["node"], b["node"])
                for a in info["publishers"]
                for b in info["subscribers"]
                if (a["reliability"] == "BEST_EFFORT" and b["reliability"] == "RELIABLE")
                or (a["durability"] == "VOLATILE" and b["durability"] == "TRANSIENT_LOCAL")
            }
            if mismatch and name not in incompatible:
                observer.log("qos_incompatible", "WARN", name + " · " + str(sorted(mismatch))[:360])
                incompatible.add(name)
            elif not mismatch and name in incompatible:
                observer.log(
                    "qos_pair_changed",
                    "INFO",
                    name + " · original incompatible pair no longer observed",
                )
                incompatible.remove(name)
            signature = (
                tuple(sorted(bytes(e.endpoint_gid) for e in pubs)),
                tuple(sorted(bytes(e.endpoint_gid) for e in sinks)),
            )
            if name in previous and previous[name] != signature:
                observer.log("endpoints_changed", "INFO", name)
            previous[name] = signature
            topics[name] = info
            message_type = observed_types.get(name)
            if name in cameras:
                message_type = next(
                    (
                        t
                        for t in types
                        if t in ("sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage")
                    ),
                    None,
                )
            if not policy.enabled(name, restricted):
                continue
            if name in subs and (not message_type or message_type not in types):
                drop(name)
            if message_type and message_type in types and pubs and name not in subs:
                spec = policy.topics.get(name, {})
                durability = (
                    DurabilityPolicy.TRANSIENT_LOCAL
                    if name in ("/tf_static", "/exploration/status", "/vision/status")
                    and all(
                        e.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL for e in pubs
                    )
                    else DurabilityPolicy.VOLATILE
                )
                qos = QoSProfile(
                    depth=spec.get("depth", 1 if name in cameras else 8),
                    reliability=ReliabilityPolicy.RELIABLE
                    if spec.get("reliability") == "reliable"
                    else ReliabilityPolicy.BEST_EFFORT,
                    durability={
                        "transient_local": DurabilityPolicy.TRANSIENT_LOCAL,
                        "volatile": DurabilityPolicy.VOLATILE,
                    }.get(spec.get("durability"), durability),
                )
                from rclpy.qos_event import SubscriptionEventCallbacks, UnsupportedEventTypeError

                def receive(msg, topic=name):
                    observer.accept(topic, msg, time.monotonic())

                def lost(event, topic=name):
                    observer.lost(topic, event)

                msg_type = get_message(message_type)
                raw_path = (name == "/exploration/trajectory"
                            and os.getenv("ROS_DISTRO") == "humble"
                            and os.getenv("RMW_IMPLEMENTATION") == "rmw_fastrtps_cpp")
                try:
                    subs[name] = node.create_subscription(
                        msg_type,
                        name,
                        receive,
                        qos,
                        raw=raw_path,
                        event_callbacks=SubscriptionEventCallbacks(message_lost=lost),
                    )
                    observer.dds_lost[name] = 0
                except UnsupportedEventTypeError:
                    subs[name] = node.create_subscription(msg_type, name, receive, qos, raw=raw_path)
                observer.watched[name] = time.monotonic()
        for name in previous.keys() - topics.keys():
            observer.log("endpoints_changed", "INFO", name + " removed")
            del previous[name]
            incompatible.discard(name)
        return dict(
            nodes=[
                ns.rstrip("/") + "/" + n for n, ns in node.get_node_names_and_namespaces()[:128]
            ],
            topics=topics,
            services=[]
            if policy.selected or restricted
            else node.get_service_names_and_types()[:128],
            actions=[] if policy.selected or restricted else get_action_names_and_types(node)[:64],
            topic_count=len(names),
            selected=policy.selected or restricted,
            sampled_mono_ms=int(started * 1000),
            scan_ms=(time.monotonic() - started) * 1000,
        )

    # Keep the same executor across callbacks. rclpy.spin_once(node)
    # otherwise adds and removes the node for every single message.
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        next_graph = next_write = 0
        warmup = iter((0.7, 2.5, 3.0))
        while rclpy.ok():
            executor.spin_once(timeout_sec=max(0.0, min(next_graph, next_write) - time.monotonic()))
            now = time.monotonic()
            if now >= next_write:
                current = limited(args.agent_status)
                changed = False
                if args.subscriptions:
                    try:
                        stamp_ns = args.subscriptions.stat().st_mtime_ns
                        if stamp_ns != version:
                            policy = Policy(args.subscriptions, known)
                            version = stamp_ns
                            changed = True
                    except (OSError, ValueError) as exc:
                        observer.log("subscription_error", "WARN", str(exc))
                if changed or current != restricted:
                    restricted = current
                    for name in list(subs):
                        if changed or not policy.enabled(name, restricted):
                            drop(name)
                    next_graph = 0
            if now >= next_graph:
                try:
                    graph = discover()
                except (RuntimeError, ValueError, ImportError) as e:
                    observer.log("graph_error", "WARN", str(e))
                    graph = {}
                # DDS endpoint GUIDs can arrive before their node names.
                # Cover late publishers during startup, then use the slow cache.
                next_graph = now + min(policy.graph, next(warmup, policy.graph))
            if now >= next_write:
                try:
                    atomic_snapshot(
                        args.output,
                        dict(
                            graph=graph,
                            subscription_count=len(subs),
                            limited=restricted,
                            **observer.snapshot(time.monotonic()),
                        ),
                    )
                except (ValueError, OSError) as e:
                    observer.log("snapshot_error", "WARN", str(e))
                next_write = now + policy.interval / 1000
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except RuntimeError:
        # Humble 退出时可能在 take_message 与 context 关闭之间抛出 RuntimeError。
        if rclpy.ok():
            raise
    finally:
        executor.shutdown()
        try:
            atomic_snapshot(args.output, dict(graph=graph, **observer.snapshot(time.monotonic())))
        except (ValueError, OSError) as exc:
            print(f"最后一次 ROS 快照写入失败，{exc}", file=sys.stderr)
        observer.quality.close()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
