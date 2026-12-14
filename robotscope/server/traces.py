"""RSCP trace batches. Server supplies session and Agent identity, never a remote wall time."""

import json
from metrics import number

SCHEMA = """
CREATE TABLE IF NOT EXISTS spans(
 session TEXT REFERENCES sessions ON DELETE CASCADE, device TEXT, instance TEXT,
 process TEXT, trace TEXT, span TEXT, received_ms INTEGER, pipeline TEXT,
 start_ns INTEGER, payload TEXT NOT NULL,
 UNIQUE(session,device,instance,process,trace,span));
CREATE INDEX IF NOT EXISTS span_window ON spans(session,device,instance,received_ms);
CREATE INDEX IF NOT EXISTS span_event_window ON spans(session,device,instance,start_ns);
CREATE INDEX IF NOT EXISTS span_lookup ON spans(session,trace);
"""


def token(v):
    return isinstance(v, str) and 0 < len(v) <= 160 and v.isprintable()


SENSOR_TOPICS = frozenset(
    ("/clock", "/joint_states", "/tf", "/imu", "/scan", "/odom", "/exploration/imu_odom")
)


def _callback(row, process):
    if not isinstance(row, list) or len(row) != 10:
        raise ValueError("invalid compact callback")
    serial, topic, seq, thread, start, end, interval, jitter, age, clock = row
    if (
        not isinstance(topic, str)
        or topic not in SENSOR_TOPICS
        or clock not in ("unknown", "simulation")
        or not all(type(v) is int and 0 <= v < 2**63 for v in (serial, seq, thread, start, end))
        or end < start
        or not all(v is None or number(v) for v in (interval, jitter, age))
    ):
        raise ValueError("invalid compact callback fields")
    # Unique within the publisher instance and stable across retransmissions.
    suffix = f"{serial:016x}"
    return dict(
        trace_id=process[:16] + suffix,
        span_id=process[16:] + suffix,
        parent_span_id=None,
        pipeline="ros",
        stage="callback",
        sequence=seq,
        start_ns=start,
        end_ns=end,
        duration_ns=end - start,
        thread_id=thread,
        status="ok",
        clock_domain="monotonic",
        attributes=dict(
            topic=topic,
            interval_ms=interval,
            jitter_ms=jitter,
            data_age_ms=age,
            header_clock=clock,
            callback_ms=(end - start) / 1e6,
            callback_wait_ms=None,
            backlog=None,
            sequence_gap=None,
            prepare_to_callback_ms=None,
            delay_method="Latency unavailable",
            error_ms=None,
        ),
    )


def decode(record, session):
    batch = record["data"]
    process = batch["process_instance_id"]
    rows = batch["spans"]
    version = batch["schema_version"]
    callbacks = batch.get("callbacks", [])
    if (
        type(version) is not int
        or version not in (1, 2)
        or not token(process)
        or not isinstance(callbacks, list)
        or (version == 1 and "callbacks" in batch)
        or (version == 2 and (not callbacks or len(process) != 32))
        or any(
            k in batch and (type(batch[k]) != int or not 0 <= batch[k] < 2**63)
            for k in ("dropped", "depth", "capacity")
        )
        or not isinstance(rows, list)
        or not 0 < len(rows) + len(callbacks) <= 128
    ):
        raise ValueError("invalid trace batch")
    result = []
    for row in rows:
        if not all(token(row[k]) for k in ("trace_id", "span_id", "stage", "pipeline", "status")):
            raise ValueError("invalid span")
        if (row["parent_span_id"] is not None and not token(row["parent_span_id"])) or row[
            "clock_domain"
        ] != "monotonic":
            raise ValueError("invalid span context")
        if (
            not all(
                type(row[k]) is int and 0 <= row[k] < 2**63
                for k in ("start_ns", "end_ns", "duration_ns", "sequence", "thread_id")
            )
            or row["end_ns"] - row["start_ns"] != row["duration_ns"]
        ):
            raise ValueError("invalid span timing")
        attrs = row["attributes"]
        if (
            not isinstance(attrs, dict)
            or len(attrs) > 64
            or any(
                not token(k) or not (number(v) or v is None or type(v) is bool or token(v))
                for k, v in attrs.items()
            )
        ):
            raise ValueError("invalid attributes")
        for field in ("model", "backend", "topic", "run"):
            if field in attrs and attrs[field] is not None and not token(attrs[field]):
                raise ValueError("invalid workload tag")
        result.append(row)
    result.extend(_callback(row, process) for row in callbacks)
    for row in result:
        row.update(
            schema_version=1,
            device_id=record["device"],
            session_id=session,
            agent_instance=record["instance"],
            process_instance_id=process,
            received_ms=record["received_ms"],
        )
    return result


def persist(con, spans):
    con.executemany(
        "INSERT OR IGNORE INTO spans VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            (
                s["session_id"],
                s["device_id"],
                s["agent_instance"],
                s["process_instance_id"],
                s["trace_id"],
                s["span_id"],
                s["received_ms"],
                s["pipeline"],
                s["start_ns"],
                json.dumps(s, separators=(",", ":"), allow_nan=False),
            )
            for s in spans
        ),
    )


def reconstruct(rows):
    seen = {}
    for s in rows:
        seen.setdefault(
            (s["device_id"], s["agent_instance"], s["process_instance_id"], s["span_id"]), s
        )
    ids = {k[-1] for k in seen}
    parents = {s["span_id"]: s["parent_span_id"] for s in seen.values()}
    children = {}
    for s in seen.values():
        children.setdefault(s["parent_span_id"], set()).add(s["stage"])
    visited = set()
    cycle = False
    for node in parents:
        path = set()
        while node in parents and node not in visited:
            if node in path:
                cycle = True
                break
            path.add(node)
            node = parents[node]
        visited.update(path)
    missing = set()
    for s in seen.values():
        if s["parent_span_id"] and s["parent_span_id"] not in ids:
            missing.add(s["parent_span_id"])
        expected = s["attributes"].get("expected")
        if isinstance(expected, str):
            actual = children.get(s["span_id"], set())
            missing.update(set(expected.split(",")) - actual)
    domains = {(s["device_id"], s["agent_instance"]) for s in seen.values()}
    complete = (
        bool(seen) and not missing and not cycle and len(ids) == len(seen) and None in children
    )
    # Subtract only the publisher's own serialization interval across hosts.
    publishes = {
        s["parent_span_id"]: s
        for s in seen.values()
        if s["pipeline"] == "vision" and s["stage"] == "publish"
    }
    for item in seen.values():
        peer = publishes.get(item["parent_span_id"])
        if peer and item["pipeline"] == "ros" and item["stage"] == "callback":
            attrs = item["attributes"]
            ms = None
            if attrs.get("delay_method") == "local monotonic" and (
                item["device_id"],
                item["agent_instance"],
            ) == (peer["device_id"], peer["agent_instance"]):
                ms = (item["start_ns"] - peer["start_ns"]) / 1e6
            elif (
                attrs.get("delay_method") == "Estimated latency · NTP"
                and number(attrs.get("prepare_ns"))
                and number(attrs.get("prepare_to_callback_ms"))
            ):
                ms = (
                    attrs["prepare_to_callback_ms"]
                    - (peer["start_ns"] - attrs["prepare_ns"]) / 1e6
                )
            attrs["publish_to_receive_ms"] = ms if ms is not None and ms >= 0 else None
    starts = {}
    for s in seen.values():
        key = s["device_id"], s["agent_instance"]
        starts[key] = min(starts.get(key, s["start_ns"]), s["start_ns"])
    for s in seen.values():
        origin = starts[s["device_id"], s["agent_instance"]]
        s["offset_ms"] = (s["start_ns"] - origin) / 1e6
        s["finish_ms"] = (s["end_ns"] - origin) / 1e6
    return dict(
        complete=complete,
        cycle=cycle,
        missing=sorted(missing),
        same_clock=len(domains) == 1,
        spans=sorted(
            seen.values(),
            key=lambda s: (s["device_id"], s["agent_instance"], s["start_ns"], -s["duration_ns"]),
        ),
    )


def read(con, args):
    sid = args.get("session")
    if not sid or not args.get("device") or not args.get("instance"):
        raise ValueError("请选择会话、设备与实例")
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='spans'").fetchone():
        return []
    where = ["session=?", "device=?", "instance=?"]
    params = [sid, args["device"], args["instance"]]
    for k, col in (
        ("from", "received_ms>="),
        ("to", "received_ms<="),
        ("trace", "trace="),
        ("pipeline", "pipeline="),
        ("process", "process="),
    ):
        if args.get(k) not in ("", None):
            where.append(col + "?")
            params.append(int(args[k]) if k in ("from", "to") else args[k])
    if args.get("axis") == "event":
        for field, op in (("event_from", ">="), ("event_to", "<=")):
            if args.get(field) not in ("", None):
                bound = float(args[field])
                if not number(bound):
                    raise ValueError("业务时间边界无效")
                where.append("start_ns / 1000000.0 " + op + " ?")
                params.append(bound)
    if args.get("trace") and args.get("linked") == "1":
        if not con.execute(
            "SELECT 1 FROM spans WHERE " + " AND ".join(where) + " LIMIT 1", params
        ).fetchone():
            return []
        where = ["session=?", "trace=?"]
        params = [sid, args["trace"]]
    sql = (
        "SELECT payload FROM spans WHERE "
        + " AND ".join(where)
        + (
            " ORDER BY start_ns DESC,rowid DESC LIMIT ?"
            if args.get("axis") == "event"
            else " ORDER BY received_ms DESC,rowid DESC LIMIT ?"
        )
    )
    limit = max(1, min(20000, int(args.get("limit", 2000))))
    return [json.loads(r[0]) for r in con.execute(sql, (*params, limit))]
