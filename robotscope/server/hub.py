import collections
from quality import qualify
from metrics import number, quantiles
import traces
from alerts import Detector
from retention import Detail, rollup
import threading
import time
from history import encode
from recorder import Recorder


class Hub:
    def __init__(self, writer, pre, post):
        self.writer = writer
        self.detector = Detector(writer.profile)
        self.recorder = Recorder(pre, post)
        self.detail = Detail(writer.profile or {}, self.recorder.pre, self.recorder.post)
        self.writer.detail = self.detail
        self.cv = threading.Condition()
        self.recent = collections.deque()
        self.bytes = self.index = 0
        self.instances = collections.OrderedDict()
        self.done = False
        self.sources = collections.OrderedDict()
        self.channels = collections.OrderedDict()

    def ingest(self, record):
        start = time.perf_counter_ns()
        key = record["device"], record["instance"]
        new_events = []
        if record["kind"] == "trace":
            spans = traces.decode(record, self.writer.session)
            batch = record["data"]
            origin = (*key, batch["process_instance_id"])
            channel = self.channels.setdefault(
                key,
                {
                    "high": 0,
                    "missing": set(),
                    "seen": collections.OrderedDict(),
                    "gaps": 0,
                    "duplicates": 0,
                },
            )
            self.channels.move_to_end(key)
            if len(self.channels) > 128:
                self.channels.popitem(last=False)
            seq = record.get("seq")
            if type(seq) is int and seq > 0:
                last = channel["high"]
                if seq in channel["seen"]:
                    channel["duplicates"] += 1
                    if origin in self.sources:
                        self.sources[origin]["transport_duplicates"] = channel["duplicates"]
                    return
                channel["seen"][seq] = True
                if len(channel["seen"]) > 512:
                    channel["seen"].popitem(last=False)
                if seq > last:
                    channel["gaps"] += max(0, seq - last - 1) if last else 0
                    if seq > last + 1 and last:
                        channel["missing"].update(range(max(last + 1, seq - 512), seq))
                    if channel["missing"]:
                        channel["missing"] = {i for i in channel["missing"] if i > seq - 512}
                    channel["high"] = seq
                elif seq in channel["missing"]:
                    channel["missing"].remove(seq)
                    channel["gaps"] -= 1
            prev = self.sources.get(origin, {})
            self.sources[origin] = dict(
                device=key[0],
                instance=key[1],
                process=origin[-1],
                received=prev.get("received", 0) + len(spans),
                dropped=max(batch.get("dropped", 0), prev.get("dropped") or 0)
                if "dropped" in batch
                else prev.get("dropped"),
                transport_gaps=channel["gaps"],
                transport_duplicates=channel["duplicates"],
                depth=batch.get("depth"),
                receiver_dropped=record.get("receiver_dropped"),
                capacity=batch.get("capacity"),
                bytes=prev.get("bytes", 0) + record["wire_bytes"],
                processing_ms=(time.perf_counter_ns() - start) / 1e6,
            )
            self.sources.move_to_end(origin)
            if len(self.sources) > 64:
                self.sources.popitem(last=False)
            self.writer.trace_status = list(self.sources.values())
            old = prev.get("dropped", 0)
            drops = self.sources[origin]["dropped"]
            loss = max(0, drops - old) if type(old) is int and type(drops) is int else None
            unique = []
            new_events = self.detector.batch(spans, record["receiver_mono_ms"], loss, unique)
            self.sources[origin]["received"] = prev.get("received", 0) + len(unique)
            # The recorder below owns the trigger decision for both trace and
            # telemetry events. Only first delivery contributes to minute totals.
            details = self.detail.select(
                key, record["receiver_mono_ms"], unique, (), record["wire_bytes"]
            )
            self.writer.sampled_out = self.detail.skipped
            if unique:
                groups = rollup(unique)
                self.writer.tracebox.put(
                    (None, (details, groups), ()),
                    record["wire_bytes"] + (len(details) + len(groups)) * 640,
                )
            self.sources[origin]["processing_ms"] = (time.perf_counter_ns() - start) / 1e6
            if not new_events:
                return
            record = dict(record, kind="diagnostic", data={}, seq=None)
        elif record["kind"] == "sample":
            self.detail.expire(record["receiver_mono_ms"])
            new_events = self.detector.sample(key, record["data"], record["receiver_mono_ms"])
        with self.cv:
            state = self.instances.setdefault(
                key, {"seq": 0, "ros_id": None, "ros_n": 0, "lost_at": None}
            )
            self.instances.move_to_end(key)
            if len(self.instances) > 128:
                self.instances.popitem(last=False)
            events = new_events

            def log(kind, level, detail):
                events.append(dict(type=kind, level=level, detail=detail, pid=None))

            now = record["receiver_mono_ms"]
            kind = record["kind"]
            if kind == "sample":
                data = qualify(record["data"])
                vision = (data.get("ros") or {}).get("vision")
                if isinstance(vision, dict):
                    for fields in vision.values():
                        if not isinstance(fields, dict):
                            continue
                        window = fields.pop("inference_window_ms", None)
                        if (
                            isinstance(window, list)
                            and 0 < len(window) <= 120
                            and all(map(number, window))
                        ):
                            for percentile, value in quantiles(sorted(window)).items():
                                fields[f"inference_p{percentile}_ms"] = value
                            fields["inference_samples"] = len(window)
                record["monitor"] = dict(
                    sources=[s for k, s in self.sources.items() if k[:2] == key],
                    transport_gaps=self.channels.get(key, {}).get("gaps"),
                    write_ms=self.writer.write_ms,
                    **self.writer.trace_stats(),
                )
                state["level"] = (data.get("agent") or {}).get("level", "NORMAL")
                state["interval"] = (data.get("agent") or {}).get("interval_ms", 1000)
                seq = record["seq"]
                if seq <= state["seq"] and (data.get("agent") or {}).get("priority"):
                    # An acknowledgement may have been lost after receiving an alert.
                    return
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
            critical = any(e.get("level") in {"WARN", "ERROR", "FATAL"} for e in events) or any(
                change[0] != "include" for change in changes
            )
            self.writer.inbox.put((record, payload, changes), size + len(changes) * 100, critical)
            if any(change[0] in ("open", "merge") for change in changes):
                self.writer.recover(self.detail.trigger(key, now))
            self.cv.notify_all()

    def preview_allowed(self, key):
        with self.cv:
            state = self.instances.get(key)
            if not state or "sample_ms" not in state:
                return True
            age = time.monotonic_ns() // 1000000 - state["sample_ms"]
            return (
                state.get("level") == "NORMAL"
                and state["lost_at"] is None
                and age <= max(4000, 3 * state["interval"])
            )

    def expire(self, finish=False):
        with self.cv:
            changes = self.recorder.expire(time.monotonic_ns() // 1_000_000, finish)
            if changes:
                self.writer.inbox.put((None, None, changes), len(changes) * 100, True)
            if finish:
                self.detail.close()
                self.done = True
                self.cv.notify_all()

    def live(self, after):
        with self.cv:
            self.cv.wait_for(lambda: self.done or self.index > after, timeout=1)
            return [(i, p) for i, p, _ in self.recent if i > after][:16]
