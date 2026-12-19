"""Optional closed loop benchmark with synthetic sensors and isolated ROS 2 processes.

Run from a sourced install with python3 test/compare_modes.py slam /tmp/new-dir.
The second mode is imu. The guard and bridge are test endpoints, not Fortress.
"""
import json
import math
import os
from pathlib import Path
import shutil
import signal
import sys
import time
import unittest

import numpy as np
import psutil
from ament_index_python.packages import get_package_prefix
from geometry_msgs.msg import TransformStamped, Twist
from nav_msgs.msg import Odometry
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Imu, LaserScan
import rclpy

if __name__ != "__main__":
    raise ImportError("Run compare_modes.py as a standalone benchmark")
if len(sys.argv) != 3 or sys.argv[1] not in ("imu", "slam"):
    sys.exit("usage: compare_modes.py {imu,slam} NEW_OUTPUT_DIRECTORY")
mode, out = sys.argv[1], Path(sys.argv[2]).absolute()
out.mkdir()
prefix = Path(get_package_prefix("autonomous_exploration"))
sys.argv[1:] = [str(prefix / "lib/autonomous_exploration/exploration_node"),
                str(prefix / "share/autonomous_exploration/config/exploration.yaml")]
import test_ros_slam as integration
os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(40 + 2*(os.getpid() % 25) + int(mode=="imu")))

# World origin at the initial base. Two rooms with a 1 m wide doorway.
bounds = (-1.2, -1.1, 4.8, 2.9)
walls = [(1.72, -1.1, 1.88, .4), (1.72, 1.4, 1.88, 2.9)]
angles = np.arange(360) * math.tau/360 - math.pi


def ranges(x, y, heading):
    dx, dy = np.cos(angles+heading), np.sin(angles+heading)
    x += .06*math.cos(heading)
    y += .06*math.sin(heading)

    def intersect(box):
        ax, ay, bx, by = box
        with np.errstate(divide="ignore"):
            l, r, d, u = (ax-x)/dx, (bx-x)/dx, (ay-y)/dy, (by-y)/dy
        return (np.maximum(np.minimum(l,r), np.minimum(d,u)),
                np.minimum(np.maximum(l,r), np.maximum(d,u)))
    _, hit = intersect(bounds)
    for wall in walls:
        near, far = intersect(wall)
        hit = np.where((near > 0) & (near <= far), np.minimum(hit,near),hit)
    return hit.tolist()


def clearance(x, y):
    lo, bot, hi, top = bounds
    d = np.minimum.reduce([x-lo, hi-x, y-bot, top-y])
    for l, b, r, t in walls:
        d = np.minimum(d, np.hypot(np.maximum(0, np.maximum(l-x,x-r)),
                                   np.maximum(0, np.maximum(b-y,y-t))))
    return d


def assess(grid):
    meta = grid.info
    occ = np.array(grid.data).reshape(meta.height, meta.width)
    r, origin = meta.resolution, meta.origin.position
    x, y = np.meshgrid(np.arange(120)*.05-1.175, np.arange(80)*.05-1.075)
    free = clearance(x,y)>0
    xx, yy = np.floor((x-origin.x)/r).astype(int), np.floor((y-origin.y)/r).astype(int)
    valid = free & (xx>=0) & (yy>=0) & (xx<meta.width) & (yy<meta.height)
    coverage = (occ[yy[valid],xx[valid]]==0).sum()/free.sum()
    row, col = np.where(occ==100)
    x, y = origin.x+(col+.5)*r, origin.y+(row+.5)*r
    # Distance from each occupied cell centre to the closest finite wall segment.
    errors = []
    for l,b,u,t in [bounds,*walls]:
        for xx in (l,u):
            errors.append(np.hypot(x-xx, y-np.clip(y,b,t)))
        for yy in (b,t):
            errors.append(np.hypot(x-np.clip(x,l,u), y-yy))
    return float(coverage), float(np.percentile(np.minimum.reduce(errors),95))


def move(p, arc, turn):
    a = p[2]+turn/2
    p[0] += arc*math.cos(a)
    p[1] += arc*math.sin(a)
    p[2] += turn


class Drive(integration.Modes):
    def setUp(self):
        super().setUp()
        self.position, self.wheel = [0.]*3, [0.]*3
        self.t, self.distance, self.command_time = self.sim_offset, 0., -1.
        self.speed, self.turn, self.closest = 0., 0., math.inf
        self.bridge.create_subscription(Twist, "/sim/cmd_vel_safe", self.apply, 1)
        self.epoch = time.monotonic()

    def apply(self, msg):
        self.speed = msg.linear.x
        self.turn = msg.angular.z
        self.command_time = self.t

    def sensors(self):
        now = self.sim_offset + time.monotonic() - self.epoch
        dt, self.t = now-self.t, now
        if self.t - self.command_time > .5:
            self.speed, self.turn = 0., 0.
        arc, turn = self.speed*dt, self.turn*dt
        self.distance += abs(arc)
        move(self.position, arc, turn)
        # Integrate separate encoder measurements with distance and heading bias.
        move(self.wheel, arc*1.002, turn*1.004 + arc*.001)
        stamp = rclpy.time.Time(nanoseconds=int(now*1e9)).to_msg()
        self.clock_pub.publish(Clock(clock=stamp))
        odom = Odometry()
        odom.header.frame_id, odom.child_frame_id, odom.header.stamp = "odom", "base_link", stamp
        p, q = odom.pose.pose.position, odom.pose.pose.orientation
        p.x, p.y, a = self.wheel
        q.z, q.w = math.sin(a/2), math.cos(a/2)
        odom.twist.twist.linear.x, odom.twist.twist.angular.z = self.speed, self.turn
        self.odom_pub.publish(odom)
        tr = TransformStamped(header=odom.header, child_frame_id=odom.child_frame_id)
        tr.transform.translation.x, tr.transform.translation.y = p.x, p.y
        tr.transform.rotation = q
        self.dynamic.sendTransform(tr)
        if self.mode == "imu":
            imu = Imu()
            imu.header.stamp, imu.header.frame_id = stamp, "base_link"
            heading = self.position[2]+.001*math.sin(now)
            imu.orientation.z, imu.orientation.w = math.sin(heading/2), math.cos(heading/2)
            self.imu_pub.publish(imu)
        self.seq += 1
        if self.seq % 4 == 0:
            scan = LaserScan()
            scan.header.frame_id, scan.header.stamp = self.frame, stamp
            scan.angle_min, scan.angle_increment = -math.pi, math.tau/360
            scan.angle_max = scan.angle_min + 359*scan.angle_increment
            scan.range_min, scan.range_max = .12, 8.
            scan.ranges = ranges(*self.position)
            self.scan_pub.publish(scan)
        self.closest = min(self.closest, float(clearance(*self.position[:2])))

    def trial(self):
        self.ready()
        self.assertFalse(self.commands)
        tasks = psutil.Process(self.proc.pid).children()
        def usage():
            return sum(sum(p.cpu_times()[:2]) for p in tasks)
        peak, start, cpu = 0, time.monotonic(), usage()
        self.call("start")
        old = ""
        while time.monotonic()-start < 300:
            self.executor.spin_once(timeout_sec=.05)
            state = self.status.get("state")
            if state != old:
                print(round(self.t,2), state, self.status.get("dfs_stack"), self.status.get("reason"), flush=True)
                old = state
            if self.seq % 20 == 0:
                peak = max(peak, sum(p.memory_info().rss for p in tasks))
            if state in ("ERROR","INCOMPLETE","COMPLETED","EMERGENCY_STOP"):
                break
        elapsed = time.monotonic()-start
        cpu = (usage()-cpu)*100/elapsed
        status = self.status
        self.call("stop")
        self.proc.send_signal(signal.SIGINT)
        self.proc.wait(timeout=15)
        self.log.seek(0)
        (out/"launch.log").write_text(self.log.read())
        for path in Path(self.temp.name).iterdir():
            if path.is_dir() and not path.name.startswith("."):
                shutil.copytree(path, out/path.name)
        shutil.copyfile(Path(self.temp.name)/"control.csv", out/"control.csv")
        timestamps = np.loadtxt(out/"control.csv", delimiter=",", skiprows=2, usecols=0)
        median, p95 = np.percentile(np.diff(timestamps)*1e-6,[50,95])
        coverage, error = assess(self.map)
        estimate = [status["last_scan_pose_x"],status["last_scan_pose_y"]]
        summary = dict(mode=mode, state=state, elapsed_wall_s=elapsed, path_m=self.distance,
            estimate_m=status["distance_m"], actual_home_error_m=math.hypot(*self.position[:2]),
            final_pose_error_m=math.dist(estimate,self.position[:2]), minimum_clearance_m=self.closest,
            body_radius_m=math.hypot(.35,.30)/2, cpu_pct=cpu, peak_rss_mib=peak/1048576,
            median_ms=median,p95_ms=p95, free_coverage=coverage, surface_p95_m=error)
        print(summary,flush=True)
        (out/"results.json").write_text(json.dumps(summary,indent=2))
        self.assertEqual(state,"COMPLETED")
        self.assertGreater(self.distance, 1.)
        self.assertGreater(self.closest,summary["body_radius_m"])
        self.assertLess(summary["actual_home_error_m"], .15)


setattr(Drive, "drive_"+mode, Drive.trial)
suite = unittest.TestSuite([Drive("drive_"+mode)])
sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
