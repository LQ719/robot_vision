"""Distributed deployment, outage, replay and sampling regressions on loopback."""

import json
import time
from unittest.mock import patch
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest
from urllib.parse import urlencode
import uuid

import test_integration as base
from test_storage import Hub, Mailbox, Writer, wait_for, sample
from test_overhead import packet
from adapter import Observer
from subscriptions import Policy
from tracing import Publisher

ROOT = base.ROOT
RUN = ROOT / "scripts/run"


class Edge(unittest.TestCase):
    setUp = base.Integration.setUp
    tearDown = base.Integration.tearDown
    enter_temp = base.Integration.enter_temp
    launch = base.Integration.launch
    get = base.Integration.get
    start_server = base.Integration.start_server

    def test_protect_faults_and_round_trip_percentiles(self):
        q = Mailbox(2, 20)
        q.put(1, 8, True)
        q.put(2, 8)
        q.put(3, 7)
        self.assertEqual(q.batch(), [1, 3])
        q.put(4, 8, True)
        q.put(5, 8, True)
        q.put(6, 4)
        self.assertEqual(q.batch(), [4, 5])
        reader = Observer(2, remote_stats=True)
        legacy = Observer(2)
        topic = "/robot_vision/results"
        for i in range(151):
            msg = SimpleNamespace(data=json.dumps({"metrics": {"inference_ms": (i * 3) % 90}}))
            for observer in (reader, legacy):
                observer.accept(topic, msg, i / 10)
        data = reader.snapshot(16)
        self.assertEqual(len(data["vision"][topic]["inference_window_ms"]), 120)
        hub = Hub(Writer(self.db, "s", 1), 1, 1)
        rec = sample(1)
        rec["data"]["ros"] = data
        hub.ingest(rec)
        self.assertEqual(json.loads(hub.live(0)[0][1])["data"]["ros"]["vision"], legacy.vision)

        topic = "/exploration/semantic_detections"
        for i, mission in enumerate(("old", "old", "new")):
            reader.accept(
                topic,
                SimpleNamespace(
                    data=json.dumps(
                        dict(mission_id=mission, segment=1, metrics={"inference_ms": i})
                    )
                ),
                17 + i,
            )
        self.assertEqual(reader.snapshot(20)["vision"][topic]["inference_window_ms"], [2])

    def test_lite_semantic_results(self):
        try:
            import rclpy
            from std_msgs.msg import String
        except ImportError:
            self.skipTest("ROS 2 is optional")
        self.start_server()
        with patch.dict(
            os.environ,
            ROS_DOMAIN_ID="204",
            ROS_LOCALHOST_ONLY="1",
            RS_RUNTIME=str(Path(self.temp) / "rt"),
            ROBOTSCOPE_BIN=str(base.BIN),
            ROBOTSCOPE_TRACE="lite-" + uuid.uuid4().hex,
        ):
            rclpy.init()
            self.addCleanup(rclpy.try_shutdown)
            node = rclpy.create_node("robotscope_test_semantic_results", enable_rosout=False)
            self.addCleanup(node.destroy_node)
            topic = "/exploration/semantic_detections"
            pub = node.create_publisher(String, topic, 1)
            proc = self.launch(RUN, "remote", "--ros", "--port", self.port)
            message = String(
                data=json.dumps(
                    {
                        "mission_id": "first",
                        "segment": 2,
                        "detections": [{"private": "not forwarded"}],
                        "metrics": {"inference_ms": 24.5},
                    }
                )
            )
            for i in range(90):
                self.assertIsNone(proc.poll())
                pub.publish(message)
                time.sleep(0.15)
                if i % 3:
                    continue
                for record in self.get("records?kind=sample"):
                    ros = record["data"]["ros"] or {}
                    result = ros.get("vision", {}).get(topic)
                    if result:
                        self.assertEqual(result["mission_id"], "first")
                        self.assertEqual(result["inference_p99_ms"], 24.5)
                        self.assertEqual(result["detection_count"], 1)
                        self.assertNotIn("detections", result)
                        self.assertNotIn("inference_window_ms", result)
                        self.assertEqual(ros["subscription_count"], 1)
                        return
            self.fail("semantic summary not received by PC")

    def test_reordered_trace_frames_and_counting(self):
        w = Writer(self.db, "s", 1)
        h = Hub(w, 1, 1)
        for seq in (3, 1, 4, 6, 6, 5, 2):
            r = packet(1000 + seq, seq)
            r["seq"] = seq
            r["data"]["dropped"] = seq
            h.ingest(r)
        self.assertEqual(w.trace_status[0]["received"], 6)
        self.assertEqual(w.trace_status[0]["dropped"], 6)
        self.assertEqual(w.trace_status[0]["transport_duplicates"], 1)
        self.assertEqual(w.trace_status[0]["transport_gaps"], 0)

    def test_config_and_network_validation(self):
        f = Path(self.temp) / "policy"
        f.write_text(
            json.dumps(dict(allow=["/a", "/b"], deny=["/a"], topics={"/b": {"essential": True}}))
        )
        policy = Policy(f, {"/a", "/b", "/c"})
        self.assertTrue(policy.enabled("/b", True))
        self.assertFalse(policy.enabled("/a", False))
        self.assertFalse(policy.enabled("/c", False))
        f.write_text('{"topics":{"/b":{"depth":0}}}')
        with self.assertRaises(ValueError):
            Policy(f, {"/b"})
        for args in (
            ["server", "--telemetry-bind", "0.0.0.0"],
            ["server", "--telemetry-bind", "192.168.10.2"],
            ["server", "--server-config", str(f)],
            ["remote", "--seconds", "2000"],
            ["agent", "--port", "-1"],
        ):
            self.assertNotEqual(
                subprocess.run([RUN, *args], capture_output=True, timeout=4).returncode, 0
            )

    def test_standalone_and_pid_safety(self):
        runtime = Path(self.temp) / "runtime"
        env = dict(os.environ, RS_RUNTIME=str(runtime))

        def command(*args):
            return subprocess.run([RUN, *args], capture_output=True, env=env, timeout=8)

        sleeper = self.launch(sys.executable, "-c", "import time; time.sleep(30)")
        self.assertEqual(command("start", "standalone").returncode, 0)
        try:
            self.assertNotEqual(command("start", "standalone").returncode, 0)
            self.assertIn(b"STANDALONE", command("status", "standalone").stdout)
            info = json.loads((runtime / "standalone.json").read_text())
            self.assertFalse(info["agent"]["trace_bound"])
            self.assertFalse(info["latest"]["processes"][0]["tasks_enabled"])
            self.assertIsNone(info["latest"]["network"]["sockets"])
            pid = runtime / "remote.pid"
            pid.write_text(json.dumps(dict(pid=sleeper.pid, start="stale")))
            self.assertNotEqual(command("stop", "remote").returncode, 0)
            self.assertIsNone(sleeper.poll())
        finally:
            self.assertEqual(command("stop", "standalone").returncode, 0)
        self.assertFalse((runtime / "standalone.pid").exists())

    def test_reconnect_and_priority(self):
        # No receiver at first. A disappearing critical PID must survive a
        # full ordinary queue, with a fresh heartbeating connection later.
        cfg = Path(self.temp) / "cfg.json"
        status = Path(self.temp) / "edge.json"
        target = self.launch(sys.executable, "-c", "import time;time.sleep(30)")
        cfg.write_text(
            json.dumps(
                dict(
                    queue=2,
                    alerts=2,
                    interval_ms=120,
                    threads_every=0,
                    sockets_every=0,
                    critical_pids=[target.pid],
                    status_file=str(status),
                )
            )
        )
        agent = self.launch(base.BIN / "robotscope-agent", "--config", cfg, "--port", self.port)
        wait_for(status.exists)
        target.terminate()
        target.wait(3)
        wait_for(lambda: json.loads(status.read_text())["agent"]["queue_dropped"] >= 3)
        self.assertLessEqual(json.loads(status.read_text())["agent"]["queue_depth"], 4)
        self.start_server()
        wait_for(lambda: any(e["type"] == "process_disappeared" for e in self.get("events")), 9)
        wait_for(lambda: len(self.get("records?kind=sample")) >= 3)
        agent.send_signal(signal.SIGINT)
        self.assertEqual(agent.wait(4), 0)

    def test_repeated_reconnect_resources(self):
        # Alternate successful handshakes with abrupt loss of the read end.
        header = struct.Struct("!4sHHIQ")
        seen = []
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", self.port))
            listener.listen(2)
            listener.settimeout(5)
            agent = subprocess.Popen(
                [
                    base.BIN / "robotscope-agent",
                    "--config",
                    ROOT / "config/lite.json",
                    "--port",
                    str(self.port),
                    "--interval-ms",
                    "120",
                ],
                env=dict(os.environ, ROBOTSCOPE_TRACE=""),
                stderr=subprocess.DEVNULL,
            )
            self.children.append(agent)
            root = Path(f"/proc/{agent.pid}")
            for _ in range(10):
                sock, _ = listener.accept()
                with sock, sock.makefile("rb") as stream:
                    sock.settimeout(3)
                    for expected in (1, 3):
                        magic, version, kind, n, seq = header.unpack(stream.read(header.size))
                        self.assertEqual((magic, version, kind), (b"RSCP", 1, expected))
                        self.assertEqual(len(stream.read(n)), n)
                    sock.sendall(header.pack(b"RSCP", 1, 4, 0, seq))
                    seen.append(
                        (len(list((root / "fd").iterdir())), len(list((root / "task").iterdir())))
                    )
            agent.terminate()
            self.assertEqual(agent.wait(5), 0)
        # The sampler can have transient sysfs/procfs descriptors open.
        self.assertLessEqual(seen[-1][0], min(d for d, _ in seen) + 3, seen)
        self.assertEqual({n for _, n in seen}, {2})

    def test_managed_local_lifecycle(self):
        env = dict(
            os.environ,
            RS_RUNTIME=str(Path(self.temp) / "rt"),
            ROBOTSCOPE_BIN=str(base.BIN),
            ROBOTSCOPE_TRACE="",
        )

        def run(*args):
            return subprocess.run(
                [RUN, *map(str, args)], env=env, check=True, timeout=20, capture_output=True
            )

        run("start", "local", "--db", self.db, "--port", self.web, "--telemetry-port", self.port)
        try:
            self.assertIn(b"children", run("status", "local").stdout)
            wait_for(lambda: self.get("records?kind=sample"))
        finally:
            run("stop", "local")
        self.assertFalse((Path(env["RS_RUNTIME"]) / "local.pid").exists())

    def test_expired_data_is_counted(self):
        # Exercise both clocks independently. Build up ordinary samples while
        # offline, then let a single sparse trace exceed the configured TTL.
        name = "expires-" + uuid.uuid4().hex
        status = Path(self.temp) / "status"
        config = json.loads((ROOT / "config/lite.json").read_text())
        config.update(interval_ms=150, max_age_ms=200, batch_ms=450, status_file=str(status))
        cfg = Path(self.temp) / "ttl.json"
        cfg.write_text(json.dumps(config))
        agent = subprocess.Popen(
            [base.BIN / "robotscope-agent", "--config", cfg, "--port", str(self.port)],
            env=dict(os.environ, ROBOTSCOPE_TRACE=name),
            stderr=subprocess.DEVNULL,
        )
        self.children.append(agent)

        def stats():
            return json.loads(status.read_text())["agent"]

        wait_for(lambda: status.exists() and stats()["queue_depth"] >= 3)
        self.start_server()
        wait_for(lambda: stats()["expired"] > 0 and stats()["state"] == "RUNNING", 8)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.sendto(json.dumps(packet(1000, 1)["data"]).encode(), "\0" + name)
        wait_for(lambda: stats()["trace_discarded"] == 1)
        self.assertEqual(stats()["trace_frames"], 0)
        agent.terminate()
        self.assertEqual(agent.wait(5), 0)

    def test_trace_retry_keeps_frame_id(self):
        # A v1 peer deliberately closes after reading a trace but before Pong.
        name = "retry-" + uuid.uuid4().hex
        header = struct.Struct("!4sHHIQ")

        def frame(stream):
            magic, version, kind, n, seq = header.unpack(stream.read(header.size))
            self.assertEqual((magic, version), (b"RSCP", 1))
            return kind, seq, stream.read(n)

        def accept(listener):
            while True:
                sock, _ = listener.accept()
                sock.settimeout(5)
                stream = sock.makefile("rb")
                self.addCleanup(sock.close)
                self.addCleanup(stream.close)
                hello = json.loads(frame(stream)[2])
                kind, seq, _ = frame(stream)
                self.assertEqual(kind, 3)
                sock.sendall(header.pack(b"RSCP", 1, 4, 0, seq))
                if hello.get("channel") == "trace":
                    return sock, stream

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", self.port))
            listener.listen(8)
            listener.settimeout(5)
            agent = subprocess.Popen(
                [base.BIN / "robotscope-agent", "--port", str(self.port)],
                env=dict(os.environ, ROBOTSCOPE_TRACE=name),
            )
            self.children.append(agent)
            sock, stream = accept(listener)
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
                sender.sendto(json.dumps(packet(1000, 1)["data"]).encode(), "\0" + name)
            first = frame(stream)
            self.assertEqual(first[0], 6)
            self.assertEqual(frame(stream)[0], 3)
            stream.close()
            sock.close()
            sock, stream = accept(listener)
            self.assertEqual(first, frame(stream))
            _, seq, _ = frame(stream)
            sock.sendall(header.pack(b"RSCP", 1, 4, 0, seq))
            agent.terminate()
            self.assertEqual(agent.wait(5), 0)

    def test_queued_trace_still_batches_after_wait_window(self):
        # A short outage outlasts batch_ms but not the frame TTL. No extra
        # wait is needed on reconnect, and one ACK should drain the backlog.
        name = "backlog-" + uuid.uuid4().hex
        status = Path(self.temp) / "status"
        cfg = Path(self.temp) / "cfg.json"
        cfg.write_text(json.dumps(dict(interval_ms=150, batch_ms=40, batch_frames=8,
                                       status_file=str(status), threads_every=0, sockets_every=0)))
        agent = subprocess.Popen(
            [base.BIN / "robotscope-agent", "--config", cfg, "--port", str(self.port)],
            env=dict(os.environ, ROBOTSCOPE_TRACE=name), stderr=subprocess.DEVNULL,
        )
        self.children.append(agent)

        def stats():
            return json.loads(status.read_text())["agent"]

        wait_for(lambda: status.exists() and stats()["trace_bound"])
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.settimeout(2)
            for i in range(8):
                sender.sendto(json.dumps(packet(1000, i + 1)["data"]).encode(), "\0" + name)
        time.sleep(.12)
        self.start_server()
        wait_for(lambda: stats()["trace_frames"] == 8)
        self.assertEqual(stats()["trace_discarded"], 0)
        self.assertEqual(stats()["trace_batches"], 1)
        agent.terminate()
        self.assertEqual(agent.wait(5), 0)

    def test_throttled_trace_drain(self):
        # Force pressure without loading the machine. All protection tiers
        # must leave enough throughput for several 20 Hz publishers.
        name = "throttle-" + uuid.uuid4().hex
        status = Path(self.temp) / "status"
        cfg = Path(self.temp) / "cfg.json"
        # The 100 ms test cadence can itself use >5% CPU on a busy board.
        # Isolate the forced memory signal from higher-priority CPU thresholds.
        cfg.write_text(json.dumps(dict(interval_ms=100, batch_ms=50, max_age_ms=1200,
                                       adaptive=True, mem_warn=1, agent_warn=800, cpu_warn=100,
                                       trigger=1, dwell_ms=100,
                                       threads_every=0, sockets_every=0, status_file=str(status))))
        self.start_server()
        agent = subprocess.Popen(
            [base.BIN / "robotscope-agent", "--config", cfg, "--port", str(self.port)],
            env=dict(os.environ, ROBOTSCOPE_TRACE=name),
        )
        self.children.append(agent)

        def stats():
            return json.loads(status.read_text())["agent"]

        wait_for(lambda: status.exists() and stats()["level"] == "MINIMAL")
        self.assertEqual(stats()["pressure"], "memory")
        wait_for(lambda: self.get("records?kind=sample"))
        first = min(self.get("records?kind=sample"), key=lambda row: row["seq"])
        self.assertIsNone(first["data"]["agent"]["cpu_single_pct"])
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.settimeout(1)
            for i in range(60):
                sender.sendto(json.dumps(packet(1000, i + 1)["data"]).encode(), "\0" + name)
                time.sleep(.025)
        wait_for(lambda: stats()["trace_frames"] + stats()["trace_discarded"] >= 60)
        self.assertEqual(stats()["trace_discarded"], 0)
        self.assertEqual(stats()["trace_frames"], 60)
        self.assertEqual(stats()["level"], "MINIMAL")

    def test_trace_batch_statistics(self):
        name = "edge-" + uuid.uuid4().hex
        cfg = Path(self.temp) / "cfg.json"
        status = Path(self.temp) / "status"
        cfg.write_text(
            json.dumps(
                dict(
                    interval_ms=150,
                    batch_ms=150,
                    threads_every=0,
                    sockets_every=0,
                    status_file=str(status),
                )
            )
        )
        self.start_server()
        agent = subprocess.Popen(
            [base.BIN / "robotscope-agent", "--config", cfg, "--port", str(self.port)],
            env=dict(os.environ, ROBOTSCOPE_TRACE=name),
        )
        self.children.append(agent)
        wait_for(lambda: status.exists() and json.loads(status.read_text())["agent"]["trace_bound"])
        wait_for(lambda: self.get("records?kind=sample"))
        record = self.get("records?kind=sample")[0]
        scope = urlencode({k: record[k] for k in ("device", "instance", "session")})
        pub = Publisher("")
        pub.enabled = True
        pub.name = name
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            for i in range(10):
                pub.record(
                    "t",
                    "vision",
                    "inference",
                    i,
                    1000,
                    1000 + i * 1000000,
                    {},
                    parent="missing",
                    span=str(i),
                )
                pub._flush(sock, [pub.buf.get_nowait()])
        wait_for(lambda: len(self.get("traces?" + scope)) == 10)
        wait_for(lambda: json.loads(status.read_text())["agent"]["trace_frames"] == 10)
        counts = json.loads(status.read_text())["agent"]
        self.assertLess(counts["trace_batches"], 10)
        profile = self.get("profile?" + scope + "&axis=event")
        self.assertEqual(profile["integrity"]["incomplete"], 1)
        stats = profile["groups"][0]["stats"]["vision.inference_ms"]
        self.assertEqual((stats["n"], stats["mean"], stats["percentiles"]["95"]), (10, 4.5, 9))
        agent.terminate()
        self.assertEqual(agent.wait(5), 0)


if __name__ == "__main__":
    unittest.main()
