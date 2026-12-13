"""Verify actual event coordinates and selection against SQLite, including a split batch."""

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / "server"))
import itertools

import profiler

for db in ["motion", "vision"]:
    with closing(
        sqlite3.connect(
            Path(os.environ["AU"] + "/tests/" + db + ".sqlite").as_uri() + "?mode=ro", uri=True
        )
    ) as c:
        c.row_factory = sqlite3.Row
        q = dict(
            c.execute("select session,device,instance from devices").fetchone(),
            axis="event",
            context="resource",
        )
        d = profiler.profile(c, q)
        spans = {
            s["span_id"]: s
            for (payload,) in c.execute("select payload from spans")
            if (s := json.loads(payload))
        }
        assert d["axis"] == "event"
        for g in d["groups"]:
            res = profiler.profile(c, dict(q, group=g["id"]))
            pts = res["points"]
            assert all(x["t"] <= y["t"] for x, y in itertools.pairwise(pts))
            for p in pts:
                s = spans[p["span"]]
                assert (
                    p["t"] == s["start_ns"] / 1e6
                    and p["received_ms"] == s["received_ms"]
                    and p["end_ms"] == s["end_ns"] / 1e6
                )
            p = pts[len(pts) // 2]
            z = profiler.profile(c, dict(q, group=g["id"], event_from=p["t"], event_to=p["t"]))
            assert z["points"] and all(x["t"] == p["t"] for x in z["points"])
            print(
                db,
                g["pipeline"],
                g["primary"],
                "all",
                g["stats"][g["primary"]]["n"],
                "drawn",
                len(pts),
                "single",
                len(z["points"]),
            )
        if db == "motion":
            controls = [
                s
                for s in spans.values()
                if s["stage"] == "execution" and s["pipeline"] == "control"
            ]
            assert len(controls) == 546 and len({s["received_ms"] for s in controls}) < 546
            assert len({s["start_ns"] for s in controls}) == 546
        else:
            assert d["normal"]["seq"] == 13 and d["tail"][0]["seq"] == 30
            s = {
                x["stage"]: x
                for x in spans.values()
                if x["sequence"] == 45 and x["pipeline"] == "vision"
            }
            assert s["inference"]["received_ms"] - s["local_e2e"]["received_ms"] == 56
            assert s["inference"]["end_ns"] < s["local_e2e"]["end_ns"]
        assert all(r["t"] == r["mono"] for r in d["resources"])
        print("PASS", db, "monotonic and receipt")
