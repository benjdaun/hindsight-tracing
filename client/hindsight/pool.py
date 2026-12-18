"""One nonblocking local stream per worker thread. See docs/abi.md."""

import os
import socket
import struct
import threading
import time

RAW, OTLP, BREADCRUMB, TRIGGER, PACKED, SPAN = range(1, 7)
_header = struct.Struct("<I16sB32s")
_event = struct.Struct("<IQ8s")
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
            self._sock = self._identity = None
            self.refresh()
        elif time.monotonic() >= self._retry:
            self.refresh()
        return self._identity

    def writer(self, trace_id):
        return Writer(self, trace_id) if self.identity else None

    def publish(self, trace_id, kind, data=b"", extra=b""):
        if len(trace_id) != 16 or len(extra) > 32 or len(data) > 65536:
            self.unavailable += 1
            return False
        if self.identity:
            frame = _header.pack(len(data), trace_id, kind, extra) + data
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
        self.unavailable += 1
        return False


class Writer:
    __slots__ = ("pool", "tid", "data")

    def __init__(self, pool, tid):
        self.pool, self.tid, self.data = pool, tid, bytearray()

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
        if len(self.data) + 20 + n > 2048:
            if not self.flush():
                return False
            if n + 20 > 2048:
                return self.pool.publish(
                    self.tid, RAW, payload, struct.pack("<Q8s", time.time_ns(), parent)
                )
        self.data.extend(_event.pack(n, time.time_ns(), parent))
        self.data.extend(payload)
        return True
