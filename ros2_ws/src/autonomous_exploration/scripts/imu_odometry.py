#!/usr/bin/env python3
"""Align planar wheel displacement to a time-interpolated, upright IMU heading."""
import math
from bisect import bisect_left
from collections import deque

import rclpy
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import Imu
from tf2_ros import Buffer, TransformBroadcaster, TransformException, TransformListener


def wrap(angle):
    return math.remainder(angle, math.tau)


# ROS 四元数按 x、y、z、w 存放，这里只提取绕竖直轴的平面航向。
def heading(q):
    if not 0.98 <= sum(a * a for a in (q.x, q.y, q.z, q.w)) <= 1.02:
        raise ValueError("orientation quaternion")
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def rotate(x, y, a):
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


# 在轮里程计的时间戳两侧寻找 IMU 观测，用最短角差插值以跨越正负 π。
def phase_at(history, t):
    i = bisect_left(history, (t,))
    if i < len(history) and history[i][0] == t:
        return history[i][1]
    if i == 0 or i == len(history):
        return None
    t0, a0 = history[i - 1]
    t1, a1 = history[i]
    if t1 - t0 > 100_000_000:
        return None
    return a0 + (t - t0) / (t1 - t0) * wrap(a1 - a0)


# 轮里程计给出平移，IMU 提供航向。两种测量在独立的探索坐标系中组合。
class HeadingOdometry(Node):
    def __init__(self):
        super().__init__("exploration_imu_odometry")
        self.base = self.declare_parameter("base_frame", "base_link").value
        self.wheel_frame = self.declare_parameter("wheel_frame", "odom").value
        self.frame = self.declare_parameter("local_frame", "exploration_imu_odom").value
        self.bridge = self.declare_parameter("bridge_node", "/sim_bridge").value
        self.wheel_topic = self.declare_parameter("odom_topic", "/odom").value
        self.imu_topic = self.declare_parameter("imu_topic", "/imu").value
        if not self.get_parameter("use_sim_time").value or self.frame in (self.base, self.wheel_frame):
            raise ValueError("需要仿真时钟和独立的探索坐标系")
        self.tf = Buffer()
        self.listener = TransformListener(self.tf, self)
        self.broadcaster = TransformBroadcaster(self)
        self.publisher = self.create_publisher(Odometry, "/exploration/imu_odom", 3)
        self.create_subscription(Imu, self.imu_topic, self.on_imu, qos_profile_sensor_data)
        self.create_subscription(Odometry, self.wheel_topic, self.on_wheel, qos_profile_sensor_data)
        self.angles = deque(maxlen=240)
        self.wheels = deque(maxlen=50)
        self.previous = None
        self.xy = (0., 0.)
        self.stopped = False
        self.sim_sources = False
        self.create_timer(.5, self.check_sources)

    # 只接受配置的仿真桥提供的两路数据，以免把另一套定位源混入同一历史。
    def check_sources(self):
        def owned(topic):
            endpoints = self.get_publishers_info_by_topic(topic)
            return (len(endpoints) == 1 and
                    endpoints[0].node_namespace.rstrip("/") + "/" + endpoints[0].node_name == self.bridge)
        self.sim_sources = all(owned(t) for t in (self.wheel_topic, self.imu_topic, "/clock"))

    # 先核对 IMU 安装方向和量测有效性，再把航向按采样时间加入历史。
    def on_imu(self, msg):
        if self.stopped or not self.sim_sources or msg.orientation_covariance[0] < 0:
            return
        when = Time.from_msg(msg.header.stamp)
        try:
            mount = self.tf.lookup_transform(self.base, msg.header.frame_id, when).transform.rotation
            if abs(mount.x) + abs(mount.y) > .001:
                return
            a = wrap(heading(msg.orientation) - heading(mount))
        except (TransformException, ValueError):
            return
        t = when.nanoseconds
        if self.angles and t <= self.angles[-1][0]:
            if t < self.angles[-1][0] - 300_000_000:
                self.fail("IMU 时钟回退，需要重新启动任务")
            return
        self.angles.append((t, a))
        self.drain()

    # 将轮位姿暂存，等待对应时刻已经有可用的 IMU 航向。
    def on_wheel(self, msg):
        if (self.stopped or not self.sim_sources or msg.header.frame_id != self.wheel_frame
                or msg.child_frame_id != self.base):
            return
        self.wheels.append((Time.from_msg(msg.header.stamp).nanoseconds, msg))
        self.drain()

    def fail(self, reason):
        self.stopped = True
        self.get_logger().error(reason)

    # 按时间消费挂起的轮位姿。相邻轮测量给出位移长度和方向，航向增量取自 IMU。
    def drain(self):
        while self.wheels and self.angles and self.wheels[0][0] <= self.angles[-1][0]:
            t, msg = self.wheels.popleft()
            a = phase_at(self.angles, t)
            if a is None or t <= 0 or abs(t - self.get_clock().now().nanoseconds) > 250_000_000:
                continue
            p = msg.pose.pose.position
            try:
                wheel = heading(msg.pose.pose.orientation)
            except ValueError:
                continue
            if not all(math.isfinite(v) for v in (p.x, p.y, a, msg.twist.twist.linear.x, msg.twist.twist.angular.z)):
                continue
            if self.previous is None:
                self.xy = (0., 0.)
            else:
                last_t, x0, y0, wheel0, a0 = self.previous
                if t <= last_t:
                    continue
                dt = (t - last_t) * 1e-9
                dx, dy = p.x - x0, p.y - y0
                # 连续性门限随采样间隔放宽。若长时间失去输入却有明显位移或转角，就冻结这次定位。
                da = wrap(a - a0)
                if (math.hypot(dx, dy) > .025 + .4 * dt or abs(da) > .04 + 1.1 * dt or
                        (dt > .30 and (math.hypot(dx, dy) > .005 or abs(da) > .02))):
                    self.fail("定位输入中断或跳变，本次坐标系已冻结")
                    return
                # 轮位移最初在轮式里程计系中表达。同一测量区间内，
                # 用区间中点的两种航向之差，把它转到 IMU 提供的方向。
                mid = a0 + da / 2
                wheel_mid = wheel0 + wrap(wheel - wheel0) / 2
                dx, dy = rotate(dx, dy, mid - wheel_mid)
                self.xy = self.xy[0] + dx, self.xy[1] + dy
            self.previous = (t, p.x, p.y, wheel, a)
            # 此处发布 odom 到独立探索系的变换，仿真器仍负责 odom 到 base_link。
            frame_yaw = wrap(wheel - a)
            rx, ry = rotate(*self.xy, frame_yaw)
            tf = TransformStamped()
            tf.header.stamp = msg.header.stamp
            tf.header.frame_id = self.wheel_frame
            tf.child_frame_id = self.frame
            tf.transform.translation.x, tf.transform.translation.y = p.x - rx, p.y - ry
            tf.transform.rotation.z = math.sin(frame_yaw / 2)
            tf.transform.rotation.w = math.cos(frame_yaw / 2)
            self.broadcaster.sendTransform(tf)
            msg.header.frame_id = self.frame
            p.x, p.y = self.xy
            q = msg.pose.pose.orientation
            q.x = q.y = 0.
            q.z, q.w = math.sin(a / 2), math.cos(a / 2)
            self.publisher.publish(msg)


def main():
    rclpy.init()
    node = HeadingOdometry()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
