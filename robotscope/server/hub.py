import collections
import threading
import time
from history import encode
from recorder import Recorder


class Hub:
    def __init__(self, writer, pre, post):
        self.writer = writer
        self.recorder = Recorder(pre, post)
        self.cv = threading.Condition()
        self.recent = collections.deque()
        self.bytes = self.index = 0
        self.instances = collections.OrderedDict()
        self.done = False

    def ingest(self, record):
        key = record["device"], record["instance"]
        with self.cv:
            state = self.instances.setdefault(
                key, {"seq": 0, "ros_id": None, "ros_n": 0, "lost_at": None}
            )
            self.instances.move_to_end(key)
            if len(self.instances) > 128:
                self.instances.popitem(last=False)
            events = []

            def log(kind, level, detail):
                events.append(dict(type=kind, level=level, detail=detail, pid=None))

            now = record["receiver_mono_ms"]
            kind = record["kind"]
            if kind == "sample":
                data = record["data"]
                seq = record["seq"]
                if seq <= state["seq"]:
                    log(
                        "sequence_duplicate" if seq == state["seq"] else "sequence_out_of_order",
                        "WARN",
                        f"received {seq}, highest {state['seq']}",
                    )
                elif seq > state["seq"] + 1:
                    log(
                        "sequence_gap",
                        "WARN",
                        f"missing {seq - state['seq'] - 1} application samples",
                    )
                state["seq"] = max(seq, state["seq"])
                for e in (data.get("events") or [])[:256]:
                    if isinstance(e, dict) and all(
                        isinstance(e.get(k), str) for k in ("type", "level", "detail")
                    ):
                        events.append(
                            dict(
                                **(
                                    {"critical": e["critical"]}
                                    if isinstance(e.get("critical"), bool)
                                    else {}
                                ),
                                type=e["type"][:80],
                                level=e["level"][:12],
                                detail=e["detail"][:1000],
                                pid=e.get("pid") if isinstance(e.get("pid"), int) else None,
                            )
                        )
                ros = data.get("ros") or {}
                if ros.get("available") and ros.get("adapter_id"):
                    if state["ros_id"] != ros["adapter_id"]:
                        state.update(ros_id=ros["adapter_id"], ros_n=0)
                    for e in ros.get("events", [])[:64]:
                        if e["n"] > state["ros_n"]:
                            events.append(
                                dict(
                                    type=e["type"],
                                    level=e["level"],
                                    detail=e["detail"],
                                    source_ms=e.get("wall_ms"),
                                    pid=None,
                                )
                            )
                            state["ros_n"] = e["n"]
                prev = state.get("sample_ms")
                if prev is not None and now > prev:
                    record["payload_Bps"] = record["wire_bytes"] * 1000 / (now - prev)
                state["sample_ms"] = now
            elif kind == "disconnected":
                state["lost_at"] = now
                log("link_lost", "WARN", record["reason"])
            elif kind == "connected":
                log("agent_connected", "INFO", key[0])
                if state["lost_at"] is not None:
                    log(
                        "link_restored",
                        "INFO",
                        f"{now - state['lost_at']} ms since disconnect observed",
                    )
                    state["lost_at"] = None
            elif kind == "stopped":
                log("agent_stopped", "INFO", "agent sent BYE")
            self.index += 1
            record.update(id=self.index, session=self.writer.session, events=events)
            if events:
                record["window_config_ms"] = {"pre": self.recorder.pre, "post": self.recorder.post}
            payload = encode(record)
            size = len(payload.encode())
            self.recent.append((self.index, payload, size))
            self.bytes += size
            while len(self.recent) > 256 or self.bytes > 8 << 20:
                self.bytes -= self.recent.popleft()[2]
            changes = self.recorder.observe(record)
            self.writer.inbox.put((record, payload, changes), size + len(changes) * 100)
            self.cv.notify_all()

    def expire(self, finish=False):
        with self.cv:
            changes = self.recorder.expire(time.monotonic_ns() // 1_000_000, finish)
            if changes:
                self.writer.inbox.put((None, None, changes), len(changes) * 100)
            if finish:
                self.done = True
                self.cv.notify_all()

    def live(self, after):
        with self.cv:
            self.cv.wait_for(lambda: self.done or self.index > after, timeout=1)
            return [(i, p) for i, p, _ in self.recent if i > after][:16]
