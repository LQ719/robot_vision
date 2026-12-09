import math
import json
import sys
from pathlib import Path
import sqlite3
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capture.dataset import laser_bins, split_groups, match, aligned, make_step
from capture.session import config, DEFAULT


class Alignment(unittest.TestCase):
    def test_guard_and_contact_evidence(self):
        from types import SimpleNamespace
        from capture.dataset import unpack

        self.assertEqual(unpack("contact", SimpleNamespace(data=True)), {"contact": True})
        with self.assertRaises(ValueError):
            unpack("contact", SimpleNamespace(data="false"))
        evidence = dict(episode="e1", seq=3, source_ns=100, intervened=True, reason="bumper")
        self.assertEqual(unpack("guard_status", SimpleNamespace(data=json.dumps(evidence))), evidence)
        del evidence["seq"]
        with self.assertRaises(ValueError):
            unpack("guard_status", SimpleNamespace(data=json.dumps(evidence)))

    def test_headerless_real_robot_requires_clock_evidence(self):
        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE TABLE obs(role,epoch,src,rx,mono,clock,episode,data)")
            cfg = config(DEFAULT, "real_robot", "navigation")
            now = 10**12
            stamp = now - 10**6
            observations = dict(
                scan=dict(
                    src=stamp,
                    frame="base_link",
                    angle=-math.pi,
                    step=math.pi / 180,
                    lo=0.1,
                    hi=5,
                    ranges=[2.0] * 360,
                ),
                wheel=dict(src=stamp, frame="odom", child="base_link", pose=[0, 0, 0], v=[0.2, 0]),
                goal=dict(src=stamp, frame="odom", xy=[1, 0]),
            )
            for role, data in observations.items():
                con.execute(
                    "INSERT INTO obs VALUES(?,0,?,?,?,NULL,NULL,?)",
                    (role, stamp, now - 1, 900, json.dumps(data)),
                )

            def step():
                return make_step(
                    con, cfg["laser"], 0, now, 1000, None, {"v": [0.2, 0]}, "approximate", "e", cfg
                )

            self.assertIn("unverified_source_clock_scan", step()["reason"])
            cfg["source_clocks"] = {k: "board" for k in observations}
            cfg["peer_bounds"] = {"board": (0, 1000, now)}
            s = step()
            self.assertTrue(s["valid"])
            self.assertEqual(s["source_ns"], -1)
            cfg["peer_bounds"] = {"board": (10**9, 1000, now)}
            self.assertIn("unverified_source_age_scan", step()["reason"])
        finally:
            con.close()

    def test_blind_bins_and_units(self):
        scan = dict(
            angle=-math.pi,
            step=math.pi / 180,
            lo=0.1,
            hi=5,
            ranges=[math.nan, math.inf, 1.0, 0.09, 5.1, -math.inf],
        )
        val, mask = laser_bins(scan, math.pi / 2, 4)
        self.assertEqual(mask.tolist().count(0), 358)
        self.assertEqual((val[91], mask[91], val[92], mask[92]), (4, 1, 1, 2))

    def test_episode_scene_batch_never_cross(self):
        pairs = [("a", "1"), ("b", "1"), ("b", "2"), ("c", "3"), ("d", "4")]
        rows = [dict(scene=s, batch=b, robot="r", session=str(i)) for i, (s, b) in enumerate(pairs)]
        out = split_groups(rows)
        self.assertEqual(len(set(out[i] for i in (0, 1, 2))), 1)
        self.assertEqual(len(set(out.values())), 3)

    def test_epoch_and_duplicates(self):
        con = sqlite3.connect(":memory:")
        con.execute("create table obs(role,epoch,src,data)")
        con.executemany(
            "insert into obs values(?,?,?,?)",
            [("scan", 0, 9, "{}"), ("scan", 1, 7, "{}"), ("scan", 1, 7, "{}"), ("scan", 1, 3, "{}")],
        )
        self.assertEqual(match(con, "scan", 1, "src", 9), (None, None))
        self.assertEqual(aligned(con, "scan", 0, "src", 12, 2), (None, 3))
        con.close()


if __name__ == "__main__":
    unittest.main()
