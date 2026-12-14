"""Real archive I/O in temporary directories, without a robot or a remote host."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from sync_missions import ROOM, receive, send
from mission_sync import MissionSync, ssh_command
from missions import Missions


class MissionSyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = Path(tmp.name) / "board"
        self.pc = Path(tmp.name) / "pc"
        self.mid = "completed-1797226327325544288-126038"
        self.src = self.board / self.mid
        self.src.mkdir(parents=True)
        (self.src / "summary.yaml").write_text("state: COMPLETED\n")
        (self.src / "detections.jsonl").write_text("not part of a picture")
        self.render("white")
        (self.board / "latest-room-summary.png").symlink_to(Path(self.mid) / ROOM)

    def render(self, color):
        Image.new("RGB", (20, 20), color).save(self.src / ROOM)

    def message(self):
        stream = io.BytesIO()
        send(self.board, stream, once=True)
        return stream.getvalue()

    def test_import_and_rerender(self):
        dest = self.pc / self.mid
        self.assertEqual(receive(self.pc, io.BytesIO(b"\n" + self.message())), self.mid)
        self.assertEqual(set(p.name for p in dest.iterdir()), {ROOM, "summary.yaml"})
        self.assertEqual(Missions(self.pc).asset(self.mid, "room")[2], (self.src / ROOM).read_bytes())
        old = Missions(self.pc).catalog()
        self.render("blue")
        receive(self.pc, io.BytesIO(self.message()))
        self.assertNotEqual(Missions(self.pc).catalog()[0]["revision"], old[0]["revision"])
        self.assertEqual((dest / ROOM).read_bytes(), (self.src / ROOM).read_bytes())
        (dest / "summary.yaml").write_text("state: OTHER\n")
        with self.assertRaises(ValueError):
            receive(self.pc, io.BytesIO(self.message()))
        self.assertEqual((dest / "summary.yaml").read_text(), "state: OTHER\n")

    def test_delayed_report(self):
        partial = self.board / (self.mid + ".partial")
        partial.mkdir()
        (partial / "summary.yaml").touch()
        (self.src / ROOM).unlink()
        catalog = Missions(self.board)
        self.assertEqual(len(catalog.catalog()), 1)
        initial = catalog.catalog()[0]
        self.render("red")
        self.assertNotEqual(catalog.catalog()[0]["revision"], initial["revision"])
        os.utime(self.src / ROOM, (1670000000, 1670000000))
        self.assertEqual(catalog.catalog()[0]["modified_ms"], initial["modified_ms"])

    def test_incomplete_and_unexpected_data(self):
        with self.assertRaises(EOFError):
            receive(self.pc, io.BytesIO(self.message()[:-1]))
        self.assertEqual(list(self.pc.iterdir()), [])
        for mid, name in [("../bad", ROOM), (self.mid, "../outside"), (self.mid, "raw.jpg")]:
            data = {"id": mid, "sizes": {name: 0, ROOM: 0, "summary.yaml": 0}}
            with self.assertRaises(ValueError):
                receive(self.pc, io.BytesIO(json.dumps(data).encode() + b"\n"))
        (self.pc / self.mid).symlink_to(self.src, target_is_directory=True)
        with self.assertRaises(ValueError):
            receive(self.pc, io.BytesIO(self.message()))

    def test_automatic_follow_only_for_configured_root(self):
        root = self.board.parent
        config = root / "mission-sync.json"
        sync = MissionSync(self.pc, config)
        self.addCleanup(sync.close)
        self.assertEqual(sync.poll(), "off")
        config.write_text(json.dumps(dict(
            board="example", board_project="robot_vision", mission_root=str(self.pc)
        )))
        self.assertEqual(MissionSync(self.board, config).poll(), "off")
        self.assertIn("BatchMode=yes", ssh_command("example", "robot_vision", batch=True))
        data = root / "payload"
        data.write_bytes(self.message())
        script = (
            "import sys,time; from pathlib import Path; "
            "sys.stdout.buffer.write(Path(sys.argv[1]).read_bytes()); "
            "sys.stdout.buffer.flush(); time.sleep(30)"
        )
        with patch("mission_sync.ssh_command", return_value=[sys.executable, "-c", script, data]):
            sync.checked = 0
            sync.poll()
            for _ in range(150):
                if sync.state == "connected":
                    break
                time.sleep(0.02)
            self.assertEqual(sync.state, "connected")
            self.assertEqual((self.pc / self.mid / ROOM).read_bytes(), (self.src / ROOM).read_bytes())
            child = sync.child
            config.unlink()
            sync.checked = 0
            self.assertEqual(sync.poll(), "off")
            self.assertIsNotNone(child.poll())


if __name__ == "__main__":
    unittest.main()
