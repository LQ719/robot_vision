import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get("SCOPE_BIN", ROOT / "build"))
sys.path.insert(0, str(ROOT / "tests"))
from test_storage import wait_for


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Integration(unittest.TestCase):
    def setUp(self):
        self.temp = self.enter_temp()
        self.db = Path(self.temp) / "db"
        self.web, self.port = free_port(), free_port()
        while self.web == self.port:
            self.port = free_port()
        self.children = []

    def enter_temp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return directory.name

    def tearDown(self):
        for p in reversed(self.children):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()

    def launch(self, *args):
        p = subprocess.Popen([str(a) for a in args], stdout=subprocess.DEVNULL)
        self.children.append(p)
        return p

    def get(self, endpoint):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.web}/api/{endpoint}", timeout=2) as res:
            return json.load(res)

    def start_server(self, history=False):
        args = [
            sys.executable,
            ROOT / "server/app.py",
            "--db",
            self.db,
            "--port",
            self.web,
            "--telemetry-port",
            self.port,
            "--receiver",
            BIN / "robotscope-receiver",
            "--timeout-ms",
            1500,
        ]
        if history:
            args += ["--history"]
        p = self.launch(*args)

        def ready():
            try:
                return bool(self.get("status"))
            except OSError:
                return False

        wait_for(ready)
        return p

    def test_unused_browser_preconnection_expires(self):
        self.start_server()
        with socket.create_connection(("127.0.0.1", self.web), timeout=8) as idle:
            self.assertEqual(idle.recv(1), b"")
        self.assertEqual(self.get("status")["mode"], "live")

    def test_launcher_reports_busy_ports_without_attaching_an_agent(self):
        self.start_server()
        second_db = Path(self.temp) / "second.sqlite"
        for mode, web, occupied, flag in (
            ("history", self.web, self.web, "--port"),
            ("local", self.web, self.web, "--port"),
            ("local", 0, self.port, "--telemetry-port"),
        ):
            with self.subTest(mode=mode, occupied=occupied):
                result = subprocess.run(
                    [
                        ROOT / "scripts/run", mode, "--port", str(web),
                        "--telemetry-port", str(self.port), "--db", second_db,
                    ],
                    env=dict(os.environ, ROBOTSCOPE_BIN=str(BIN)),
                    capture_output=True, text=True, timeout=6,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"127.0.0.1:{occupied}", result.stderr)
                self.assertIn(flag, result.stderr)
        self.assertFalse(second_db.exists())
        self.assertEqual(self.get("devices"), [])

    def test_local_waits_for_its_receiver(self):
        with tempfile.TemporaryFile(mode="w+") as output:
            local = subprocess.Popen(
                [
                    ROOT / "scripts/run", "local", "--port", str(self.web),
                    "--telemetry-port", str(self.port), "--db", self.db,
                ],
                env=dict(os.environ, ROBOTSCOPE_BIN=str(BIN)),
                stdout=output, stderr=subprocess.STDOUT,
            )
            self.children.append(local)

            def has_samples():
                try:
                    return bool(self.get("records?kind=sample"))
                except OSError:
                    return False

            wait_for(has_samples)
            local.terminate()
            self.assertEqual(local.wait(6), 0)
            output.seek(0)
            self.assertNotIn("Connection refused", output.read())

    def test_agent_restart_receiver_sse_and_offline(self):
        server = self.start_server()
        agent = self.launch(
            BIN / "robotscope-agent",
            "--port",
            self.port,
            "--interval-ms",
            150,
            "--device",
            "integration",
        )
        wait_for(lambda: len(self.get("records?kind=sample")) >= 3)
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.web}/api/live?after=0", timeout=2
        ) as stream:
            while True:
                line = stream.readline()
                self.assertTrue(line)
                if line.startswith(b"data: "):
                    record = json.loads(line[6:])
                    break
        wait_for(lambda: any(r == record for r in self.get("records")))
        server.send_signal(signal.SIGINT)
        self.assertEqual(server.wait(6), 0)
        time.sleep(3)
        server = self.start_server()
        wait_for(
            lambda: any(r["data"]["agent"]["reconnects"] for r in self.get("records?kind=sample")), 8
        )
        agent.terminate()
        self.assertEqual(agent.wait(5), 0)
        wait_for(lambda: bool(self.get("records?kind=stopped")))
        server.terminate()
        self.assertEqual(server.wait(5), 0)
        offline = self.start_server(history=True)
        self.assertEqual(self.get("status")["mode"], "history")
        self.assertEqual(len(self.get("sessions")), 2)
        self.assertTrue(self.get("records?kind=sample"))
        offline.send_signal(signal.SIGINT)
        self.assertEqual(offline.wait(3), 0)

    def test_heartbeat_timeout_and_partial_frames(self):
        self.start_server()
        with socket.create_connection(("127.0.0.1", self.port)) as s:
            body = json.dumps(dict(device="fixture", instance="one", metadata={"test": True})).encode()
            header = struct.pack("!IHHIQ", 0x52534350, 1, 1, len(body), 0)
            s.sendall(header[:3])
            s.sendall(header[3:] + body)
            wait_for(lambda: bool(self.get("events?level=WARN")), 4)
            self.assertIn("timeout", self.get("events?level=WARN")[0]["detail"])
            self.assertEqual(len(self.get("incidents")), 1)

    def test_two_devices_and_adapter_failure_isolation(self):
        self.start_server()
        snapshot = Path(self.temp) / "ros.json"
        snapshot.write_text("{")
        first = self.launch(
            BIN / "robotscope-agent",
            "--device",
            "a",
            "--port",
            self.port,
            "--interval-ms",
            150,
            "--ros-file",
            snapshot,
        )
        second = self.launch(
            BIN / "robotscope-agent", "--device", "b", "--port", self.port, "--interval-ms", 150
        )
        wait_for(lambda: len(self.get("devices")) == 2)
        wait_for(lambda: any(e["type"] == "collector_error" for e in self.get("events?device=a")))
        snapshot.write_text(
            json.dumps({"mono_ms": time.monotonic_ns() // 1000000, "adapter_id": "fixture"})
        )
        wait_for(
            lambda: any(
                (r["data"].get("ros") or {}).get("available")
                for r in self.get("records?device=a&kind=sample")
            )
        )
        rows = self.get("records?kind=sample")
        self.assertEqual({r["device"] for r in rows}, {"a", "b"})
        self.assertEqual(len({r["session"] for r in rows}), 1)
        self.assertTrue(all(r["data"]["system"]["mem_total"] for r in rows))
        first.send_signal(signal.SIGINT)
        second.terminate()
        self.assertEqual((first.wait(5), second.wait(5)), (0, 0))


if __name__ == "__main__":
    unittest.main()
