import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capture.session import atomic
from capture.spool import Outbox, ingest, checksum, encoded, transfer
from capture.record import Mailbox


def record(i):
    return dict(wall_ns=i, mono_ns=i, data="test" + str(i))


class Critical(unittest.TestCase):
    def test_delay_and_transport_loss(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pc = root / "pc"
            atomic(pc / "r/s/manifest.json", dict(robot="r", session="s"))
            b = Outbox(root / "board", "r", "s")
            b.append("status", [record(1)])
            state = {"retries": 0}
            stop = threading.Event()
            attempts = []

            def network(dest, body, sha):
                time.sleep(0.05)
                attempts.append(sha)
                if len(attempts) == 1:
                    raise OSError("injected lost segment")
                reply = ingest(dest, body, sha)
                if len(attempts) == 2:
                    raise OSError("injected lost ACK")
                stop.set()
                return reply

            with patch("capture.spool.ingest", side_effect=network):
                transfer(SimpleNamespace(kib_s=8, peer=None, destination=pc), b, stop, state)
            self.assertEqual((len(set(attempts)), state["retries"], b.status()["acked"]), (1, 2, 1))
            b.close()

    def test_disconnect_restart_ack_loss_and_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pc = root / "pc"
            args = SimpleNamespace(kib_s=4, peer=None, destination=pc)
            box = Outbox(root / "board", "r", "s")
            box.append("decision", [record(i) for i in range(12)])
            key, sha, body = box.first()
            box.close()
            stop = threading.Event()
            state = dict(retries=0)
            opened = threading.Event()

            def work():
                b = Outbox(root / "board", "r", "s")
                opened.set()
                try:
                    transfer(args, b, stop, state)
                finally:
                    b.close()

            w = threading.Thread(target=work)
            w.start()
            try:
                opened.wait(2)
                for _ in range(40):
                    if state["retries"]:
                        break
                    time.sleep(0.05)
                self.assertGreater(state["retries"], 0)
                atomic(pc / "r/s/manifest.json", dict(robot="r", session="s"))
                self.assertEqual(ingest(pc, body, sha)["ack"], sha)  # persisted, first ACK lost
                for _ in range(60):
                    if state.get("connection") == "online":
                        break
                    time.sleep(0.05)
                self.assertEqual(state["connection"], "online")
            finally:
                stop.set()
                w.join(5)
            with self.assertRaises(ValueError):
                ingest(pc, body + b"!", sha)
            altered = json.loads(body)
            altered["records"][0]["data"] = "changed"
            new = encoded(altered)
            with self.assertRaises(ValueError):
                ingest(pc, new, checksum(new))
            with sqlite3.connect(pc / "r/s/telemetry/backfill.sqlite") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM records").fetchone()[0], 12)
            box = Outbox(root / "board", "r", "s")
            self.assertEqual(box.status()["acked"], 12)
            box.append("decision", [record(13)])
            self.assertEqual(json.loads(box.first()[2])["first"], 13)
            box.close()

    def test_retention_and_bounded_queue(self):
        with tempfile.TemporaryDirectory() as root:
            b = Outbox(root, "r", "s", 1024, 2, 0.02)
            for i in range(5):
                b.append("status", [record(i)])
            self.assertLessEqual(b.status()["segments"], 2)
            self.assertLessEqual(b.status()["bytes"], 1024)
            time.sleep(0.03)
            self.assertIsNone(b.first())
            loss = b.status()["losses"][0]
            self.assertEqual((loss["count"], loss["first_seq"], loss["last_seq"]), (5, 1, 5))
            b.close()
        q = Mailbox(2, 5)
        self.assertTrue(q.offer(("a", b"123")))
        self.assertFalse(q.offer(("a", b"123")))
        self.assertTrue(q.offer(("b", b"1")))
        self.assertFalse(q.offer(("b", b"1")))
        q.close()
        self.assertEqual(q.take()[-1], b"123")
        self.assertEqual(q.take()[-1], b"1")
        self.assertIsNone(q.take())


if __name__ == "__main__":
    unittest.main()
