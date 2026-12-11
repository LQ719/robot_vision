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

    def test_incident_gap_counts_only_recorded_members(self):
        from observations import window_gaps

        self.db.execute(
            "INSERT INTO incidents VALUES('test-gap','fixture','board','old',1,13,0,'complete','[]')"
        )
        for index in (1, 3, 13):
            self.db.execute(
                "INSERT INTO incident_records(incident_id,session,id) VALUES('test-gap','fixture',?)",
                (index,),
            )
        gaps = window_gaps(self.db, {"incident_id": "test-gap"})
        self.assertEqual(gaps["count"], 1)
        self.assertEqual(gaps["intervals"][0]["unobserved_seq"], 4)

    def test_loopback_and_stale_vision_excluded(self):
        from observations import measurements

        d = dict(
            network=dict(
                interfaces=[
                    dict(name="lo", rx_Bps=99999, tx_Bps=7777),
                    dict(name="eth0", rx_Bps=0, tx_Bps=3),
                ]
            ),
            ros=dict(
                available=True, rates={"/r": {"timeout": True}}, vision={"/r": {"input_fps": 11}}
            ),
        )
        v = measurements(d)
        self.assertEqual((v["rx"], v["tx"]), (0, 3))
        self.assertNotIn("/r input_fps", v)
        d["network"]["interfaces"][1]["rx_Bps"] = None
        self.assertNotIn("rx", measurements(d))

    def test_distributions_and_lifecycle_cutoff(self):
        d = query(self.db, "distribution", {**self.args, "metric": "cpu"})
        self.assertEqual(
            (d["n"], d["missing"], d["max"], d["percentiles"]["99"]), (150, 170, 99, 0)
        )
        self.assertEqual(sum(d["bins"]), 150)
        self.assertIsNone(d["time_mean"])
        early = query(self.db, "lifecycles", {**self.args, "to": 2000})
        self.assertEqual([p["start_ticks"] for p in early["items"]], [9])
        self.assertLessEqual(early["items"][0]["last_ms"], 2000)
        self.assertEqual(
            {p["start_ticks"] for p in query(self.db, "lifecycles", self.args)["items"]}, {9, 30}
        )

    def test_time_mean_resets_on_sequence_gaps(self):
        for i, (seq, t, v) in enumerate(
            ((1, 0, 10), (2, 1000, 20), (4, 2000, 30), (5, 2500, 50), (6, 10000, 999)), 1000
        ):
            data = dict(mono_ms=t, system=dict(cpu_pct=v), agent=dict(interval_ms=1000))
            self.db.execute(
                "INSERT INTO records VALUES('fixture',?,?,?,?,?,?,?)",
                (i, "weights", "i", t, "sample", seq, json.dumps(dict(data=data))),
            )
        d = query(
            self.db,
            "distribution",
            dict(session="fixture", device="weights", instance="i", metric="cpu"),
        )
        self.assertEqual(d["weight_ms"], 1500)
        self.assertAlmostEqual(d["time_mean"], (10 * 1000 + 30 * 500) / 1500)
        self.assertEqual(d["percentiles"], {"50": 30, "95": 999, "99": 999})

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
        self.assertEqual(
            query(self.db, "window", dict(self.args, instance="absent"))["records"], []
        )


if __name__ == "__main__":
    unittest.main()
