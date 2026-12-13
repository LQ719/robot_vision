"""Deterministic whole-trace storage sampling and bounded per-minute summaries."""

from collections import OrderedDict, deque
from traces import SENSOR_TOPICS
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
CREATE INDEX IF NOT EXISTS guard_lookup ON trace_guards(session,device,instance,begin_ms,end_ms);
CREATE INDEX IF NOT EXISTS minute_age ON trace_minutes(session,minute);
"""


class Detail:
    """Single receiver thread. Hold only suppressed rows, once, until the pre-window expires."""

    def __init__(self, policy, pre_ms=60000, post_ms=0, capacity=65536):
        self.every = policy.get("detail_every", 1)
        self.ros_ms = policy.get("ros_detail_ms", 0)
        self.pre = pre_ms
        self.burst = max(post_ms, policy.get("burst_ms", 10000) if self.every > 1 else 0)
        self.hot = OrderedDict()
        self.last = OrderedDict()
        self.before = deque()
        self.capacity = capacity
        self.held = self.cost = self.skipped = self.evicted = self.restored = 0

    def expire(self, now):
        while self.before and (self.before[0][0] < now - self.pre or self.cost > self.capacity):
            at, _, rows, cost = self.before.popleft()
            if at >= now - self.pre:
                self.evicted += len(rows)
            self.held -= len(rows)
            self.cost -= cost

    def close(self):
        self.before.clear()
        self.last.clear()
        self.hot.clear()
        self.held = self.cost = 0

    def trigger(self, key, now):
        self.expire(now)
        self.hot[key] = now + self.burst
        self.hot.move_to_end(key)
        if len(self.hot) > 128:
            self.hot.popitem(last=False)
        recovered = []
        for _ in range(len(self.before)):
            entry = self.before.popleft()
            _, owner, rows, cost = entry
            if owner == key:
                recovered.extend(rows)
                self.held -= len(rows)
                self.cost -= cost
            else:
                self.before.append(entry)
        self.restored += len(recovered)
        return recovered

    def _keep(self, key, now, s):
        if (
            self.ros_ms
            and s["pipeline"] == "ros"
            and s["stage"] == "callback"
            and s["parent_span_id"] is None
            and s["status"] == "ok"
            and s["attributes"].get("topic") in SENSOR_TOPICS
        ):
            topic = (*key, s["process_instance_id"], s["attributes"]["topic"])
            last = self.last.get(topic)
            if last is not None and 0 <= now - last < self.ros_ms:
                return False
            self.last[topic] = now
            self.last.move_to_end(topic)
            if len(self.last) > 1024:
                self.last.popitem(last=False)
            return True
        if self.every == 1:
            return True
        digest = hashlib.blake2b(s["trace_id"].encode(), digest_size=8).digest()
        return int.from_bytes(digest, "little") % self.every == 0

    def select(self, key, now, spans, events, wire_bytes=0):
        if self.every == 1 and not self.ros_ms:
            return spans
        if events:
            return self.trigger(key, now) + spans
        self.expire(now)
        if now <= self.hot.get(key, -1):
            return spans
        details, held = [], []
        for s in spans:
            (details if self._keep(key, now, s) else held).append(s)
        if held:
            self.skipped += len(held)
            # Bound both row count and the cost of large variable-length attributes.
            cost = max(len(held), (wire_bytes + 1023) // 1024)
            self.before.append((now, key, held, cost))
            self.held += len(held)
            self.cost += cost
            self.expire(now)
        return details


def rollup(spans):
    groups = {}
    for s in spans:
        key = (
            s["session_id"],
            s["device_id"],
            s["agent_instance"],
            s["received_ms"] // 60000,
            identity(s),
            metric(s),
        )
        v = s["duration_ns"]
        n, total, peak = groups.get(key, (0, 0.0, 0))
        groups[key] = n + 1, total + v, max(peak, v)
    return groups


def aggregate(con, spans):
    return save_groups(con, rollup(spans))


def save_groups(con, groups):
    con.executemany(
        """INSERT INTO trace_minutes VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT DO UPDATE SET n=n+excluded.n,total_ns=total_ns+excluded.total_ns,
        peak_ns=max(peak_ns,excluded.peak_ns)""",
        (
            (*key[:4], json.dumps(key[4], separators=(",", ":")), key[5], *v)
            for key, v in groups.items()
        ),
    )
    return len(groups)


def trim(con, session, limit, count=None, minutes_due=True):
    if count is None:
        count = con.execute("SELECT count(*) FROM spans WHERE session=?", (session,)).fetchone()[0]
    excess = count - limit
    if excess > 0:
        deleted = con.execute(
            """DELETE FROM spans WHERE rowid IN (
         SELECT rowid FROM spans s WHERE session=? AND NOT EXISTS(
           SELECT 1 FROM trace_guards g WHERE g.session=s.session AND g.device=s.device
           AND g.instance=s.instance AND s.received_ms BETWEEN g.begin_ms AND g.end_ms)
         ORDER BY received_ms LIMIT ?)""",
            (session, min(excess, 4096)),
        ).rowcount
        count -= deleted
    if minutes_due:
        con.execute(
            """DELETE FROM trace_minutes WHERE rowid IN (
          SELECT rowid FROM trace_minutes WHERE session=? ORDER BY minute DESC LIMIT -1 OFFSET 24000)""",
            (session,),
        )
    return count


def minutes(con, args, limit=1000):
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
        for r in con.execute(sql + " ORDER BY minute DESC LIMIT ?", [*params, limit])
    ]
