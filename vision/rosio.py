import threading
import time
from collections import deque

import cv2
import numpy as np
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CompressedImage, Image


SENSOR_QOS = QoSProfile(
    history=HistoryPolicy.KEEP_LAST,
    depth=1,
    reliability=ReliabilityPolicy.BEST_EFFORT,
    durability=DurabilityPolicy.VOLATILE,
)
RAW = "sensor_msgs/msg/Image"
SCENE_QOS = QoSProfile(
    depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL
)
COMPRESSED = "sensor_msgs/msg/CompressedImage"
IMAGE_TYPES = {RAW: Image, COMPRESSED: CompressedImage}


def stamp_ns(header):
    return header.stamp.sec * 1_000_000_000 + header.stamp.nanosec


# Image.step 是整行字节数，可能含行尾填充。用显式步幅和字节序构造视图以避免行错位。
def pixels(msg, dtype, channels):
    pixel = np.dtype(dtype).newbyteorder(">" if msg.is_bigendian else "<")
    row = msg.width * channels * pixel.itemsize
    if not msg.width or not msg.height or msg.step < row or len(msg.data) != msg.step * msg.height:
        raise ValueError("图像宽高、step 与数据长度不符")
    return np.ndarray(
        (msg.height, msg.width, channels),
        dtype=pixel,
        buffer=memoryview(msg.data),
        strides=(msg.step, channels * pixel.itemsize, pixel.itemsize),
    )


# 将原始或压缩的可见光消息统一为 RGB，识别器据此固定颜色通道顺序。
def rgb_image(msg):
    if isinstance(msg, CompressedImage):
        if "compresseddepth" in msg.format.lower():
            raise ValueError("压缩深度图不能作为 RGB 输入")
        bgr = cv2.imdecode(np.frombuffer(msg.data, np.uint8), cv2.IMREAD_UNCHANGED)
        if bgr is None or bgr.dtype != np.uint8:
            raise ValueError("无法解码压缩图像")
        if bgr.ndim == 2:
            return cv2.cvtColor(bgr, cv2.COLOR_GRAY2RGB)
        return cv2.cvtColor(bgr, cv2.COLOR_BGRA2RGB if bgr.shape[2] == 4 else cv2.COLOR_BGR2RGB)
    formats = {
        "rgb8": (3, None),
        "bgr8": (3, cv2.COLOR_BGR2RGB),
        "rgba8": (4, cv2.COLOR_RGBA2RGB),
        "bgra8": (4, cv2.COLOR_BGRA2RGB),
        "mono8": (1, cv2.COLOR_GRAY2RGB),
    }
    if msg.encoding.lower() not in formats:
        raise ValueError(f"不支持的可见光图像编码 {msg.encoding}")
    channels, code = formats[msg.encoding.lower()]
    array = pixels(msg, np.uint8, channels)
    return np.ascontiguousarray(array) if code is None else cv2.cvtColor(array, code)


def jpeg(rgb, quality):
    ok, data = cv2.imencode(
        ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, quality]
    )
    if not ok:
        raise ValueError("JPEG 编码失败")
    return data.tobytes()


# 单槽只保存最近一帧。相机比推理更快时覆盖等待中的旧帧，并统计跳过了多少帧。
class Latest:
    """A single overwriteable slot. Image callbacks never wait for inference."""

    def __init__(self):
        self.cv = threading.Condition()
        self.item = None
        self.closed = False
        self.dropped = 0
        self.arrivals = deque(maxlen=32)

    def put(self, item, *, reset_arrivals=False):
        with self.cv:
            if self.closed:
                return
            self.dropped += int(self.item is not None)
            if reset_arrivals:
                self.arrivals.clear()  # 任务切换通知不计入相机输入。
            else:
                self.arrivals.append(time.monotonic())
            self.item = item
            self.cv.notify()

    def metrics(self):
        with self.cv:
            span = self.arrivals[-1] - self.arrivals[0] if self.arrivals else 0
            return {
                "input_fps": (len(self.arrivals) - 1) / span if span > 0 else None,
                "queue_length": int(self.item is not None),
            }

    # 按单调时钟等待最早处理时刻，同时重查槽和关闭标志以处理提前唤醒。
    def take(self, earliest=0):
        with self.cv:
            while not self.closed:
                delay = earliest - time.monotonic()
                if self.item is not None and delay <= 0:
                    item, self.item = self.item, None
                    return item
                self.cv.wait(max(0, delay) if self.item is not None else None)
            return None

    # 关停持锁丢弃待处理帧，再唤醒等待者，使后台线程能退出。
    def close(self):
        with self.cv:
            self.closed = True
            self.item = None
            self.cv.notify_all()


def camera_candidates(node):
    found = {}
    for name, types in node.get_topic_names_and_types():
        possible = set(types) & IMAGE_TYPES.keys()
        if len(types) == 1 and possible and node.count_publishers(name):
            found[name] = possible.pop()
    return found


# 原始与压缩话题可能来自同一相机。排除本节点输出后仍有多个来源时需显式指定。
def choose_camera(candidates, requested, excluded):
    available = {name: typ for name, typ in candidates.items() if name not in excluded}
    if requested:
        return (requested, available[requested]) if requested in available else None
    # 同一相机的 raw 与 compressed 是两种传输形式，自动发现时只计一个相机源。
    for name, typ in list(available.items()):
        if typ == RAW and available.get(name + "/compressed") == COMPRESSED:
            del available[name]
    if len(available) == 1:
        return next(iter(available.items()))
    return None


class CameraSource:
    def __init__(self, node, cfg, receive, extra_excluded=()):
        self.node, self.cfg, self.receive = node, cfg, receive
        self.excluded = {
            cfg["preview_topic"],
            cfg["spatial"]["registered_rectified_depth_topic"],
            *extra_excluded,
        }
        self.current = self.sub = self.last_status = None
        self.publisher_gid = None
        self.generation = 0
        self.timer = node.create_timer(1, self.refresh)

    # 发布者或话题改变时递增代号，下游可识别仍从旧订阅返回的帧。
    def refresh(self):
        found = camera_candidates(self.node)
        chosen = choose_camera(found, self.cfg["camera_topic"], self.excluded)
        gid = None
        if chosen:
            endpoints = self.node.get_publishers_info_by_topic(chosen[0])
            if len(endpoints) == 1:
                gid = bytes(endpoints[0].endpoint_gid)
            else:
                chosen = None
        state = (chosen, tuple(sorted(found)))
        if state != self.last_status:
            self.node.get_logger().info(f"图像输入 {chosen}，发现的图像话题 {list(found)}")
            self.last_status = state
        if self.current == chosen and self.publisher_gid == gid:
            return
        self.generation += 1
        if self.sub is not None:
            self.node.destroy_subscription(self.sub)
            self.sub = None
        self.current = chosen
        self.publisher_gid = gid
        if chosen:
            name, typ = chosen
            generation = self.generation

            def receive(msg):
                self.receive((msg, name, generation, time.monotonic()))

            self.sub = self.node.create_subscription(IMAGE_TYPES[typ], name, receive, SENSOR_QOS)
