"""隔离 DDS 域的 ROS 节点联测。测试进程内合成 /clock、里程计、激光、URDF 与速度保护端点。"""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

os.environ["ROS_DOMAIN_ID"] = str(110 + os.getpid() % 80)
os.environ["ROS_LOCALHOST_ONLY"] = "1"
import rclpy
import yaml
from PIL import Image
from geometry_msgs.msg import TransformStamped, Twist
from nav_msgs.msg import Odometry, OccupancyGrid
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import LaserScan
from std_msgs.msg import String
from std_srvs.srv import Trigger
from visualization_msgs.msg import MarkerArray
from tf2_ros import StaticTransformBroadcaster

BINARY, PARAMS = sys.argv[1:3]
del sys.argv[1:3]


class RosSafety(unittest.TestCase):
    # 测试创建独立 ROS 域、传感器和保护端点，并启动被测节点，所有控制交互都在夹具内发生。
    def setUp(self):
        rclpy.init()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bridge = rclpy.create_node("sim_bridge")
        self.guard = rclpy.create_node("control_guard")
        self.guard.declare_parameter("timeout_ms", 500)
        self.guard.declare_parameter("clock_stall_ms", 250)
        from rclpy.parameter import Parameter
        self.guard.set_parameters([Parameter("use_sim_time", value=True)])
        self.executor = SingleThreadedExecutor()
        for node in (self.bridge, self.guard):
            self.executor.add_node(node)
        durable = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.odom_pub = self.bridge.create_publisher(Odometry, "/odom", 5)
        self.scan_pub = self.bridge.create_publisher(LaserScan, "/scan", qos_profile_sensor_data)
        self.clock_pub = self.bridge.create_publisher(Clock, "/clock", 5)
        self.desc = self.bridge.create_publisher(String, "/robot_description", durable)
        self.desc.publish(String(data='<robot name="test"><link name="base_link"><collision>'
                                      '<geometry><box size="0.35 0.30 0.1"/></geometry>'
                                      '</collision></link></robot>'))
        self.tf = StaticTransformBroadcaster(self.bridge)
        t = TransformStamped()
        t.header.frame_id, t.child_frame_id = "base_link", "test_laser"
        t.transform.translation.x, t.transform.rotation.w = .06, 1.
        self.tf.sendTransform(t)
        self.output = self.guard.create_publisher(Twist, "/sim/cmd_vel_safe", 1)
        self.commands = []
        self.guard.create_subscription(Twist, "/cmd_vel", self.relay, 5)
        self.bridge.create_subscription(Twist, "/sim/cmd_vel_safe", lambda m: None, 1)
        self.status, self.map = {}, None
        self.bridge.create_subscription(String, "/exploration/status",
                                        lambda msg: setattr(self, "status", yaml.safe_load(msg.data)), durable)
        self.bridge.create_subscription(OccupancyGrid, "/exploration/map",
                                        lambda msg: setattr(self, "map", msg), durable)
        self.markers = None
        self.bridge.create_subscription(MarkerArray, "/exploration/topology",
                                        lambda msg: setattr(self, "markers", msg), 1)
        self.services = {name: self.bridge.create_client(Trigger, "/exploration/" + name)
                         for name in ("start", "pause", "resume", "recover", "stop", "save")}
        self.epoch = time.monotonic()
        self.sim_offset = 20
        self.frame, self.bad_beams, self.odom_on, self.frozen = "test_laser", False, True, False
        self.closed_room = False
        self.seq = 0
        self.bridge.create_timer(.025, self.sensors)
        self.log = tempfile.TemporaryFile(mode="w+")
        self.semantics = self._testMethodName != "test_completed_snapshot"
        command = [BINARY, "--ros-args", "--params-file", PARAMS,
                   "-p", "room_semantics:=" + str(self.semantics).lower(),
                   "-p", "map_cells:=128", "-p", "save_directory:=" + self.temp.name,
                   *getattr(self, "extra_node_args", ())]
        if hasattr(self, "launch_command"):
            command = self.launch_command(command)
        env = os.environ.copy()
        if self._testMethodName == "test_slow_failed_export":
            # 只在这个子进程的 ament 索引中模拟慢速、失败的图片导出器。
            prefix = Path(self.temp.name) / "slow_export"
            marker = prefix / "share/ament_index/resource_index/packages/autonomous_exploration"
            marker.parent.mkdir(parents=True)
            marker.touch()
            renderer = prefix / "lib/autonomous_exploration/render_trajectory.py"
            renderer.parent.mkdir(parents=True)
            renderer.write_text("#!/bin/sh\nsleep 4\nexit 1\n")
            renderer.chmod(0o755)
            env["AMENT_PREFIX_PATH"] = str(prefix) + os.pathsep + env["AMENT_PREFIX_PATH"]
        self.proc = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT, env=env)
        self.addCleanup(self.shutdown)

    def shutdown(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.log.close()
        self.executor.shutdown()
        self.bridge.destroy_node()
        self.guard.destroy_node()
        rclpy.shutdown()

    def relay(self, msg):
        self.commands.append((msg.linear.x, msg.angular.z))
        self.output.publish(msg)

    # 由夹具发布时钟、位姿和扫描，可以单独制造断流、时间回拨或异常读数。
    def sensors(self):
        if not self.frozen:
            self.t = self.sim_offset + (time.monotonic() - self.epoch) * getattr(self, "sim_rate", 1.)
        stamp = rclpy.time.Time(nanoseconds=int(self.t * 1e9)).to_msg()
        self.clock_pub.publish(Clock(clock=stamp))
        if self.odom_on:
            o = Odometry()
            o.header.frame_id, o.child_frame_id, o.header.stamp = "odom", "base_link", stamp
            o.pose.pose.orientation.w = 1.
            self.odom_pub.publish(o)
        self.seq += 1
        if self.seq % getattr(self, "scan_period", 4) == 0 and getattr(self, "scan_on", True):
            s = LaserScan()
            s.header.frame_id, s.header.stamp = self.frame, stamp
            s.angle_min, s.angle_increment = -math.pi, 2 * math.pi / 360
            s.angle_max = s.angle_min + 359 * s.angle_increment
            s.range_min, s.range_max = .12, 2.
            s.ranges = [float("nan") if self.bad_beams else float("inf")] * 360
            if self.closed_room:
                s.ranges = [.85 / max(abs(math.cos(i * math.tau / 360)),
                                      abs(math.sin(i * math.tau / 360))) for i in range(360)]
            self.scan_pub.publish(s)

    def wait_for(self, predicate, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end and self.proc.poll() is None:
            self.executor.spin_once(timeout_sec=.03)
            if predicate():
                return
        self.log.seek(0)
        self.fail(f"等待超时，状态 {self.status}，进程日志 {self.log.read()[-1200:]}")

    def call(self, name, success=True):
        client = self.services[name]
        self.wait_for(client.service_is_ready)
        future = client.call_async(Trigger.Request())
        self.wait_for(future.done)
        response = future.result()
        self.assertEqual(response.success, success, response.message)
        return response

    def state(self, value):
        self.wait_for(lambda: self.status.get("state") == value)

    def zero(self):
        self.commands.clear()
        self.wait_for(lambda: len(self.commands) >= 5)
        self.assertTrue(all(v == (0., 0.) for v in self.commands[-4:]), self.commands[-5:])

    def check_image(self, snapshot):
        image = snapshot / "trajectory-map.png"
        self.assertEqual((Path(self.temp.name) / "latest-trajectory.png").resolve(strict=True), image)
        with Image.open(image) as png:
            self.assertEqual(png.format, "PNG")
            self.assertGreater(png.height, 107)
            png.verify()
        if self.semantics:
            report = json.loads((snapshot / "objects.json").read_text())
            self.assertEqual(report["vision_status"], "no_frames")
            self.assertEqual(report["confirmed_total"], 0)
            self.assertEqual(report["map_frame"], "odom")
            with Image.open(snapshot / "room-summary.png") as semantic:
                self.assertGreaterEqual(semantic.width, 1920)
                semantic.verify()
        return image

    # 通过终态快照和导出图检查服务、后台线程以及退出写盘是否正确衔接。
    def test_completed_snapshot(self):
        self.closed_room = True
        self.wait_for(lambda: self.status.get("input_ready") and self.status.get("state") == "IDLE")
        self.call("start")
        self.state("COMPLETED")
        self.assertEqual(self.status["archive_state"], "SAVED")
        self.wait_for(lambda: bool(list(Path(self.temp.name).glob("completed-*/metrics.csv"))))
        snapshot = next(Path(self.temp.name).glob("completed-*"))
        summary = yaml.safe_load((snapshot / "summary.yaml").read_text())
        self.assertTrue(summary["returned_home"])
        self.assertEqual(summary["reachable_frontiers_at_last_check"], 0)
        self.assertEqual(self.status["dfs_stack"], [0])
        self.wait_for(lambda: self.markers and any(m.ns == "nodes" for m in self.markers.markers))
        self.assertIn("Start", {m.text for m in self.markers.markers})
        self.assertFalse(any(m.ns == "paths" for m in self.markers.markers))

        self.assertTrue((snapshot / "trajectory_modes.csv").is_file())
        self.check_image(snapshot)
        self.assertEqual(self.commands[-1], (0., 0.))

    def test_slow_failed_export(self):
        self.closed_room = True
        self.wait_for(lambda: self.status.get("input_ready") and self.status.get("state") == "IDLE")
        self.call("start")
        self.state("SAVING")
        self.assertFalse(self.status["input_ready"])
        self.assertTrue(self.status["stop_requested"])
        self.assertEqual(self.status["archive_state"], "SAVING")
        self.assertIn("保存", self.call("start", False).message)
        self.assertIn("保存", self.call("save", False).message)
        # 保存未结束时也必须保持心跳，重复收到同一条缓存消息不算更新。
        for _ in range(2):
            previous = self.status
            self.wait_for(lambda: self.status is not previous, timeout=1.9)
            self.assertEqual(self.status["state"], "SAVING")
        self.state("COMPLETED")
        self.assertEqual(self.status["archive_state"], "FAILED")
        self.assertTrue(self.commands)
        self.assertTrue(all(v == (0., 0.) for v in self.commands))

    def test_interrupt_saves_active_run(self):
        self.wait_for(lambda: self.status.get("input_ready"))
        self.call("start")
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        self.proc.send_signal(signal.SIGINT)
        self.assertEqual(self.proc.wait(timeout=8), 0)
        snapshots = list(Path(self.temp.name).glob("failure-*"))
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(yaml.safe_load((snapshots[0] / "summary.yaml").read_text())["state"], "INCOMPLETE")
        self.check_image(snapshots[0])

    # 按服务和传感器变化推进状态，逐次核对速度门控与故障后的恢复条件。
    def test_lifecycle_and_faults(self):
        self.state("IDLE")
        self.call("recover", False)
        self.wait_for(lambda: self.map is not None)
        self.assertEqual(self.map.header.frame_id, "odom")
        self.wait_for(lambda: self.status.get("input_ready"))
        self.call("start")
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        self.call("pause")
        self.call("pause", False)
        self.state("PAUSED")
        self.zero()
        self.call("resume")
        for field, bad, good in [("bad_beams", True, False),
                                 ("frame", "missing_laser", "test_laser"),
                                 ("odom_on", False, True), ("frozen", True, False)]:
            setattr(self, field, bad)
            self.state("EMERGENCY_STOP")
            self.zero()
            setattr(self, field, good)
            before = self.seq
            self.wait_for(lambda: self.seq >= before + 14 and self.status.get("input_ready"))
            self.call("resume")
            self.wait_for(lambda: self.status.get("state") != "EMERGENCY_STOP")
        self.call("pause")
        self.sim_offset -= 10
        self.state("EMERGENCY_STOP")
        self.zero()
        self.call("resume", False)
        stopped = self.call("stop")
        snapshot = next(Path(self.temp.name).glob("failure-*"))
        self.assertIn(str(self.check_image(snapshot)), stopped.message)
        self.state("INCOMPLETE")
        saved = Path(self.call("save").message)
        self.check_image(saved)
        self.assertTrue((saved / "map.pgm").is_file())
        self.assertIsNone(yaml.safe_load((saved / "summary.yaml").read_text())["home_error_m"])
        self.call("start")
        self.call("stop")
        self.assertEqual(len(list(Path(self.temp.name).glob("failure-*/trajectory-map.png"))), 2)
        self.assertEqual(len({json.loads(f.read_text())["mission_id"]
                              for f in Path(self.temp.name).glob("failure-*/objects.json")}), 2)


if __name__ == "__main__":
    unittest.main()
