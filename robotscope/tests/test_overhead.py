"""Regression tests for the high-rate observer, fault windows and transaction accounting."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

from test_storage import sample
from history import Writer, read_db
from hub import Hub
from retention import Detail, minutes, rollup
import profiler
import traces

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "adapters/ros2"))
from tracing import Publisher


def packet(now, serial, count=1, topic="/clock", device="board"):
    rows = [
        [i, topic, i, 11, i * 10000, i * 10000 + 100 + i, 5, -0.1, None, "simulation"]
        for i in range(serial, serial + count)
    ]
    return dict(
        kind="trace",
        device=device,
        instance="test",
        received_ms=now,
        receiver_mono_ms=now,
        wire_bytes=len(json.dumps(rows)),
        data=dict(
            process_instance_id="a" * 32, schema_version=2, dropped=0, spans=[], callbacks=rows
        ),
    )


class Overhead(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "history.sqlite"

    def test_mixed_wire_round_trip_and_invalid_fields(self):
        out = []
        sock = NS(sendto=lambda payload, name: out.append(json.loads(payload)))
        pub = Publisher("")
        pub.enabled = True
        pub.callback("/joint_states", 9, 100, 190, 1, -0.5, 2, "simulation")
        pub.record("linked", "ros", "callback", 12, 201, 230, {"topic": "/joint_states"}, "parent")
        pub._flush(sock, [pub.buf.get_nowait(), pub.buf.get_nowait()])
        r = packet(1200, 1)
        r["data"] = out[0]
        spans = traces.decode(r, "s")
        cb = spans[1]
        self.assertEqual((cb["sequence"], cb["duration_ns"], cb["received_ms"]), (9, 90, 1200))
        self.assertEqual(cb["attributes"]["jitter_ms"], -0.5)
        self.assertEqual(cb["attributes"]["data_age_ms"], 2)
        self.assertEqual(traces.decode(r, "s")[1], cb)
        sampler = Detail({"ros_detail_ms": 1000})
        self.assertEqual(sampler.select(("a",), 10, spans, []), spans)
        self.assertEqual(sampler.select(("a",), 11, spans, []), spans[:1])
        for index, bad in [
            (1, "/vision/status"),
            (2, True),
            (4, -1),
            (5, 0),
            (6, float("inf")),
            (9, 30),
        ]:
            r = packet(0, 1)
            r["data"]["callbacks"][0][index] = bad
            with self.assertRaises(ValueError):
                traces.decode(r, "s")
        with self.assertRaises(ValueError):
            traces.decode(packet(0, 1, 129), "s")
        r = packet(0, 1)
        r["data"]["schema_version"] = 1
        with self.assertRaises(ValueError):
            traces.decode(r, "s")

    def test_publisher_isolates_oversize_and_invalid_rows(self):
        out = []
        sock = NS(sendto=lambda payload, name: out.append(json.loads(payload)))
        pub = Publisher("")
        pub._flush(sock, [{"k": "a" * 29000}, {"k": "b" * 29000}, {"k": float("nan")}])
        self.assertEqual((pub.sent, pub.dropped, len(out)), (2, 1, 2))
        self.assertTrue(all(x["schema_version"] == 1 for x in out))

    def test_dds_burst_preserves_task_transition_and_jitter(self):
        try:
            from adapter import Observer
        except ModuleNotFoundError as exc:
            if exc.name != "yaml":
                raise
            self.skipTest("optional PyYAML")
        o = Observer(2)
        o.watched["/clock"] = 0
        o.accept("/exploration/status", NS(data="state: EMERGENCY_STOP"), 0)
        for i in range(1, 501):
            o.lost("/clock", NS(total_count=i * 2, total_count_change=2))
            o.accept(
                "/clock", NS(clock=NS(sec=0, nanosec=i)), i / 1000 + (0.0008 if i == 500 else 0)
            )
        snap = o.snapshot(0.6)
        self.assertEqual([e["type"] for e in snap["events"]], ["task_error", "dds_message_lost"])
        self.assertIn("delta=1000", snap["events"][-1]["detail"])
        self.assertEqual(snap["rates"]["/clock"]["dds_reported_lost"], 1000)
        self.assertAlmostEqual(snap["rates"]["/clock"]["jitter_ms"], 1.8 - 31.8 / 31)
        self.assertEqual(o.snapshot(0.7)["events"], snap["events"])

    def test_telemetry_trigger_pre_post_merge_isolation_and_rollup(self):
        w = Writer(self.path, "s", 0, profile={"ros_detail_ms": 1000})
        h = Hub(w, 2, 1)
        w.start()
        try:
            for n in range(10, 81):
                if n in (40, 50):
                    h.ingest(
                        sample(n // 10, [dict(type="task_error", level="WARN", detail="fixture")])
                    )
                for device in ("board", "other"):
                    r = packet(n * 100, n, device=device)
                    h.ingest(r)
                    h.ingest(r)
                if n % 10 == 0:
                    from test_storage import wait_for

                    wait_for(lambda: w.tracebox.stats()[0] < 20)
        finally:
            h.expire(True)
            w.stopping.set()
            w.join(8)
        self.assertFalse(w.is_alive())
        self.assertFalse(w.error, w.status())
        self.assertEqual(w.status()["trace_batches_lost"], 0)
        self.assertEqual(w.status()["trace_pre_buffered"], 0)
        self.assertEqual(w.status()["trace_pre_requeued"], 18)
        with closing(read_db(self.path)) as db:
            for device in ("board", "other"):
                scope = dict(session="s", device=device, instance="test")
                saved = traces.read(db, scope)
                ids = {s["sequence"] for s in saved}
                expected = set(range(10, 81, 10))
                if device == "board":
                    # The first normal sample after the guard is at 6100 ms.
                    expected = {10, 61, 71} | set(range(20, 61))
                self.assertEqual(ids, expected)
                self.assertEqual(len(ids), len(saved))
                self.assertTrue(all(s["received_ms"] == 100 * s["sequence"] for s in saved))
                rollup = minutes(db, scope)
                self.assertEqual(len(rollup), 1)
                self.assertEqual(rollup[0]["n"], 71)
                self.assertAlmostEqual(rollup[0]["mean_ms"], 145 / 1e6)
                self.assertAlmostEqual(rollup[0]["max_ms"], 180 / 1e6)
                self.assertEqual(profiler.profile(db, scope)["groups"][0]["ros_detail_ms"], 1000)
            self.assertEqual(
                tuple(db.execute("select begin_ms,end_ms from trace_guards").fetchone()),
                (2000, 6000),
            )

    def test_fault_window_larger_than_tracebox_is_protected_from_trim(self):
        w = Writer(self.path, "s", 0, profile={"ros_detail_ms": 1000, "max_spans": 256})
        h = Hub(w, 60, 30)
        # 6000 suppressed rows would overflow the regular trace queue as one item.
        for i in range(50):
            h.ingest(packet(1000 + i * 1000, 1 + i * 121, 121, topic="/joint_states"))
        h.ingest(sample(52, [dict(type="task_error", level="ERROR", detail="test")]))
        h.ingest(packet(82000, 6051, 100))
        h.ingest(packet(82001, 6151, 100))
        h.expire(True)
        w.stopping.set()
        w.start()
        w.join(16)
        self.assertFalse(w.is_alive())
        self.assertFalse(w.error, w.status())
        self.assertEqual(w.trace_stats()["trace_pre_requeued"], 6000)
        self.assertEqual(w.trace_stats()["trace_batches_lost"], 0)
        with closing(read_db(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM spans").fetchone()[0], 6150)
            self.assertEqual(db.execute("SELECT sum(n) FROM trace_minutes").fetchone()[0], 6250)
            self.assertEqual(db.execute("pragma quick_check").fetchone()[0], "ok")

    def test_pre_ring_bounds_full_mode_and_config(self):
        d = Detail({"ros_detail_ms": 1000}, pre_ms=50, post_ms=30, capacity=4)
        rows = traces.decode(packet(50, 1, 4), "s")
        self.assertEqual(len(d.select(("a",), 0, rows, [])), 1)
        d.select(("b",), 1, rows, [])
        self.assertEqual((d.held, d.evicted), (3, 3))
        self.assertFalse(d.trigger(("b",), 52))
        self.assertEqual((d.held, d.evicted), (0, 3))
        self.assertEqual(Detail({"ros_detail_ms": 0}).select(("a",), 1, rows, []), rows)
        for value in (-1, True, 90000, 1.2):
            self.path.write_text(json.dumps(dict(ros_detail_ms=value)))
            with self.assertRaises(ValueError):
                profiler.config(self.path)

    def test_rollback_duplicate_and_minute_cleanup(self):
        w = Writer(self.path, "s", 0)
        db = w.open()
        self.addCleanup(w.lockfile.close)
        self.addCleanup(db.close)
        rows = traces.decode(packet(11, 1, 3), "s")
        pending = [(None, (rows + rows, rollup(rows)), ())]
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON trace_minutes BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            w.commit_batch(db, pending)
        self.assertEqual(w.span_count, 0)
        self.assertEqual(db.execute("select count(*) from spans").fetchone()[0], 0)
        db.execute("DROP TRIGGER fail")
        w.commit_batch(db, pending)
        self.assertEqual(w.span_count, 3)
        self.assertEqual(db.execute("select sum(n) from trace_minutes").fetchone()[0], 3)
        from retention import trim

        db.executemany(
            "insert into trace_minutes values('s','d','i',?,'[]','m',1,1,1)",
            ((i,) for i in range(1, 24008)),
        )
        trim(db, "s", 5)
        self.assertEqual(
            tuple(db.execute("select count(*),min(minute) from trace_minutes").fetchone()),
            (24000, 8),
        )


if __name__ == "__main__":
    unittest.main()
