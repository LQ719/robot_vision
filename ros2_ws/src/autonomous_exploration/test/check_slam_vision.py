"""Vision environment smoke test. No ROS publishers. Optional RK3576 inference on archived frames."""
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--npu", action="store_true")
    args = parser.parse_args()
    check_geometry()
    if args.npu:
        check_npu()
