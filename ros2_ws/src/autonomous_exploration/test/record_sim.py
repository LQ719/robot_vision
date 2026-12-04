#!/usr/bin/env python3
"""只读记录原仿真的状态、里程计和双级控制指令。每条记录带本机单调时间。"""
import argparse
import json
import time
from pathlib import Path

import rclpy
import yaml
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.qos import qos_profile_sensor_data
from std_msgs.msg import String


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rclpy.init()
    node = rclpy.create_node("exploration_trial_observer")
    start = time.monotonic()
    values = {}
    finished = False

    def velocity(key, msg):
        values[key] = [msg.linear.x, msg.angular.z]

    def odometry(msg):
        p = msg.pose.pose.position
        stamp = msg.header.stamp
        values.update(odom_xy=[p.x, p.y], odom_v=msg.twist.twist.linear.x,
                      stamp=stamp.sec + stamp.nanosec * 1e-9)

    with args.output.open("x", encoding="utf-8", buffering=1) as stream:
        def status(msg):
            nonlocal finished
            data = dict(wall_s=round(time.monotonic() - start, 3), **values,
                        **yaml.safe_load(msg.data))
            stream.write(json.dumps(data, ensure_ascii=False) + "\n")
            finished = data["state"] in {"COMPLETED", "INCOMPLETE", "ERROR"}

        node.create_subscription(String, "/exploration/status", status, 5)
        node.create_subscription(Odometry, "/odom", odometry, qos_profile_sensor_data)
        for topic, key in [("/cmd_vel", "requested"), ("/sim/cmd_vel_safe", "guarded")]:
            node.create_subscription(Twist, topic, lambda msg, k=key: velocity(k, msg), 5)
        try:
            while rclpy.ok() and not finished:
                rclpy.spin_once(node, timeout_sec=0.25)
        except KeyboardInterrupt:
            pass
        finally:
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()


if __name__ == "__main__":
    main()
