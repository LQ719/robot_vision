"""Per-frame timing on Linux CLOCK_MONOTONIC. Preview is outside the result span."""

import atexit
from robotscope.tracing import new_id, publisher
from robotscope.clock_quality import Quality

quality = Quality()
if publisher.enabled:
    quality.start()
    atexit.register(quality.close)


class FrameTrace:
    def __init__(self, seq, arrival, decode_start, decode_end, model, backend, topic, stamp, run):
        self.seq = seq
        self.trace = new_id()
        self.root = new_id()
        self.start = round(arrival * 1e9)
        self.context = dict(
            model=model, backend=backend, topic=topic, stamp_ns=str(stamp), run=str(run)
        )
        self.steps = [
            ("queue_wait", self.start, decode_start),
            ("decode", decode_start, decode_end),
        ]

    def detector(self, limits):
        self.steps.extend(zip(("preprocess", "inference", "postprocess"), limits, limits[1:]))

    def add(self, name, start, end):
        self.steps.append((name, start, end))

    def link(self, frame):
        frame["trace_id"] = self.trace
        frame["parent_span_id"] = self.root

    def emit(self, end, dropped, overwrites, queue_length, fps=None, output=publisher):
        duration = end - self.start
        info = dict(
            self.context,
            frame_drop_rate=dropped / (self.seq + dropped) if self.seq + dropped else None,
            overwrites=overwrites,
            queue_length=queue_length,
            fps=fps,
            latest_age_ms=duration / 1e6,
            expected=",".join(dict.fromkeys(name for name, _, _ in self.steps)),
        )
        if duration > 0:
            for stage in ("preprocess", "inference", "postprocess"):
                parts = [b - a for name, a, b in self.steps if name == stage]
                if parts:
                    info[stage + "_share"] = sum(parts) / duration
        output.record(
            self.trace, "vision", "local_e2e", self.seq, self.start, end, info, span=self.root
        )
        for name, a, b in self.steps:
            output.record(
                self.trace, "vision", name, self.seq, a, b, self.context, parent=self.root
            )

    def preview(self, name, start, end):
        publisher.record(self.trace, "preview", name, self.seq, start, end, self.context)
