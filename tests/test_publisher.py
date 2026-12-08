import threading
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from vision.rosio import rgb_image, stamp_ns
from vision.settings import ROOT, config
from vision.simulator import CameraPublisher


class PublisherTests(unittest.TestCase):
    # 把仿真器的原始缓冲立刻清零，再检查异步发布的图像仍来自采样时刻且原戳保留。
    def test_native_simulator_buffer_timestamp_and_ownership(self):
        rgb = cv2.cvtColor(cv2.imread(str(ROOT / "assets/meeting.jpg")), cv2.COLOR_BGR2RGB)
        original = rgb.copy()
        node = Mock()
        published = threading.Event()
        pub = node.create_publisher.return_value
        pub.get_subscription_count.return_value = 1
        pub.publish.side_effect = lambda msg: published.set()
        camera = CameraPublisher(node, config())
        try:
            camera.offer_rgb(rgb, 4, 123, "robot_camera_optical")
            rgb.fill(0)
            self.assertTrue(published.wait(3))
            msg = pub.publish.call_args.args[0]
            self.assertEqual(
                (stamp_ns(msg.header), msg.header.frame_id), (4_000_000_123, "robot_camera_optical")
            )
            decoded = rgb_image(msg)
            self.assertEqual(decoded.shape, original.shape)
            self.assertLess(np.abs(decoded.astype(float) - original).mean(), 12)
        finally:
            camera.close()
