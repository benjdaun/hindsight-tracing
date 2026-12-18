"""Request-scoped Hindsight API. Call begin/end at service boundaries."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from . import _ring
from . import pool as shared
from .pool import BREADCRUMB, RAW, TRIGGER, Pool


@dataclass(slots=True)
class Request:
    trace_id: bytes
    reason: str = ""
    writer: object = None
    process: object = None


class Client:
    def __init__(self, pool: Pool):
        self.pool = pool
        self._request = ContextVar("hindsight_request", default=None)

    def begin(self, trace_id: bytes | None = None):
        tid = trace_id if trace_id is not None else os.urandom(16)
        if len(tid) != 16 or not any(tid):
            raise ValueError("expected a nonzero 128-bit trace ID")
        return self._request.set(Request(tid))

    @property
    def current(self):
        return self._request.get()

    def end(self, token):
        self.flush()
        self._request.reset(token)

    @contextmanager
    def trace(self, trace_id=None):
        token = self.begin(trace_id)
        try:
            yield self.current
        finally:
            self.end(token)

    def flush(self):
        r = self._request.get()
        if r and r.writer and r.process is shared._process:
            _ring.flush(r.writer)
            r.writer = None

    def tracepoint(self, payload: bytes, parent: bytes = b""):
        r = self._request.get()
        if r is None:
            return False
        if r.writer is None:
            r.writer = self.pool.writer(r.trace_id)
            r.process = shared._process
        if r.process is not shared._process:
            return False
        if r.writer is not None:
            ok = _ring.append(r.writer, payload, parent)
            if ok is not None:
                return ok
        return self.pool.publish(
            r.trace_id, RAW, payload, b"\0" * 8 + parent if parent else b""
        )

    def breadcrumb(self, identity: bytes, trace_id=None):
        tid = trace_id or (self.current and self.current.trace_id)
        if not tid or len(identity) != 32 or identity == self.pool.identity:
            return False
        return self.pool.publish(tid, BREADCRUMB, b"", identity)

    def serialize(self):
        request = self.current
        identity = self.pool.identity
        if not request or not identity:
            return {}
        headers = {"hindsight-breadcrumb": identity.hex()}
        if request.reason:
            headers["hindsight-triggered"] = request.reason
        return headers

    def trigger(self, reason: str, trace_id=None, lateral=()):
        request = self.current
        tid = trace_id or (request and request.trace_id)
        if not tid:
            return False
        encoded = reason.encode("ascii")
        if not encoded or len(encoded) > 32 or not all(32 < x < 127 for x in encoded):
            raise ValueError("invalid reason")
        group = tuple(dict.fromkeys(t for t in lateral if t != tid))
        if len(group) > 100 or any(len(t) != 16 for t in group):
            raise ValueError("expected at most 100 related trace IDs")
        if request and request.trace_id == tid:
            self.flush()
        accepted = self.pool.publish(tid, TRIGGER, b"".join(group), encoded)
        if accepted and request and request.trace_id == tid:
            request.reason = reason
        return accepted
