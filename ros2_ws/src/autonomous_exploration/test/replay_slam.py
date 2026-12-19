"""Read-only western Fortress bag replay. No command topics or reference geometry in the mapper."""
import argparse
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time

import numpy as np
from PIL import Image
import psutil
import yaml

pkg = Path(__file__).resolve().parents[1]
archive = pkg.parents[2] / "runs/fortress-live-20261206"
bag = archive / "sensors-west/sensors-west_0.db3"
snapshot = pkg.parents[1] / "exploration_runs/completed-1796531466927652618-15305"


def xytheta(p):
    return [p.position.x, p.position.y, 2 * math.atan2(p.orientation.z, p.orientation.w)]


def replay(out, rate):
    os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(150 + os.getpid() % 45))
    import rclpy
    from ament_index_python.packages import get_package_prefix
    from geometry_msgs.msg import PoseWithCovarianceStamped, TransformStamped
    from nav_msgs.msg import OccupancyGrid, Odometry
    from rclpy.serialization import deserialize_message
    from rosgraph_msgs.msg import Clock
    from sensor_msgs.msg import LaserScan
    from tf2_msgs.msg import TFMessage
    from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster

    meta = yaml.safe_load((snapshot / "summary.yaml").read_text())
    end = meta["last_scan_stamp"]
    begin = end - meta["elapsed_sim_s"]
    events = []
    with sqlite3.connect(bag.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        for topic, raw in db.execute("SELECT name,data FROM topics JOIN messages ON topics.id=topic_id "
                                     "WHERE name IN ('/tf_static','/scan','/odom')"):
            if topic == "/tf_static":
                static = deserialize_message(raw, TFMessage).transforms
                continue
            msg = deserialize_message(raw, LaserScan if topic == "/scan" else Odometry)
            t = rclpy.time.Time.from_msg(msg.header.stamp).nanoseconds * 1e-9
            if begin - .25 <= t <= end + .1 and (topic == "/odom" or begin <= t <= end + 1e-6):
                events.append((t, topic, msg))
    events.sort(key=lambda e: e[:2])
    rclpy.init()
    n = rclpy.create_node("offline_lidar_replay")
    clock = n.create_publisher(Clock, "/clock", 10)
    scan = n.create_publisher(LaserScan, "/scan", 10)
    tf = TransformBroadcaster(n)
    mounts = StaticTransformBroadcaster(n)
    mounts.sendTransform(static)
    maps, poses = [], []

    def on_map(m):
        maps[:] = [m]

    def on_pose(m):
        poses.append([rclpy.time.Time.from_msg(m.header.stamp).nanoseconds * 1e-9,
                      *xytheta(m.pose.pose), *[m.pose.covariance[i] for i in (0, 7, 35)]])

    n.create_subscription(OccupancyGrid, "/map", on_map, 1)
    n.create_subscription(PoseWithCovarianceStamped, "/pose", on_pose, 20)
    exe = Path(get_package_prefix("slam_toolbox")) / "lib/slam_toolbox/async_slam_toolbox_node"
    proc = subprocess.Popen([str(exe), "--ros-args", "--params-file", str(pkg / "config/slam_humble.yaml")],
                            stdout=(out / "mapper.log").open("w"), stderr=subprocess.STDOUT)
    task = psutil.Process(proc.pid)
    peak, count = 0, 0
    try:
        timeout = time.monotonic() + 12
        while not scan.get_subscription_count() or not n.count_publishers("/pose"):
            if proc.poll() is not None or time.monotonic() > timeout:
                raise RuntimeError("mapper discovery failed")
            rclpy.spin_once(n, timeout_sec=.05)
        time.sleep(.6)
        start = time.monotonic()
        for t, topic, m in events:
            delta = start + (t - events[0][0]) / rate - time.monotonic()
            while delta > .001:
                rclpy.spin_once(n, timeout_sec=delta)
                delta = start + (t - events[0][0]) / rate - time.monotonic()
            clock.publish(Clock(clock=m.header.stamp))
            if topic == "/odom":
                tr = TransformStamped(header=m.header, child_frame_id=m.child_frame_id)
                p = m.pose.pose.position
                tr.transform.translation.x, tr.transform.translation.y = p.x, p.y
                tr.transform.rotation = m.pose.pose.orientation
                tf.sendTransform(tr)
            else:
                scan.publish(m)
                count += 1
                peak = max(peak, task.memory_info().rss)
                if count % 500 == 0:
                    print(count, "scans", len(poses), "poses", flush=True)
            rclpy.spin_once(n, timeout_sec=0)
        elapsed = time.monotonic() - start
        cpu = sum(task.cpu_times()[:2]) / elapsed * 100
        while time.monotonic() < start + elapsed + 3:
            rclpy.spin_once(n, timeout_sec=.05)
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=10)
        n.destroy_node()
        rclpy.shutdown()
    if not poses or not maps or poses[-1][0] < end - 1.5:
        raise RuntimeError("incomplete replay. Inspect mapper.log")
    m = maps[-1]
    cells = np.array(m.data).reshape(m.info.height, m.info.width)[::-1]
    Image.fromarray(np.select([cells == 0, cells == 100], [254, 0], 205).astype("uint8")).save(out / "map.pgm")
    (out / "map.yaml").write_text(yaml.safe_dump(dict(image="map.pgm", resolution=m.info.resolution,
        origin=xytheta(m.info.origin), occupied_thresh=.65, free_thresh=.196)))
    np.savetxt(out / "poses.csv", poses, delimiter=",")
    return dict(scans=count, poses=len(poses), rate=rate, wall_s=elapsed, mapper_cpu_percent=cpu,
                peak_mapper_rss_mib=peak / 1048576, last_pose_s=poses[-1][0])


def evaluate_offline(out):
    # Only after the mapper has exited, use the existing offline evaluator and the SDF surfaces.
    sys.dont_write_bytecode = True  # Archived experiment directories stay read-only.
    sys.path.insert(0, str(archive))
    from evaluate_map import Raster, evaluate
    from validate import reference, objects, nearest_surface, spin
    base = json.loads((archive / "west-quality.json").read_text())
    poses = np.loadtxt(out / "poses.csv", delimiter=",")
    first = base["initial_scan_fit_world"]
    yaw = first[2] - poses[0, 3]
    trans = first[:2] - spin(poses[0, 1:3], yaw)
    estimate = Raster(out / "map.yaml")
    stats, _ = evaluate(Raster(reference / "lidar_truth.yaml"), Raster(reference / "body_truth.yaml"),
                     estimate, base["start_world"], [*trans, yaw], base["physical_radius_m"], 8.)
    yy, xx = np.where(estimate.cells == 100)
    walls = spin(np.column_stack(estimate.world(xx, yy)), yaw) + trans
    stats["occupied_center_p95_m"] = np.percentile(nearest_surface(walls, objects()), 95)
    final = spin(poses[-1, 1:3], yaw) + trans
    stats["last_pose_disagreement_m"] = np.linalg.norm(final - base["final_scan_fit_world"][:2])
    stats["estimated_end_to_start_m"] = np.linalg.norm(final - first[:2])
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--rate", type=float, default=1.)
    args = parser.parse_args()
    if not 0 < args.rate <= 5:
        parser.error("expected 0 < rate <= 5")
    args.directory.mkdir()
    result = replay(args.directory, args.rate)
    (args.directory / "resources.json").write_text(json.dumps(result, indent=2))
    result.update(evaluate_offline(args.directory))
    (args.directory / "comparison.json").write_text(json.dumps(result, indent=2))
    print(result)
