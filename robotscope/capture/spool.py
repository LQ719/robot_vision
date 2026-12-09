"""Critical-record outbox. SQLite commits on the sidecar and PC, SSH supplies authentication."""

import collections
import hashlib
import json
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path
from .session import atomic, config, identifier, read

ROLES = ("decision", "decision_scan", "status", "vision_status", "rosout", "spool_health")
MAX_SEGMENT = 262144


def encoded(val):
    return json.dumps(val, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def checksum(data):
    return hashlib.sha256(data).hexdigest()


class Outbox:
    """One writer owns the spool. A second connection transfers immutable committed segments."""

    def __init__(self, path, robot, session, limit=32 << 20, count=256, age=86400):
        if limit < 1024 or count < 1 or age <= 0:
            raise ValueError("invalid spool budget")
        self.path = Path(path) / identifier(robot) / identifier(session) / "outbox.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.robot = robot
        self.session = session
        self.limit, self.count, self.age = limit, count, age
        self.db = sqlite3.connect(self.path, timeout=3)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""CREATE TABLE IF NOT EXISTS streams(name TEXT PRIMARY KEY,next INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS pending(id INTEGER PRIMARY KEY AUTOINCREMENT,stream TEXT,first INTEGER,last INTEGER,
         created INTEGER,sha TEXT,body BLOB);
        CREATE TABLE IF NOT EXISTS losses(stream TEXT PRIMARY KEY,n INTEGER,first INTEGER,last INTEGER,first_ns INTEGER,last_ns INTEGER);
        CREATE TABLE IF NOT EXISTS sent(id INTEGER PRIMARY KEY CHECK(id=1),n INTEGER DEFAULT 0,bytes INTEGER DEFAULT 0);""")

    def close(self):
        self.db.close()

    def loss(self, stream, first, last, ts):
        self.db.execute(
            """INSERT INTO losses VALUES(?,?,?,?,?,?) ON CONFLICT(stream) DO UPDATE SET
           n=n+excluded.n,first=min(first,excluded.first),last=max(last,excluded.last),last_ns=excluded.last_ns""",
            (stream, last - first + 1, first, last, ts, ts),
        )

    def reserve(self, stream, n):
        if stream not in ROLES:
            raise ValueError("unknown critical stream")
        row = self.db.execute("SELECT next FROM streams WHERE name=?", (stream,)).fetchone()
        start = row[0] if row else 1
        self.db.execute("INSERT OR REPLACE INTO streams VALUES(?,?)", (stream, start + n))
        return start

    def discard(self, stream, n, ts):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            start = self.reserve(stream, n)
            self.loss(stream, start, start + n - 1, ts)

    def trim(self, now, extra=0):
        rows = self.db.execute(
            "SELECT id,stream,first,last,created,length(body) FROM pending ORDER BY id"
        ).fetchall()
        total = sum(r[-1] for r in rows) + extra
        count = len(rows) + bool(extra)
        for key, s, a, b, t, size in rows:
            if total <= self.limit and count <= self.count and now - t < self.age * 1e9:
                break
            self.loss(s, a, b, now)
            self.db.execute("DELETE FROM pending WHERE id=?", (key,))
            total -= size
            count -= 1

    def append(self, stream, records):
        if not records:
            return
        now = time.time_ns()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            start = self.reserve(stream, len(records))
            last = start + len(records) - 1
            body = encoded(
                dict(
                    version=1,
                    robot=self.robot,
                    session=self.session,
                    stream=stream,
                    first=start,
                    records=records,
                )
            )
            if len(body) > min(MAX_SEGMENT, self.limit):
                self.loss(stream, start, last, now)
                return
            self.trim(now, len(body))
            self.db.execute(
                "INSERT INTO pending(stream,first,last,created,sha,body) VALUES(?,?,?,?,?,?)",
                (stream, start, last, now, checksum(body), body),
            )

    def first(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.trim(time.time_ns())
        return self.db.execute("SELECT id,sha,body FROM pending ORDER BY id LIMIT 1").fetchone()

    def ack(self, key, sha):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT length(body),last-first+1 FROM pending WHERE id=? AND sha=?", (key, sha)
            ).fetchone()
            if row:
                self.db.execute("DELETE FROM pending WHERE id=?", (key,))
                self.db.execute(
                    "INSERT INTO sent VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET n=n+excluded.n,bytes=bytes+excluded.bytes",
                    (row[1], row[0]),
                )

    def status(self):
        size = self.db.execute(
            "SELECT count(*),coalesce(sum(length(body)),0),coalesce(sum(last-first+1),0) FROM pending"
        ).fetchone()
        sent = self.db.execute("SELECT n,bytes FROM sent").fetchone() or (0, 0)
        return dict(
            robot=self.robot,
            session=self.session,
            segments=size[0],
            bytes=size[1],
            pending=size[2],
            acked=sent[0],
            acked_bytes=sent[1],
            losses=[
                dict(stream=s, count=n, first_seq=a, last_seq=b, first_ns=t, last_ns=u)
                for s, n, a, b, t, u in self.db.execute("SELECT * FROM losses")
            ],
        )


def ingest(root, body, sha):
    if not 0 < len(body) <= MAX_SEGMENT or checksum(body) != sha:
        raise ValueError("segment checksum or length mismatch")
    data = json.loads(body)
    robot = identifier(data["robot"])
    session = identifier(data["session"])
    stream = data["stream"]
    if (
        data.get("version") != 1
        or stream not in ROLES
        or type(data["first"]) is not int
        or data["first"] < 1
        or not 1 <= len(data["records"]) <= 256
    ):
        raise ValueError("invalid segment")
    folder = Path(root) / robot / session
    m = read(folder / "manifest.json")
    if (m["robot"], m["session"]) != (robot, session):
        raise ValueError("session identity mismatch")
    folder = folder / "telemetry"
    folder.mkdir(exist_ok=True)
    with closing(sqlite3.connect(folder / "backfill.sqlite", timeout=10)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript("""CREATE TABLE IF NOT EXISTS records(robot TEXT,session TEXT,stream TEXT,seq INTEGER,
            board_rx_ns INTEGER,board_mono_ns INTEGER,data TEXT,hash TEXT, PRIMARY KEY(robot,session,stream,seq));
            CREATE TABLE IF NOT EXISTS receipts(sha TEXT PRIMARY KEY,at_ns INTEGER);""")
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM receipts WHERE sha=?", (sha,)).fetchone():
                for i, r in enumerate(data["records"], data["first"]):
                    if (
                        type(r["wall_ns"]) is not int
                        or type(r["mono_ns"]) is not int
                        or not isinstance(r["data"], str)
                    ):
                        raise ValueError("invalid record")
                    key = (robot, session, stream, i)
                    h = checksum(encoded(r))
                    prior = db.execute(
                        "SELECT hash FROM records WHERE robot=? AND session=? AND stream=? AND seq=?",
                        key,
                    ).fetchone()
                    if prior and prior[0] != h:
                        raise ValueError("sequence identity conflict")
                    db.execute(
                        "INSERT OR IGNORE INTO records VALUES(?,?,?,?,?,?,?,?)",
                        (*key, r["wall_ns"], r["mono_ns"], r["data"], h),
                    )
                db.execute("INSERT OR IGNORE INTO receipts VALUES(?,?)", (sha, time.time_ns()))
    return dict(ack=sha, records=len(data["records"]))


def transfer(opts, box, stop, state):
    wait = 0.25
    while not stop.is_set():
        try:
            row = box.first()
            if row is None:
                stop.wait(0.5)
                continue
            key, sha, body = row
            # Rate-limit the whole segment including retries. Only one bounded batch may be in flight.
            if stop.wait(len(body) / (1024 * opts.kib_s)):
                break
            if opts.peer:
                command = shlex.join(
                    [
                        opts.remote_tool,
                        "collection",
                        "ingest",
                        "--root",
                        str(opts.destination),
                        "--sha",
                        sha,
                    ]
                )
                proc = subprocess.run(
                    [
                        "ssh",
                        "-oBatchMode=yes",
                        "-oConnectTimeout=3",
                        "-oControlMaster=auto",
                        "-oControlPersist=20",
                        "-oControlPath=" + opts.ssh_socket,
                        opts.peer,
                        command,
                    ],
                    input=body,
                    capture_output=True,
                    timeout=8,
                )
                if proc.returncode:
                    raise OSError("ssh exit " + str(proc.returncode))
                result = json.loads(proc.stdout)
            else:
                result = ingest(opts.destination, body, sha)
            if result.get("ack") != sha:
                raise ValueError("missing matching receipt")
            box.ack(key, sha)
            wait = 0.25
            state.update(connection="online", last_ack_ns=time.time_ns(), error=None)
        except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
            state.update(connection="retry", error=str(exc), retries=state["retries"] + 1)
            stop.wait(wait)
            wait = min(wait * 2, 15)


def run(opts):
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from rclpy.qos import qos_profile_sensor_data
    from rosidl_runtime_py.utilities import get_message

    if opts.peer and (not opts.destination or not re.fullmatch(r"[a-zA-Z0-9_][\w.@:-]*", opts.peer)):
        raise ValueError("invalid SSH destination")
    if opts.kib_s <= 0:
        raise ValueError("positive upload rate required")
    os.umask(0o077)
    os.nice(5)
    cfg = config(opts.config, opts.environment, "diagnostic")

    def connect():
        return Outbox(
            opts.root, opts.robot, opts.session, opts.mib * 1048576, opts.segments, opts.hours * 3600
        )

    box = connect()
    import fcntl

    lock = box.path.with_suffix(".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stop = threading.Event()
    state = dict(connection="offline", retries=0)

    def uploader():
        import tempfile

        peer = connect()
        try:
            with tempfile.TemporaryDirectory(prefix="robotscope-ssh-") as tmp:
                opts.ssh_socket = tmp + "/master"
                try:
                    transfer(opts, peer, stop, state)
                finally:
                    if opts.peer and Path(opts.ssh_socket).exists():
                        subprocess.run(
                            ["ssh", "-S", opts.ssh_socket, "-O", "exit", opts.peer],
                            capture_output=True,
                            timeout=3,
                        )
        finally:
            peer.close()

    worker = threading.Thread(target=uploader, daemon=True)
    buffers = collections.defaultdict(list)
    sizes = collections.Counter()
    last = time.monotonic()
    health_due = last

    def flush(role):
        if buffers[role]:
            box.append(role, buffers[role])
            buffers[role] = []
            sizes[role] = 0

    def receive(role, msg):
        if role == "rosout":
            if msg.level < 40:
                return
            data = json.dumps(
                dict(level=int(msg.level), node=msg.name, message=msg.msg), ensure_ascii=False
            )
        else:
            data = msg.data
        size = len(data.encode()) + 128
        if size > MAX_SEGMENT // 2:
            box.discard(role, 1, time.time_ns())
            return
        if sizes[role] + size > 65536 or len(buffers[role]) >= 64:
            flush(role)
        buffers[role].append(dict(wall_ns=time.time_ns(), mono_ns=time.monotonic_ns(), data=data))
        sizes[role] += size

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    try:
        rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node(
            "robotscope_critical_spool", enable_rosout=False, start_parameter_services=False
        )
        for role in ROLES:
            if role not in cfg["topics"]:
                continue
            spec = cfg["topics"][role]
            node.create_subscription(
                get_message(spec["type"]),
                spec["name"],
                lambda m, k=role: receive(k, m),
                qos_profile_sensor_data,
            )
        if opts.destination:
            worker.start()
        while not stop.is_set():
            rclpy.spin_once(node, timeout_sec=0.1)
            if time.monotonic() - last >= 0.5:
                for k in list(buffers):
                    flush(k)
                with box.db:
                    box.db.execute("BEGIN IMMEDIATE")
                    box.trim(time.time_ns())
                health = dict(box.status(), **state)
                atomic(box.path.with_suffix(".json"), health)
                last = time.monotonic()
                if opts.destination and last >= health_due:
                    box.append(
                        "spool_health",
                        [
                            dict(
                                wall_ns=time.time_ns(),
                                mono_ns=time.monotonic_ns(),
                                data=encoded(health).decode(),
                            )
                        ],
                    )
                    health_due = last + 5
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join(10)
        for k in list(buffers):
            flush(k)
        result = dict(box.status(), **state)
        atomic(box.path.with_suffix(".json"), result)
        box.close()
        lock.close()
        rclpy.try_shutdown()
    return result
