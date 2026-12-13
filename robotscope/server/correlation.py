"""Keep low-rate resource context separate from per-event statistics."""

import json
from observations import measurements, scope
from metrics import number
from motion import overlap


def snapshots(con, args):
    where, params = scope(args["session"], args)
    event = args.get("axis") == "event"
    rows = con.execute(
        "SELECT payload FROM records r WHERE "
        + where
        + " AND kind='sample' ORDER BY "
        + ("json_extract(payload,'$.data.mono_ms')" if event else "received_ms")
        + " DESC,id DESC LIMIT 321",
        params,
    )
    out = []
    for (payload,) in rows:
        r = json.loads(payload)
        d = r["data"]
        if event and not number(d.get("mono_ms")):
            continue
        v = measurements(d)
        processes = d.get("processes") or []
        agent = next(
            (p for p in processes if (p.get("name") or "").startswith("robotscope-agen")), {}
        )
        out.append(
            dict(
                t=d["mono_ms"] if event else r["received_ms"],
                received_ms=r["received_ms"],
                device_wall_ms=d.get("wall_ms"),
                mono=d.get("mono_ms"),
                interval=(d.get("agent") or {}).get("interval_ms"),
                cpu=v.get("cpu"),
                npu=v.get("npu"),
                rx=v.get("rx"),
                tx=v.get("tx"),
                collect=v.get("collect"),
                rtt=v.get("rtt"),
                agent_cpu=agent.get("cpu_pct"),
                rss=agent.get("rss"),
                monitor=r.get("monitor"),
                clock=(d.get("ros") or {}).get("clock_quality"),
            )
        )
    return list(reversed(out[:320])), len(out) > 320


def lanes(rows):
    events = sorted(
        [s for s in rows if s["stage"] not in ("local_e2e", "lock_wait", "queue_wait")],
        key=lambda s: s["start_ns"],
    )[-480:]
    if not events:
        return []
    origin = events[0]["start_ns"]
    return [
        dict(
            process=s["process_instance_id"],
            tid=s["thread_id"],
            pipeline=s["pipeline"],
            stage=s["stage"],
            start=(s["start_ns"] - origin) / 1e6,
            end=(s["end_ns"] - origin) / 1e6,
            t=s["received_ms"],
            event_ms=s["start_ns"] / 1e6,
            trace=s["trace_id"],
            seq=s["sequence"],
        )
        for s in events
    ]


def control(rows, proc):
    times = sorted(
        [
            s
            for s in rows
            if s["process_instance_id"] == proc
            and s["pipeline"] == "control"
            and s["stage"] == "execution"
        ],
        key=lambda s: s["start_ns"],
    )
    info = {
        "overlap": 0,
        "streak": 0,
        "execution_overrun": 0,
        "deadline": 0,
        "misses": 0,
        "cycles": len(times),
    }
    links = overlap(rows)
    run = 0
    for s in times:
        a = s["attributes"]
        info["overlap"] += s["span_id"] in links
        if a.get("execution_overrun"):
            run += 1
            info["execution_overrun"] += 1
            info["streak"] = max(info["streak"], run)
        else:
            run = 0
        if number(a.get("deadline_miss")):
            info["deadline"] += 1
            info["misses"] += bool(a["deadline_miss"])
    return info


def evidence(con, args, spans):
    local = [
        s
        for s in spans
        if s["agent_instance"] == args["instance"] and s["device_id"] == args["device"]
    ]
    if not local:
        return {}
    target = next((s for s in local if s["span_id"] == args.get("span")), local[0])
    at = target["received_ms"]
    mono = target["start_ns"] / 1e6
    where, params = scope(args["session"], {k: args[k] for k in ("device", "instance")})
    candidates = []
    # Query by the same device/instance's monotonic clock. Delayed batches
    # can arrive many samples after execution. Exclude snapshots lacking a clock.
    records = con.execute(
        f"""SELECT payload FROM records r WHERE {where} AND kind='sample'
            AND json_type(payload,'$.data.mono_ms') IN ('integer','real')
            ORDER BY abs(json_extract(payload,'$.data.mono_ms')-?), id LIMIT 3""",
        [*params, mono],
    )
    for row in records:
        data = json.loads(row[0])["data"]
        interval = (data.get("agent") or {}).get("interval_ms")
        if number(interval) and abs(data["mono_ms"] - mono) <= interval:
            candidates.append(data)
    response = dict(received_ms=at)
    if candidates:
        nearest = min(candidates, key=lambda d: abs(d["mono_ms"] - mono))
        metrics = measurements(nearest)
        response.update(
            offset_ms=nearest["mono_ms"] - mono,
            **{k: metrics.get(k) for k in ("cpu", "npu", "tx", "rx", "temp")},
        )
        for p in nearest.get("processes") or []:
            for t in p.get("tasks") or []:
                if t.get("tid") == target["thread_id"]:
                    response["thread"] = dict(
                        tid=t["tid"],
                        pid=p.get("pid"),
                        start_ticks=t.get("start_ticks"),
                        cpu=t.get("cpu_pct"),
                        wait_ns=(t.get("scheduler") or {}).get("wait_ns"),
                    )
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='incidents'").fetchone():
        match = con.execute(
            """SELECT i.incident_id FROM incidents i JOIN incident_records ir USING(incident_id)
            JOIN records r ON r.session=ir.session AND r.id=ir.id
            WHERE i.session=? AND i.device=? AND i.instance=? GROUP BY i.incident_id
            HAVING min(r.received_ms)<=? AND max(r.received_ms)>=? ORDER BY abs(i.at_ms-?) LIMIT 1""",
            [*params, at, at, at],
        ).fetchone()
        if match:
            response["incident"] = match[0]
    return response
