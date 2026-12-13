"""Optional, bounded Linux trace publisher. No transport on the calling thread."""

import atexit
import contextlib
import json
import os
import queue
import socket
import threading
import time
import uuid

now = time.perf_counter_ns


def new_id():
    return uuid.uuid4().hex


class Publisher:
    def __init__(self, name=None, capacity=2048):
        if capacity < 1:
            raise ValueError("trace capacity")
        self.name = os.getenv("ROBOTSCOPE_TRACE", "") if name is None else name
        self.process = new_id()
        self.enabled = bool(self.name)
        self.buf = queue.Queue(capacity)
        self.dropped = self.sent = 0
        self.stop = threading.Event()
        self.worker = None
        if self.enabled:
            self.worker = threading.Thread(target=self._send, name="trace-batch", daemon=True)
            self.worker.start()
            atexit.register(self.close)

    def record(
        self,
        trace,
        pipeline,
        stage,
        seq,
        start,
        end,
        attrs=None,
        parent=None,
        span=None,
        status="ok",
    ):
        if not self.enabled:
            return
        item = dict(
            trace_id=trace,
            span_id=span or new_id(),
            parent_span_id=parent,
            pipeline=pipeline,
            stage=stage,
            sequence=seq,
            start_ns=start,
            end_ns=end,
            duration_ns=end - start,
            clock_domain="monotonic",
            thread_id=threading.get_native_id(),
            status=status,
            attributes=attrs or {},
        )
        try:
            self.buf.put_nowait(item)
        except queue.Full:
            self.dropped += 1

    @contextlib.contextmanager
    def span(self, trace, pipeline, stage, seq, **kwargs):
        if not self.enabled:
            yield None
            return
        start = now()
        ident = new_id()
        status = "ok"
        try:
            yield ident
        except BaseException:
            status = "error"
            raise
        finally:
            self.record(
                trace, pipeline, stage, seq, start, now(), span=ident, status=status, **kwargs
            )

    def _send(self):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                while not self.stop.is_set() or not self.buf.empty():
                    self.stop.wait(0.05)
                    batch = []
                    for _ in range(64):
                        try:
                            batch.append(self.buf.get_nowait())
                        except queue.Empty:
                            break
                    if not batch:
                        continue
                    try:
                        payload = json.dumps(
                            dict(
                                schema_version=1,
                                process_instance_id=self.process,
                                dropped=self.dropped,
                                depth=self.buf.qsize(),
                                capacity=self.buf.maxsize,
                                spans=batch,
                            ),
                            allow_nan=False,
                            separators=(",", ":"),
                        ).encode()
                        if len(payload) > 49152:
                            raise ValueError("oversized batch")
                        sock.sendto(payload, "\0" + self.name)
                        self.sent += len(batch)
                    except (OSError, ValueError, TypeError, OverflowError):
                        self.dropped += len(batch)
        except OSError:
            self.enabled = False
            self.dropped += self.buf.qsize()

    def close(self):
        self.enabled = False
        self.stop.set()
        if self.worker:
            self.worker.join(1)
            atexit.unregister(self.close)


publisher = Publisher()
