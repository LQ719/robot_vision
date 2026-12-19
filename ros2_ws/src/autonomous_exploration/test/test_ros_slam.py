"""Exercise historical TF and watchdogs with isolated DDS endpoints, plus real launch processes."""
import signal
import subprocess
import statistics
import time
import psutil
from pathlib import Path
import unittest

import test_ros_safety as fixture
import rclpy
import yaml
from ament_index_python.packages import get_package_prefix, get_package_share_directory, PackageNotFoundError
from rcl_interfaces.srv import GetParameters
from rclpy.parameter import parameter_value_to_python
from geometry_msgs.msg import PoseWithCovarianceStamped, TransformStamped, Twist
from nav_msgs.msg import OccupancyGrid, Odometry
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import Imu
from tf2_ros import TransformBroadcaster
from visualization_msgs.msg import Marker, MarkerArray


class Modes(fixture.RosSafety):
    def launch_command(self, command):
        if self.mode == "mock":
            return [*command, "-p", "fixed_frame:=map", "-p", "use_slam:=true",
                    "-p", "room_semantics:=false", "-p", "slam_map_timeout:=2.2"]
        config = yaml.safe_load(Path(fixture.PARAMS).read_text())
        config["autonomous_exploration"]["ros__parameters"].update(
            save_directory=self.temp.name, map_cells=128,
            control_timing_file=str(Path(self.temp.name) / "control.csv"))
        path = Path(self.temp.name) / "params.yaml"
        path.write_text(yaml.safe_dump(config))
        return ["ros2", "launch", "autonomous_exploration", "exploration.launch.py",
                "localization:=" + self.mode, "semantics:=false", "params_file:=" + str(path)]

    def setUp(self):
        self.mode = self._testMethodName.split("_")[-1]
        if self.mode == "slam":
            try:
                get_package_prefix("slam_toolbox")
            except PackageNotFoundError:
                self.skipTest("Humble slam_toolbox not installed")
        super().setUp()
        self.dynamic = TransformBroadcaster(self.bridge)
        self.closed_room = self.mode != "mock"
        self.have_tf = True
        if self.mode == "imu":
            self.imu_pub = self.bridge.create_publisher(Imu, "/imu", 5)
        if self.mode == "mock":
            self.fake = rclpy.create_node("slam_toolbox")
            self.executor.add_node(self.fake)
            self.addCleanup(self.fake.destroy_node)
            self.map_on = self.pose_on = False
            self.map_pub = self.fake.create_publisher(OccupancyGrid, "/map",
                QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
            self.graph_pub = self.fake.create_publisher(MarkerArray, "/slam_toolbox/graph_visualization", 1)
            self.pose_pub = self.fake.create_publisher(PoseWithCovarianceStamped, "/pose", 5)
            self.global_tf = TransformBroadcaster(self.fake)

    def sensors(self):
        super().sensors()
        stamp = rclpy.time.Time(nanoseconds=int(self.t*1e9)).to_msg()
        odom = TransformStamped()
        odom.header.stamp, odom.header.frame_id, odom.child_frame_id = stamp, "odom", "base_link"
        odom.transform.rotation.w = 1.
        self.dynamic.sendTransform(odom)
        if self.mode == "imu":
            imu = Imu()
            imu.header.stamp, imu.header.frame_id = stamp, "base_link"
            imu.orientation.w = 1.
            self.imu_pub.publish(imu)
        if self.mode != "mock":
            return
        if self.have_tf:
            tr = TransformStamped()
            tr.header.stamp, tr.header.frame_id, tr.child_frame_id = stamp, "map", "odom"
            tr.transform.translation.x, tr.transform.rotation.w = 3., 1.
            self.global_tf.sendTransform(tr)
        if self.pose_on and self.seq % 8 == 0:
            p = PoseWithCovarianceStamped()
            p.header.stamp, p.header.frame_id = stamp, "map"
            p.pose.pose.position.x, p.pose.pose.orientation.w = 3., 1.
            self.pose_pub.publish(p)
        if self.map_on and self.seq % 32 == 0:
            m = OccupancyGrid()
            m.header.stamp, m.header.frame_id = stamp, "map"
            m.info.width, m.info.height, m.info.resolution = 120, 80, .05
            m.info.origin.position.y, m.info.origin.orientation.w = -2., 1.
            m.data = [-1 if x < 15 or x > 98 or y < 9 or y > 71 else 0
                      for y in range(80) for x in range(120)]
            self.map_pub.publish(m)
            v = Marker(ns="slam_toolbox", id=0, action=Marker.ADD)
            v.header = m.header
            v.pose.position.x = 3.
            self.graph_pub.publish(MarkerArray(markers=[v]))

    def ready(self):
        self.wait_for(lambda: self.status.get("input_ready") and self.map, timeout=18)

    def test_watchdogs_mock(self):
        self.wait_for(lambda: self.seq >= 70)
        self.call("start", False)
        self.assertFalse(self.commands)
        self.map_on = self.pose_on = True
        self.ready()
        self.assertEqual((self.map.info.width, self.map.info.height), (120, 80))
        self.assertAlmostEqual(self.status["last_scan_pose_x"], 3.)
        self.call("start")
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        for flag in ("have_tf", "map_on", "pose_on"):
            setattr(self, flag, False)
            self.state("EMERGENCY_STOP")
            self.zero()
            self.call("resume", False)
            setattr(self, flag, True)
            self.ready()
            self.call("resume")
            self.wait_for(lambda: self.status.get("state") != "EMERGENCY_STOP")
        # 一个异常样本后紧接着收到合法数据，20 Hz 定时器仍应锁存停车。
        invalid = Odometry()
        invalid.header.frame_id, invalid.child_frame_id = "odom", "base_link"
        invalid.header.stamp = rclpy.time.Time(nanoseconds=int(self.t*1e9)).to_msg()
        invalid.pose.pose.orientation.w = 1.
        invalid.twist.twist.linear.x = float("nan")
        self.odom_pub.publish(invalid)
        self.state("EMERGENCY_STOP")
        self.zero()
        self.ready()
        self.call("resume")
        self.wait_for(lambda: self.status.get("state") != "EMERGENCY_STOP")
        invalid.header.stamp = rclpy.time.Time(nanoseconds=int(self.t*1e9)+1).to_msg()
        invalid.twist.twist.linear.x = 0.
        invalid.pose.pose.position.x = .16
        self.odom_pub.publish(invalid)
        self.state("EMERGENCY_STOP")
        self.zero()
        self.ready()
        self.call("resume")
        self.wait_for(lambda: self.status.get("state") != "EMERGENCY_STOP")
        # Merely discovering a competing safe velocity publisher must inhibit the robot.
        self.fake.create_publisher(Twist, "/sim/cmd_vel_safe", 1)
        self.state("EMERGENCY_STOP")
        self.zero()
        self.call("resume", False)
        self.call("stop")

    def sample_idle(self):
        root = psutil.Process(self.proc.pid)
        tasks = root.children()
        self.assertTrue(tasks)
        def usage():
            return sum(sum(p.cpu_times()[:2]) for p in tasks)
        start, cpu = time.monotonic(), usage()
        seq = self.seq
        self.wait_for(lambda: self.seq >= seq + 120)
        elapsed = time.monotonic()-start
        rss = sum(p.memory_info().rss for p in tasks) / 1048576
        print(f"IDLE {self.mode} {elapsed:.2f}s CPU {(usage()-cpu)*100/elapsed:.2f}% RSS {rss:.2f}MiB")

    def finish_launch(self):
        self.proc.send_signal(signal.SIGINT)
        # Relaunch uses the same isolated guard. Drain parameter requests while the old client exits.
        deadline = time.monotonic()+12
        while self.proc.poll() is None and time.monotonic() < deadline:
            self.executor.spin_once(timeout_sec=.03)
        self.proc.wait(timeout=1)
        timing = Path(self.temp.name) / "control.csv"
        rows = [int(line.split(",")[0]) for line in timing.read_text().splitlines()[2:]]
        periods = [(b-a)*1e-6 for a,b in zip(rows, rows[1:])]
        median = statistics.median(periods)
        p95 = statistics.quantiles(periods,n=100)[94]
        print(f"PERIOD {self.mode} n={len(periods)} median={median:.3f}ms p95={p95:.3f}ms")
        self.assertTrue(42 < median < 58)
        timing.unlink()

    def test_launch_imu(self):
        self.ready()
        self.sample_idle()
        self.assertTrue(self.map.header.frame_id.startswith("exploration_imu_odom_"))
        self.assertFalse(self.commands)
        self.call("start")
        self.call("stop")
        self.finish_launch()

    def test_launch_wheel(self):
        self.ready()
        self.assertEqual(self.map.header.frame_id, "odom")
        self.assertFalse(self.commands)
        self.call("start")
        self.call("stop")

    def test_launch_slam(self):
        self.ready()
        # LaserAssistant 在收到第一帧后才声明量程。进程栈在节点构造前单独读取。
        config = Path(get_package_share_directory("autonomous_exploration"))/"config/slam_humble.yaml"
        params = yaml.safe_load(config.read_text())["slam_toolbox"]["ros__parameters"]
        params.pop("stack_size_to_use")
        client = self.bridge.create_client(GetParameters, "/slam_toolbox/get_parameters")
        self.wait_for(client.service_is_ready)
        future = client.call_async(GetParameters.Request(names=list(params)))
        self.wait_for(future.done)
        values = [parameter_value_to_python(v) for v in future.result().values]
        self.assertEqual(list(params.values()), values)
        self.assertEqual(self.map.header.frame_id, "map")
        self.sample_idle()
        self.assertFalse(self.commands)
        self.call("start")
        self.state("CHECKING_FRONTIER")
        self.call("pause")
        self.zero()
        saved = Path(self.call("save").message)
        self.assertFalse((saved / "map_odds.bin").exists())
        for name in ("slam.posegraph", "slam.data", "slam_manifest.json", "anchors.csv", "map.pgm"):
            self.assertGreater((saved / name).stat().st_size, 0)
        self.call("stop")
        self.finish_launch()
        self.status, self.commands, self.map = {}, [], None
        self.proc = subprocess.Popen([*self.launch_command([]), "slam_snapshot:=" + str(saved)],
                                     stdout=self.log, stderr=subprocess.STDOUT)
        self.ready()
        self.call("start", False)
        self.call("recover")
        self.call("resume", False)
        self.assertFalse(any(cmd != (0., 0.) for cmd in self.commands))
        self.call("start")
        self.state("COMPLETED")
        self.assertEqual(self.status["dfs_stack"], [0])


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(Modes(name) for name in Modes.__dict__ if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
