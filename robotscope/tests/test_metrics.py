import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from metrics import REGISTRY, Window, summarize


class Metrics(unittest.TestCase):
    def test_registry(self):
        self.assertEqual(len({m.split(".")[0] for m in REGISTRY}), 12)
        for key, row in REGISTRY.items():
            self.assertEqual(key, row["id"])
            self.assertTrue(
                {"type", "source", "unit", "sampling", "clock_domain", "aggregation", "budget_ms"}
                <= row.keys()
            )

    def test_rank(self):
        s = summarize(range(1, 101), 95)
        self.assertEqual(s["percentiles"], {"50": 50, "90": 90, "95": 95, "99": 99})
        self.assertEqual(sum(s["bins"]), 100)
        self.assertEqual(s["deadline_miss_rate"], 0.05)
        self.assertEqual(summarize(range(1000))["percentiles"]["99.9"], 998)
        self.assertEqual(summarize([1, 3])["stddev"], 1)
        self.assertIsNone(summarize([])["max"])

    def test_event_time(self):
        w = Window(10, 5)
        for t in (20, 18, 15, 20, 0):
            w.add(t, str(t), t)
        self.assertEqual(w.stats(16)["n"], 2)
        w.add(26, "x", float("nan"))
        self.assertEqual(w.stats()["missing"], 1)
        self.assertEqual(w.stats()["n"], 2)
        self.assertEqual(summarize([False, None, float("inf"), 1, 1])["missing"], 3)
        with self.assertRaises(ValueError):
            summarize([3], -1)


if __name__ == "__main__":
    unittest.main()
