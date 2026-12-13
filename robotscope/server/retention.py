"""Deterministic whole-trace storage sampling and bounded per-minute summaries."""

from collections import OrderedDict
import hashlib
import json
from profiler import identity, metric

SCHEMA = """
CREATE TABLE IF NOT EXISTS trace_minutes(
 session TEXT REFERENCES sessions ON DELETE CASCADE,device TEXT,instance TEXT,minute INTEGER,
 workload TEXT,metric TEXT,n INTEGER,total_ns REAL,peak_ns INTEGER,
 PRIMARY KEY(session,device,instance,minute,workload,metric));
CREATE TABLE IF NOT EXISTS trace_guards(
 incident TEXT PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,session TEXT,device TEXT,
 instance TEXT,begin_ms INTEGER,end_ms INTEGER);
CREATE INDEX IF NOT EXISTS trace_by_time ON spans(session,received_ms);
"""


class Detail:
    def __init__(self, policy):
        self.every = policy.get("detail_every", 1)
        self.burst = policy.get("burst_ms", 10000)
        self.hot = OrderedDict()
        self.before = OrderedDict()
        self.skipped = 0

    def select(self, key, now, spans, events):
        if self.every == 1:
            return spans
        details = []
        if events:
            self.hot[key] = now + self.burst
            self.hot.move_to_end(key)
            if len(self.hot) > 128:
                self.hot.popitem(last=False)
            for key_id, (record_key, rows) in list(self.before.items()):
                if record_key == key:
                    details.extend(rows)
                    self.before.pop(key_id)
        for s in spans:
            digest = hashlib.blake2b(s["trace_id"].encode(), digest_size=8).digest()
            if now <= self.hot.get(key, -1) or int.from_bytes(digest, "little") % self.every == 0:
                details.append(s)
            else:
                self.skipped += 1
                idx = (*key, s["trace_id"])
                group = self.before.setdefault(idx, (key, []))[1]
                if len(group) < 32:
                    group.append(s)
                if len(self.before) > 64:
                    self.before.popitem(last=False)
        return details


def aggregate(con, spans):
    groups = {}
    for s in spans:
        key = (
            s["session_id"],
            s["device_id"],
            s["agent_instance"],
            s["received_ms"] // 60000,
            json.dumps(identity(s), separators=(",", ":")),
            metric(s),
        )
        v = s["duration_ns"]
        n, total, peak = groups.get(key, (0, 0.0, 0))
        groups[key] = n + 1, total + v, max(peak, v)
    con.executemany(
        """INSERT INTO trace_minutes VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT DO UPDATE SET n=n+excluded.n,total_ns=total_ns+excluded.total_ns,
        peak_ns=max(peak_ns,excluded.peak_ns)""",
        ((*key, *v) for key, v in groups.items()),
    )


def trim(con, session, limit):
    excess = (
        con.execute("SELECT count(*) FROM spans WHERE session=?", (session,)).fetchone()[0] - limit
    )
    if excess > 0:
        con.execute(
            """DELETE FROM spans WHERE rowid IN (
         SELECT rowid FROM spans s WHERE session=? AND NOT EXISTS(
           SELECT 1 FROM trace_guards g WHERE g.session=s.session AND g.device=s.device
           AND g.instance=s.instance AND s.received_ms BETWEEN g.begin_ms AND g.end_ms)
         ORDER BY received_ms LIMIT ?)""",
            (session, excess),
        )
    con.execute(
        """DELETE FROM trace_minutes WHERE rowid IN (
      SELECT rowid FROM trace_minutes WHERE session=? ORDER BY minute DESC LIMIT -1 OFFSET 24000)""",
        (session,),
    )


def minutes(con, args,limit=1000):
    if not all(args.get(k) for k in ("session", "device", "instance")):
        raise ValueError("请选择会话和实例")
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='trace_minutes'").fetchone():
        return []
    sql = "SELECT minute,workload,metric,n,total_ns/n/1000000.0,peak_ns/1000000.0 FROM trace_minutes WHERE session=? AND device=? AND instance=?"
    params = [args[k] for k in ("session", "device", "instance")]
    for k, op in (("from", ">="), ("to", "<=")):
        if args.get(k):
            sql += " AND minute" + op + "?"
            params.append(int(args[k]) // 60000)
    return [
        dict(
            minute_ms=r[0] * 60000,
            workload=json.loads(r[1]),
            metric=r[2],
            n=r[3],
            mean_ms=r[4],
            max_ms=r[5],
        )
        for r in con.execute(sql + " ORDER BY minute DESC LIMIT ?", [*params,limit])
    ]
