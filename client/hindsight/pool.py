"""One nonblocking local stream per worker thread. See docs/abi.md."""

import asyncio
import os
import socket
import struct
import threading
import time
from contextlib import contextmanager
from contextvars import Context

RAW, OTLP, BREADCRUMB, TRIGGER, PACKED, SPAN = range(1, 7)
_header = struct.Struct("<I16sB32s")
_event = struct.Struct("<IQ8s")
_BATCH_BYTES = 16384
_RAW_BYTES = 8192
_process = object()


def _after_fork():
    global _process
    _process = object()


os.register_at_fork(after_in_child=_after_fork)


class Pool(threading.local):
    def __init__(self, path="/run/hindsight/pool"):
        self.path = os.fspath(path)
        self._process = _process
        self._sock = self._identity = None
        self._loop = self._scheduled = None
        self._batch = bytearray()
        self._count = 0
        self.unavailable = 0
        self.refresh()

    def refresh(self):
        self._retry = time.monotonic() + 0.25
        self._process = _process
        try:
            with open(self.path + ".id", "rb") as f:
                identity = f.read(33)
            if len(identity) == 32:
                if identity == self._identity:
                    return
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.setblocking(False)
                try:
                    sock.connect(self.path + ".sock")
                except OSError:
                    sock.close()
                    raise
                self._sock, self._identity = sock, identity
                return
        except OSError:
            pass
        self._sock = self._identity = None

    @property
    def identity(self):
        if self._process is not _process:
            self._loop = self._scheduled = None
            self._batch = bytearray()
            self._count = 0
            self._sock = self._identity = None
            self.refresh()
        elif time.monotonic() >= self._retry:
            self.refresh()
        return self._identity

    def writer(self, trace_id):
        return Writer(self, trace_id) if self.identity else None

    @contextmanager
    def batch_on_loop(self):
        """Opt in for the lifetime of a single asyncio worker."""
        if self._loop is not None:
            raise RuntimeError("batching already enabled")
        self._loop = asyncio.get_running_loop()
        try:
            yield
        finally:
            self._loop = None
            if self._scheduled:
                self._scheduled.cancel()
            self._drain()

    def _drain(self):
        self._scheduled = None
        if self._count:
            self._flush_batch()

    def _flush_batch(self):
        ok = self._send(self._batch, self._count)
        self._batch.clear()
        self._count = 0
        return ok

    def publish(self, trace_id, kind, data=b"", extra=b""):
        if len(trace_id) != 16 or len(extra) > 32 or len(data) > 65536:
            self.unavailable += 1
            return False
        if not self.identity:
            self.unavailable += 1
            return False
        frame = _header.pack(len(data), trace_id, kind, extra) + data
        if self._loop is None or (not self._batch and kind in (PACKED, RAW, TRIGGER)):
            return self._send(frame, 1)

        # Triggers and raw flushes must never wait for a callback or
        # overtake earlier breadcrumbs and spans from the same worker.
        if self._batch and len(self._batch) + len(frame) > _BATCH_BYTES:
            self._flush_batch()
        if len(frame) > _BATCH_BYTES:
            return self._send(frame, 1)
        self._batch.extend(frame)
        self._count += 1
        if kind not in (SPAN, OTLP, BREADCRUMB):
            return self._flush_batch()
        if self._scheduled is None:
            self._scheduled = self._loop.call_soon(self._drain, context=Context())
        return True

    def _send(self, frame, count):
        if self._sock is not None and self._process is _process:
            try:
                sent = self._sock.send(frame)
                if sent == len(frame):
                    return True
                # Never append a new frame to a partially written one.
                self._sock = self._identity = None
            except BlockingIOError:
                pass
            except OSError:
                self._sock = self._identity = None
        self.unavailable += count
        return False


class Writer:
    __slots__ = ("pool", "tid", "data", "layout")

    def __init__(self, pool, tid):
        self.pool, self.tid, self.data = pool, tid, bytearray()
        self.layout = None

    def flush(self):
        if not self.data:
            return True
        ok = self.pool.publish(self.tid, PACKED, self.data)
        self.data.clear()
        return ok

    def append(self, payload, parent):
        n = len(payload)
        if parent and len(parent) != 8:
            raise ValueError("expected an 8-byte parent")
        if len(self.data) + 20 + n > _RAW_BYTES:
            if not self.flush():
                return False
            if n + 20 > _RAW_BYTES:
                return self.pool.publish(
                    self.tid, RAW, payload, struct.pack("<Q8s", time.time_ns(), parent)
                )
        # Most tracepoints in a loop share one payload width. Pack header
        # and body together without retaining a cache of arbitrary sizes.
        if self.layout is None:
            self.layout = struct.Struct(f"<IQ8s{n}s")
        if self.layout.size == n + 20 and isinstance(payload, bytes):
            self.data.extend(self.layout.pack(n, time.time_ns(), parent, payload))
        else:
            self.data.extend(_event.pack(n, time.time_ns(), parent))
            self.data.extend(payload)
        return True
