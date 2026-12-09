"""Pinned references to closed bag segments, with measured PC arrival-time coverage."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
import yaml
from .bags import metadata, messages
from .session import atomic, identifier, read


def window(folder, key, at, pre=60, post=30, reason="operator"):
    folder = Path(folder)
    identifier(key)
    if pre < 0 or post < 0 or at < 0:
        raise ValueError("invalid fault window")
    first, last = at - int(pre * 1e9), at + int(post * 1e9)
    report = read(folder / "reports/integrity.json")
    if not report["ok"]:
        raise ValueError("integrity check required")
    evidence = {x["name"]: x for x in report["files"]}
    selected = []
    for f in metadata(folder / "sensor_bag")["files"]:
        start = f["starting_time"]["nanoseconds_since_epoch"]
        end = start + f["duration"]["nanoseconds"]
        if start <= last and end >= first:
            selected.append(dict(evidence[f["path"]], start_ns=start, end_ns=end))
    with closing(
        sqlite3.connect((folder / "arrival.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        rows = db.execute(
            "SELECT topic,min(rx_ns),max(rx_ns),count(*),min(epoch),max(epoch) FROM arrivals WHERE rx_ns BETWEEN ? AND ? GROUP BY topic",
            (first, last),
        ).fetchall()
        gaps = [
            dict(topic=name, first_missing=a + 1, last_missing=b - 1)
            for name, a, b in db.execute(
                """SELECT topic,prev,seq FROM
        (SELECT topic,seq,lag(seq) OVER(PARTITION BY topic ORDER BY seq) prev FROM arrivals WHERE rx_ns BETWEEN ? AND ?) WHERE seq>prev+1""",
                (first, last),
            )
        ]
        bounds = db.execute("SELECT min(rx_ns),max(rx_ns) FROM arrivals").fetchone()
    covered_start = min((r[1] for r in rows), default=None)
    covered_end = max((r[2] for r in rows), default=None)
    available_bytes = sum(f["bytes"] for f in evidence.values())
    elapsed = (bounds[1] - bounds[0]) / 1e9 if bounds[0] is not None else 0
    result = dict(
        id=key,
        reason=reason,
        at_rx_ns=at,
        requested_pre_s=pre,
        requested_post_s=post,
        clock="PC receive CLOCK_REALTIME",
        covered_start_ns=covered_start,
        covered_end_ns=covered_end,
        observed_pre_s=max(0, (at - covered_start) / 1e9) if rows else 0,
        observed_post_s=max(0, (covered_end - at) / 1e9) if rows else 0,
        full_time_span=bool(rows and bounds[0] <= first and bounds[1] >= last),
        segments=selected,
        arrival_seq_gaps=gaps,
        estimated_window_bytes=round(available_bytes / elapsed * (pre + post)) if elapsed > 0 else None,
        topics={
            r[0]: dict(first_ns=r[1], last_ns=r[2], count=r[3], epoch_min=r[4], epoch_max=r[5])
            for r in rows
        },
    )
    atomic(folder / "diagnostics" / (key + ".json"), result)
    return result


def detect(folder, pre=60, post=30):
    from rclpy.serialization import deserialize_message
    from rosidl_runtime_py.utilities import get_message

    folder = Path(folder)
    cfg = read(folder / "configuration/profile.json")
    roles = {
        v["name"]: (k, get_message(v["type"]))
        for k, v in cfg["topics"].items()
        if k in ("status", "vision_status", "rosout")
    }
    triggers = {}
    planning_failures = {}

    def add(at, reason):
        previous = triggers.get(reason)
        if previous is None or at - previous >= max(1, post) * 1e9:
            window(folder, "fault-" + str(at), at, pre, post, reason)
            triggers[reason] = at

    for line in (folder / "events.jsonl").open():
        e = json.loads(line)
        if e["kind"] in (
            "clock_stalled",
            "clock_rewind",
            "dds_message_lost",
            "shed_low_priority",
            "publisher_disconnected",
        ):
            add(e["wall_ns"], e["kind"])
    status = read(folder / "recording.json")
    if status.get("reason") in ("disk_reserve", "session_quota", "low_memory"):
        add(status["updated_ns"], status["reason"])
    for name, raw, rx in messages(folder / "sensor_bag", set(roles)):
        role, typ = roles[name]
        m = deserialize_message(raw, typ)
        if role == "rosout":
            if m.level >= 40:
                add(rx, m.name + " " + m.msg[:180])
        else:
            try:
                s = yaml.safe_load(m.data)
            except yaml.YAMLError:
                continue
            if isinstance(s, dict):
                state = str(s.get("state", s.get("status", ""))).upper()
                reason = s.get("last_error") or s.get("reason") or state
                if role == "status":
                    ep = s.get("decision_episode") or "status"
                    failures = s.get("planning_failures")
                    if isinstance(failures, int):
                        if failures > planning_failures.get(ep, 0):
                            add(rx, "planner_failure")
                        planning_failures[ep] = failures
                if state in ("ERROR", "EMERGENCY_STOP", "INCOMPLETE", "FAULT", "FAILED") or any(
                    k in str(reason).lower()
                    for k in ("timeout", "a* fail", "sensor stale", "odom jump", "inference error")
                ):
                    add(rx, str(reason)[:200])
    manifest = read(folder / "manifest.json")
    link = manifest.get("telemetry", {})
    history = Path(link.get("path", folder / "telemetry/history.sqlite"))
    if history.is_file():
        with closing(sqlite3.connect(history.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='incidents'").fetchone():
                for key, at, reason in db.execute(
                    "SELECT incident_id,at_ms,triggers FROM incidents WHERE session=?",
                    (link.get("session", folder.name),),
                ):
                    window(folder, identifier(key), at * 1000000, pre, post, reason)
    return sorted(f.stem for f in (folder / "diagnostics").glob("*.json"))
