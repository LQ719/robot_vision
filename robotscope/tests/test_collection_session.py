import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capture.archive import attach, episode
from capture.session import atomic, catalog


class SessionTests(unittest.TestCase):
    def test_session_telemetry_and_legacy_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "board/run1"
            atomic(folder / "manifest.json", dict(robot="board", session="run1"))
            artifact = root / "frames.jsonl"
            artifact.write_text('{"sequence":1}\n')
            one = attach(folder, "vision", artifact, True)
            self.assertEqual(one, attach(folder, "vision", artifact, True))
            self.assertEqual(
                (Path(one["path"]) / "files/frames.jsonl").read_bytes(), artifact.read_bytes()
            )
            episode(folder, "task", 1, 20, "success", "fixture")
            self.assertEqual(catalog(root)[0]["episodes"], ["task"])
            with self.assertRaises(ValueError):
                episode(folder, "overlap", 3, 30, "unknown", None)
            with socket.socket() as a, socket.socket() as b:
                a.bind(("127.0.0.1", 0))
                b.bind(("127.0.0.1", 0))
                ports = [str(s.getsockname()[1]) for s in (a, b)]
            db = folder / "telemetry/history.sqlite"
            child = subprocess.Popen(
                [
                    ROOT / "scripts/run",
                    "local",
                    "--session-id",
                    "run1",
                    "--db",
                    db,
                    "--device",
                    "board",
                    "--port",
                    ports[0],
                    "--telemetry-port",
                    ports[1],
                ],
                stdout=subprocess.DEVNULL,
            )
            try:
                end = time.monotonic() + 8
                while time.monotonic() < end:
                    if db.is_file():
                        try:
                            with sqlite3.connect(db) as conn:
                                if conn.execute(
                                    "select count(*) from records where session='run1' and kind='sample'"
                                ).fetchone()[0]:
                                    break
                        except sqlite3.OperationalError:
                            pass
                    time.sleep(0.1)
                else:
                    self.fail("no telemetry received in common session")
            finally:
                child.send_signal(signal.SIGTERM)
                child.wait(8)
            self.assertEqual(child.returncode, 0)


if __name__ == "__main__":
    unittest.main()
