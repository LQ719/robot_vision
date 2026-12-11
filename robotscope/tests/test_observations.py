"""Read-only dashboard queries against the unchanged V1 schema and explicitly labeled fixtures."""

import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from history import SCHEMA
from query import query


class DashboardQueryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT INTO sessions VALUES('fixture',0,900000,'stopped','test fixture')")
        for inst in ("old", "new"):
            self.db.execute("INSERT INTO devices VALUES('fixture','board',?,'{}')", (inst,))
        for i in range(1, 641):
            inst = "old" if i % 2 else "new"
            t = (i // 8) * 1000 + (60000 if i > 416 else 0)
            p = dict(
                id=i,
                kind="sample",
                session="fixture",
                device="board",
                instance=inst,
                received_ms=t,
                seq=i // 2,
                data=dict(
                    processes=[dict(pid=4, start_ticks=9 if i < 280 else 30)],
                    system=dict(cpu_pct=99 if i == 13 else 0 if i < 300 else None),
                ),
            )
            self.db.execute(
                "INSERT INTO records VALUES('fixture',?,?,?,?,?,?,?)",
                (i, "board", inst, t, "sample", i // 2, json.dumps(p)),
            )
            if i in (13, 14):
                self.db.execute(
                    "INSERT INTO events VALUES('fixture',?,0,'board',?,'WARN','cpu_high',4,'fixture')",
                    (i, t),
                )
        self.args = dict(session="fixture", device="board", instance="old")

    def test_window_keyset_ties_and_identity(self):
        first = query(self.db, "window", dict(self.args, at=0, anchor_id=1, limit=3))
        self.assertEqual([r["id"] for r in first["records"]], [1, 3, 5, 7])
        page = query(self.db, "window", dict(self.args, at=0, anchor_id=7, limit=3))
        self.assertEqual([r["id"] for r in page["records"]], [3, 5, 7, 9, 11, 13])
        self.assertTrue(page["more_before"] and page["more_after"])
        self.assertEqual([e["id"] for e in query(self.db, "events", self.args)], [13])
        self.assertEqual(len(query(self.db, "latest", self.args)), 2)

    def test_export_optional_bounds(self):
        self.assertEqual(query(self.db, "incidents", {**self.args, "from": None, "to": None}), [])
        self.assertEqual(len(query(self.db, "events", {**self.args, "from": None, "to": None})), 1)

    def test_whole_range_and_spike(self):
        t = query(self.db, "timeline", self.args)
        self.assertEqual(t["samples"], 320)
        self.assertTrue(t["gap_count"])
        self.assertEqual((t["axis_first"], t["axis_last"]), (0, 900000))
        self.assertLess(t["last"], t["axis_last"])
        stats = query(self.db, "summary", self.args)[0]["metrics"]["cpu"]
        self.assertEqual((stats["min"], stats["max"], stats["n"]), (0, 99, 150))
        series = query(self.db, "trends", dict(self.args, **{"from": 0, "to": 200000}))[0]
        self.assertEqual(max(pair[1][1] for pair in series["metrics"]["cpu"].values()), 99)
        with self.assertRaises(ValueError):
            query(self.db, "trends", dict(self.args, **{"from": 0, "to": 4000000}))
        self.assertEqual(query(self.db, "window", dict(self.args, instance="absent"))["records"], [])


if __name__ == "__main__":
    unittest.main()
