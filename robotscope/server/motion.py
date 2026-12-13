"""Associate actual time overlap only within one process and Agent lifetime."""

from collections import defaultdict


def overlap(spans):
    workers = defaultdict(list)
    controls = defaultdict(list)
    for s in spans:
        key = tuple(
            s[k] for k in ("session_id", "device_id", "agent_instance", "process_instance_id")
        )
        if s["pipeline"] == "control" and s["stage"] == "execution":
            controls[key].append(s)
        elif s["pipeline"] == "planning" and s["stage"] == "worker":
            workers[key].append(s)
    matches = {}
    for key, cycles in controls.items():
        periods = sorted(workers[key], key=lambda v: v["start_ns"])
        pos = 0
        for cycle in sorted(cycles, key=lambda v: v["start_ns"]):
            while pos < len(periods) and periods[pos]["end_ns"] <= cycle["start_ns"]:
                pos += 1
            if pos < len(periods) and periods[pos]["start_ns"] < cycle["end_ns"]:
                matches[cycle["span_id"]] = periods[pos]["trace_id"]
    return matches
