"""Optional, bounded Linux trace publisher. No transport on the calling thread."""

import atexit
import contextlib
import itertools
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
        self.callback_ids = itertools.count(1)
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
        self._enqueue(item)

    def callback(self, topic, sequence, start, end, interval, jitter, age, clock):
        """Fixed fields of an unlinked sensor callback, no per-message UUIDs."""
        if self.enabled:
            self._enqueue(
                (
                    next(self.callback_ids),
                    topic,
                    sequence,
                    threading.get_native_id(),
                    start,
                    end,
                    interval,
                    jitter,
                    age,
                    clock,
                )
            )

    def _enqueue(self, item):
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

    def _flush(self, sock, batch):
        callbacks = [s for s in batch if isinstance(s, tuple)]
        packet = dict(
            schema_version=2 if callbacks else 1,
            process_instance_id=self.process,
            dropped=self.dropped,
            depth=self.buf.qsize(),
            capacity=self.buf.maxsize,
            spans=[s for s in batch if isinstance(s, dict)] if callbacks else batch,
        )
        if callbacks:
            packet["callbacks"] = callbacks
        try:
            payload = json.dumps(packet, allow_nan=False, separators=(",", ":")).encode()
            if len(payload) > 49152:
                raise ValueError("oversized batch")
            sock.sendto(payload, "\0" + self.name)
            self.sent += len(batch)
        except (ValueError, TypeError, OverflowError):
            # A large or invalid span must not discard its valid neighbours.
            if len(batch) > 1:
                mid = len(batch) // 2
                self._flush(sock, batch[:mid])
                self._flush(sock, batch[mid:])
            else:
                self.dropped += 1
        except OSError:
            self.dropped += len(batch)

    def _send(self):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                while True:
                    # Sleep indefinitely while idle. The sentinel wakes this
                    # worker on close, even when there has never been a span.
                    if self.stop.is_set() and self.buf.empty():
                        return
                    first = self.buf.get()
                    if first is None:
                        return
                    self.stop.wait(0.05)
                    batch = [first]
                    for _ in range(63):
                        try:
                            item = self.buf.get_nowait()
                        except queue.Empty:
                            break
                        if item is None:
                            break
                        batch.append(item)
                    self._flush(sock, batch)
        except OSError:
            self.enabled = False
            self.dropped += self.buf.qsize()

    def close(self):
        self.enabled = False
        self.stop.set()
        if self.worker:
            try:
                self.buf.put_nowait(None)
            except queue.Full:
                pass
            self.worker.join(1)
            atexit.unregister(self.close)


publisher = Publisher()
