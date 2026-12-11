"""On-demand exact scalar distributions. Temporary sorted values never modify the telemetry DB."""

import json
import math
import sqlite3
from contextlib import closing
from observations import scope, measurements, number


def distribution(con, sid, args):
    if not args.get("device") or not args.get("instance"):
        raise ValueError("请选择设备实例")
    key = args.get("metric", "cpu")
    if not isinstance(key, str) or len(key) > 200:
        raise ValueError("指标名无效")
    where, params = scope(sid, args)
    bounds = con.execute(
        f"SELECT min(received_ms),max(received_ms) FROM records r WHERE {where} AND kind='sample'",
        params,
    ).fetchone()
    low, high = bounds
    total = n = 0
    weight = integral = mean = m2 = 0.0
    prev = None
    trend = [None] * 40
    minimum = maximum = None
    with closing(sqlite3.connect("")) as scratch:
        scratch.execute("PRAGMA cache_size=-512")
        scratch.execute("CREATE TABLE v(value REAL)")
        for at, seq, payload in con.execute(
            f"SELECT received_ms,seq,payload FROM records r WHERE {where} AND kind='sample' ORDER BY received_ms,id",
            params,
        ):
            d = json.loads(payload).get("data") or {}
            v = measurements(d).get(key)
            mono = d.get("mono_ms")
            total += 1
            interval = (d.get("agent") or {}).get("interval_ms") or 1000
            if not number(v):
                prev = None
                continue
            n += 1
            delta = v - mean
            mean += delta / n
            m2 += delta * (v - mean)
            minimum = v if minimum is None else min(v, minimum)
            maximum = v if maximum is None else max(v, maximum)
            scratch.execute("INSERT INTO v VALUES (?)", (v,))
            i = min(39, (at - low) * 40 // max(1, high - low + 1))
            trend[i] = v if trend[i] is None else max(v, trend[i])
            if prev and number(mono) and number(seq):
                old_mono, old_seq, old_v = prev
                dt = mono - old_mono
                if old_seq + 1 == seq and 0 < dt <= 3 * interval:
                    weight += dt
                    integral += old_v * dt
            prev = (mono, seq, v) if number(mono) and number(seq) else None
        bins = [0] * 16
        q = {}
        ranks = {p: max(1, math.ceil(p * n / 100)) for p in (50, 95, 99)}
        for i, (v,) in enumerate(scratch.execute("SELECT value FROM v ORDER BY value"), 1):
            j = 0 if maximum == minimum else min(15, int((v - minimum) * 16 / (maximum - minimum)))
            bins[j] += 1
            for p, idx in ranks.items():
                if idx == i:
                    q[str(p)] = v
    return dict(
        metric=key,
        first=low,
        last=high,
        n=n,
        missing=total - n,
        min=minimum,
        max=maximum,
        mean=mean if n else None,
        stddev=math.sqrt(max(0, m2 / n)) if n else None,
        percentiles=q,
        time_mean=integral / weight if weight else None,
        weight_ms=weight,
        bins=bins,
        trend=trend,
    )
