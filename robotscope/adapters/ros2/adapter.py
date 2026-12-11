#!/usr/bin/env python3
"""Low-bandwidth ROS 2 observer. No actuator publishers, action clients or service calls."""

import argparse
import collections
import json
import math
import os
import tempfile
import time
import uuid
from pathlib import Path

import yaml

SENSORS = {"/scan", "/odom", "/imu", "/clock", "/tf", "/exploration/imu_odom"}
VISUAL = {"/vision/performance", "/robot_vision/results", "/exploration/semantic_detections"}
TYPES = {
    "/scan": "sensor_msgs/msg/LaserScan",
    "/odom": "nav_msgs/msg/Odometry",
    "/exploration/imu_odom": "nav_msgs/msg/Odometry",
    "/imu": "sensor_msgs/msg/Imu",
    "/clock": "rosgraph_msgs/msg/Clock",
    "/tf": "tf2_msgs/msg/TFMessage",
    "/tf_static": "tf2_msgs/msg/TFMessage",
    "/rosout": "rcl_interfaces/msg/Log",
    **{topic: "std_msgs/msg/String" for topic in VISUAL | {"/vision/status", "/exploration/status"}},
}


class Observer:
    def __init__(self, timeout):
        self.timeout = timeout
        self.adapter_id = uuid.uuid4().hex
        self.arrivals = collections.defaultdict(lambda: collections.deque(maxlen=32))
        self.watched = {}
        self.received = collections.Counter()
        self.scan = None
        self.timed_out = set()
        self.values = {}
        self.vision = {}
        self.latencies = collections.defaultdict(lambda: collections.deque(maxlen=120))
        self.events = collections.deque(maxlen=64)
        self.serial = 0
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

    def accept(self, topic, msg, now):
        self.arrivals[topic].append(now)
        self.received[topic] += 1
        if topic in self.timed_out:
            self.timed_out.remove(topic)
            self.log("sensor_restored", "INFO", topic)
        try:
            self.message(topic, msg)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, yaml.YAMLError) as e:
            self.log("ros_decode_error", "WARN", topic + " " + str(e))

    def message(self, topic, msg):
        if topic in VISUAL or topic in {"/vision/status", "/exploration/status"}:
            if len(msg.data) > 512 * 1024:
                raise ValueError("message exceeds observation limit")
            d = yaml.safe_load(msg.data) if topic == "/exploration/status" else json.loads(msg.data)
            if not isinstance(d, dict):
                raise ValueError("expected a mapping")
            if topic in VISUAL:
                metrics = d.get("metrics", d)
                fields = {
                    k: v for k, v in metrics.items() if isinstance(v, (float, int)) and math.isfinite(v)
                }
                if isinstance(d.get("detections"), list):
                    fields["detection_count"] = len(d["detections"])
                latency = fields.get("inference_ms")
                if latency is not None:
                    window = self.latencies[topic]
                    window.append(latency)
                    ordered = sorted(window)
                    for p in (50, 95, 99):
                        fields[f"inference_p{p}_ms"] = ordered[math.ceil(len(ordered) * p / 100) - 1]
                    fields["inference_samples"] = len(window)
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
                    "completed_paths",
                    "elapsed_sim_s",
                    "plans",
                    "planning_failures",
                    "planning_successes",
                    "last_plan_ms",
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
        elif topic == "/scan":
            self.scan = msg if 0 < len(msg.ranges) <= 32768 else None
        elif topic == "/clock":
            ns = msg.clock.sec * 1_000_000_000 + msg.clock.nanosec
            if ns < self.values.get(topic, ns):
                self.log("clock_rewind", "WARN", str(ns))
            self.values[topic] = ns
        elif topic in ("/odom", "/exploration/imu_odom"):
            p, v = msg.pose.pose.position, msg.twist.twist
            pose = dict(x=p.x, y=p.y, linear=v.linear.x, angular=v.angular.z)
            if not all(math.isfinite(value) for value in pose.values()):
                self.values[topic] = None
                raise ValueError("non-finite odometry")
            pose["frame"] = msg.header.frame_id
            self.values[topic] = pose
        elif topic in ("/tf", "/tf_static"):
            self.values[topic] = [[t.header.frame_id, t.child_frame_id] for t in msg.transforms[:32]]
        elif topic == "/rosout":
            level = {10: "DEBUG", 20: "INFO", 30: "WARN", 40: "ERROR", 50: "FATAL"}.get(
                msg.level, "INFO"
            )
            inference = msg.level >= 40 and any(s in msg.msg.lower() for s in ("npu", "rknn", "推理"))
            self.log("inference_error" if inference else "rosout", level, f"{msg.name} {msg.msg}")

    def snapshot(self, now):
        rates = {}
        for topic, start in self.watched.items():
            times = self.arrivals[topic]
            age = now - (times[-1] if times else start)
            continuous = topic in SENSORS or (
                topic in ("/robot_vision/results", "/vision/performance") and bool(times)
            )
            if continuous and age > self.timeout and topic not in self.timed_out:
                self.log(
                    "sensor_timeout" if topic in SENSORS else "vision_result_timeout", "WARN", topic
                )
                self.timed_out.add(topic)
            span = times[-1] - times[0] if len(times) > 1 else 0
            rates[topic] = dict(
                hz=(len(times) - 1) / span if span and age <= self.timeout else None,
                interval_ms=(times[-1] - times[-2]) * 1000 if len(times) > 1 else None,
                age_s=round(age, 3),
                received=self.received[topic],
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
                if math.isfinite(r) and math.isfinite(angle) and msg.range_min <= r <= msg.range_max:
                    points.append([round(r * math.cos(angle), 3), round(r * math.sin(angle), 3)])
            scan = dict(points=points, frame=msg.header.frame_id, beams=len(msg.ranges))
        return dict(
            scan=scan,
            adapter_id=self.adapter_id,
            mono_ms=int(now * 1000),
            rates=rates,
            values=self.values,
            vision=self.vision,
            events=list(self.events),
        )


def atomic_snapshot(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as f:
        name = f.name
        try:
            json.dump(data, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            f.flush()
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)


def main():
    import rclpy
    from rclpy.action.graph import get_action_names_and_types
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from rosidl_runtime_py.utilities import get_message

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--timeout", type=float, default=2)
    args, ros_args = p.parse_known_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        p.error("timeout must be positive")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rclpy.init(args=ros_args)
    node = rclpy.create_node("robotscope_observer", enable_rosout=False, start_parameter_services=False)
    observer = Observer(args.timeout)
    subs, previous = {}, {}
    graph = {}

    def describe(endpoint):
        q = endpoint.qos_profile
        return dict(
            node=(endpoint.node_namespace.rstrip("/") + "/" + endpoint.node_name),
            reliability=q.reliability.name,
            durability=q.durability.name,
            history=q.history.name,
            depth=q.depth,
        )

    def discover():
        topics = {}
        for name, types in sorted(node.get_topic_names_and_types())[:128]:
            pubs = node.get_publishers_info_by_topic(name)
            sinks = node.get_subscriptions_info_by_topic(name)
            info = dict(
                types=types,
                publishers=[describe(e) for e in pubs[:8]],
                subscribers=[describe(e) for e in sinks[:8]],
                publisher_count=len(pubs),
                subscriber_count=len(sinks),
            )
            signature = (
                tuple(sorted(bytes(e.endpoint_gid) for e in pubs)),
                tuple(sorted(bytes(e.endpoint_gid) for e in sinks)),
            )
            if name in previous and previous[name] != signature:
                observer.log("endpoints_changed", "INFO", name)
            previous[name] = signature
            topics[name] = info
            if TYPES.get(name) in types and pubs and name not in subs:
                durability = (
                    DurabilityPolicy.TRANSIENT_LOCAL
                    if name in ("/tf_static", "/exploration/status", "/vision/status")
                    and all(e.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL for e in pubs)
                    else DurabilityPolicy.VOLATILE
                )
                qos = QoSProfile(
                    depth=8, reliability=ReliabilityPolicy.BEST_EFFORT, durability=durability
                )
                subs[name] = node.create_subscription(
                    get_message(TYPES[name]),
                    name,
                    lambda msg, topic=name: observer.accept(topic, msg, time.monotonic()),
                    qos,
                )
                observer.watched[name] = time.monotonic()
        for name in previous.keys() - topics.keys():
            observer.log("endpoints_changed", "INFO", name + " removed")
            del previous[name]
        return dict(
            nodes=[ns.rstrip("/") + "/" + n for n, ns in node.get_node_names_and_namespaces()[:128]],
            topics=topics,
            services=node.get_service_names_and_types()[:128],
            actions=get_action_names_and_types(node)[:64],
        )

    try:
        next_graph = next_write = 0
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.15)
            now = time.monotonic()
            if now >= next_graph:
                try:
                    graph = discover()
                except (RuntimeError, ValueError, ImportError) as e:
                    observer.log("graph_error", "WARN", str(e))
                next_graph = now + 3
            if now >= next_write:
                try:
                    atomic_snapshot(args.output, dict(graph=graph, **observer.snapshot(now)))
                except (ValueError, OSError) as e:
                    observer.log("snapshot_error", "WARN", str(e))
                next_write = now + 1
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
