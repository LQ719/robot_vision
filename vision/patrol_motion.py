"""Bounded simulation exploration. The only direct command output is the guard input."""

import math
import time
import uuid

from geometry_msgs.msg import PoseStamped, Twist
from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import GetParameters
from rclpy.action.graph import get_action_names_and_types
from rclpy.time import Time

from .rosio import SENSOR_QOS


def wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


# 独立巡检可以手动观察或申请自动运动。许可依赖速度通道的所有者和传感器新鲜度。
class PatrolMotion:
    def __init__(self, node, cfg, sensors, mode):
        self.node, self.cfg, self.sensors, self.mode = node, cfg, sensors, mode
        self.publisher = None
        self.active = False
        self.safe = (0.0, 0.0)
        self.safe_time = 0.0
        self.gazebo_verified = False
        self.params = node.create_client(GetParameters, "/" + cfg["bridge"] + "/get_parameters")
        self.query = None
        self.sub = node.create_subscription(Twist, cfg["guarded"], self.feedback, SENSOR_QOS)
        self.nav = None
        self.nav_name = None
        self.nav_future = None
        self.nav_goal = None
        self.nav_result = None
        self.nav_external = False
        self.nav_uuid = None
        self.map_frame = None
        self.events = []
        self.route = []
        self.target = None
        self.state = "waiting_for_simulation"
        self.halt_reason = None
        self.turn_left = 2 * math.pi
        self.prev_yaw = None
        self.spin_mark = 0.0
        self.stuck_since = None
        self.progress_xy = None
        self.desired = (0.0, 0.0)
        self.last_graph = 0.0
        self.last_grid = 0.0
        self.started = None
        self.proximity_until = 0.0
        self.proximity_time = -1e6
        self.watch_pose = None
        self.watch_time = None
        self.hold_since = None

    # 收集受保护速度的回报，配合里程计判断停车是否被独立观察到。
    def feedback(self, m):
        self.safe = (m.linear.x, m.angular.z)
        self.safe_time = time.monotonic()

    def endpoints(self, topic, kind):
        call = (
            self.node.get_publishers_info_by_topic
            if kind == "pub"
            else self.node.get_subscriptions_info_by_topic
        )
        return {p.node_name for p in call(topic)}

    def identify(self):
        if self.gazebo_verified:
            return
        if self.query is None and self.params.service_is_ready():
            req = GetParameters.Request(
                names=["expand_gz_topic_names", "use_sim_time", "config_file"]
            )
            self.query = self.params.call_async(req)
        if self.query is not None and self.query.done():
            reply = self.query.result()
            self.gazebo_verified = bool(
                reply
                and len(reply.values) == 3
                and reply.values[0].type == ParameterType.PARAMETER_BOOL
                and (reply.values[1].bool_value or reply.values[2].string_value)
            )
            self.query = None

    # 同时检查请求、保护后速度和仿真桥的端点，避免两套控制器同时驱动同一底盘。
    def graph_ok(self):
        c = self.cfg
        board = self.node.get_name()
        if any(
            self.endpoints(t, "pub") != {c["bridge"]}
            for t in ("/clock", "/scan", "/odom", "/camera/image_raw")
        ):
            return False
        if self.endpoints(c["guarded"], "pub") != {c["guard"]} or self.endpoints(
            c["guarded"], "sub"
        ) - {board} != {c["bridge"]}:
            return False
        if self.endpoints(c["command"], "sub") != {c["guard"]}:
            return False
        pubs = self.endpoints(c["command"], "pub") - {board}
        return (
            not pubs
            if self.nav is None
            else pubs.issubset({"controller_server", "velocity_smoother", "collision_monitor"})
        )

    # 发现可用的地图与导航动作时走 Nav2，其他情况下由巡检配置决定采用本地路线或等待。
    def select_navigation(self):
        if self.nav is not None:
            return True
        actions = [
            n
            for n, types in get_action_names_and_types(self.node)
            if "nav2_msgs/action/NavigateToPose" in types
        ]
        if not actions:
            return True
        if len(actions) != 1:
            self.halt("ambiguous_nav2_action")
            return False
        try:
            from nav2_msgs.action import NavigateToPose
            from nav_msgs.msg import OccupancyGrid
            from action_msgs.msg import GoalStatusArray
            from rclpy.action import ActionClient
            from .rosio import SCENE_QOS
        except ImportError:
            self.halt("nav2_present_client_package_missing")
            return False
        maps = [
            n
            for n, types in self.node.get_topic_names_and_types()
            if "nav_msgs/msg/OccupancyGrid" in types and n.rsplit("/", 1)[-1] == "map"
        ]
        if len(maps) != 1:
            self.halt("nav2_map_unavailable")
            return False
        self.nav_name = actions[0]
        self.nav = ActionClient(self.node, NavigateToPose, self.nav_name)
        self.nav_type = NavigateToPose
        self.map_sub = self.node.create_subscription(OccupancyGrid, maps[0], self.on_map, SCENE_QOS)
        self.nav_status = self.node.create_subscription(
            GoalStatusArray, self.nav_name + "/_action/status", self.on_nav_status, SCENE_QOS
        )
        return True

    def on_map(self, msg):
        self.map_frame = msg.header.frame_id or None

    def on_nav_status(self, msg):
        self.nav_external = any(
            s.status in (1, 2, 3) and bytes(s.goal_info.goal_id.uuid) != self.nav_uuid
            for s in msg.status_list
        )

    def send(self, v=0.0, w=0.0):
        if max(abs(v), abs(w)) > 0.07 and max(map(abs, self.desired)) <= 0.07:
            self.watch_pose = None
        self.desired = (v, w)
        if self.publisher is not None:
            m = Twist()
            m.linear.x = float(v)
            m.angular.z = float(w)
            self.publisher.publish(m)

    # 停车时还要取消已发送或仍在建立的导航目标，以免迟到的 Action 应答重新触发运动。
    def halt(self, reason):
        if self.halt_reason is None:
            self.halt_reason = reason
            self.events.append({"event": "stop", "reason": reason, "monotonic": time.monotonic()})
        self.state = "stopped"
        if reason == "control_graph_changed_or_operator_takeover" and self.publisher is not None:
            self.node.destroy_publisher(self.publisher)
            self.publisher = None
        self.send()
        if self.nav_goal is not None:
            self.nav_goal.cancel_goal_async()
            self.nav_goal = None
        if self.nav_future is not None:

            def cancel_late(future):
                handle = future.result()
                if handle and handle.accepted:
                    handle.cancel_goal_async()

            if self.nav_future.done():
                cancel_late(self.nav_future)
            else:
                self.nav_future.add_done_callback(cancel_late)
            self.nav_future = None

    # 各传感器按各自的到达时刻检查超时，把具体缺项带回终止原因。
    def missing_inputs(self, now, last_image):
        s = self.sensors
        missing = []
        if not self.gazebo_verified:
            missing.append("gazebo_bridge_identity")
        if now - last_image > 0.85:
            missing.append("camera")
        for name, limit in (("clock", 0.35), ("scan", 0.55), ("odom", 0.55)):
            if now - s.arrived.get(name, -1e9) > limit:
                missing.append(name)
        ns = s.clock_ns
        if ns is None or s.mapped_stamp is None or abs(ns - s.mapped_stamp) >= 550_000_000:
            missing.append("scan_to_odom_tf")
        if ns is None or not s.poses or abs(ns - s.poses[-1]["stamp_ns"]) >= 550_000_000:
            missing.append("odom_time")
        return missing

    # 管理异步导航目标从发送到返回的生命周期，失败目标会影响后续选点。
    def nav_step(self, pose):
        if self.nav_external:
            self.halt("other_navigation_goal_active")
            return
        if self.nav_future and self.nav_future.done():
            self.nav_goal = self.nav_future.result()
            self.nav_future = None
            if not self.nav_goal or not self.nav_goal.accepted:
                self.halt("navigation_goal_rejected")
                return
            self.nav_result = self.nav_goal.get_result_async()
        if self.nav_result and self.nav_result.done():
            status = self.nav_result.result().status
            self.events.append({"event": "nav2_goal_result", "status": int(status)})
            self.sensors.grid.exclude_goal(self.target)
            self.nav_goal = self.nav_result = self.target = None
        if self.nav_goal or self.nav_future:
            return
        path, reason = self.sensors.grid.plan(pose["xy"], self.cfg["clearance_m"])
        if not path:
            self.halt(reason)
            return
        self.target = path[-1]
        try:
            t = self.sensors.buffer.lookup_transform(self.map_frame, "odom", Time()).transform
        except Exception:
            self.halt("nav2_map_tf_unavailable")
            return
        from .spatial import rotation
        import numpy as np

        xy = rotation(t.rotation) @ np.array([*self.target, 0.0]) + [
            t.translation.x,
            t.translation.y,
            t.translation.z,
        ]
        msg = PoseStamped()
        msg.header.frame_id = self.map_frame
        msg.header.stamp = Time(nanoseconds=self.sensors.clock_ns).to_msg()
        msg.pose.position.x, msg.pose.position.y = map(float, xy[:2])
        msg.pose.orientation.w = 1.0
        goal = self.nav_type.Goal()
        goal.pose = msg
        from unique_identifier_msgs.msg import UUID

        self.nav_uuid = uuid.uuid4().bytes
        self.nav_future = self.nav.send_goal_async(goal, goal_uuid=UUID(uuid=list(self.nav_uuid)))
        self.state = "nav2"

    # 每个控制周期先检查时钟、输入和控制权，随后才进入转向、跟踪路线或等待等阶段。
    def tick(self, last_image, small_centered):
        now = time.monotonic()
        grid_refreshed = now - self.last_grid > 0.23
        if grid_refreshed:
            self.sensors.update_grid()
            self.last_grid = now
        if self.mode == "manual":
            self.state = "manual_observation"
            return
        if self.halt_reason:
            return
        self.identify()
        if self.sensors.discontinuity:
            self.halt("odometry_or_clock_discontinuity")
            return
        missing = self.missing_inputs(now, last_image)
        if missing and not self.active:
            return
        if now - self.last_graph > 0.4:
            if not self.active and not self.select_navigation():
                return
            if not self.graph_ok():
                if self.active:
                    self.halt("control_graph_changed_or_operator_takeover")
                self.state = "waiting_for_idle_guard"
                return
            self.last_graph = now
        if missing:
            self.send()
            if self.hold_since is None:
                self.hold_since = now
                self.events.append({"event": "sensor_hold", "missing": missing, "monotonic": now})
            self.state = "holding_for_" + "_".join(missing)
            if self.nav is not None or now - self.hold_since >= 2.0:
                self.halt("sensor_timeout_" + "_".join(missing))
            return
        if self.hold_since is not None:
            self.events.append(
                {"event": "inputs_recovered", "hold_s": round(now - self.hold_since, 3)}
            )
            self.hold_since = self.watch_pose = None
        pose = self.sensors.poses[-1]
        if not self.active:
            if abs(pose["v"]) > 0.025 or abs(pose["w"]) > 0.045 or max(map(abs, self.safe)) > 0.025:
                return
            if self.nav is not None and (
                not self.nav.server_is_ready() or not self.map_frame or self.nav_external
            ):
                return
            if not self.graph_ok():
                return
            if self.nav is None:
                self.publisher = self.node.create_publisher(Twist, self.cfg["command"], 1)
            self.active = True
            self.started = now
            self.events.append(
                {
                    "event": "control_armed",
                    "mode": "nav2" if self.nav else "laser_frontier",
                    "stamp_ns": pose["stamp_ns"],
                }
            )
        if self.nav:
            self.nav_step(pose)
            return
        if self.publisher.get_subscription_count() == 0:
            self.send()
            return
        current = (pose["xy"][0], pose["xy"][1], pose["yaw"])
        if (
            self.watch_pose is None
            or math.dist(current[:2], self.watch_pose[:2]) > 0.025
            or abs(wrap(current[2] - self.watch_pose[2])) > 0.04
        ):
            self.watch_pose, self.watch_time = current, now
        if max(map(abs, self.desired)) > 0.07 and now - self.watch_time > 3.5:
            self.events.append(
                {
                    "event": "no_progress",
                    "desired": list(self.desired),
                    "guard": list(self.safe),
                    "measured": [pose["v"], pose["w"]],
                    "clearance": self.sensors.clearance,
                }
            )
            self.halt("guard_or_odometry_no_motion_feedback")
            return
        if (
            max(map(abs, self.desired)) > 0.07
            and now - self.started > 1.0
            and now - self.safe_time > 0.75
        ):
            self.halt("guard_output_lost")
            return
        nearest = self.sensors.clearance
        if nearest["all"] < self.cfg["clearance_m"] - 0.06:
            self.halt("laser_clearance_stop")
            return
        yaw = pose["yaw"]
        if self.turn_left > 0.035:
            if self.prev_yaw is not None:
                self.turn_left -= wrap(yaw - self.prev_yaw)
            self.prev_yaw = yaw
            self.state = "observing_in_place"
            self.send(0.0, min(self.cfg["angular_rps"], max(0.12, self.turn_left)))
            return
        self.prev_yaw = None
        if self.sensors.distance - self.spin_mark > 1.7:
            self.spin_mark = self.sensors.distance
            self.turn_left = 2 * math.pi
            self.route = []
            self.send()
            return
        if small_centered and now - self.proximity_time > 18 and nearest["front"] > 1.15:
            self.proximity_time = now
            self.proximity_until = now + 1.4
        if now < self.proximity_until and nearest["front"] > 0.85:
            self.state = "small_target_observation"
            self.send(min(0.10, self.cfg["linear_mps"]), 0.0)
            return
        if self.route and grid_refreshed:
            grid = self.sensors.grid
            free = grid.walkable(self.cfg["clearance_m"])
            cells = [grid.cell(xy) for xy in self.route[:5]]
            if any(not grid.inside((x, y)) or not free[y, x] for x, y in cells):
                self.route = []
        if not self.route:
            self.route, reason = self.sensors.grid.plan(pose["xy"], self.cfg["clearance_m"])
            if not self.route:
                self.halt(reason)
                return
            self.target = self.route[-1]
            self.progress_xy = pose["xy"]
            self.stuck_since = now
        while self.route and math.dist(self.route[0], pose["xy"]) < 0.14:
            self.route.pop(0)
        if not self.route:
            self.sensors.grid.exclude_goal(self.target)
            self.send()
            return
        delta = (self.route[0][0] - pose["xy"][0], self.route[0][1] - pose["xy"][1])
        error = wrap(math.atan2(delta[1], delta[0]) - yaw)
        w = max(-self.cfg["angular_rps"], min(self.cfg["angular_rps"], 1.5 * error))
        v = (
            0.0
            if abs(error) > 0.45 or nearest["front"] < 0.65
            else self.cfg["linear_mps"] * max(0.3, math.cos(error))
        )
        self.state = "following_laser_route"
        self.send(v, w)
        if math.dist(self.progress_xy, pose["xy"]) > 0.12:
            self.progress_xy, self.stuck_since = pose["xy"], now
        if now - self.stuck_since > 9:
            self.sensors.grid.exclude_goal(self.target)
            self.route = []
            self.send()
