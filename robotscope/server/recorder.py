"""Bounded per-device fault windows, measured on the receiver's steady clock."""

import collections
import uuid
from alerts import TYPES

TRIGGERS = set(TYPES) | {
    "process_exited",
    "process_disappeared",
    "cpu_high",
    "rss_growth",
    "thread_high",
    "fd_high",
    "link_lost",
    "sensor_timeout",
    "vision_result_timeout",
    "inference_error",
    "task_error",
    "stop_feedback_missing",
    "interface_error",
    "qos_incompatible",
    "business_rule_active",
}


class Recorder:
    def __init__(self, pre=60, post=30, capacity=600):
        self.pre = pre * 1000
        self.post = post * 1000
        self.ring = collections.deque(maxlen=capacity)
        self.active = {}

    def observe(self, record):
        now = record["receiver_mono_ms"]
        key = (record["device"], record["instance"])
        changes = self.expire(now)
        while self.ring and self.ring[0][0] < now - self.pre:
            self.ring.popleft()
        triggers = [
            e
            for e in record["events"]
            if e["type"] in TRIGGERS
            and (
                e["type"] not in ("process_exited", "process_disappeared")
                or e.get("critical") is True
            )
        ]
        if triggers and key not in self.active:
            if len(self.active) >= 64:
                oldest = next(iter(self.active))
                changes.append(("close", self.active.pop(oldest)[0], "capacity_limited"))
            ident = uuid.uuid4().hex
            self.active[key] = [ident, now + self.post, now]
            changes.append(("open", ident, record["id"], triggers))
            for _, old_key, index in self.ring:
                if old_key == key:
                    changes.append(("include", ident, index))
        elif triggers:
            incident = self.active[key]
            incident[1] = min(now + self.post, incident[2] + max(self.post * 5, 1000))
            changes.append(("merge", incident[0], record["id"], triggers))
        if key in self.active:
            changes.append(("include", self.active[key][0], record["id"]))
        self.ring.append((now, key, record["id"]))
        return changes

    def expire(self, now, shutdown=False):
        changes = []
        for key, (ident, deadline, _) in list(self.active.items()):
            if shutdown or now > deadline:
                changes.append(("close", ident, "partial" if now < deadline else "complete"))
                del self.active[key]
        return changes
