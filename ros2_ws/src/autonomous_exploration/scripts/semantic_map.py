#!/usr/bin/env python3
"""Publish confirmed passive landmarks in the active exploration frame for RViz."""

import copy
import json
import math
import os
from pathlib import Path

import rclpy
import yaml
import numpy as np
from nav_msgs.msg import OccupancyGrid
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import String
from visualization_msgs.msg import Marker, MarkerArray

from robotscope.tracing import publisher, new_id
from vision.semantic_fusion import fuse, stable_ids
from vision.semantic_grid import OccupancySupport
from vision.semantic_history import prior_table_views
from vision.semantic_report import COLORS, load_frames
from vision.slam_anchors import reproject, decode_anchors


# 独立进程读取同一任务的逐帧文件，将多视角融合结果发布成可查询物体和 RViz 标记。
class SemanticMap(Node):
    def __init__(self):
        super().__init__("exploration_semantic_map")
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.markers = self.create_publisher(MarkerArray, "/exploration/semantic_markers", qos)
        self.objects = self.create_publisher(String, "/exploration/semantic_objects", qos)
        self.event = None
        self.table_views = None
        self.vertices = {}
        self.graph_stamp = 0
        self.create_subscription(String, "/exploration/slam_anchors", self.graph, 1)
        self.grid = None
        self.final = False
        self.create_subscription(String, "/exploration/semantic_mission", self.mission, qos)
        self.create_subscription(
            OccupancyGrid, "/exploration/map", lambda msg: setattr(self, "grid", msg), qos
        )
        self.create_timer(25.0, self.refresh)

    def graph(self, msg):
        sample = decode_anchors(msg.data)
        if not sample or sample[0] <= self.graph_stamp:
            return
        self.graph_stamp, latest = sample
        if self.event and self.event["frame"] == "map" and self.event["active"]:
            if any(i not in latest or math.dist(p, latest[i]) >= .08 for i, p in self.vertices.items()):
                self.publish(self.event, [], [])
        self.vertices = latest

    # 任务 ID 改变时切换数据范围，防止两个房间的检测记录被合并。
    def mission(self, msg):
        event = yaml.safe_load(msg.data)
        if not self.event or event["id"] != self.event["id"]:
            self.publish(event, [], [])
            self.table_views = None
        self.event = event
        self.final = False

    # 发布前清除旧的可视标记，让这次已经消失的候选也从 RViz 中移除。
    def publish(self, event, objects, classes):
        frame = event["frame"]
        msg = MarkerArray(markers=[Marker(action=Marker.DELETEALL)])
        for obj in objects:
            ident = int(obj["id"][4:])
            cls = obj["class"]
            color = COLORS[classes.index(cls) % len(COLORS)].lstrip("#")
            for kind, ns, z in ((Marker.SPHERE, "objects", 0.13), (Marker.TEXT_VIEW_FACING, "labels", 0.36)):
                m = Marker(ns=ns, id=ident, type=kind, action=Marker.ADD)
                # 物体已在固定坐标系中，零时间戳让 RViz 采用最新可用的显示变换。
                m.header.frame_id = frame
                m.pose.position.x, m.pose.position.y = obj["map_xy_m"]
                m.pose.position.z, m.pose.orientation.w = z, 1.0
                m.scale.x = m.scale.y = m.scale.z = 0.18
                m.color.r, m.color.g, m.color.b = [int(color[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
                m.color.a, m.text = 1.0, f"{cls} {obj['id']}"
                msg.markers.append(m)
        self.markers.publish(msg)
        self.objects.publish(
            String(
                data=json.dumps(
                    dict(mission_id=event["id"], frame=frame, objects=objects),
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
        )

    # 汇总时按任务时段取帧，把同一时刻的重复记录去掉，再用可用栅格检查几何支撑。
    def refresh(self):
        if not self.event or self.final:
            return
        event = self.event
        directory = Path(event["directory"])
        try:
            segs = [json.loads(p.read_text()) for p in sorted(directory.glob("segment-*.json"))]
            if not segs or any(s["frame"] != event["frame"] or s["id"] != event["id"] for s in segs):
                return
            classes = list(dict.fromkeys(k for s in segs for k in s["model"]["classes"]))
            frames, _ = load_frames(
                sorted(directory.glob("frames-*.jsonl")), event["start_ns"], event.get("end_ns", 2**63 - 1)
            )
            if event["frame"] == "map":
                # 仅缓存已加载快照里的桌面观测。每次从原始锚点投到当前地图，
                # 避免恢复后规划器等到再次拍到桌子才有机会选择远处的补拍站位。
                if self.table_views is None:
                    try:
                        self.table_views = prior_table_views(directory.parent.parent, event)
                    except (OSError, KeyError, ValueError, TypeError) as error:
                        self.get_logger().warning(f"仅使用本段视觉观测。{error}")
                        self.table_views = []
                if self.table_views and self.vertices:
                    previous = copy.deepcopy(self.table_views)
                    frames = previous + frames
                    classes.extend(sorted({d["class"] for f in previous for d in f["detections"]} - set(classes)))
                reproject(frames, self.vertices)
            grid = None
            scans = sorted(directory.glob("scan-*.json"))
            m = self.grid
            if m and m.header.frame_id == event["frame"] and scans:
                info = m.info
                p, q = info.origin.position, info.origin.orientation
                cells = np.asarray(m.data).reshape(info.height, info.width)
                z = json.loads(scans[0].read_text())["origin"][2]
                grid = OccupancySupport(cells, [p.x, p.y, 2 * math.atan2(q.z, q.w)], info.resolution, z)
            with publisher.span(new_id(), "fusion", "fusion", len(frames),
                                attrs={"run":str(event["id"]), "frames":len(frames)}):
                objects, _, _ = fuse(frames, grid, slam=event["frame"] == "map")
            stable_ids(objects, directory, frames[-1]["stamp_ns"] if frames else event["start_ns"])
            self.publish(event, objects, classes)
            self.final = not event["active"] and len(list(directory.glob("closed-*.json"))) == len(segs)
        except (ValueError, OSError) as error:
            self.get_logger().error(str(error))


def main():
    os.nice(5)
    rclpy.init()
    node = SemanticMap()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
