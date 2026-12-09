"""No-space, killed writer, authenticated dashboard start/stop and defensive replay selection."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    import rosbag2_py
except ImportError:
    sys.exit(77)
from capture.session import catalog, read


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait(fn):
    for _ in range(140):
        value = fn()
        if value:
            return value
        time.sleep(0.08)
    raise AssertionError("state deadline")


class Limits(unittest.TestCase):
    def setUp(self):
        self.assertIn("sqlite3", rosbag2_py.get_registered_writers())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ, ROS_DOMAIN_ID=str(150 + os.getpid() % 40), ROS_LOCALHOST_ONLY="1")

    def command(self, *args):
        p = subprocess.Popen(
            [ROOT / "scripts/run", *args],
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def stop():
            if p.poll() is None:
                p.terminate()
                p.wait(12)

        self.addCleanup(stop)
        return p

    def test_reserve_and_crash(self):
        def rec(s, *args):
            return self.command(
                "collection",
                "record",
                "--root",
                self.root,
                "--session",
                s,
                "--mode",
                "monitor",
                "--labels",
                "isolated_fixture",
                *args,
            )

        p = rec("no-space", "--free-mib", "999999999")
        self.assertNotEqual(p.wait(10), 0)
        self.assertEqual(read(self.root / "robot01/no-space/manifest.json")["error"], "disk_reserve")
        p = rec("crash")
        wait(lambda: (self.root / "robot01/crash/recording.json").exists())
        p.kill()
        p.wait(3)
        self.assertEqual(
            next(m["state"] for m in catalog(self.root) if m["session"] == "crash"), "interrupted"
        )

    def test_dashboard_controls(self):
        http = port()
        tl = port()
        self.command(
            "server",
            "--db",
            self.root / "history.sqlite",
            "--port",
            str(http),
            "--telemetry-port",
            str(tl),
            "--session-id",
            "dtest",
            "--collection-root",
            self.root / "sessions",
            "--enable-recording",
            "--receiver",
            Path(os.getenv("SCOPE_BIN", ROOT / "build")) / "robotscope-receiver",
        )
        url = f"http://127.0.0.1:{http}/api/collection"

        def view():
            try:
                with urllib.request.urlopen(url, timeout=1) as f:
                    return json.load(f)
            except (OSError, ValueError):
                return {}

        token = wait(view)["token"]

        def post(action, token):
            data = json.dumps(dict(action=action, mode="monitor")).encode()
            req = urllib.request.Request(
                url, data=data, headers={"Content-Type": "application/json", "X-RobotScope-Token": token}
            )
            with urllib.request.urlopen(req, timeout=2) as f:
                return json.load(f)

        with self.assertRaises(urllib.error.HTTPError) as invalid:
            post("start", "invalid")
        self.assertEqual(invalid.exception.code, 403)
        self.assertEqual(post("start", token)["session"], "dtest")
        wait(lambda: view().get("selected", {}).get("manifest", {}).get("state") == "recording")
        post("stop", token)
        done = wait(
            lambda: (d := view()).get("selected", {}).get("manifest", {}).get("state") == "stopped" and d
        )
        self.assertEqual(done["selected"]["integrity"]["total"], 0)

    def test_writer_quota_and_hysteresis(self):
        from capture.session import DEFAULT, config
        from capture.record import Recorder

        cfg = config(DEFAULT, "simulation", "full")
        cfg["budgets"].update(quota_mib=1, free_mib=1, cpu_high_pct=99, cpu_low_pct=98)
        rec = Recorder(self.root, cfg, "sqlite3")
        self.addCleanup(rec.event_file.close)
        rec.control_pressure_until = time.monotonic() + 5
        rec.pressure_since = time.monotonic() - 3
        rec.budgets()
        self.assertTrue(rec.low_priority_paused)
        rec.control_pressure_until = 0
        rec.cpu_prev = None
        rec.free_since = time.monotonic() - 6
        rec.budgets()
        self.assertFalse(rec.low_priority_paused)
        rec.worker.start()
        rec.ready.wait(5)
        try:
            self.assertIsNone(rec.error)
            rec.offers["/camera/image_raw"] = "[]"
            rec.receive("camera", bytes(2 << 20))
        finally:
            rec.q.close()
            rec.worker.join(6)
        self.assertEqual(rec.writer_stop, "session_quota")
        self.assertEqual(rec.streams["/camera/image_raw"]["budget_dropped"], 1)
        self.assertLess(rec.storage_bytes(), 1048576)


if __name__ == "__main__":
    unittest.main()
