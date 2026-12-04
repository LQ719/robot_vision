"""Embed in a PC simulator camera callback when it only exposes a native RGB buffer."""

import threading
import time

import numpy as np
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Header

from .rosio import Latest, SENSOR_QOS, jpeg


class CameraPublisher:
    def __init__(self, existing_ros_node, cfg):
        self.pub = existing_ros_node.create_publisher(
            CompressedImage, cfg["relay_topic"], SENSOR_QOS
        )
        self.logger = existing_ros_node.get_logger()
        self.quality, self.period = cfg["jpeg_quality"], 1 / cfg["max_fps"]
        self.slot = Latest()
        self.thread = threading.Thread(target=self._encode)
        self.thread.start()

    def offer_rgb(self, rgb, sec, nanosec, optical_frame):
        if not self.pub.get_subscription_count():
            return
        if rgb.ndim != 3 or rgb.shape[-1] != 3 or rgb.dtype != np.uint8:
            raise ValueError("仿真回调需提供 RGB8 HWC")
        hdr = Header(frame_id=optical_frame)
        hdr.stamp.sec, hdr.stamp.nanosec = int(sec), int(nanosec)
        self.slot.put((hdr, rgb.copy(), time.monotonic()))

    def _encode(self):
        due = 0
        while True:
            item = self.slot.take(due)
            if item is None:
                break
            hdr, rgb, _ = item
            due = time.monotonic() + self.period
            try:
                self.pub.publish(
                    CompressedImage(header=hdr, format="jpeg", data=jpeg(rgb, self.quality))
                )
            except Exception as exc:
                self.logger.error(f"发布摄像头帧失败 {exc}", throttle_duration_sec=2)

    def close(self):
        self.slot.close()
        self.thread.join()
