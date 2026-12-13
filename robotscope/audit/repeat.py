"""Independent repetition, stored separately from the first five phases. Save aggregates only."""

import tempfile
from collections import Counter

import base
import board


def main():
    with tempfile.TemporaryDirectory(dir=base.TMP) as d:
        base.OUT = base.Path(d)
        orig = board.analyse

        def observe(db, windows, probes, wire, dom, near, snap, observed, sent):
            orig(db, windows, probes, wire, dom, near, snap, observed, sent)
            with base.read(db) as c:
                samples = {
                    r["seq"]: base.json.loads(r["payload"])
                    for r in c.execute("select * from records where kind='sample'")
                }
                spans = [
                    base.json.loads(r[0])
                    for r in c.execute("select payload from spans order by start_ns")
                ]
            hits = {s["seq"]: s for s in snap}
            root = {s["sequence"]: s for s in spans if s["stage"] == "local_e2e"}
            inf = {s["sequence"]: s for s in spans if s["stage"] == "inference"}
            queue = {s["sequence"]: s for s in spans if s["stage"] == "queue_wait"}
            stats = Counter()
            for n, sample in samples.items():
                stats["wire_payloads"] += int(n in wire)
                stats["api_exact"] += int(sample == hits.get(n))
                stats["wire_data_exact"] += int(sample["data"] == wire.get(n))
                for k in set(sample["data"]) | set(wire.get(n, {})):
                    if sample["data"].get(k) != wire.get(n, {}).get(k):
                        stats["changed_" + k] += 1
            for mono, seq, ms, q, dropped in observed:
                if seq not in inf or seq not in queue:
                    continue
                stats["matched_output_seq"] += 1
                stats["inference_rounded_ok"] += (
                    abs(ms - (inf[seq]["end_ns"] - inf[seq]["start_ns"]) / 1e6)
                    <= 0.00500001
                )
                stats["queue_ns_ok"] += base.compare(
                    q, (queue[seq]["end_ns"] - queue[seq]["start_ns"]) / 1e6
                )
                stats["drop_fraction_ok"] += base.compare(
                    root[seq]["attributes"]["frame_drop_rate"],
                    dropped / (seq + dropped),
                )
            stats["sample_count"] = len(samples)
            stats["callback_count"] = sum(
                s["stage"] == "callback"
                and s["attributes"]["topic"] == "/robot_vision/results"
                for s in spans
            )
            stats["independent_outputs"] = len(observed)
            stats["root_count"] = len(root)
            stats["warmup_ignored"] = sum(
                row[11] == "—" for row in base.rows("board-chain")
            )
            stats["dom_100"] = sum(row[11] == "100" for row in base.rows("board-chain"))
            stats["raw_devfreq100"] = sum(
                row[2].startswith("100@") for row in base.rows("board-raw")
            )
            stats["raw_total"] = len(base.rows("board-raw"))
            stats["stale_temperature"] = sum(
                row[2] == "True" and row[7] != "—" for row in base.rows("board-ui")
            )
            stats["stale_net"] = sum(
                row[2] == "True" and row[8] != "—" for row in base.rows("board-ui")
            )
            base.OUT = base.ROOT / "docs/audit"
            base.save("repetition.json", stats)
            for name in ("board-phases", "board-chain", "board-ui", "board-raw"):
                (base.OUT / ("repeat-" + name + ".tsv")).write_bytes(
                    (base.Path(d) / (name + ".tsv")).read_bytes()
                )

        board.analyse = observe
        board.trial(base.Path(d))


if __name__ == "__main__":
    main()
