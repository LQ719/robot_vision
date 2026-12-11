import csv
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from archive_io import Files
from missions import Missions
from experiments import Experiments
from recorder import Recorder


class WorkbenchTests(unittest.TestCase):
    def test_room_matches_existing_export(self):
        root = ROOT.parent / "ros2_ws/exploration_runs"
        mid = "completed-1796965368311312355-2418"
        m = Missions(root)
        data = m.load(mid)
        raw = json.loads((root / mid / "objects.json").read_text())
        with (root / mid / "metrics.csv").open() as f:
            old = next(csv.DictReader(f))
        self.assertAlmostEqual(data["summary"]["distance_m"], float(old["distance_m"]))
        self.assertEqual(data["semantic"]["per_class"], raw["per_class"])
        self.assertEqual(len(data["objects"]), raw["confirmed_total"])
        self.assertEqual(data["semantic"]["performance"], raw["performance"])
        with (root / mid / "trajectory_modes.csv").open() as f:
            original = list(csv.DictReader(f))
        self.assertEqual(len(data["trajectory"]), len(original))
        self.assertTrue(all(r[3] is None for r in data["trajectory"]))
        self.assertAlmostEqual(
            sum(
                math.dist(a[:2], b[:2]) for a, b in zip(data["trajectory"], data["trajectory"][1:])
            ),
            sum(
                math.hypot(float(a["x_m"]) - float(b["x_m"]), float(a["y_m"]) - float(b["y_m"]))
                for a, b in zip(original, original[1:])
            ),
        )
        from PIL import Image

        with (
            Image.open(io.BytesIO(m.asset(mid, "map")[2])) as converted,
            Image.open(root / mid / "map.pgm") as pgm,
        ):
            self.assertEqual(converted.size, pgm.size)
            gray = pgm.convert("L")
            rgb = converted.convert("RGB")
            seen = set()
            meta = data["map"]
            for pixel, color in zip(gray.getdata(), rgb.getdata()):
                prob = pixel / 255 if meta.get("negate") else 1 - pixel / 255
                expected = (
                    (39, 53, 65)
                    if prob > meta["occupied_thresh"]
                    else (217, 225, 223)
                    if prob < meta["free_thresh"]
                    else (78, 93, 101)
                )
                if expected not in seen:
                    self.assertEqual(color, expected)
                    seen.add(expected)
                    if len(seen) == 3:
                        break
            self.assertEqual(len(seen), 3)
        first = m.detections(mid, limit=1)
        second = m.detections(mid, offset=first["next_offset"], limit=1)
        with (root / mid / "detections.jsonl").open() as fh:
            for page in (first, second):
                source = json.loads(fh.readline())
                frame = page["frames"][0]
                self.assertEqual(frame["stamp_ns"], str(source["stamp_ns"]))
                self.assertEqual(frame["box_count"], len(source["detections"]))
                self.assertEqual(
                    [d.get("bbox_xyxy") for d in frame["detections"]],
                    [d.get("bbox_xyxy") for d in source["detections"]],
                )
        with self.assertRaises(ValueError):
            m.detections(mid, offset=3)
        obj = raw["objects"][0]
        self.assertEqual(
            m.asset(mid, "photo", obj["id"])[2],
            (root / mid / obj["best_view"]["image"]).read_bytes(),
        )
        self.assertIsNone(data["summary"]["reachable_free_coverage"])
        self.assertTrue(data["aligned_objects"])
        self.assertEqual(data["link"], {})

    def test_coordinate_identity_and_corrupt_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "run"
            p.mkdir()
            (p / "summary.yaml").write_text("fixed_frame: map\nsemantic_session_id: one\n")
            (p / "objects.json").write_text(
                json.dumps(dict(map_frame="odom", units="metres", mission_id="other", objects=[]))
            )
            (p / "map.yaml").write_text("[[")
            m = Missions(tmp)
            d = m.load("run")
            self.assertFalse(d["aligned_objects"])
            self.assertTrue(d["issues"])
            (p / "outside").symlink_to(ROOT / "README.md")
            with self.assertRaises(OSError):
                Files(tmp).read("run/outside", 1024)
            with self.assertRaises(ValueError):
                Files(tmp).read("run/../other", 128)
            with self.assertRaises(ValueError):
                m.asset("run", "unregistered")
            (p / "robotscope-link.json").write_text(
                '{"mission_id":"other","telemetry_session":"foo"}'
            )
            self.assertEqual(m.load("run")["link"], {})
            (p / "summary.yaml").write_text("fixed_frame: map\n")
            (p / "objects.json").write_text(
                json.dumps(dict(map_frame="map", units="metres", mission_id="foreign", objects=[]))
            )
            self.assertFalse(m.load("run")["aligned_objects"])

    def test_stamped_trajectory_and_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "run"
            p.mkdir()
            (p / "summary.yaml").write_text(
                "fixed_frame: map\nsemantic_session_id: m1\nplanned_path_xy_m: [[0,0],[2,1]]\n"
            )
            (p / "trajectory_modes.csv").write_text("x_m,y_m,phase\n0,0,DFS\n1,1,HOME\n")
            (p / "trajectory_time.csv").write_text("index,scan_stamp_s\n0,\n1,12.5\n")
            (p / "robotscope-link.json").write_text(
                json.dumps(
                    dict(
                        mission_id="m1",
                        telemetry_session="one",
                        device="rk",
                        instance="i",
                        anchors=[dict(scan_stamp_s=12.5, received_ms=12003)],
                    )
                )
            )
            d = Missions(tmp).load("run")
            self.assertEqual(d["trajectory"], [[0, 0, "DFS", None], [1, 1, "HOME", 12.5]])
            self.assertEqual(d["route"], [[0, 0], [2, 1]])
            self.assertEqual(d["link"]["anchors"][0]["received_ms"], 12003)
            link = d["link"]
            link["anchors"].append(dict(scan_stamp_s=12.5, received_ms=13004))
            (p / "robotscope-link.json").write_text(json.dumps(link))
            self.assertEqual(Missions(tmp).load("run")["link"]["anchors"], [])

    def test_experiment_inputs_and_permissions(self):
        e = Experiments(ROOT.parent)
        rows = e.data("training", "results.csv")
        self.assertIn("metrics/mAP50(B)", rows[-1])
        old = json.loads(
            (ROOT.parent / "validation/patrol/mission/survey-summary.json").read_text()
        )
        self.assertEqual(e.data("patrol", "survey-summary.json")["coverage"], old["coverage"])
        with self.assertRaises(ValueError):
            e.asset("training", "weights/best.pt")

    def test_expected_exit_and_critical_absence(self):
        r = Recorder(2, 1)

        def event(i, critical):
            return dict(
                id=i,
                device="fixture",
                instance="one",
                receiver_mono_ms=i * 1000,
                events=[dict(type="process_disappeared", critical=critical)],
            )

        unclassified = event(0, False)
        unclassified["events"][0].pop("critical")
        self.assertEqual(r.observe(unclassified), [])
        self.assertEqual(r.observe(event(1, False)), [])
        self.assertTrue(any(c[0] == "open" for c in r.observe(event(2, True))))
        self.assertTrue(any(c[0] == "merge" for c in r.observe(event(3, True))))
        self.assertTrue(any(c[0] == "close" for c in r.expire(6000)))


if __name__ == "__main__":
    unittest.main()
