"""Offline Linux clock fixture plus optional verification of an actual RKNN replay."""

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vision.frame_trace import FrameTrace


class Sink:
    def __init__(self):
        self.rows = []

    def record(self, *a, **kw):
        self.rows.append((a, kw))


def check():
    sink = Sink()
    f = FrameTrace(3, 1, 1003000000, 1004000000, "model", "cpu", "camera", 11, "run")
    f.detector([1004000000, 1005000000, 1010000000, 1012000000])
    f.add("publish", 1013000000, 1014000000)
    f.emit(1014000000, 1, 1, 0, 6, sink)
    root = sink.rows[0][0]
    assert root[5] - root[4] == 14000000 and root[6]["frame_drop_rate"] == 0.25
    assert root[6]["inference_share"] == 5 / 14
    for row, kw in sink.rows[1:]:
        assert row[0] == f.trace and kw["parent"] == f.root and row[3] == 3
    assert sink.rows[1][0][5] - sink.rows[1][0][4] == 3000000
    print("known intervals and same-frame identity passed")


def replay(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    groups = {}
    for trace, data in con.execute("select trace,payload from spans where pipeline='vision'"):
        row = json.loads(data)
        groups.setdefault(trace, {})[row["stage"]] = row
    con.close()
    assert len(groups) > 20
    durations = []
    for stages in groups.values():
        root = stages["local_e2e"]
        assert root["start_ns"] == stages["queue_wait"]["start_ns"]
        assert root["end_ns"] == stages["publish"]["end_ns"]
        assert set(root["attributes"]["expected"].split(",")) <= stages.keys()
        assert root["attributes"]["overwrites"] >= 0
        assert all(s["sequence"] == root["sequence"] for s in stages.values())
        durations.append(root["duration_ns"] / 1e6)
    from robotscope.server.metrics import summarize

    print("actual replay", summarize(durations))


if __name__ == "__main__":
    check()
    if sys.argv[1:]:
        replay(sys.argv[1])
