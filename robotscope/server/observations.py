"""Bounded, read-only views of receiver time. Works with the original telemetry schema."""

import json
import math
from quality import qualify, qualified
from metrics import accumulate, number

PAGE_BYTES = 3 << 20
BUCKETS = 96


def scope(session, args, alias="r", time_column="received_ms"):
    where, params = [alias + ".session=?"], [session]
    for key in ("device", "instance"):
        if args.get(key):
            where.append(f"{alias}.{key}=?")
            params.append(args[key])
    for key, op in (("from", ">="), ("to", "<=")):
        if args.get(key) not in (None, ""):
            where.append(f"{alias}.{time_column}{op}?")
            params.append(int(args[key]))
    if all(args.get(k) not in (None, "") for k in ("from", "to")) and int(args["from"]) > int(
        args["to"]
    ):
        raise ValueError("起始时间晚于结束时间")
    return " AND ".join(where), params


def window(con, sid, args):
    """Two keyset seeks. A boundary sample with the same timestamp keeps its record identity."""
    where, params = scope(sid, args)
    limit = max(1, min(96, int(args.get("limit", 36))))
    at = int(args.get("at", 2**62))
    ident = int(args.get("anchor_id", 2**62))

    def side(older):
        op, order = ("<=", "DESC") if older else (">", "ASC")
        fields = (
            "id,device,instance,received_ms,seq" if args.get("index_only") == "1" else "payload"
        )
        sql = f"""SELECT {fields} FROM records r WHERE {where} AND kind='sample'
            AND (received_ms,id){op}(?,?) ORDER BY received_ms {order},id {order} LIMIT ?"""
        rows, used = [], 0
        for row in con.execute(sql, (*params, at, ident, limit + 1)):
            size = len(row[0]) if fields == "payload" else 64
            if len(rows) == limit or (rows and used + size > PAGE_BYTES):
                return rows, True
            rows.append(qualified(json.loads(row[0])) if fields == "payload" else dict(row))
            used += size
        return rows, False

    before, more_before = side(True)
    after, more_after = side(False)
    return dict(records=before[::-1] + after, more_before=more_before, more_after=more_after)


def incident_bounds(con, incident):
    where = (incident["incident_id"],)
    ids = con.execute(
        "SELECT min(id),max(id) FROM incident_records WHERE incident_id=?", where
    ).fetchone()
    times = dict(
        con.execute(
            "SELECT id,received_ms FROM records WHERE session=? AND id IN (?,?,?)",
            (incident["session"], *ids, incident["last_trigger_id"]),
        )
    )
    return dict(
        start_ms=times.get(ids[0]),
        end_ms=times.get(ids[1]),
        last_trigger_ms=times.get(incident["last_trigger_id"]),
    )


def incident_focus(con, incident):
    """Small projections around both triggers, independent of the raw-record page."""
    rows = {}
    triggers = json.loads(incident["triggers"])
    pids = {event.get("pid") for event in triggers if event.get("pid") is not None}
    for boundary, op, order in (
        (incident["first_id"], "<=", "DESC"),
        (incident["first_id"], ">=", "ASC"),
        (incident["last_trigger_id"], ">=", "ASC"),
    ):
        sql = f"""SELECT r.payload FROM incident_records m JOIN records r ON r.session=m.session AND r.id=m.id
            WHERE m.incident_id=? AND m.id{op}? AND r.kind='sample' ORDER BY m.id {order} LIMIT 16"""
        for (payload,) in con.execute(sql, (incident["incident_id"], boundary)):
            record = qualified(json.loads(payload))
            if record["id"] in rows:
                continue
            d = record.get("data") or {}
            ros = d.get("ros") or {}
            processes = []
            for proc in d.get("processes") or []:
                if proc.get("pid") in pids:
                    observed = {
                        k: proc.get(k)
                        for k in ("pid", "name", "start_ticks", "rss", "cpu_pct", "threads")
                    }
                    observed["fd"] = {"count": (proc.get("fd") or {}).get("count")}
                    processes.append(observed)
            projected = dict(
                mono_ms=d.get("mono_ms"),
                metadata={"parameters": (d.get("metadata") or {}).get("parameters")},
                agent={
                    k: (d.get("agent") or {}).get(k)
                    for k in (
                        "interval_ms",
                        "rtt_ms",
                        "queue_depth",
                        "queue_dropped",
                        "jitter_ms",
                        "collect_ms",
                    )
                },
                system={
                    k: (d.get("system") or {}).get(k)
                    for k in ("cpu_pct", "mem_pct", "mem_available")
                },
                hardware={
                    k: (d.get("hardware") or {}).get(k) for k in ("npu", "gpu", "temperatures")
                },
                processes=processes,
                network={
                    "interfaces": [
                        {k: n.get(k) for k in ("name", "kind", "rx_Bps", "tx_Bps")}
                        for n in (d.get("network") or {}).get("interfaces") or []
                    ]
                },
                ros={
                    k: ros.get(k)
                    for k in (
                        "available",
                        "reason",
                        "vision",
                        "rates",
                        "values",
                        "rules",
                        "timeout_s",
                        "domain",
                        "adapter_id",
                    )
                },
            )
            rows[record["id"]] = {
                k: record.get(k)
                for k in (
                    "session",
                    "id",
                    "kind",
                    "device",
                    "instance",
                    "received_ms",
                    "seq",
                    "events",
                )
            }
            rows[record["id"]]["data"] = projected
    return [rows[k] for k in sorted(rows)]


def window_gaps(con, incident):
    sql = """SELECT r.received_ms,r.seq,json_extract(r.payload,'$.receiver_mono_ms'),
        json_extract(r.payload,'$.data.agent.interval_ms') FROM incident_records m
        JOIN records r ON r.session=m.session AND r.id=m.id
        WHERE m.incident_id=? AND r.kind='sample' ORDER BY r.id"""
    spans, count, previous = [], 0, None
    for at, seq, mono, interval in con.execute(sql, (incident["incident_id"],)):
        if previous is not None:
            before, prev_seq, prev_mono, prev_interval = previous
            skipped = (
                seq - prev_seq - 1 if number(seq) and number(prev_seq) and seq > prev_seq else None
            )
            elapsed = mono - prev_mono if number(mono) and number(prev_mono) else None
            periods = [p for p in (interval, prev_interval) if number(p) and p > 0]
            late = number(elapsed) and bool(periods) and elapsed > 3 * max(periods)
            if skipped or late:
                count += 1
                if len(spans) < 32:
                    spans.append(
                        dict(
                            start_ms=before,
                            end_ms=at,
                            unobserved_seq=skipped,
                            receiver_span_ms=elapsed,
                        )
                    )
        previous = (at, seq, mono, interval)
    return dict(count=count, intervals=spans)


def sample_coverage(con, incident):
    row = con.execute(
        """SELECT count(*),min(r.id),max(r.id),
        count(CASE WHEN r.id<? THEN 1 END),count(CASE WHEN r.id>? THEN 1 END)
        FROM incident_records m JOIN records r ON r.session=m.session AND r.id=m.id
        WHERE m.incident_id=? AND r.kind='sample'""",
        (incident["first_id"], incident["last_trigger_id"], incident["incident_id"]),
    ).fetchone()
    times = dict(
        con.execute(
            """SELECT id,json_extract(payload,'$.receiver_mono_ms') FROM records
        WHERE session=? AND id IN (?,?,?,?)""",
            (
                incident["session"],
                row[1],
                row[2],
                incident["first_id"],
                incident["last_trigger_id"],
            ),
        )
    )

    def span(a, b):
        lo, hi = times.get(a), times.get(b)
        return max(0, hi - lo) if lo is not None and hi is not None else None

    return dict(
        samples=row[0],
        before=row[3],
        after=row[4],
        pre_ms=span(row[1], incident["first_id"]),
        post_ms=span(incident["last_trigger_id"], row[2]),
    )


def timeline(con, sid, args):
    where, params = scope(sid, args)
    lo, hi, count = con.execute(
        f"""SELECT min(received_ms),max(received_ms),count(*) FROM records r
        WHERE {where} AND kind='sample'""",
        params,
    ).fetchone()
    session = con.execute("SELECT started_ms,ended_ms FROM sessions WHERE id=?", (sid,)).fetchone()
    axis_first, axis_last = lo, hi
    if session:
        axis_first = session[0] if lo is None else min(lo, session[0])
        end = session[1]
        if end is None:
            end = con.execute(
                "SELECT max(received_ms) FROM records WHERE session=?", (sid,)
            ).fetchone()[0]
        if end is not None:
            axis_last = end if hi is None else max(hi, end)
    result = dict(
        first=lo,
        last=hi,
        axis_first=axis_first,
        axis_last=axis_last,
        samples=count,
        bins=[],
        gaps=[],
        gap_count=0,
        windows=[],
    )
    if not count:
        return result

    def index(t):
        return min(BUCKETS - 1, max(0, (t - lo) * BUCKETS // (hi - lo + 1)))

    bins = [dict(samples=0, info=0, warn=0, error=0) for _ in range(BUCKETS)]
    intervals = {
        (d, i): json.loads(m).get("interval_ms", 1000)
        for d, i, m in con.execute(
            "SELECT device,instance,metadata FROM devices WHERE session=?", (sid,)
        )
    }
    previous = {}
    for t, dev, inst, seq in con.execute(
        f"""SELECT received_ms,device,instance,seq FROM records r
            WHERE {where} AND kind='sample' ORDER BY received_ms,id""",
        params,
    ):
        bins[index(t)]["samples"] += 1
        key = dev, inst
        prev = previous.get(key)
        if prev and (
            (seq is not None and prev[1] is not None and seq > prev[1] + 1)
            or t - prev[0] > 3 * (intervals.get(key) or 1000)
        ):
            result["gap_count"] += 1
            if len(result["gaps"]) < 256:
                result["gaps"].append([prev[0], t, dev, inst])
        previous[key] = t, seq
    for row in con.execute(
        f"""SELECT e.at_ms,e.level FROM events e JOIN records r
        ON r.session=e.session AND r.id=e.id WHERE {where} AND e.level IN ('INFO','WARN','ERROR','FATAL')
        ORDER BY e.at_ms""",
        params,
    ):
        k = {"WARN": "warn", "INFO": "info"}.get(row[1], "error")
        bucket = bins[index(row[0])]
        bucket[k] += 1
        bucket.setdefault(k + "_ms", row[0])
    iw, ip = scope(sid, args, "i", "at_ms")
    for row in con.execute(
        f"SELECT * FROM incidents i WHERE {iw} ORDER BY at_ms DESC LIMIT 256", ip
    ):
        result["windows"].append(
            dict(
                id=row["incident_id"],
                at=row["at_ms"],
                state=row["state"],
                **incident_bounds(con, row),
            )
        )
    result["bins"] = bins
    return result


def latest(con, sid, args):
    # Fleet cards contain no raw samples. Never substitute another instance's last record.
    devices = con.execute(
        "SELECT device,instance,metadata FROM devices WHERE session=? ORDER BY device,instance LIMIT 128",
        (sid,),
    )
    rows = []
    for dev, inst, metadata in devices:
        w, p = scope(sid, dict(args, device=dev, instance=inst))
        tail = con.execute(
            f"SELECT kind,received_ms FROM records r WHERE {w} ORDER BY received_ms DESC,id DESC LIMIT 1",
            p,
        ).fetchone()
        sample = con.execute(
            f"""SELECT received_ms,seq,json_extract(payload,'$.data.system.cpu_pct'),
            json_extract(payload,'$.data.system.mem_pct'),json_extract(payload,'$.data.agent.interval_ms') FROM records r WHERE {w} AND kind='sample'
            ORDER BY received_ms DESC,id DESC LIMIT 1""",
            p,
        ).fetchone()
        if tail is None:
            continue
        rows.append(
            dict(
                device=dev,
                instance=inst,
                interval_ms=(
                    sample[4] if sample and sample[4] else json.loads(metadata).get("interval_ms")
                ),
                kind=tail[0] if tail else None,
                last_ms=tail[1] if tail else None,
                sample_ms=sample[0] if sample else None,
                seq=sample[1] if sample else None,
                cpu=sample[2] if sample else None,
                mem=sample[3] if sample else None,
            )
        )
    return rows


def measurements(d):
    qualify(d)
    s, h, net = (d.get(k) or {} for k in ("system", "hardware", "network"))
    a = d.get("agent") or {}
    values = dict(
        cpu=s.get("cpu_pct"),
        mem=s.get("mem_pct"),
        available=s.get("mem_available"),
        rtt=a.get("rtt_ms"),
        collect=a.get("collect_ms"),
        drops=a.get("queue_dropped"),
    )
    if number(s.get("mem_total")) and number(s.get("mem_available")):
        values["used"] = s["mem_total"] - s["mem_available"]
    for name in ("gpu", "npu"):
        values[name] = (h.get(name) or {}).get("load_pct")
    temps = [t["celsius"] for t in h.get("temperatures") or [] if number(t.get("celsius"))]
    values["temp"] = max(temps, default=None)
    for name in ("rx", "tx"):
        links = net.get("interfaces") or []
        rates = [i.get(name + "_Bps") for i in links if i.get("name") != "lo"]
        if rates and all(map(number, rates)):
            values[name] = sum(rates)
    for topic, stats in ((d.get("ros") or {}).get("vision") or {}).items():
        for field in (
            "input_fps",
            "detection_fps",
            "inference_ms",
            "queue_wait_ms",
            "local_arrival_to_result_ms",
            "queue_length",
            "local_dropped",
        ):
            if (d.get("ros") or {}).get("available") and not (
                ((d.get("ros") or {}).get("rates") or {}).get(topic) or {}
            ).get("timeout"):
                values[topic + " " + field] = stats.get(field)
    return {k: v for k, v in values.items() if number(v)}


def lifecycles(con, sid, args):
    if not args.get("device") or not args.get("instance"):
        raise ValueError("请选择单一设备实例")
    where, params = scope(sid, args)
    # Read only the five fields needed here. JSON1 parses a task-heavy process
    # once, and the bounded fast path avoids sorting all snapshots on disk.
    groups = {}
    cursor = con.execute(
        f"""SELECT r.received_ms,
       json_extract(p.value,'$.pid','$.start_ticks','$.name','$.cpu_pct','$.rss')
       FROM records r,json_each(r.payload,'$.data.processes') p
       WHERE {where} AND r.kind='sample'""",
        params,
    )
    for at, raw in cursor:
        pid, ticks, name, cpu, rss = json.loads(raw)
        if type(ticks) is not int:
            continue
        key = pid, ticks
        if key not in groups:
            if len(groups) >= 4096:
                cursor.close()
                break
            groups[key] = dict(
                pid=pid,
                start_ticks=ticks,
                name=name,
                first_ms=at,
                last_ms=at,
                samples=0,
                peak_cpu=cpu,
                peak_rss=rss,
            )
        g = groups[key]
        g["samples"] += 1
        g["first_ms"] = min(at, g["first_ms"])
        g["last_ms"] = max(at, g["last_ms"])
        for field, value in (("peak_cpu", cpu), ("peak_rss", rss), ("name", name)):
            if value is not None and (g[field] is None or g[field] < value):
                g[field] = value
    else:
        items = sorted(
            groups.values(), key=lambda g: (-g["last_ms"], g["pid"] or 0, g["start_ticks"])
        )
        return dict(items=items[:500], truncated=len(items) > 500)
    # Extremely high process churn falls back to SQLite's external grouping.
    rows = con.execute(
        f"""SELECT json_extract(p.value,'$.pid') pid,
        json_extract(p.value,'$.start_ticks') start_ticks, max(json_extract(p.value,'$.name')) name,
        min(r.received_ms) first_ms,max(r.received_ms) last_ms, count(*) samples,
        max(json_extract(p.value,'$.cpu_pct')) peak_cpu, max(json_extract(p.value,'$.rss')) peak_rss
        FROM records r, json_each(r.payload,'$.data.processes') p WHERE {where} AND r.kind='sample'
        AND json_type(p.value,'$.start_ticks')='integer' GROUP BY 1,2
        ORDER BY last_ms DESC,pid,start_ticks LIMIT 501""",
        params,
    )
    result = [dict(r) for r in rows]
    return dict(items=result[:500], truncated=len(result) > 500)


def statistics(con, sid, args, trend=False):
    """Stream one selected scope, O(metrics × buckets) memory, no writer or hub lock."""
    if trend and not (args.get("device") and args.get("instance")):
        raise ValueError("请选择设备实例")
    w, p = scope(sid, args)
    if trend and (
        "from" not in args or "to" not in args or int(args["to"]) - int(args["from"]) > 3600000
    ):
        raise ValueError("趋势范围须在一小时以内")
    groups = {}
    previous = {}
    for dev, inst, at, seq, payload in con.execute(
        f"""SELECT device,instance,received_ms,seq,payload
            FROM records r WHERE {w} AND kind='sample' ORDER BY received_ms,id""",
        p,
    ):
        key = dev, inst
        if key not in groups and len(groups) >= 128:
            raise ValueError("实例超过 128 个，请选择设备")
        g = groups.setdefault(
            key, dict(device=dev, instance=inst, first=at, last=at, count=0, metrics={})
        )
        g["count"] += 1
        g["last"] = at
        index = (
            (at - int(args["from"])) * BUCKETS // (int(args["to"]) - int(args["from"]) + 1)
            if trend
            else 0
        )
        data = json.loads(payload).get("data") or {}
        values = measurements(data)
        if trend:
            prior = previous.get(key)
            interval_ms = (
                (data.get("agent") or {}).get("interval_ms")
                or (data.get("metadata") or {}).get("interval_ms")
                or 1000
            )
            gaps = g.setdefault("breaks", {})
            if prior:
                old_seq, old_at, old_fields = prior
                disconnected = at - old_at > 3 * interval_ms or (
                    seq is not None and old_seq is not None and seq != old_seq + 1
                )
                changed = (
                    values.keys() | old_fields if disconnected else values.keys() ^ old_fields
                )
                for name in changed:
                    breaks = gaps.setdefault(name, [])
                    if not breaks or breaks[-1] != index:
                        breaks.append(index)
            previous[key] = seq, at, set(values)
        for k, value in values.items():
            if trend:
                bucket = (
                    g["metrics"].setdefault(k, {}).setdefault(index, [[at, value], [at, value]])
                )
                if value < bucket[0][1]:
                    bucket[0] = [at, value]
                if value >= bucket[1][1]:
                    bucket[1] = [at, value]
            else:
                accumulate(g["metrics"].setdefault(k, {}), value)
    if not trend:
        for g in groups.values():
            for stat in g["metrics"].values():
                stat["stddev"] = math.sqrt(max(0, stat.pop("m2") / stat["n"]))
                stat["missing"] = g["count"] - stat["n"]
            ew, ep = scope(sid, dict(args, device=g["device"], instance=g["instance"]))
            g["levels"] = dict(
                con.execute(
                    f"""SELECT e.level,count(*) FROM events e JOIN records r
                ON e.session=r.session AND e.id=r.id WHERE {ew} GROUP BY e.level""",
                    ep,
                )
            )
            iw, ip = scope(
                sid, dict(args, device=g["device"], instance=g["instance"]), "i", "at_ms"
            )
            g["windows"] = dict(
                con.execute(
                    f"SELECT state,count(*) FROM incidents i WHERE {iw} GROUP BY state", ip
                )
            )
            ranges = []
            for incident in con.execute(f"SELECT * FROM incidents i WHERE {iw}", ip):
                bounds = incident_bounds(con, incident)
                if bounds["start_ms"] is not None and bounds["end_ms"] is not None:
                    ranges.append(
                        (max(g["first"], bounds["start_ms"]), min(g["last"], bounds["end_ms"]))
                    )
            covered, end = 0, g["first"]
            for a, b in sorted(ranges):
                covered += max(0, b - max(a, end))
                end = max(end, b)
            g["window_span_ms"] = covered
    return list(groups.values())
