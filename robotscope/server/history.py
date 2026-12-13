import collections
import traces
import retention
import fcntl
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile_settings(session TEXT PRIMARY KEY REFERENCES sessions ON DELETE CASCADE, settings TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, started_ms INTEGER NOT NULL, ended_ms INTEGER, state TEXT NOT NULL, reason TEXT);
CREATE TABLE IF NOT EXISTS devices (
 session TEXT REFERENCES sessions ON DELETE CASCADE, device TEXT, instance TEXT, metadata TEXT,
 PRIMARY KEY(session,device,instance));
CREATE TABLE IF NOT EXISTS records (
 session TEXT REFERENCES sessions ON DELETE CASCADE, id INTEGER, device TEXT, instance TEXT,
 received_ms INTEGER, kind TEXT, seq INTEGER, payload TEXT NOT NULL, PRIMARY KEY(session,id));
CREATE INDEX IF NOT EXISTS record_lookup ON records(session,device,received_ms,id);
CREATE INDEX IF NOT EXISTS record_instance_time ON records(session,device,instance,kind,received_ms,id,seq);
CREATE INDEX IF NOT EXISTS record_time ON records(session,received_ms,id);
CREATE TABLE IF NOT EXISTS events (
 session TEXT, id INTEGER, ordinal INTEGER, device TEXT, at_ms INTEGER, level TEXT, type TEXT, pid INTEGER,
 detail TEXT, PRIMARY KEY(session,id,ordinal), FOREIGN KEY(session,id) REFERENCES records ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS event_lookup ON events(session,device,level,at_ms);
CREATE TABLE IF NOT EXISTS incidents (
 incident_id TEXT PRIMARY KEY, session TEXT REFERENCES sessions ON DELETE CASCADE, device TEXT, instance TEXT,
 first_id INTEGER, last_trigger_id INTEGER, at_ms INTEGER, state TEXT, triggers TEXT);
CREATE TABLE IF NOT EXISTS incident_records (
 incident_id TEXT REFERENCES incidents ON DELETE CASCADE, session TEXT, id INTEGER, PRIMARY KEY(incident_id,id),
 FOREIGN KEY(session,id) REFERENCES records ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS artifacts (
 session TEXT REFERENCES sessions ON DELETE CASCADE, device TEXT, at_ms INTEGER, tool TEXT, path TEXT,
 incident_id TEXT REFERENCES incidents ON DELETE SET NULL);
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def wall_ms():
    return time.time_ns() // 1_000_000


def read_db(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    return con


class Mailbox:
    """One writer queue. Byte and entry limits also bound backlog under persistent I/O errors."""

    def __init__(self, capacity=256, byte_limit=12 << 20):
        self.capacity, self.byte_limit = capacity, byte_limit
        self.items = collections.deque()
        self.total = self.drops = 0
        self.cv = threading.Condition()

    def put(self, item, size):
        with self.cv:
            if size > self.byte_limit:
                self.drops += 1
                return
            while self.items and (
                len(self.items) >= self.capacity or self.total + size > self.byte_limit
            ):
                self.total -= self.items.popleft()[0]
                self.drops += 1
            self.items.append((size, item))
            self.total += size
            self.cv.notify()

    def batch(self, wait=0.20):
        with self.cv:
            if not self.items:
                self.cv.wait(wait)
            result = []
            while self.items and len(result) < 16:
                size, item = self.items.popleft()
                self.total -= size
                result.append(item)
            return result

    def stats(self):
        with self.cv:
            return len(self.items), self.drops


class Writer(threading.Thread):
    def __init__(self, path, session, started, max_mib=256, keep=20, incidents=128, profile=None):
        self.profile = profile
        self.sampled_out = 0
        self.max_spans = (profile or {}).get("max_spans", min(80000, max(256, max_mib * 300)))
        self.new_spans = 0
        super().__init__(name="sqlite-writer")
        self.path, self.session, self.started = Path(path), session, started
        self.limit, self.keep, self.incident_limit = max_mib * (1 << 20), keep, incidents
        self.inbox = Mailbox()
        self.tracebox = Mailbox(64, 4 << 20)
        self.trace_status = {}
        self.stopping = threading.Event()
        self.lockfile = None
        self.state, self.error = "INIT", None
        self.commits = self.rows = self.lost = 0
        self.write_ms = None
        self.reason = "signal"
        self._session_created = False

    def open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.lockfile is None:
            handle = open(str(self.path) + ".writer.lock", "a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                raise RuntimeError("database already has a live writer")
            self.lockfile = handle
        con = sqlite3.connect(self.path, timeout=0.25)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA auto_vacuum=INCREMENTAL")
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=FULL")
            con.execute("PRAGMA wal_autocheckpoint=128")
            con.execute("PRAGMA journal_size_limit=524288")
            con.executescript(SCHEMA + traces.SCHEMA + retention.SCHEMA)
            pagesize = con.execute("PRAGMA page_size").fetchone()[0]
            con.execute(f"PRAGMA max_page_count={max(1, self.limit * 3 // 4 // pagesize)}")
            if not self._session_created:
                with con:
                    # The exclusive OS writer lock guarantees other RUNNING sessions have lost their writer.
                    con.execute("""UPDATE incidents SET state='interrupted' WHERE state='open'""")
                    con.execute("""UPDATE sessions SET state='interrupted',reason='previous writer ended',
                        ended_ms=coalesce((SELECT max(received_ms) FROM records WHERE session=sessions.id),started_ms)
                        WHERE state='running'""")
                    con.execute(
                        "INSERT INTO sessions VALUES(?,?,NULL,'running',NULL)",
                        (self.session, self.started),
                    )
                    if self.profile:
                        con.execute(
                            "INSERT INTO profile_settings VALUES(?,?)",
                            (self.session, json.dumps(self.profile)),
                        )
                    con.execute(
                        """DELETE FROM sessions WHERE id IN
                        (SELECT id FROM sessions WHERE id<>? ORDER BY started_ms DESC LIMIT -1 OFFSET ?)""",
                        (self.session, self.keep - 1),
                    )
                self._session_created = True
            return con
        except BaseException:
            con.close()
            raise

    def usage(self):
        return sum(
            p.stat().st_size for p in (self.path, Path(str(self.path) + "-wal")) if p.exists()
        )

    def reserve(self, con):
        if self.usage() < self.limit * 0.69:
            return
        oldest = con.execute(
            "SELECT id FROM sessions WHERE id<>? ORDER BY started_ms LIMIT 1", (self.session,)
        ).fetchone()
        if oldest:
            with con:
                con.execute("DELETE FROM sessions WHERE id=?", oldest)
            con.execute("PRAGMA incremental_vacuum(1024)")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if self.usage() >= self.limit * 0.9:
            raise OSError("history quota reached")

    def change(self, con, change, r):
        op, ident, *args = change
        if op == "open":
            con.execute(
                "INSERT INTO incidents VALUES(?,?,?,?,?,?,?,'open',?)",
                (
                    ident,
                    self.session,
                    r["device"],
                    r["instance"],
                    args[0],
                    args[0],
                    r["received_ms"],
                    encode(args[1]),
                ),
            )
            con.execute(
                """DELETE FROM incidents WHERE incident_id IN (SELECT incident_id FROM incidents
                WHERE session=? AND state<>'open' ORDER BY at_ms LIMIT
                (SELECT max(0,count(*)-?) FROM incidents WHERE session=?))""",
                (self.session, self.incident_limit, self.session),
            )
            bounds = r.get("window_config_ms") or {}
            con.execute(
                "INSERT INTO trace_guards VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.session,
                    r["device"],
                    r["instance"],
                    r["received_ms"] - bounds.get("pre", 0),
                    r["received_ms"] + bounds.get("post", 0),
                ),
            )
        elif op == "merge":
            con.execute(
                "UPDATE trace_guards SET end_ms=max(end_ms,?) WHERE incident=?",
                (r["received_ms"] + (r.get("window_config_ms") or {}).get("post", 0), ident),
            )
            # Keep the first trigger details. Every later event remains in the indexed timeline.
            con.execute(
                "UPDATE incidents SET last_trigger_id=? WHERE incident_id=?", (args[0], ident)
            )
        elif op == "include":
            con.execute(
                """INSERT OR IGNORE INTO incident_records
                SELECT ?,?,? WHERE EXISTS(SELECT 1 FROM records WHERE session=? AND id=?)
                AND EXISTS(SELECT 1 FROM incidents WHERE incident_id=?)""",
                (ident, self.session, args[0], self.session, args[0], ident),
            )
        else:
            con.execute("UPDATE incidents SET state=? WHERE incident_id=?", (args[0], ident))

    def persist(self, con, item):
        r, payload, changes = item
        if r is None and payload:
            details, unique = payload
            traces.persist(con, details)
            retention.aggregate(con, unique)
            self.new_spans += len(unique)
            if self.new_spans >= min(self.max_spans, 1024):
                retention.trim(con, self.session, self.max_spans)
                self.new_spans = 0
            return
        if r:
            sid, dev, inst = self.session, r["device"], r["instance"]
            meta = r.get("metadata") or r.get("data", {}).get("metadata")
            if meta:
                con.execute(
                    "INSERT OR IGNORE INTO devices VALUES(?,?,?,?)", (sid, dev, inst, encode(meta))
                )
            con.execute(
                "INSERT INTO records VALUES(?,?,?,?,?,?,?,?)",
                (sid, r["id"], dev, inst, r["received_ms"], r["kind"], r.get("seq"), payload),
            )
            con.executemany(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    (
                        sid,
                        r["id"],
                        i,
                        dev,
                        r["received_ms"],
                        e["level"],
                        e["type"],
                        e.get("pid"),
                        e["detail"],
                    )
                    for i, e in enumerate(r["events"])
                ),
            )
        for change in changes:
            self.change(con, change, r)

    def run(self):
        con = None
        pending = []
        until = None
        try:
            while True:
                if self.stopping.is_set() and until is None:
                    until = time.monotonic() + 3
                if until and time.monotonic() > until:
                    self.lost += len(pending) + self.inbox.stats()[0] + self.tracebox.stats()[0]
                    break
                try:
                    if con is None:
                        con = self.open()
                    if not pending:
                        pending = self.inbox.batch(0 if until else 0.10)
                        pending.extend(self.tracebox.batch(0))
                    if pending:
                        self.reserve(con)
                        start = time.monotonic()
                        with con:
                            for item in pending:
                                self.persist(con, item)
                        self.write_ms = round((time.monotonic() - start) * 1000, 3)
                        self.commits += 1
                        self.rows += sum(bool(item[0]) for item in pending)
                        pending.clear()
                    self.state, self.error = "RUNNING", None
                    if until and not self.inbox.stats()[0] and not self.tracebox.stats()[0]:
                        break
                except (OSError, sqlite3.Error, RuntimeError) as e:
                    self.state, self.error = "DEGRADED", str(e)
                    if con:
                        con.close()
                        con = None
                    time.sleep(0.25)
            if con:
                with con:
                    con.execute(
                        "UPDATE sessions SET ended_ms=?,state='stopped',reason=? WHERE id=?",
                        (wall_ms(), self.reason, self.session),
                    )
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except (sqlite3.Error, OSError) as e:
            self.error = str(e)
        finally:
            if con:
                con.close()
            if self.lockfile:
                self.lockfile.close()
            self.state = "DEGRADED" if self.error else "STOPPED"

    def status(self):
        depth, dropped = self.inbox.stats()
        return dict(
            state=self.state,
            error=self.error,
            queue_depth=depth,
            dropped=dropped,
            unflushed=self.lost,
            commits=self.commits,
            records=self.rows,
            last_write_ms=self.write_ms,
            trace_sampled_out=self.sampled_out,
            trace_queue=self.tracebox.stats()[0],
            trace_batches_lost=self.tracebox.stats()[1],
            trace=self.trace_status,
        )
