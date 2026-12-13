import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from history import Writer
import profiler
from retention import Detail, trim, aggregate, minutes
import traces


class Profile(unittest.TestCase):
    def test_signed_jitter(self):
        series = {"control.jitter_ms": [(v, {}) for v in (-9, -3, 0, 3, 4)]}
        group = profiler.project(
            ("control", "p", None, None, None, None), series, {"control.jitter_ms": 3}
        )
        stats = group["stats"]["control.jitter_ms"]
        self.assertEqual(stats["deadline_miss_rate"], 2 / 5)
        self.assertEqual(stats["min"], -9)
        self.assertEqual(stats["percentiles"]["50"], 0)

    def test_policy(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "rules.json"
            for value in [None, True, 0, -2, "1", float("inf")]:
                f.write_text(
                    json.dumps(dict(budgets_ms={"vision.inference_ms": value}))
                )
                with self.assertRaises(ValueError):
                    profiler.config(f)
            budget = {"budgets_ms": {"vision.inference_ms": 2}}
            f.write_text(json.dumps(budget))
            w = Writer(Path(tmp) / "test.db", "run", 1, profile=profiler.config(f))
            con = w.open()
            self.addCleanup(w.lockfile.close)
            self.addCleanup(con.close)
            scope = dict(session="run", device="a", instance="i")
            rows = [
                dict(
                    session_id="run",
                    device_id="a",
                    agent_instance="i",
                    process_instance_id="work",
                    trace_id=str(i),
                    span_id=str(i),
                    received_ms=i,
                    pipeline="vision",
                    stage="inference",
                    start_ns=i,
                    duration_ns=i * 1000000,
                    attributes=dict(model="alpha" if i < 4 else "beta"),
                    thread_id=1,
                    sequence=i,
                    status="ok",
                )
                for i in [4, 2, 3, 1]
            ]
            traces.persist(con, rows * 2)
            aggregate(con, rows)
            rollup = minutes(con, scope)
            self.assertEqual(sum(a["n"] for a in rollup), 4)
            sampler = Detail({"detail_every": 1000, "burst_ms": 30})
            held = sampler.select(("a",), 1, [rows[0]], [])
            restored = sampler.select(("a",), 2, [rows[1]], [{"type": "alert"}])
            self.assertEqual(held + restored, rows[:2])
            self.assertEqual(sampler.select(("a",), 32, rows[2:], []), rows[2:])
            result = profiler.profile(
                con, scope, {"budgets_ms": {"control.jitter_ms": 2}}
            )
            self.assertTrue(result["override"])
            self.assertEqual(len(result["groups"]), 2)
            g = next(g for g in result["groups"] if g["model"] == "alpha")
            self.assertEqual(
                g["stats"]["vision.inference_ms"]["deadline_miss_rate"], 1 / 3
            )
            self.assertEqual(
                len(profiler.profile(con, {**scope, "from": 2, "to": 3})["points"]), 2
            )
            self.assertEqual(
                profiler.profile(con, dict(scope, instance="b"))["groups"], []
            )

            trim(con, "run", 2)
            self.assertEqual(con.execute("select count(*) from spans").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
