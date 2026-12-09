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
