"""在仅本机 DDS 域验收 SLAM 总览。RS_CHECK_NPU=1 额外核对板端授权快照。"""
import json
import os
import re
from pathlib import Path
import threading
import unittest
import uuid

import rclpy
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from nav_msgs.msg import OccupancyGrid, Odometry, Path as RosPath
from playwright.sync_api import expect, sync_playwright
from std_msgs.msg import String

import test_integration as base


class SlamOverview(unittest.TestCase):
    setUp = base.Integration.setUp
    tearDown = base.Integration.tearDown
    enter_temp = base.Integration.enter_temp
    launch = base.Integration.launch
    get = base.Integration.get
    start_server = base.Integration.start_server

    def test_overview(self):
        os.environ.update(ROS_DOMAIN_ID="203", ROS_LOCALHOST_ONLY="1",
                          RS_RUNTIME=str(Path(self.temp) / "rt"), ROBOTSCOPE_BIN=str(base.BIN),
                          ROBOTSCOPE_TRACE="test-" + uuid.uuid4().hex)
        self.start_server()
        npu = os.getenv("RS_CHECK_NPU") == "1"
        agent = self.launch(base.ROOT / "scripts/run", "remote", "--ros", "--port", self.port,
                            "--device", "SLAM-test", *(["--npu"] if npu else []))
        rclpy.init()
        self.addCleanup(rclpy.try_shutdown)
        node = rclpy.create_node("test_robot_overview", enable_rosout=False)
        self.addCleanup(node.destroy_node)
        pose = PoseWithCovarianceStamped()
        pose.header.frame_id = "map"
        pose.pose.pose.position.x, pose.pose.pose.position.y = -1.25, 2.5
        wheel = Odometry()
        wheel.header.frame_id, wheel.pose.pose.position.x = "odom", 123.
        trail = RosPath()
        trail.header.frame_id = "map"
        for x, y in [(0., 0.), (-1.5, .3), (-1.25, 2.5)]:
            point = PoseStamped()
            point.header.frame_id = "map"
            point.pose.position.x, point.pose.position.y = x, y
            trail.poses.append(point)
        turn = PoseStamped()
        turn.header.frame_id = "map"
        turn.pose.position.x, turn.pose.position.y = .25, 2.5
        plan = RosPath(header=trail.header, poses=[trail.poses[-1], turn, trail.poses[0]])
        grid = OccupancyGrid()
        grid.header.frame_id = "map"
        grid.info.width, grid.info.height, grid.info.resolution = 100, 90, .05
        grid.info.origin.position.x, grid.info.origin.position.y = -3., -1.
        grid.data = [-1 if x < 5 or y < 5 else 100 if x in (5, 99) or y in (5, 89)
                     or x == 43 and 26 < y < 63 else 0 for y in range(90) for x in range(100)]
        nav = String(data=json.dumps(dict(state="BACKTRACKING", current_motion="BACKTRACK",
                                         map_source="slam_toolbox", input_ready=True, plans=24,
                                         distance_m=8.39, fixed_frame="map")))
        visual = String(data=json.dumps(dict(mission_id="test-only", detections=[],
                        metrics=dict(inference_ms=57.7, input_fps=10., detection_fps=2.5,
                                     local_arrival_to_result_ms=130.))))
        topics = {"/pose": pose, "/exploration/map": grid, "/odom": wheel, "/exploration/status": nav,
                  "/exploration/trajectory": trail, "/exploration/global_path": plan,
                  "/exploration/semantic_detections": visual}
        pairs = [(node.create_publisher(type(msg), topic, 1), msg) for topic, msg in topics.items()]
        done, expire = threading.Event(), threading.Event()

        def publish():
            while not done.wait(.15):
                for pub, msg in pairs:
                    if expire.is_set() and (msg is visual or msg is pose):
                        continue
                    if hasattr(msg, "header"):
                        msg.header.stamp = node.get_clock().now().to_msg()
                    pub.publish(msg)

        worker = threading.Thread(target=publish)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(done.set)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport=dict(width=1550, height=930))
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{self.web}/#overview")
            cards = page.locator(".panel").filter(has_text="任务与感知").first
            insights = page.locator(".panel").filter(has_text="当前观测能说明什么").first
            expect(cards).to_contain_text("-1.25, 2.5 m", timeout=16000)
            expect(cards).to_contain_text("10 / 2.5 FPS")
            expect(insights).to_contain_text("57.7 ms")
            expect(page.locator("canvas.spatial").first).to_be_visible()
            expect(page.locator(".maplayers label").filter(has_text="占据栅格").first).to_be_visible()
            expect(page.locator(".maplayers").first).to_contain_text("实际轨迹")
            expect(page.locator(".maplayers").first).to_contain_text("当前规划")
            self.assertIsNone(agent.poll())
            if npu:
                number = page.get_by_role("button", name="NPU 平均核心负载").locator(".number")
                expect(number).to_have_text(re.compile(r"^\d+(\.\d+)?\s*%$"), timeout=12000)
                values = [r["data"]["hardware"]["npu"] for r in self.get("records?kind=sample")]
                good = [n for n in values if n.get("quality") == "valid"]
                self.assertTrue(good)
                self.assertEqual(good[0]["access"], "snapshot")
                self.assertEqual(good[0]["valid_cores"], 2)
                self.assertAlmostEqual(good[0]["load_pct"], sum(good[0]["cores_pct"].values()) / 2)
                print("NPU", good[0]["cores_pct"], good[0]["load_pct"])
            if os.getenv("RS_SCREENSHOT"):
                page.screenshot(path=os.environ["RS_SCREENSHOT"])
            # 采集保护降至 4 秒一包时，不要把同一包的旧状态渲染为当前位姿或指令。
            result = page.evaluate("""async () => {
              const {liveSpace} = await import('/pages/missions.js');
              const {effectiveData} = await import('/core/quality.js');
              const data = {ros:{available:true,timeout_s:2,age_ms:100,
                  rates:{'/exploration/status':{age_s:.5},'/pose':{age_s:.2}},
                  values:{'/exploration/status':{state:'RETURNING_HOME',fixed_frame:'map'},
                          '/pose':{frame:'map',x:1,y:0}}}};
              const c = {last:{received_ms:Date.now(),data},data:effectiveData(data,3100),rows:[]};
              const d = liveSpace(c);
              data.ros.age_ms = 2100;
              return [d.previousTask, !!d.nav.state, !!d.pose, !!liveSpace(c).previousTask];
            }""")
            self.assertEqual(result, ["RETURNING_HOME", False, False, False])
            progress = page.evaluate("""async () => {
              const {liveSpace,taskProgress,reportInterval} = await import('/pages/missions.js');
              const {effectiveData} = await import('/core/quality.js');
              const nav = {state:"VISUAL_SURVEY",current_motion:"VISUAL",visual_turning:true,
                visual_stations_completed:35,visual_stations_skipped:0,
                visual_stations_queued:1,visual_turn_percent:72};
              const data = {ros:{available:true,timeout_s:2,age_ms:100,
                rates:{"/exploration/status":{age_s:.3}},values:{"/exploration/status":nav}}};
              const d = liveSpace({last:{received_ms:Date.now(),data},
                data:effectiveData(data,3100),rows:[]});
              return [taskProgress(nav),taskProgress({...nav,visual_turning:false}),
                d.previousProgress, taskProgress(d.nav), taskProgress({archive_state:"FAILED"}),
                taskProgress({archive_state:"SAVING"}),
                reportInterval({interval_ms:4000, level:"MINIMAL"}),
                reportInterval({interval_ms:4000, level:"NORMAL"}), reportInterval(null)];
            }""")
            self.assertEqual(progress[0], [["补拍进度", "已完成 35 站 · 另有 1 站排队"],
                                          ["站位任务", "原地环视 72%"]])
            self.assertEqual(progress[1][1][1], "前往补拍站")
            self.assertEqual(progress[2][0][0], "上次补拍进度")
            self.assertFalse(progress[3])
            self.assertIn("保存失败", progress[4][0][1])
            self.assertIn("正在保存", progress[5][0][1])
            self.assertIn("已降频", progress[6][0][1])
            self.assertNotIn("已降频", progress[7][0][1])
            self.assertFalse(progress[8])
            expire.set()
            expect(insights).to_contain_text("未收到新鲜的视觉结果", timeout=12000)
            expect(cards).not_to_contain_text("57.7")
            expect(cards).to_contain_text("缺少同帧位姿")
            expect(cards).not_to_contain_text("123")
            expect(page.locator("canvas.spatial").first).to_be_visible()
            # 原始里程计仍在发布，结束后失去定位时只能回退到同一地图的归档末帧。
            nav.data = json.dumps(dict(state="INCOMPLETE", current_motion="NONE",
                fixed_frame="map", map_source="slam_toolbox", stopped_verified=True,
                archive_state="SAVED", distance_m=116.06, home_error_m=.0726,
                last_scan_pose_x=-.02, last_scan_pose_y=.07, last_scan_pose_yaw=0.,
                reason="尚有 1 处不可接近或无进展前沿。", plans=199, planning_failures=0))
            expect(cards).to_contain_text("未完成 · INCOMPLETE", timeout=12000)
            expect(cards).to_contain_text("归档末帧位置")
            expect(cards).to_contain_text("-0.02, 0.07 m")
            expect(cards).to_contain_text("7.26 cm")
            expect(cards).to_contain_text("暂无实时视觉数据")
            expect(insights).to_contain_text("任务已结束，暂无实时视觉数据")
            expect(cards).not_to_contain_text("— / — FPS")
            expect(cards).not_to_contain_text("123")
            nav.data = json.dumps(dict(json.loads(nav.data), state="COMPLETED",
                stopped_verified=False, reason="已到达返航位姿"))
            expect(cards).to_contain_text("已完成 · COMPLETED", timeout=12000)
            expect(cards).to_contain_text("等待停车确认")
            expect(cards).to_contain_text("缺少同帧位姿")
            self.assertFalse(errors, errors)
            browser.close()


if __name__ == "__main__":
    unittest.main()
