"""Offline acceptance on a copy of a real controller fixture bag; original evidence is read-only."""

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from rclpy.serialization import deserialize_message
from std_msgs.msg import String
from capture.archive import episode
from capture.bags import messages
from capture.dataset import export
from capture.replay import compare, source_id
from capture.session import atomic, read
from capture.spool import encoded, checksum, ingest


def check(source):
    m = read(source / "manifest.json")
    if m["labels"] != "isolated_fixture":
        raise ValueError("use an isolated controller fixture")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        folder = root / "pc" / m["robot"] / m["session"]
        shutil.copytree(source, folder)
        ident = source_id(source)
        rows = (
            deserialize_message(raw, String).data
            for _, raw, _ in messages(source / "sensor_bag", {"/robotscope/decision"})
        )
        native = next(json.loads(raw) for raw in rows if json.loads(raw).get("active"))
        # Mimic one board-only decision at a scan already present on the PC.
        native["seq"] += 10000000
        side = folder / "telemetry/backfill.sqlite"
        with sqlite3.connect(side) as db:
            seq = (
                db.execute(
                    "select coalesce(max(seq),0) from records where stream='decision'"
                ).fetchone()[0]
                + 1
            )
        data = dict(
            version=1,
            robot=m["robot"],
            session=m["session"],
            stream="decision",
            first=seq,
            records=[dict(wall_ns=8000000000, mono_ns=9000000000, data=json.dumps(native))],
        )
        body = encoded(data)
        ingest(root / "pc", body, checksum(body))
        ingest(root / "pc", body, checksum(body))
        ds = export([folder], root / "exact")
        recovered = []
        for s in ds["shards"]:
            with np.load(root / "exact" / s["path"], allow_pickle=False) as a:
                for i in np.nonzero(a["seq"] == native["seq"])[0]:
                    recovered.append(
                        (int(a["rx_ns"][i]), int(a["board_backfill_rx_ns"][i]), a["guarded"][i])
                    )
        assert (
            len(recovered) == 1
            and recovered[0][:2] == (-1, 8000000000)
            and np.all(np.isnan(recovered[0][2]))
        )
        episode(folder, "manual", m["started_ns"], m["end_ns"], "aborted", "fixture stop")
        approx = export([folder], root / "approximate", "approximate")
        assert approx["usable"]
        for s in approx["shards"]:
            with np.load(root / "approximate" / s["path"], allow_pickle=False) as a:
                assert np.all(a["source_ns"] == -1) and np.all(a["episode"] == "manual")
        m["replay_source"] = ident
        atomic(folder / "manifest.json", m)
        identical = compare(folder, folder)
        assert identical["exact_decisions_matched"] > 0 and identical[
            "mean_absolute_action_difference"
        ] == [0, 0]
        print(
            json.dumps(
                dict(
                    backfill_recovered=1,
                    approximate_valid=approx["valid"],
                    approximate_rows=approx["rows"],
                    compared_exact=identical["exact_decisions_matched"],
                    delta=identical["mean_absolute_action_difference"],
                )
            )
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    check(p.parse_args().folder.resolve())
