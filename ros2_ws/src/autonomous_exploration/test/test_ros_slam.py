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
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Imu
from tf2_ros import TransformBroadcaster
from visualization_msgs.msg import Marker, MarkerArray


class Modes(fixture.RosSafety):
    def launch_command(self, command):
        if self.mode == "mock":
            slow = self._testMethodName == "test_slow_scan_mock"
            if slow:
                self.sim_rate, self.scan_period = .25, 14
            return [*command, "-p", "fixed_frame:=map", "-p", "use_slam:=true",
                    "-p", "room_semantics:=" + ("true" if slow else "false"),
                    "-p", "tf_timeout:=" + ("0.22" if slow else "0.4"),
                    "-p", "slam_map_timeout:=2.2"]
        config = yaml.safe_load(Path(fixture.PARAMS).read_text())
        config["autonomous_exploration"]["ros__parameters"].update(
            save_directory=self.temp.name, map_cells=128,
            control_timing_file=str(Path(self.temp.name) / "control.csv"))
        path = Path(self.temp.name) / "params.yaml"
        path.write_text(yaml.safe_dump(config))
        # 实际 Toolbox 建图、保存与重载走无定位参数的常用入口。重复实例测试仍显式指定。
        mode = [] if self._testMethodName == "test_launch_slam" else ["localization:=" + self.mode]
        return ["ros2", "launch", "autonomous_exploration", "exploration.launch.py", *mode, "semantics:=false", "params_file:=" + str(path)]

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
        if self.have_tf and getattr(self, "map_tf_on", True):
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

    def resume_mock_after_update(self):
        # 模拟地图每 32 个 tick 提交。避开刚发布地图而顶点尚未提交的窗口，
        # 此时拒绝恢复是正确的。仍要求一次显式请求成功，且此前一直是急停。
        self.wait_for(lambda: self.status.get("input_ready") and
                      self.status.get("state") == "EMERGENCY_STOP" and
                      8 <= self.seq % 32 <= 20)
        self.assertEqual(self.commands[-1], (0., 0.))
        self.call("resume")
        self.wait_for(lambda: self.status.get("state") != "EMERGENCY_STOP")

    def test_pending_tf_mock(self):
        # 构造有效帧已老于 400 ms、队首却仍在 TF 插值期限内的短暂积压。
        # 仿真时钟比墙钟快，确保两种时间的超时判断可以分别覆盖。
        self.sim_rate = 1.9
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: self.seq % 4 == 1 and self.commands and
                      self.commands[-1] != (0., 0.))
        self.have_tf = False
        mark = self.seq
        self.wait_for(lambda: self.seq >= mark + 8)
        self.frozen = True
        self.commands.clear()
        self.wait_for(lambda: self.commands and self.commands[-1] == (0., 0.))
        # 迟到的变换先补齐相同时间轴上的待处理帧，不再调用 resume。
        self.have_tf = True
        mark = self.seq
        self.wait_for(lambda: self.seq >= mark + 2)
        self.sim_offset = self.t - (time.monotonic() - self.epoch) * self.sim_rate
        self.frozen = False
        self.commands.clear()
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        self.assertNotEqual(self.status["state"], "EMERGENCY_STOP")
        self.have_tf = False
        self.state("EMERGENCY_STOP")
        self.assertIn("pending_s=", self.status["reason"])
        self.zero()
        self.call("resume", False)

    def test_delayed_graph_mock(self):
        # 板端大图重建期间，墙钟与仿真都已超过 400 ms，雷达仍按 10 Hz 到达。
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: self.seq % 4 == 1 and self.commands and
                      self.commands[-1] != (0., 0.))
        self.have_tf = False
        mark = self.seq
        self.wait_for(lambda: self.seq >= mark + 19)
        self.commands.clear()
        self.wait_for(lambda: self.seq >= mark + 24)
        self.assertTrue(self.commands)
        self.assertTrue(all(v == (0., 0.) for v in self.commands))
        self.have_tf = True
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        # 真断流不能靠新入队的雷达无限延长等待，也不因 TF 恢复而自动解锁。
        self.have_tf = False
        self.state("EMERGENCY_STOP")
        self.assertIn("TF", self.status["reason"])
        self.have_tf = True
        self.ready()
        self.assertEqual(self.status["state"], "EMERGENCY_STOP")
        self.zero()

    def test_loop_closure_mock(self):
        # 连续回环计算阻塞 map → odom 一秒，轮速、局部 TF、队尾激光仍新鲜。
        self.sim_rate = .7
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: self.seq % 4 == 1 and self.commands and
                      self.commands[-1] != (0., 0.))
        self.map_tf_on = False
        mark = self.seq
        self.wait_for(lambda: self.seq >= mark + 21)
        self.commands.clear()
        self.wait_for(lambda: self.seq >= mark + 41)
        self.assertGreaterEqual(len(self.commands), 5)
        self.assertTrue(all(v == (0., 0.) for v in self.commands))
        self.call("resume", False)
        self.map_tf_on = True
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands) or
                      self.status.get("state") == "EMERGENCY_STOP")
        self.assertNotEqual(self.status["state"], "EMERGENCY_STOP", self.status.get("reason"))
        self.map_tf_on = False
        self.state("EMERGENCY_STOP")
        self.assertIn("TF", self.status["reason"])
        self.zero()
        self.map_tf_on = True
        self.ready()
        self.assertEqual(self.status["state"], "EMERGENCY_STOP")
        self.zero()

    def test_delayed_odom_mock(self):
        # 仿真端和链路短暂停顿，墙钟已超过 300 ms，传感器时间只走了约 40 ms。
        self.sim_rate = .1
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: self.seq % 4 == 1 and self.commands and
                      self.commands[-1] != (0., 0.))
        self.odom_on = False
        mark = self.seq
        self.wait_for(lambda: self.seq >= mark + 15)
        self.assertEqual(self.commands[-1], (0., 0.))
        self.commands.clear()
        self.odom_on = True
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands) or
                      self.status.get("state") == "EMERGENCY_STOP")
        self.assertNotEqual(self.status["state"], "EMERGENCY_STOP", self.status.get("reason"))
        # 同样的慢时钟下持续断流仍应锁存，不能随新帧自行解锁。
        self.odom_on = False
        self.state("EMERGENCY_STOP")
        self.assertIn("里程计", self.status["reason"])
        self.assertIn("wall_age_s=", self.status["reason"])
        self.zero()
        self.call("resume", False)
        self.odom_on = True
        self.ready()
        self.assertEqual(self.status["state"], "EMERGENCY_STOP")
        self.zero()
        self.resume_mock_after_update()
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))

    def test_delayed_scan_mock(self):
        # 上一帧有效。仿真只走过约 0.15 s，接收端已经等待了约 0.6 s。
        self.sim_rate = .25
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: self.seq % 4 == 1 and self.commands and
                      self.commands[-1] != (0., 0.))
        mark = self.seq
        self.scan_on = False
        self.wait_for(lambda: self.seq >= mark + 20)
        self.commands.clear()
        self.wait_for(lambda: self.seq >= mark + 23)
        self.assertTrue(self.commands)
        self.assertTrue(all(v == (0., 0.) for v in self.commands))
        self.scan_on = True
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands) or
                      self.status.get("state") == "EMERGENCY_STOP")
        self.assertNotEqual(self.status["state"], "EMERGENCY_STOP", self.status.get("reason"))
        self.scan_on = False
        self.state("EMERGENCY_STOP")
        self.assertIn("激光雷达断流", self.status["reason"])
        self.zero()
        self.call("resume", False)
        self.scan_on = True
        self.ready()
        self.assertEqual(self.status["state"], "EMERGENCY_STOP")
        self.zero()

    def test_ordered_odom_mock(self):
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        odom = Odometry()
        odom.header.frame_id, odom.child_frame_id = "odom", "base_link"
        odom.pose.pose.orientation.w = 1.
        for _ in range(40):
            before = self.seq
            self.wait_for(lambda: self.seq > before)
            for offset in range(1, 9):
                odom.header.stamp = rclpy.time.Time(nanoseconds=int(self.t*1e9)+offset).to_msg()
                self.odom_pub.publish(odom)
        current = self.status
        self.wait_for(lambda: self.status is not current)
        self.assertNotEqual(self.status["state"], "EMERGENCY_STOP", self.status.get("reason"))
        # 真正的倒退消息仍须触发保护，不可静默跳过。
        odom.header.stamp = rclpy.time.Time(nanoseconds=int(self.t*1e9)-10000000).to_msg()
        self.odom_pub.publish(odom)
        self.state("EMERGENCY_STOP")
        self.assertIn("里程计", self.status["reason"])
        self.zero()

    def test_delayed_pose_mock(self):
        self.sim_rate = .5
        self.map_on = self.pose_on = True
        self.ready()
        self.call("start")
        self.wait_for(lambda: self.seq % 8 == 0 and self.commands and
                      self.commands[-1] != (0., 0.))
        mark = self.seq
        self.pose_on = False
        # 仿真仅过去 0.9 s。匹配心跳超出墙钟期限后一直制动。
        self.wait_for(lambda: self.seq >= mark + 67)
        self.commands.clear()
        self.wait_for(lambda: self.seq >= mark + 71)
        self.assertTrue(self.commands)
        self.assertTrue(all(v == (0., 0.) for v in self.commands))
        self.pose_on = True
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        self.pose_on = False
        self.state("EMERGENCY_STOP")
        self.assertIn("匹配心跳", self.status["reason"])
        self.zero()
        self.call("resume", False)

    def test_slow_scan_mock(self):
        # 每 350 ms 收到一帧，仿真时间只过 87.5 ms。中间必须制动，不能把收包间隔当成 TF 故障。
        self.map_on = self.pose_on = True
        summaries = []
        self.bridge.create_subscription(fixture.String, "/exploration/slam_anchors",
                                        lambda msg: summaries.append(fixture.json.loads(msg.data)), 1)
        self.ready()
        self.wait_for(lambda: bool(summaries))
        self.assertEqual(summaries[-1]["vertices"], [[0, 3, 0]])
        self.assertEqual(summaries[-1]["frame"], "map")
        self.assertGreater(summaries[-1]["stamp_ns"], 0)
        self.assertEqual(self.status["fixed_frame"], "map")
        self.assertEqual(self.status["map_source"], "slam_toolbox")
        self.assertIn("current_motion", self.status)
        # 在刚收到新扫描的窗口启动。
        self.wait_for(lambda: self.seq % self.scan_period == 2)
        self.call("start")
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        self.wait_for(lambda: self.seq % self.scan_period == 1)
        self.commands.clear()
        self.wait_for(lambda: self.seq % self.scan_period == 13)
        self.assertTrue(self.commands)
        self.assertEqual(self.commands[-1], (0., 0.))
        self.commands.clear()
        self.wait_for(lambda: any(v != (0., 0.) for v in self.commands))
        self.scan_on = False
        self.state("EMERGENCY_STOP")
        self.assertIn("rx_s=", self.status["reason"])
        self.zero()
        self.call("resume", False)
        self.scan_on = True
        self.ready()
        self.assertEqual(self.status["state"], "EMERGENCY_STOP")
        self.zero()

    def test_watchdogs_mock(self):
        self.wait_for(lambda: self.seq >= 70)
        def listener(topic):
            return [e.qos_profile for e in self.bridge.get_subscriptions_info_by_topic(topic)
                    if e.node_name == "autonomous_exploration"]
        self.wait_for(lambda: listener("/tf") and listener("/tf_static"))
        self.assertEqual(listener("/tf")[0].reliability, ReliabilityPolicy.BEST_EFFORT)
        static = listener("/tf_static")[0]
        self.assertEqual(static.reliability, ReliabilityPolicy.RELIABLE)
        self.assertEqual(static.durability, DurabilityPolicy.TRANSIENT_LOCAL)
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
            if flag == "have_tf":
                self.assertIn("TF", self.status["reason"])
                self.assertIn("aligned_s=", self.status["reason"])
            self.zero()
            self.call("resume", False)
            setattr(self, flag, True)
            self.ready()
            self.resume_mock_after_update()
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
        self.resume_mock_after_update()
        invalid.header.stamp = rclpy.time.Time(nanoseconds=int(self.t*1e9)+1).to_msg()
        invalid.twist.twist.linear.x = 0.
        invalid.pose.pose.position.x = .16
        self.odom_pub.publish(invalid)
        self.state("EMERGENCY_STOP")
        self.zero()
        self.ready()
        self.resume_mock_after_update()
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
        # 停止服务返回后，等终态和归档结果发布再关闭进程。
        self.wait_for(lambda: self.status.get("archive_state") in ("SAVED", "FAILED"))
        self.assertEqual(self.status["archive_state"], "SAVED")
        self.assertEqual(self.status["state"], "INCOMPLETE")
        self.proc.send_signal(signal.SIGINT)
        # Relaunch uses the same isolated guard. Drain parameter requests while the old client exits.
        deadline = time.monotonic()+12
        while self.proc.poll() is None and time.monotonic() < deadline:
            self.executor.spin_once(timeout_sec=.03)
        self.proc.wait(timeout=1)
        timing = Path(self.temp.name) / "control.csv"
        if not timing.exists():
            self.log.seek(0)
            self.fail(f"控制周期记录未写出，进程日志 {self.log.read()[-2000:]}")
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

    def test_duplicate_slam(self):
        self.ready()
        first_revision = self.status["map_revision"]
        for mode in ("slam", "imu"):
            args = [f"localization:={mode}" if arg.startswith("localization:=") else arg
                    for arg in self.proc.args]
            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True) as other:
                try:
                    self.wait_for(lambda: other.poll() is not None)
                finally:
                    if other.poll() is None:
                        other.send_signal(signal.SIGINT)
                output = other.communicate(timeout=10)[0]
                self.assertNotEqual(other.returncode, 0, output)
                self.assertIn("拒绝重复启动", output)
                self.assertNotIn("process started with pid", output)
        self.wait_for(lambda: self.status.get("map_revision", 0) > first_revision)
        self.assertTrue(self.status["input_ready"])
        self.assertEqual(self.status["state"], "IDLE")
        self.assertFalse(self.commands)
        for topic in ("/cmd_vel", "/map", "/pose", "/exploration/status"):
            self.assertEqual(self.bridge.count_publishers(topic), 1, topic)

    def test_launch_slam(self):
        self.assertFalse(any(a.startswith("localization:=") for a in self.proc.args))
        self.ready()
        self.assertEqual(self.status["map_source"], "slam_toolbox")
        self.assertEqual(self.status["fixed_frame"], "map")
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
        revision = self.status["map_revision"]
        self.call("start")
        # 恢复后与返航停稳后各做一次前沿复核。每次确认都要等一个独立的地图版本。
        settings = yaml.safe_load(Path(fixture.PARAMS).read_text())
        checks = settings["autonomous_exploration"]["ros__parameters"]["frontier_confirmations"]
        deadline = (2 * checks + 1) * params["map_update_interval"] + 4.
        self.wait_for(lambda: self.status.get("state") in
                      ("COMPLETED", "ERROR", "EMERGENCY_STOP", "INCOMPLETE"), timeout=deadline)
        self.assertEqual(self.status["state"], "COMPLETED", self.status.get("reason"))
        self.assertGreaterEqual(self.status["map_revision"] - revision, checks)
        self.assertFalse(any(cmd != (0., 0.) for cmd in self.commands))
        self.assertEqual(self.status["dfs_stack"], [0])


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(Modes(name) for name in Modes.__dict__ if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
