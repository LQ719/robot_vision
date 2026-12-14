"""Receive allowlisted serialized DDS messages on the PC. A single worker owns both writers."""

import collections
import os
import shutil
import signal
import sqlite3
import threading
import time
from pathlib import Path

from .bags import verify
from .session import LATCHED, atomic, config, create


class Mailbox:
    def __init__(self, count, size):
        self.items = collections.deque()
        self.count, self.limit = count, size
        self.size = self.peak = 0
        self.cv = threading.Condition()
        self.closed = False

    def offer(self, item):
        n = len(item[-1])
        with self.cv:
            if self.closed or len(self.items) >= self.count or self.size + n > self.limit:
                return False
            self.items.append(item)
            self.size += n
            self.peak = max(self.peak, self.size)
            self.cv.notify()
            return True

    def take(self):
        with self.cv:
            self.cv.wait_for(lambda: self.items or self.closed, 0.25)
            if not self.items:
                return None
            item = self.items.popleft()
            self.size -= len(item[-1])
            return item

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()


class Recorder:
    def __init__(self, folder, settings, storage):
        import rosbag2_py

        self.bag = rosbag2_py
        self.folder, self.cfg, self.storage = folder, settings, storage
        b = settings["budgets"]
        self.q = Mailbox(int(b["queue_messages"]), int(b["queue_mib"] * 1048576))
        self.streams = {
            t["name"]: dict(
                role=k,
                received=0,
                written=0,
                dropped=0,
                budget_dropped=0,
                first_budget_drop_ns=None,
                last_budget_drop_ns=None,
                dds_reported_lost=0,
                first_drop_ns=None,
                last_drop_ns=None,
                first_rx_ns=None,
                last_rx_ns=None,
            )
            for k, t in settings["topics"].items()
        }
        self.graph = {}
        self.offers = {}
        self.clock_ns = None
        self.epoch = 0
        self.last_advance = None
        self.paused = False
        self.low_priority_paused = False
        self.events = collections.deque(maxlen=100)
        self.error = None
        self.reason = None
        self.writer_stop = None
        self.ready = threading.Event()
        self.worker = threading.Thread(target=self.write, name="rosbag-storage")
        self.event_file = (folder / "events.jsonl").open("x", encoding="utf8", buffering=1)
        self.actual_bytes = 0
        self.start = time.monotonic()
        self.cpu_prev = None
        self.pressure_since = None
        self.free_since = None
        self.control_pressure_until = 0

    def event(self, kind, **detail):
        import json

        e = dict(
            kind=kind, wall_ns=time.time_ns(), mono_ns=time.monotonic_ns(), epoch=self.epoch, **detail
        )
        self.events.append(e)
        self.event_file.write(json.dumps(e, ensure_ascii=False) + "\n")

    def receive(self, role, msg):
        spec = self.cfg["topics"][role]
        name = spec["name"]
        s = self.streams[name]
        wall = time.time_ns()
        mono = time.monotonic_ns()
        if role == "clock":
            from rclpy.serialization import deserialize_message
            from rosgraph_msgs.msg import Clock

            stamp = deserialize_message(msg, Clock).clock
            value = stamp.sec * 10**9 + stamp.nanosec
            if self.clock_ns is not None and value < self.clock_ns:
                self.epoch += 1
                self.event("clock_rewind", previous_ns=self.clock_ns, clock_ns=value)
            if self.clock_ns != value:
                if self.paused:
                    self.event("clock_resumed")
                    self.paused = False
                self.last_advance = mono
            self.clock_ns = value
        s["received"] += 1
        if s["first_rx_ns"] is None:
            s["first_rx_ns"] = wall
        s["last_rx_ns"] = wall
        low = spec["mode"] in ("full", "diagnostic")
        if (
            self.low_priority_paused
            and low
            or not self.q.offer(
                (
                    name,
                    spec["type"],
                    s["received"],
                    wall,
                    mono,
                    self.clock_ns,
                    self.epoch,
                    self.offers[name],
                    msg,
                )
            )
        ):
            s["dropped"] += 1
            s["last_drop_ns"] = wall
            if s["first_drop_ns"] is None:
                s["first_drop_ns"] = wall

    def write(self):
        writer = db = None
        try:
            b = self.cfg["budgets"]
            path = self.folder / "sensor_bag"
            writer = self.bag.SequentialWriter()
            writer.open(
                self.bag.StorageOptions(
                    uri=str(path),
                    storage_id=self.storage,
                    max_bagfile_size=int(b["segment_mib"] * 1048576),
                    max_bagfile_duration=int(b["segment_seconds"]),
                    max_cache_size=0,
                ),
                self.bag.ConverterOptions("", ""),
            )
            db = sqlite3.connect(self.folder / "arrival.sqlite")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "CREATE TABLE arrivals(topic TEXT,seq INTEGER,rx_ns INTEGER,mono_ns INTEGER,clock_ns INTEGER,epoch INTEGER,PRIMARY KEY(topic,seq))"
            )
            db.execute("CREATE INDEX arrival_time ON arrivals(topic,rx_ns)")
            known = set()
            pending = 0
            grant = 0
            last = time.monotonic()
            self.ready.set()
            while True:
                item = self.q.take()
                if item is not None:
                    name, typ, seq, wall, mono, clock, epoch, offers, raw = item
                    # Budget the serialized write plus SQLite/index growth. Hold space for
                    # final metadata; remeasure at least every few MiB and before large rows.
                    cost = len(raw) + (len(raw) // 8) + 1536
                    if cost > grant and not self.writer_stop:
                        reserved = 65536 + 4096 * len(self.streams)
                        quota = int(b["quota_mib"] * 1048576) - self.storage_bytes() - reserved
                        capacity = (
                            shutil.disk_usage(self.folder).free - int(b["free_mib"] * 1048576) - reserved
                        )
                        if cost > min(quota, capacity):
                            self.writer_stop = "session_quota" if quota < capacity else "disk_reserve"
                        grant = min(max(4 << 20, cost), quota, capacity)
                    if self.writer_stop:
                        stream = self.streams[name]
                        stream["budget_dropped"] += 1
                        stream["last_budget_drop_ns"] = wall
                        if stream["first_budget_drop_ns"] is None:
                            stream["first_budget_drop_ns"] = wall
                        continue
                    grant -= cost
                    if self.streams[name]["role"] == "decision":
                        import json
                        from rclpy.serialization import deserialize_message
                        from std_msgs.msg import String

                        try:
                            timing = json.loads(deserialize_message(raw, String).data)
                            budget = b.get("control_warning_ms", 75)
                            if timing.get("period_ms", 0) > budget or timing.get("work_ms", 0) > budget:
                                self.control_pressure_until = time.monotonic() + 2.5
                        except (ValueError, TypeError, AttributeError):
                            pass
                    if name not in known:
                        writer.create_topic(self.bag.TopicMetadata(name, typ, "cdr", offers))
                        known.add(name)
                    writer.write(name, raw, wall)
                    db.execute(
                        "INSERT INTO arrivals VALUES(?,?,?,?,?,?)", (name, seq, wall, mono, clock, epoch)
                    )
                    self.streams[name]["written"] += 1
                    pending += 1
                if pending and (pending >= 64 or time.monotonic() - last >= 0.5 or item is None):
                    db.commit()
                    pending = 0
                    last = time.monotonic()
                if item is None and self.q.closed:
                    break
            db.commit()
        except Exception as exc:
            self.error = str(exc)
        finally:
            self.ready.set()
            if db:
                db.close()
            if writer:
                try:
                    writer.close()
                except Exception as exc:
                    self.error = str(exc)

    def discover(self, node, subs):
        import yaml
        from rclpy.qos import (
            QoSProfile,
            ReliabilityPolicy as R,
            DurabilityPolicy as D,
            qos_check_compatible,
            QoSCompatibility,
        )
        from rclpy.qos_event import SubscriptionEventCallbacks
        from rosidl_runtime_py.utilities import get_message

        for role, t in self.cfg["topics"].items():
            n = t["name"]
            pubs = node.get_publishers_info_by_topic(n)
            reliable = t.get("reliability") == "reliable" or (
                role in LATCHED and all(p.qos_profile.reliability == R.RELIABLE for p in pubs)
            )
            qos = QoSProfile(
                depth=8,
                reliability=R.RELIABLE if reliable else R.BEST_EFFORT,
                durability=D.TRANSIENT_LOCAL
                if role in LATCHED or t.get("durability") == "transient_local"
                else D.VOLATILE,
            )
            source = [
                dict(
                    node=p.node_namespace.rstrip("/") + "/" + p.node_name,
                    type=p.topic_type,
                    reliability=p.qos_profile.reliability.name,
                    durability=p.qos_profile.durability.name,
                    depth=p.qos_profile.depth,
                )
                for p in pubs
            ]
            expert_guard = role in ("requested", "guarded") and any(
                "patrol" in n.lower() for n, _ in node.get_node_names_and_namespaces()
            )
            state = "ready" if pubs else "undiscovered"
            if expert_guard:
                state = "protected_graph"
            elif pubs and any(p.topic_type != t["type"] for p in pubs):
                state = "type_mismatch"
            elif pubs and any(
                qos_check_compatible(p.qos_profile, qos)[0] == QoSCompatibility.ERROR for p in pubs
            ):
                state = "qos_mismatch"
            info = dict(
                state=state,
                publishers=source,
                type=t["type"],
                requested=[qos.reliability.name, qos.durability.name],
            )
            previous = self.graph.get(n, {})
            if n in subs and previous.get("requested") != info["requested"]:
                node.destroy_subscription(subs.pop(n))
            if self.graph.get(n) != info:
                self.graph[n] = info
                self.event("discovery", topic=n, state=state)
                if previous.get("state") == "ready" and state == "undiscovered":
                    self.event("publisher_disconnected", topic=n)
            if state != "ready":
                if n in subs:
                    node.destroy_subscription(subs.pop(n))
                continue
            if n in subs:
                continue
            # Rosbag2's QoS metadata uses the rmw numeric policy values and Duration maps.
            policies = []
            for p in pubs:
                q = p.qos_profile

                def dur(d):
                    return dict(sec=d.nanoseconds // 10**9, nsec=d.nanoseconds % 10**9)

                policies.append(
                    dict(
                        history=int(q.history),
                        depth=q.depth,
                        reliability=int(q.reliability),
                        durability=int(q.durability),
                        deadline=dur(q.deadline),
                        lifespan=dur(q.lifespan),
                        liveliness=int(q.liveliness),
                        liveliness_lease_duration=dur(q.liveliness_lease_duration),
                        avoid_ros_namespace_conventions=q.avoid_ros_namespace_conventions,
                    )
                )
            self.offers[n] = yaml.safe_dump(policies)

            def lost(e, topic=n):
                self.streams[topic]["dds_reported_lost"] += e.total_count_change
                self.event("dds_message_lost", topic=topic, count=e.total_count_change)

            try:
                subs[n] = node.create_subscription(
                    get_message(t["type"]),
                    n,
                    lambda raw, k=role: self.receive(k, raw),
                    qos,
                    raw=True,
                    event_callbacks=SubscriptionEventCallbacks(message_lost=lost),
                )
            except (ImportError, AttributeError, RuntimeError) as exc:
                self.graph[n]["state"] = "unavailable"
                self.graph[n]["reason"] = str(exc)

    def storage_bytes(self):
        total = 0
        for p in [
            *self.folder.glob("arrival.sqlite*"),
            self.folder / "events.jsonl",
            *(self.folder / "sensor_bag").glob("*"),
        ]:
            try:
                total += p.stat().st_size
            except FileNotFoundError:
                continue
        return total

    def budgets(self):
        b = self.cfg["budgets"]
        self.actual_bytes = self.storage_bytes()
        free = shutil.disk_usage(self.folder).free
        if free < b["free_mib"] * 1048576:
            return "disk_reserve"
        if self.actual_bytes >= b["quota_mib"] * 1048576:
            return "session_quota"
        fields = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
        idle = fields[3] + fields[4]
        total = sum(fields)
        cpu = None
        if self.cpu_prev and total > self.cpu_prev[0]:
            cpu = 100 * (1 - (idle - self.cpu_prev[1]) / (total - self.cpu_prev[0]))
        self.cpu_prev = total, idle
        now = time.monotonic()
        with open("/proc/meminfo") as mem:
            available = next(
                (int(line.split()[1]) * 1024 for line in mem if line.startswith("MemAvailable:")), None
            )
        if available is not None and available < max(32 * 1048576, self.q.limit * 2):
            return "low_memory"
        control_pressure = now < self.control_pressure_until
        pressure = (
            (cpu is not None and cpu >= b["cpu_high_pct"])
            or self.q.size > 0.7 * self.q.limit
            or control_pressure
        )
        recovered = (
            (cpu is None or cpu < b["cpu_low_pct"])
            and self.q.size < 0.25 * self.q.limit
            and not control_pressure
        )
        self.pressure_since = (self.pressure_since or now) if pressure else None
        self.free_since = (self.free_since or now) if recovered else None
        if not self.low_priority_paused and self.pressure_since and now - self.pressure_since >= 2:
            self.low_priority_paused = True
            self.event(
                "shed_low_priority", cpu=cpu, queue_bytes=self.q.size, control_pressure=control_pressure
            )
        if self.low_priority_paused and self.free_since and now - self.free_since >= 5:
            self.low_priority_paused = False
            self.event("restore_low_priority", cpu=cpu)
        return None

    def status(self, state):
        if self.last_advance and time.monotonic_ns() - self.last_advance > 10**9 and not self.paused:
            self.paused = True
            self.event("clock_stalled")
        atomic(
            self.folder / "recording.json",
            dict(
                state=state,
                reason=self.reason or self.error,
                elapsed_s=round(time.monotonic() - self.start, 3),
                bytes=self.actual_bytes,
                streams=self.streams,
                graph=self.graph,
                queue_bytes=self.q.size,
                queue_peak_bytes=self.q.peak,
                events=list(self.events),
                clock_epoch=self.epoch,
                low_priority_paused=self.low_priority_paused,
                end_to_end_loss_rate=None,
                updated_ns=time.time_ns(),
            ),
        )


def record(args):
    if args.mode == "off":
        return {"state": "off"}
    import rclpy
    import rosbag2_py as bag
    from rclpy.signals import SignalHandlerOptions

    settings = config(args.config, args.environment, args.mode, args.control_topics)
    if args.storage not in bag.get_registered_writers():
        raise ValueError("storage plugin not installed: " + args.storage)
    for name in ("free_mib", "quota_mib", "segment_mib", "segment_seconds"):
        v = getattr(args, name, None)
        if v is not None:
            if v <= 0:
                raise ValueError(name + " must be positive")
            settings["budgets"][name] = v
    os.umask(0o077)
    folder, m = create(args, settings)
    import fcntl

    lock = (folder / "writer.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    rec = Recorder(folder, settings, args.storage)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    node = None
    try:
        shortage = rec.budgets()
        if shortage:
            raise OSError(shortage)
        rec.worker.start()
        rec.ready.wait()
        if rec.error:
            raise OSError(rec.error)
        rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node("robotscope_bag", enable_rosout=False, start_parameter_services=False)
        m["state"] = "recording"
        atomic(folder / "manifest.json", m)
        print(str(folder), flush=True)
        if getattr(args, "ready_fd", None) is not None:
            with os.fdopen(args.ready_fd, "wb") as ready:
                ready.write(b"1")
        subs = {}
        next_check = 0
        while not stop.is_set() and not rec.error and not rec.writer_stop:
            if args.duration and time.monotonic() - rec.start >= args.duration:
                break
            if time.monotonic() >= next_check:
                rec.discover(node, subs)
                rec.reason = rec.budgets()
                rec.status("recording")
                if rec.reason:
                    break
                next_check = time.monotonic() + 0.5
            rclpy.spin_once(node, timeout_sec=0.05)
    except BaseException as e:
        rec.error = str(e) or type(e).__name__
    finally:
        if node:
            node.destroy_node()
            rclpy.try_shutdown()
        rec.q.close()
        if rec.worker.ident is not None:
            rec.worker.join()
        rec.reason = rec.writer_stop or rec.reason or ("error" if rec.error else "operator_or_duration")
        rec.actual_bytes = rec.storage_bytes()
        m.update(state="failed" if rec.error else "stopped", end_ns=time.time_ns(), reason=rec.reason)
        try:
            rec.status(m["state"])
            if not rec.error:
                report = verify(folder)
                if not report["ok"]:
                    raise ValueError(str(report["errors"]))
                from .faults import detect

                detect(folder, **settings["fault_window"])
            if rec.error:
                raise RuntimeError(rec.error)
        except Exception as e:
            m.update(state="failed", error=str(e))
            raise
        finally:
            atomic(folder / "manifest.json", m)
            rec.event_file.close()
            lock.close()
    return m
