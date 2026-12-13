"""Isolated Humble end-to-end check. Publishes only clock, joint and test status messages."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.request


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return str(s.getsockname()[1])


def monitor(pid):
    """Sum child CPU counters, including the receiver, excluding the workload."""
    rows = {}
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            rows[int(path.parent.name)] = path.read_bytes().rsplit(b") ", 1)[1].split()
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            continue
    family = {pid}
    while True:
        more = {p for p, s in rows.items() if int(s[1]) in family} - family
        if not more:
            break
        family.update(more)
    return sum(int(rows[p][11]) + int(rows[p][12]) for p in family), int(rows[pid][16])


def run(args, folder):
    domain = str(150 + os.getpid() % 42)
    http, tcp = port(), port()
    while tcp == http:
        tcp = port()
    os.environ.update(
        ROS_LOCALHOST_ONLY="1",
        ROS_DOMAIN_ID=domain,
        RS_DOMAIN_ID=domain,
        RS_TRACE_DIR=str(folder),
        RS_HTTP_PORT=http,
        RS_TELEMETRY_PORT=tcp,
        RMW_IMPLEMENTATION="rmw_fastrtps_cpp",
    )
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from rosgraph_msgs.msg import Clock
    from sensor_msgs.msg import JointState
    from std_msgs.msg import String

    def api(path):
        with urllib.request.urlopen("http://127.0.0.1:" + http + "/api/" + path, timeout=4) as res:
            return json.load(res)

    rclpy.init()
    node = rclpy.create_node("robotscope_isolated_observer_check", enable_rosout=False)
    clock = node.create_publisher(Clock, "/clock", qos_profile_sensor_data)
    joints = node.create_publisher(JointState, "/joint_states", qos_profile_sensor_data)
    state = node.create_publisher(String, "/exploration/status", 1)
    joint = JointState(name=["left", "right"], position=[0.1, 0.2], velocity=[0.1, 0.1])
    cmd = [args.launcher, "record"] + (["--full"] if args.full else [])
    fault_at = args.fault_at if args.fault_at is not None else args.seconds / 2
    log = folder / "recorder.log"
    with log.open("w") as f:
        proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT)
        try:
            for _ in range(180):
                assert proc.poll() is None, log.read_text()
                if (folder / "latest").exists() and all(
                    x.get_subscription_count() for x in (clock, joints, state)
                ):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(log.read_text())
            cpu0, priority = monitor(proc.pid)
            begin = time.monotonic()
            i = 0
            msg = Clock()
            while i < args.seconds * args.rate:
                i += 1
                msg.clock.sec, msg.clock.nanosec = divmod(i * 1000000000 // args.rate, 1000000000)
                joint.header.stamp = msg.clock
                clock.publish(msg)
                joints.publish(joint)
                if i % 10 == 1:
                    fault = args.fault and i > fault_at * args.rate
                    state.publish(
                        String(data="state: " + ("EMERGENCY_STOP" if fault else "PLANNING"))
                    )
                time.sleep(max(0, begin + i / args.rate - time.monotonic()))
            cpu1, _ = monitor(proc.pid)
            time.sleep(0.6)
            status = api("status")["storage"]
            assert status["trace_batches_lost"] == status["dropped"] == 0, status
            assert all(not s["dropped"] and not s["receiver_dropped"] for s in status["trace"]), (
                status
            )
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                proc.wait(30)
            node.destroy_node()
            rclpy.try_shutdown()
    assert proc.returncode == 0, log.read_text()
    db = (folder / "latest/history.sqlite").resolve()
    snap = json.loads((db.parent / "ros.json").read_text())
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        assert con.execute("SELECT state FROM sessions").fetchone()[0] == "stopped"
        assert con.execute("pragma quick_check").fetchone()[0] == "ok"
        counts = {}
        for topic in ("/clock", "/joint_states"):
            total = con.execute(
                """select sum(n) from trace_minutes
                where metric='ros.callback_ms' and json_extract(workload,'$[4]')=?""",
                (topic,),
            ).fetchone()[0]
            rows = con.execute(
                """select json_extract(payload,'$.sequence') from spans where
                json_extract(payload,'$.attributes.topic')=? order by 1""",
                (topic,),
            ).fetchall()
            received = snap["rates"][topic]["received"]
            counts[topic] = dict(published=i, observed=received, summary=total, details=len(rows))
            assert total and total > i * 0.85, counts
            if not args.baseline:
                assert total == received, counts
                assert priority >= 5, priority
            if args.fault and args.fault_at is not None:
                begin_ms, end_ms = con.execute(
                    """SELECT begin_ms,end_ms FROM trace_guards g JOIN incidents i
                    ON i.incident_id=g.incident WHERE i.triggers LIKE '%task_error%'"""
                ).fetchone()
                window = con.execute(
                    """select received_ms,json_extract(payload,'$.sequence')
                    from spans where json_extract(payload,'$.attributes.topic')=?
                    and received_ms between ? and ? order by 2""",
                    (topic, begin_ms, end_ms),
                ).fetchall()
                elapsed = window[-1][0] - window[0][0]
                assert end_ms - begin_ms == 90000 and elapsed >= 89500, (begin_ms, end_ms, elapsed)
                assert len(window) == window[-1][1] - window[0][1] + 1, counts
                assert len(window) < len(rows) < len(window) + 2 * (args.seconds - 90) + 20, counts
                counts[topic].update(window_rows=len(window), window_ms=elapsed)
                assert status["trace_pre_evicted"] == status["trace_recovery_lost"] == 0, status
            elif args.fault or args.full or args.baseline:
                assert [s[0] for s in rows] == list(range(1, total + 1)), counts
            else:
                assert 0 < len(rows) <= args.seconds + 2, counts
        if args.fault:
            assert (
                con.execute("select count(*) from events where type='task_error'").fetchone()[0]
                == 1
            )
            if not args.full:
                assert status["trace_pre_requeued"] > 0, status
        print(
            json.dumps(
                dict(
                    domain=domain,
                    counts=counts,
                    cpu_seconds=(cpu1 - cpu0) / os.sysconf("SC_CLK_TCK"),
                    capture_nice=priority,
                    trace_wire_bytes=sum(s["bytes"] for s in status["trace"]),
                    lost=status["trace_batches_lost"],
                    restored=status.get("trace_pre_requeued"),
                    database_bytes=db.stat().st_size,
                    integrity="ok",
                )
            )
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--launcher", type=Path, default=Path(__file__).resolve().parents[1] / "scripts/trace"
    )
    p.add_argument("--seconds", type=int, default=10)
    p.add_argument("--rate", type=int, default=150)
    p.add_argument("--fault", action="store_true")
    p.add_argument("--fault-at", type=int, help="verify a complete 60 s + 30 s fault window")
    p.add_argument("--full", action="store_true")
    p.add_argument("--baseline", action="store_true")
    p.add_argument("--work", type=Path)
    args = p.parse_args()
    if args.fault_at is not None and (
        not args.fault or args.full or args.fault_at < 61 or args.seconds - args.fault_at < 34
    ):
        p.error("use --fault with at least 61 s before and 34 s after the trigger")
    if args.work:
        args.work.mkdir(parents=True, exist_ok=True)
        run(args, Path(tempfile.mkdtemp(dir=args.work)))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            run(args, Path(tmp))
