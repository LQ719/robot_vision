"""Bounded materialization of one device window, never joined by wall clock alone."""

import json
import hashlib
from collections import defaultdict
import traces
import correlation
from metrics import REGISTRY, number, summarize

MAX_ROWS = 6000
PRIMARY = dict(
    vision="local_e2e",
    ros="callback",
    planning="execution",
    control="execution",
    preview="jpeg",
    fusion="fusion",
)


def config(path):
    data = json.loads(path.read_text()) if path else {}
    if not isinstance(data, dict) or not isinstance(data.get("budgets_ms", {}), dict):
        raise ValueError("时延配置须为 JSON 对象")
    for k, low, high in (
        ("detail_every", 1, 10000),
        ("ros_detail_ms", 0, 60000),
        ("burst_ms", 0, 600000),
        ("max_spans", 256, 500000),
    ):
        if k in data and (type(data[k]) != int or not low <= data[k] <= high):
            raise ValueError("追踪采样或留存配置不合法")
    for k, v in data.get("budgets_ms", {}).items():
        if k not in REGISTRY or REGISTRY[k]["unit"] != "ms" or not number(v) or v <= 0:
            raise ValueError("预算必须是已注册毫秒指标的正数")
    return data


def identity(s):
    a = s["attributes"]
    return (
        s["pipeline"],
        s["process_instance_id"],
        *(a.get(k) for k in ("model", "backend", "topic", "run")),
    )


def metric(s):
    pipe = s["pipeline"]
    return ("vision" if pipe in ("preview", "fusion") else pipe) + "." + s["stage"] + "_ms"


def values(s):
    mid = metric(s)
    prefix = mid.split(".")[0] + "."
    if mid in REGISTRY:
        yield mid, s["duration_ns"] / 1e6
    for name, value in s["attributes"].items():
        key = prefix + name
        if key != mid and key in REGISTRY:
            yield key, int(value) if type(value) is bool else value


def compact(points):
    if len(points) <= 320:
        return points
    size = (len(points) + 79) // 80
    result = []
    for start in range(0, len(points), size):
        chunk = points[start : start + size]
        ids = range(len(chunk))
        key = lambda i: chunk[i]["v"]
        result.extend(
            chunk[i] for i in sorted({0, len(chunk) - 1, min(ids, key=key), max(ids, key=key)})
        )
    return result


def project(key, series, budgets):
    pipe, proc, model, backend, topic, run = key
    group = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:20]
    preferred = (
        ("vision" if pipe in ("preview", "fusion") else pipe)
        + "."
        + PRIMARY.get(pipe, "execution")
        + "_ms"
    )
    targets = {x for x, s in series.get("control.target_period_ms", []) if number(x) and x > 0}

    def limit(k):
        if k in budgets:
            return budgets[k]
        if k in ("control.execution_ms", "control.period_ms") and len(targets) == 1:
            return next(iter(targets))

    stats = {
        k: summarize((x for x, s in lst), limit(k), absolute=k == "control.jitter_ms")
        for k, lst in series.items()
    }
    rates = {}
    if "vision.local_e2e_ms" in stats:
        rates["vision.deadline_miss_rate"] = stats["vision.local_e2e_ms"]["deadline_miss_rate"]
    if "control.deadline_miss" in stats:
        rates["control.deadline_miss_rate"] = stats["control.deadline_miss"]["mean"]
    active = [k for k, v in stats.items() if v["n"]]
    primary = (
        preferred if preferred in active else next((k for k in active if k.endswith("_ms")), None)
    )
    return dict(
        id=group,
        pipeline=pipe,
        process=proc,
        model=model,
        backend=backend,
        topic=topic,
        run=run,
        primary=primary,
        rates=rates,
        stats=stats,
    )


def event_time(s):
    if s.get("clock_domain") == "monotonic" and type(s.get("start_ns")) is int:
        return s["start_ns"] / 1e6
    return None


def point(s, v):
    return dict(
        t=s.get("_axis_ms", s["received_ms"]),
        received_ms=s["received_ms"],
        event_ms=event_time(s),
        end_ms=s["end_ns"] / 1e6 if event_time(s) is not None and "end_ns" in s else None,
        clock_domain=s.get("clock_domain"),
        v=v,
        trace=s["trace_id"],
        span=s["span_id"],
        seq=s["sequence"],
        tid=s["thread_id"],
        status=s["status"],
    )


def loss_snapshot(con, args):
    # Cumulative counters at the last telemetry sample of the receive window.
    # Keep spans, transport frames and write batches in separate units.
    where = ["session=?", "device=?", "instance=?", "kind='sample'"]
    values = [args[k] for k in ("session", "device", "instance")]
    for k, op in (("from", ">="), ("to", "<=")):
        if args.get(k) not in ("", None):
            where.append("received_ms" + op + "?")
            values.append(int(args[k]))
    row = con.execute(
        "SELECT payload FROM records WHERE "
        + " AND ".join(where)
        + " ORDER BY received_ms DESC,id DESC LIMIT 1",
        values,
    ).fetchone()
    if not row:
        return {}
    r = json.loads(row[0])
    monitor = r.get("monitor") or {}
    sources = monitor.get("sources") or []

    def counter(key, fn):
        counts = [s[key] for s in sources if type(s.get(key)) is int]
        return fn(counts) if counts else None

    return dict(
        producer_spans=counter("dropped", sum),
        transport_frames=monitor.get("transport_gaps", counter("transport_gaps", max)),
        agent_frames=(r["data"].get("agent") or {}).get("trace_discarded"),
        receiver_frames=counter("receiver_dropped", max),
        storage_batches=monitor.get("trace_batches_lost"),
        as_of_ms=r["received_ms"],
    )


def profile(con, args, override=None):
    rows = traces.read(con, {**args, "limit": MAX_ROWS + 1})
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    event = args.get("axis") == "event"
    if event and any(event_time(s) is None for s in rows):
        return dict(
            groups=[],
            window=[],
            truncated=truncated,
            axis="unavailable",
            reason="时钟域缺失，无法重建业务时间轴",
        )
    for s in rows:
        s["_axis_ms"] = event_time(s) if event else s["received_ms"]
    policy = None
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='profile_settings'").fetchone():
        row = con.execute(
            "SELECT settings FROM profile_settings WHERE session=?", (args["session"],)
        ).fetchone()
        if row:
            policy = json.loads(row[0])
    budgets = {
        **(policy or {}).get("budgets_ms", {}),
        **(override or {}).get("budgets_ms", {}),
    }
    linked = defaultdict(list)
    for s in rows:
        linked[s["trace_id"]].append(s)
    grouped = {}
    incomplete = unknown = 0
    for spans in linked.values():
        if not all("parent_span_id" in s and "end_ns" in s for s in spans):
            unknown += 1
        elif len(spans) == 1 and not spans[0]["parent_span_id"]:
            incomplete += bool(spans[0]["attributes"].get("expected"))
        else:
            incomplete += not traces.reconstruct(spans)["complete"]
        for s in spans:
            key = identity(s)
            if len(grouped) >= 48 and key not in grouped:
                truncated = True
                continue
            series = grouped.setdefault(key, defaultdict(list))
            for k, v in values(s):
                series[k].append((v, s))
    groups = []
    lookup = {}
    for key, series in grouped.items():
        g = project(key, series, budgets)
        if g["pipeline"] == "ros" and g["topic"] in traces.SENSOR_TOPICS:
            g["ros_detail_ms"] = (policy or {}).get("ros_detail_ms", 0)
        if g["primary"]:
            groups.append(g)
            lookup[g["id"]] = series
    groups.sort(
        key=lambda g: (
            list(PRIMARY).index(g["pipeline"]) if g["pipeline"] in PRIMARY else len(PRIMARY)
        )
    )
    response = dict(
        groups=groups,
        integrity=dict(
            traces=len(linked),
            incomplete=incomplete,
            unknown=unknown,
            complete=len(linked) - incomplete - unknown,
            losses=loss_snapshot(con, args),
        ),
        truncated=truncated,
        axis="event" if event else "received",
        window=[rows[-1]["_axis_ms"], rows[0]["_axis_ms"]] if rows else [],
        override=bool((override or {}).get("budgets_ms")),
        detail_every=(policy or {}).get("detail_every", 1),
    )
    if args.get("context") in ("resource", "monitor", "ros", "control"):
        response["resources"], response["sample_limit"] = correlation.snapshots(con, args)
    if args.get("context") == "resource":
        response["lanes"] = correlation.lanes(rows)
    available = [
        g for g in groups if not args.get("view") or g["pipeline"] in args["view"].split(",")
    ]
    if not available:
        return response
    focus = next((g for g in available if g["id"] == args.get("group")), available[0])
    series = lookup[focus["id"]]
    if focus["pipeline"] == "control":
        response["control"] = correlation.control(rows, focus["process"])
    if args.get("context") == "resource":
        response["queue"] = [
            [p["t"], p["v"]]
            for p in compact(
                sorted(
                    [
                        dict(t=s["_axis_ms"], v=v)
                        for v, s in series.get("vision.queue_length", [])
                        if number(v)
                    ],
                    key=lambda p: p["t"],
                )
            )
        ]
    mid = args.get("metric")
    if not focus["stats"].get(mid, {}).get("n"):
        mid = focus["primary"]
    stat = focus["stats"][mid]
    points = [point(s, x) for x, s in series[mid] if number(x)]
    points.sort(key=lambda p: p["t"])
    ranked = sorted(points, key=lambda p: p["v"])
    normal = next(p for p in ranked if p["v"] == stat["percentiles"]["50"])

    def severity(p):
        return abs(p["v"]) if mid == "control.jitter_ms" else p["v"]

    tail = sorted(
        (
            p
            for p in ranked
            if p["v"] >= stat["percentiles"]["95"]
            or (stat["budget_ms"] is not None and severity(p) > stat["budget_ms"])
        ),
        key=severity,
        reverse=True,
    )[:50]
    response["lines"] = {}
    for k, items in series.items():
        if k != mid and REGISTRY[mid]["unit"] == REGISTRY[k]["unit"] and focus["stats"][k]["n"]:
            pts = sorted(
                ({"t": s["_axis_ms"], "v": x} for x, s in items if number(x)),
                key=lambda p: p["t"],
            )
            response["lines"][k] = [[p["t"], p["v"]] for p in compact(pts)]
    response.update(group=focus["id"], metric=mid, points=compact(points), tail=tail, normal=normal)
    return response
