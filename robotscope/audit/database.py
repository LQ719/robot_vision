"""Independent SQL + row-by-row integrity and anomaly checks. No application imports."""

import collections
import itertools
import math

from base import DBS, compare, get, json, load, read, save, table

drivers = load("driver.json")["devfreq"]


def numeric(v):
    return type(v) in (float, int) and math.isfinite(v)


def snapshot(d):
    s, h, a = d.get("system") or {}, d.get("hardware") or {}, d.get("agent") or {}
    v = {
        k: s.get(k)
        for k in "cpu_pct mem_pct mem_available mem_total swap_total swap_free cached buffers uptime_s".split()
    }
    for k in "rtt_ms jitter_ms collect_ms queue_dropped reconnects queue_depth oversize_dropped send_errors interval_ms".split():
        v["agent." + k] = a.get(k)
    for k in ["npu", "gpu"]:
        for m in ["load_pct", "hz"]:
            v[k + "." + m] = get(h, k + "." + m)
    for k in s.get("cores") or []:
        for x in ["pct", "khz", "throttle_count"]:
            v[k["name"] + "." + x] = k.get(x)
    for m in ["cpu", "memory", "io"]:
        for k in ["some_avg10_pct", "full_avg10_pct"]:
            v[m + "." + k] = get(s, "pressure." + m + "." + k)
    for k in h.get("temperatures") or []:
        v[k["zone"] + ".celsius"] = k.get("celsius")
    for k in ["total", "available"]:
        v["fs." + k] = get(s, "filesystem." + k)
    for i, x in enumerate(s.get("load") or []):
        v["load." + str([1, 5, 15][i])] = x
    for name in ["rx", "tx"]:
        links = get(d, "network.interfaces") or []
        a = [k.get(name + "_Bps") for k in links if k["name"] != "lo"]
        v[name + "_Bps"] = sum(a) if links and all(map(numeric, a)) else None
    for name, m in ((d.get("ros") or {}).get("vision") or {}).items():
        for k, x in m.items():
            if numeric(x):
                v["vision" + name + "." + k] = x
    return v


def check(path):
    ct = collections.Counter()
    ser = collections.defaultdict(list)
    prev = {}
    missing = collections.Counter()
    with read(path) as c:
        counts = {
            k[0]: c.execute('select count(*) from "' + k[0] + '"').fetchone()[0]
            for k in c.execute("select name from sqlite_master where type='table'")
        }
        integrity = [
            c.execute("pragma quick_check").fetchone()[0],
            len(c.execute("pragma foreign_key_check").fetchall()),
        ]
        for row in c.execute("select * from records order by session,id"):
            r = json.loads(row["payload"])
            for k in (
                "device",
                "session",
                "instance",
                "seq",
                "id",
                "received_ms",
                "kind",
            ):
                if r.get(k) != row[k]:
                    ct["envelope." + k] += 1
            if r["kind"] != "sample":
                continue
            ct["samples"] += 1
            key = (row["session"], row["device"], row["instance"])
            missing[key] += 1
            d = r["data"]
            v = snapshot(d)
            for n, x in v.items():
                series = ser[key, n]
                if numeric(x):
                    series.append(x)
                if not numeric(x):
                    continue
                if (
                    n.endswith(("_pct", ".pct")) and n != "vision.process_cpu_pct"
                ) and not 0 <= x <= 100:
                    ct["range." + n] += 1
                if n.endswith(".hz") and n.split(".")[0] in ("gpu", "npu"):
                    allowed = [
                        int(u)
                        for k, p in drivers.items()
                        if k.endswith(n.split(".")[0])
                        for u in p["available_frequencies"].split()
                        if u.isdigit()
                    ]
                    if allowed and x not in allowed:
                        ct["opp." + n] += 1
                if n.endswith(".khz") and x > 10000000:
                    ct["unit.khz"] += 1
                if n.endswith(".celsius") and not -273.15 <= x <= 250:
                    ct["unit.celsius"] += 1
            if v["mem_total"] and numeric(v["mem_available"]):
                if not compare(
                    100 * (v["mem_total"] - v["mem_available"]) / v["mem_total"],
                    v["mem_pct"],
                ):
                    ct["mem_formula"] += 1
            for a, b in [
                ("fs.available", "fs.total"),
                ("swap_free", "swap_total"),
                ("mem_available", "mem_total"),
            ]:
                if numeric(v[a]) and numeric(v[b]) and v[a] > v[b]:
                    ct[a + ">total"] += 1
            for x in get(d, "system.disks") or []:
                if any(x.get(k, 0) % 512 for k in ["read_bytes", "write_bytes"]):
                    ct["disk.sector"] += 1
            for proc in d.get("processes") or []:
                if numeric(proc.get("cpu_pct")) and proc["cpu_pct"] > 100:
                    ct["process.gt_one_core_observations"] += 1
            for field in ["ros", "hardware"]:
                age = get(d, field + ".age_ms")
                if numeric(age) and age > 3 * (v["agent.interval_ms"] or 1000):
                    ct[field + ".aged"] += 1
            if key in prev:
                before, old = prev[key]
                u = before["data"]
                dt = d["mono_ms"] - u["mono_ms"]
                diff = r["received_ms"] - before["received_ms"]
                if dt <= 0:
                    ct["mono_backwards_or_equal"] += 1
                if diff < 0:
                    ct["received_backwards"] += 1
                if diff == 0:
                    ct["same_receive_ms"] += 1
                if diff > 3 * max(
                    old["agent.interval_ms"] or 1000, v["agent.interval_ms"] or 1000
                ):
                    ct["stale_gap"] += 1
                if r["seq"] != before["seq"] + 1:
                    ct["seq_break"] += 1
                if (
                    dt > 0
                    and numeric(old["mem_pct"])
                    and numeric(v["mem_pct"])
                    and abs(v["mem_pct"] - old["mem_pct"]) > 25 * dt / 1000
                ):
                    ct["memory_change_screen_25pp_s"] += 1
                    print(
                        "change", path.stem, r["seq"], dt, old["mem_pct"], v["mem_pct"]
                    )
                for family in ["network.interfaces", "system.disks"]:
                    last = {x["name"]: x for x in get(u, family) or []}
                    for x in get(d, family) or []:
                        o = last.get(x["name"])
                        if not o:
                            continue
                        for b in ["rx", "tx", "read", "write"]:
                            field = b + "_bytes"
                            if field not in x or field not in o:
                                continue
                            delta = x[field] - o[field]
                            if delta < 0:
                                ct["counter.reversal." + b] += 1
                            if (
                                delta >= 0
                                and b in ("rx", "tx")
                                and dt > 0
                                and r["seq"] == before["seq"] + 1
                            ):
                                ct["interface_rate_checks"] += 1
                                if not compare(delta * 1000 / dt, x.get(b + "_Bps")):
                                    ct["interface_rate_mismatch"] += 1
                for field in (
                    "agent.queue_dropped",
                    "agent.reconnects",
                    "agent.send_errors",
                    "uptime_s",
                ):
                    if (
                        numeric(v[field])
                        and numeric(old[field])
                        and v[field] < old[field]
                    ):
                        ct["rollback." + field] += 1
            prev[key] = r, v
        ct["seq_duplicates"] = c.execute(
            "select count(*) from (select 1 from records where kind='sample' group by session,device,instance,seq having count(*)>1)"
        ).fetchone()[0]
        ct["incident_member_wrong_scope"] = c.execute(
            "select count(*) from incident_records a join records r using(session,id) join incidents i using(incident_id) where r.session!=i.session or i.device!=r.device or i.instance!=r.instance"
        ).fetchone()[0]
        ct["last_trigger_before_first"] = c.execute(
            "select count(*) from incidents where last_trigger_id<first_id"
        ).fetchone()[0]
        if "spans" in counts:
            ct["duplicate_span_id"] = c.execute(
                "select count(*) from (select 1 from spans group by session,device,instance,process,trace,span having count(*)>1)"
            ).fetchone()[0]
            for row in c.execute("select * from spans"):
                s = json.loads(row["payload"])
                for k, m in zip(
                    "session device instance process trace span pipeline received_ms start_ns".split(),
                    "session_id device_id agent_instance process_instance_id trace_id span_id pipeline received_ms start_ns".split(),
                ):
                    if s.get(m) != row[k]:
                        ct["span_envelope." + k] += 1
                if (
                    s["end_ns"] - s["start_ns"] != s["duration_ns"]
                    or s["duration_ns"] < 0
                ):
                    ct["bad_span"] += 1
                if s["start_ns"] > 2**53 or s["end_ns"] > 2**53:
                    ct["unsafe_js_time"] += 1
    series = []
    for (scope, n), a in sorted(ser.items()):
        if not a:
            series.append(
                [
                    path.stem,
                    list(prev).index(scope) + 1,
                    n,
                    0,
                    missing[scope],
                    0,
                    None,
                    None,
                    0,
                    0,
                    0,
                    "全缺失",
                ]
            )
            continue
        tag = (
            "恒零"
            if not any(a)
            else "恒满"
            if min(a) == max(a) == 100 and n.endswith(("pct", "_pct"))
            else "恒定"
            if min(a) == max(a)
            else "变化"
        )
        series.append(
            [
                path.stem,
                list(prev).index(scope) + 1,
                n,
                len(a),
                missing[scope] - len(a),
                len(set(a)),
                min(a),
                max(a),
                sum(x == 0 for x in a),
                sum(x == 100 for x in a),
                max(len(list(z)) for _, z in itertools.groupby(a)),
                tag,
            ]
        )
    same = [
        [x[1], y[1]]
        for x, y in itertools.combinations(ser, 2)
        if x[0] == y[0]
        and len(ser[x]) >= 3
        and len(set(ser[x])) > 1
        and ser[x] == ser[y]
    ]
    return dict(
        tables=counts, integrity=integrity, counters=ct, identical_nonconstant=same
    ), series


if __name__ == "__main__":
    results = {}
    out = []
    for p in DBS:
        meta, a = check(p)
        results[p.name] = meta
        out += a
        print(p.name, meta["integrity"], dict(meta["counters"]), flush=True)
    save("integrity.json", results)
    table(
        "anomaly",
        "库 实例 字段 n 缺失或无该话题 去重数 最小 最大 零次数 等于100次数 连续相同有效值上限 信号",
        out,
    )
