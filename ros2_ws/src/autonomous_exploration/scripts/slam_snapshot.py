#!/usr/bin/env python3
"""Humble graph persistence and snapshot consistency checks. Run outside the control executor."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import yaml

FILES = ("slam.posegraph", "slam.data", "map.pgm", "map.yaml", "anchors.csv", "anchor_epochs.csv", "summary.yaml",
         "topology.yaml", "trajectory.csv", "trajectory_time.csv", "trajectory_modes.csv",
         "algorithm_parameters.yaml")


def manifest(directory):
    result = {}
    for name in FILES:
        path = directory / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"快照文件缺失或为空 {name}")
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        result[name] = digest.hexdigest()
    return result


def serialize(directory):
    import rclpy
    from slam_toolbox.srv import SerializePoseGraph

    rclpy.init(args=[])
    node = rclpy.create_node("exploration_graph_export")
    try:
        client = node.create_client(SerializePoseGraph, "/slam_toolbox/serialize_map")
        # Each export starts a new DDS participant. Discovery can take several
        # seconds on a busy board. Wait here, before issuing the only write.
        if not client.wait_for_service(timeout_sec=5.0):
            raise RuntimeError("SLAM 序列化服务不可用")
        future = client.call_async(SerializePoseGraph.Request(filename=str(directory / "slam")))
        rclpy.spin_until_future_complete(node, future, timeout_sec=10.)
        if not future.done() or future.result().result != SerializePoseGraph.Response.RESULT_SUCCESS:
            raise RuntimeError("SLAM 位姿图写入失败或超时")
        (directory / "slam_manifest.json").write_text(json.dumps(manifest(directory), indent=2))
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def verify(directory):
    if json.loads((directory / "slam_manifest.json").read_text()) != manifest(directory):
        raise ValueError("SLAM 位姿图或任务文件与保存版本不匹配")
    data = yaml.safe_load((directory / "summary.yaml").read_text())
    if (data.get("snapshot_version") != 2 or data.get("map_source") != "slam_toolbox"
            or data.get("fixed_frame") != "map" or data.get("base_frame") != "base_link"
            or data.get("odom_frame") != "odom" or data.get("map_revision", 0) <= 0
            or data.get("correction_pending", True)):
        raise ValueError("快照版本、坐标系或校正状态无效")
    pose = [float(data["robot_pose"][key]) for key in ("x", "y", "yaw")]
    if not all(map(math.isfinite, pose)):
        raise ValueError("位姿必须为有限值")
    return pose


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("action", choices=("serialize", "verify"))
    args = parser.parse_args()
    folder = args.directory.resolve(strict=True)
    if args.action == "serialize":
        serialize(folder)
    else:
        print(json.dumps(verify(folder)))
