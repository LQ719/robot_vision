import json
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from history import Mailbox, Writer, read_db
from hub import Hub
from query import query
from recorder import Recorder


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.04)
    raise AssertionError("deadline expired")


def sample(n, events=None, device="board"):
    return dict(
        kind="sample",
        device=device,
        instance="test",
        seq=n,
        received_ms=n * 1000,
        receiver_mono_ms=n * 1000,
        wire_bytes=99,
        data=dict(
            wall_ms=n * 1000,
            mono_ms=n * 1000,
            metadata={"kernel": "test fixture"},
            events=events or [],
            processes=[dict(pid=42)],
        ),
    )


class HistoryTests(unittest.TestCase):
    def test_application_sequences(self):
        with tempfile.TemporaryDirectory() as temp:
            hub = Hub(Writer(Path(temp) / "db", "fixture", 0), 1, 1)
            for number in (1, 4, 4, 2):
                hub.ingest(sample(number))
            events = [
                e["type"] for _, payload in hub.live(0) for e in json.loads(payload)["events"]
            ]
            self.assertEqual(
                events, ["sequence_gap", "sequence_duplicate", "sequence_out_of_order"]
            )

    def test_wal_filters_fanout_fault_and_final_state(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history"
            w = Writer(path, "test", 1000)
            h = Hub(w, 2, 1)
            w.start()
            try:
                for n in range(1, 7):
                    e = (
                        [dict(type="task_error", level="ERROR", detail="test fixture", pid=42)]
                        if n in (3, 4)
                        else []
                    )
                    h.ingest(sample(n, e))
                h.expire(True)
                wait_for(lambda: w.rows == 6)
                with closing(read_db(path)) as db:
                    self.assertEqual(db.execute("pragma journal_mode").fetchone()[0], "wal")
                    rows = query(db, "records", {"pid": "42", "from": "2000", "after": 0})
                    self.assertEqual([json.loads(p) for _, p in h.live(1)], rows)
                    self.assertEqual(len(query(db, "events", {"level": "ERROR"})), 2)
                    incident = query(db, "incidents", {})[0]
                    self.assertEqual(incident["state"], "complete")
                    saved = query(db, "incident", {"id": incident["incident_id"]})
                    self.assertEqual([r["id"] for r in saved["records"]], [1, 2, 3, 4, 5])
                    self.assertEqual(saved["coverage"], dict(records=5, pre_ms=2000, post_ms=1000))
                    self.assertTrue(saved["clues"])
            finally:
                w.stopping.set()
                w.join(6)
            with closing(read_db(path)) as db:
                self.assertEqual(query(db, "sessions", {})[0]["state"], "stopped")

    def test_ring_and_mailbox_bounds(self):
        r = Recorder(pre=600, post=2, capacity=3)
        for n in range(10):
            rec = sample(n)
            rec.update(id=n, events=[])
            r.observe(rec)
        self.assertEqual(len(r.ring), 3)
        m = Mailbox(capacity=3, byte_limit=10)
        for i in range(12):
            m.put(i, 4)
        self.assertEqual(m.stats(), (2, 10))
        self.assertEqual(m.batch(), [10, 11])

    def test_zombie_and_disappearance_share_one_window(self):
        recorder = Recorder()
        incident_id = None
        for index, kind in enumerate(("process_exited", "process_disappeared"), start=1):
            record = sample(index)
            record.update(id=index, events=[dict(type=kind, pid=42, critical=True)])
            changes = recorder.observe(record)
            operation, ident, *_ = changes[0]
            if index == 1:
                self.assertEqual(operation, "open")
                incident_id = ident
            else:
                self.assertEqual((operation, ident), ("merge", incident_id))

    def test_unavailable_db_recovers_with_live_data(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp) / "blocked"
            parent.touch()
            w = Writer(parent / "db", "session", 1000)
            h = Hub(w, 1, 1)
            w.start()
            try:
                wait_for(lambda: w.state == "DEGRADED")
                h.ingest(sample(1))
                self.assertEqual(json.loads(h.live(0)[0][1])["seq"], 1)
                parent.unlink()
                wait_for(lambda: w.rows == 1 and w.state == "RUNNING")
            finally:
                w.stopping.set()
                w.join(6)

    def test_database_quota(self):
        with tempfile.TemporaryDirectory() as temp:
            w = Writer(Path(temp) / "db", "tiny", 1000, max_mib=1)
            h = Hub(w, 1, 1)
            w.start()
            try:
                for n in range(1, 20):
                    record = sample(n)
                    record["data"]["padding"] = "x" * 95000
                    h.ingest(record)
                wait_for(lambda: w.state == "DEGRADED")
                self.assertLess(w.path.stat().st_size, 1 << 20)
                self.assertTrue(h.live(0))
            finally:
                w.stopping.set()
                w.join(7)
            self.assertFalse(w.is_alive())
            self.assertGreater(w.lost, 0)

    def test_abandoned_session_and_retention(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "db"
            for i in range(3):
                w = Writer(path, str(i), i, keep=2)
                con = w.open()
                con.close()
                w.lockfile.close()
            with closing(read_db(path)) as con:
                rows = query(con, "sessions", {})
                self.assertEqual(
                    [(r["id"], r["state"]) for r in rows], [("2", "running"), ("1", "interrupted")]
                )


if __name__ == "__main__":
    unittest.main()
