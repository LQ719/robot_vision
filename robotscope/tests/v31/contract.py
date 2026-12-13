"""Cross-language statistic vectors with a third, independent oracle."""

import json
import math
import statistics
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / "server"))
from metrics import summarize
from profiler import compact


def verify():
    cases = []
    for key in ("control.jitter_ms", "vision.local_e2e_ms"):
        for a in [
            [],
            [0],
            [2],
            [0, 1, None],
            [-9, 1, 2],
            [-5, 5, -6, 6],
            [None, "NaN", "Inf"],
            [7, None, 0, -3, 10, "Inf"],
            [i % 107 - 53 for i in range(1105)],
        ]:
            for budget in (None, 5):
                cases.append({"key": key, "values": a, "budget": budget})
    with TemporaryDirectory() as temp:
        src = Path(temp) / "in.json"
        dst = Path(temp) / "out.json"
        src.write_text(json.dumps(cases))
        subprocess.run(["node", R / "tests/v31/replay.mjs", src, dst], cwd=R, check=True)
        for v, row in zip(cases, json.loads(dst.read_text()), strict=True):
            values = [float(x) if type(x) == str else x for x in v["values"]]
            absolute = v["key"] == "control.jitter_ms"
            expected = summarize(values, v["budget"], absolute=absolute)
            actual = row["stat"]
            for k in expected:
                if k == "method":
                    continue
                if type(expected[k]) == float:
                    assert math.isclose(expected[k], actual[k], abs_tol=1e-12), (
                        k,
                        expected[k],
                        actual[k],
                    )
                else:
                    assert expected[k] == actual[k], (k, expected[k], actual[k])
            valid = sorted(x for x in values if x is not None and math.isfinite(x))
            severity = abs if absolute else float
            if valid:
                for p, x in actual["percentiles"].items():
                    assert valid[math.ceil(float(p) * len(valid) / 100) - 1] == x
                assert math.isclose(statistics.mean(valid), actual["mean"], abs_tol=1e-10)
                assert math.isclose(statistics.pstdev(valid), actual["stddev"], abs_tol=1e-10)
                if v["budget"]:
                    assert actual["deadline_miss_rate"] == len(
                        [x for x in valid if severity(x) > v["budget"]]
                    ) / len(valid)
            points = [
                {"seq": i + 1, "v": x}
                for i, x in enumerate(values)
                if x != None and math.isfinite(x)
            ]
            assert row["points"] == [p["seq"] for p in compact(points)]
            if valid:
                ranked = sorted(points, key=lambda p: p["v"])
                tail = [
                    p
                    for p in ranked
                    if p["v"] >= actual["percentiles"]["95"]
                    or (v["budget"] and severity(p["v"]) > v["budget"])
                ]
                assert row["tail"] == [
                    p["seq"] for p in sorted(tail, key=lambda p: -severity(p["v"]))[:50]
                ]
    print(
        "PASS",
        len(cases),
        "vectors including NaN, Infinity, zero denominator, absolute and one-sided thresholds, 1105 samples and compact curves",
    )


if __name__ == "__main__":
    verify()
