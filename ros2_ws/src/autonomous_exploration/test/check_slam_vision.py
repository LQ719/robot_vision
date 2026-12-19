"""Vision smoke test. --stream tests a camera on loopback DDS with archived images only."""
import argparse
import math
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import cv2
import numpy as np
import yaml
from ament_index_python.packages import get_package_share_directory
from builtin_interfaces.msg import Time
from geometry_msgs.msg import TransformStamped
from sensor_msgs.msg import CameraInfo, LaserScan
from std_msgs.msg import Header
from tf2_ros import Buffer

from semantic_camera import SemanticCamera, Detector, detect_room
from vision.slam_anchors import anchor_for, reproject


def check_geometry():
    class Camera:
        transform = SemanticCamera.transform
        geometry = SemanticCamera.geometry

    camera = Camera()
    camera.tf, camera.lock = Buffer(), Lock()
    camera.tolerance, camera.rectified = 80_000_000, False
    for sec in (1, 2):
        for sensor in ("camera", "laser"):
            tf = TransformStamped()
            tf.header.frame_id, tf.child_frame_id = "map", sensor
            tf.header.stamp.sec = sec
            tf.transform.translation.x = float(sec)
            q = tf.transform.rotation
            if sensor == "camera":
                q.x, q.y, q.z, q.w = -.5, .5, -.5, .5
            else:
                q.w = 1.
            camera.tf.set_transform(tf, "fixture")
    hdr = Header(frame_id="camera", stamp=Time(sec=1, nanosec=500_000_000))
    info = CameraInfo(header=hdr, width=640, height=480)
    info.k = [500., 0., 320., 0., 500., 240., 0., 0., 1.]
    info.r = np.eye(3).ravel().tolist()
    info.p = np.column_stack((np.array(info.k).reshape(3,3),np.zeros(3))).ravel().tolist()
    scan = LaserScan(header=Header(frame_id="laser",stamp=Time(sec=1,nanosec=530_000_000)))
    scan.range_min, scan.range_max = .12, 8.
    scan.angle_min, scan.angle_increment = -math.pi, math.tau/360
    scan.ranges = [2. if abs(i-180) <= 4 else float("inf") for i in range(360)]
    camera.infos, camera.scans = [info], [scan]
    detections = [dict(bbox_xyxy=[275,190,365,290],confidence=.9)]
    state = SimpleNamespace(event={"frame":"map"}, reference_saved=True)
    _, origin, status, cal = camera.geometry(state,info,detections,640,480)
    assert status == "ok"
    np.testing.assert_allclose(origin,[1.5,0.,0.])
    np.testing.assert_allclose(detections[0]["ray"],[1.,0.,0.])
    # Laser was captured 30 ms later. The robot has independently advanced another 3 cm.
    np.testing.assert_allclose(detections[0]["laser_xyz_m"],[3.53,0,0],atol=.003)
    frame = dict(origin=origin, detections=detections, calibration=cal,
                 slam_anchors=anchor_for(origin, {1:(1.,0.),2:(1.5,0.)}))
    reproject([frame],{1:(0.,1.),2:(0.,1.5)})
    np.testing.assert_allclose(detections[0]["laser_xyz_m"],[0.,3.53,0.],atol=.003)
    for stamp in (Time(),Time(nanosec=900_000_000),Time(sec=3)):
        assert camera.transform("map",Header(frame_id="camera",stamp=stamp)) is None
    print("Exposure TF, laser timestamp, reprojected detection and missing TF checks passed")


def check_npu():
    share = Path(get_package_share_directory("autonomous_exploration"))
    cfg = yaml.safe_load((share/"config/semantics.yaml").read_text())
    profile = cfg["profiles"]["indoor"]
    images = Path(__file__).resolve().parents[4]/"datasets/semantic_room_review/field_a_holdout/images"
    files = sorted(images.glob("*.jpg"))[:4]
    if len(files) < 4:
        raise FileNotFoundError(images)
    model = (share/"config"/profile["manifest"]).resolve()
    detector = Detector(dict(cfg,backend="npu",manifest=model))
    try:
        for i, path in enumerate(files):
            rgb = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
            found, metrics = detect_room(detector,rgb,profile["detail_classes"],i)
            print(path.name, [d["class"] for d in found], metrics["inference_ms"], "ms")
    finally:
        detector.close()


def check_stream():
    import json
    import os
    import tempfile
    import time
    import rclpy
    from sensor_msgs.msg import Image
    from std_msgs.msg import String

    # 只发送隔离域的语义结果，不创建任何运动命令端点。
    os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID="206")
    share = Path(get_package_share_directory("autonomous_exploration"))
    args = SimpleNamespace(config=share/"config/semantics.yaml", profile="indoor", backend="npu",
                           slam=True, base="base_link", scan="/scan")
    cfg = yaml.safe_load(args.config.read_text())
    files = Path(__file__).resolve().parents[4]/"datasets/semantic_room_review/field_a_holdout/images"
    rgb = cv2.resize(cv2.imread(str(sorted(files.glob("*.jpg"))[0])), (640, 480))
    image = Image(width=640, height=480, step=1920, encoding="bgr8", data=rgb.tobytes())
    info = CameraInfo(width=640, height=480)
    info.k = [500., 0., 320., 0., 500., 240., 0., 0., 1.]
    info.r = np.eye(3).ravel().tolist()
    info.p = np.column_stack((np.array(info.k).reshape(3, 3), np.zeros(3))).ravel().tolist()
    scan = LaserScan(angle_min=-math.pi, angle_max=math.pi, angle_increment=math.tau/360,
                     range_min=.12, range_max=8., ranges=[2.] * 360)
    cv2.setNumThreads(1)
    rclpy.init()
    node = SemanticCamera(args, cfg)
    results = []
    node.create_subscription(String, "/exploration/semantic_detections",
                             lambda m: results.append(json.loads(m.data)), 5)
    with tempfile.TemporaryDirectory() as temp:
        try:
            node.mission(String(data=json.dumps(dict(active=True, id="fixture", start_ns=10**9,
                                                     directory=temp, frame="map"))))
            for sensor in ("camera", "laser"):
                tf = TransformStamped()
                tf.header.frame_id, tf.child_frame_id = "map", sensor
                if sensor == "camera":
                    q = tf.transform.rotation
                    q.x, q.y, q.z, q.w = -.5, .5, -.5, .5
                node.tf.set_transform_static(tf, "fixture")
            start = time.monotonic()
            due = start
            while time.monotonic() - start < 12 and len(results) < 20:
                now = time.monotonic()
                if now >= due:
                    ns = 10**9 + int((now - start) * 1e9)
                    stamp = Time(sec=ns // 10**9, nanosec=ns % 10**9)
                    image.header = info.header = Header(frame_id="camera", stamp=stamp)
                    scan.header = Header(frame_id="laser", stamp=stamp)
                    node.graph(String(data=json.dumps(dict(frame="map", stamp_ns=ns,
                                                            vertices=[[0, 0., 0.], [1, .4, 0.]]))))
                    node.remember(node.infos, info)
                    node.remember(node.scans, scan)
                    node.image(image)
                    due = now + .10
                rclpy.spin_once(node, timeout_sec=.01)
            assert len(results) >= 5, len(results)
            valid = [f for f in results if f["geometry"] == "ok" and f["slam_anchors"]]
            assert valid, "missing exposure geometry"
            final = valid[-1]
            assert final["backend"] == "npu" and final["map_frame"] == "map"
            measured = {k: round(final["metrics"][k], 2) for k in
                        ("input_fps", "detection_fps", "inference_ms", "local_arrival_to_result_ms")}
            assert all(x > 0 for x in measured.values())
            print("RKNN replay", len(results), "aligned", len(valid), measured)
        finally:
            node.slot.close()
            node.worker.join()
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--npu", action="store_true")
    parser.add_argument("--stream", action="store_true", help="RKNN + loopback ROS camera metrics")
    args = parser.parse_args()
    check_geometry()
    if args.npu:
        check_npu()
    if args.stream:
        check_stream()
