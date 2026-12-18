"""Non-blocking attachment to a single sidecar generation."""

import fcntl
import mmap
import os
import threading
import time

from ._ring import write

RAW, OTLP, BREADCRUMB, TRIGGER = range(1, 5)


class Pool:
    def __init__(self, path="/run/hindsight/pool"):
        self.path = path
        self._pid = os.getpid()
        self._mapping = None
        self._inode = None
        self._retry = 0
        self._lock = threading.Lock()
        self.unavailable = 0
        self.refresh()

    def refresh(self):
        if not self._lock.acquire(False):
            return
        try:
            self._retry = time.monotonic() + 0.25
            stat = os.stat(self.path)
            key = stat.st_dev, stat.st_ino
            if self._inode == key:
                return
            with open(self.path, "r+b", buffering=0) as f:
                # mmap keeps its duplicate descriptor (and flock) alive.
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                m = mmap.mmap(f.fileno(), 0)
                if m[:8] != b"HIND0001":
                    m.close()
                    return
                self._mapping = m
                self._inode = key
        except (OSError, ValueError):
            self._mapping = self._inode = None
        finally:
            self._lock.release()

    def mapping(self):
        if self._pid != os.getpid():
            return None
        if time.monotonic() >= self._retry:
            self.refresh()
        return self._mapping

    @property
    def identity(self):
        m = self.mapping()
        return m[16:48] if m is not None else None

    def publish(self, trace_id: bytes, kind: int, data=b"", extra=b"") -> bool:
        m = self.mapping()
        if m is None:
            self.unavailable += 1
            return False
        return write(m, trace_id, kind, data, extra)
