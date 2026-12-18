"""Bounded sliding-window detectors. Use one instance per monitored queue."""

from bisect import bisect_left, insort
from collections import Counter, deque
from math import ceil
from threading import Lock


class Percentile:
    def __init__(self, p=99, window=1000, warmup=100):
        if not (0 < p <= 100 and 1 <= warmup <= window):
            raise ValueError("invalid percentile or window")
        self.p, self.warmup = p, warmup
        self.samples = deque(maxlen=window)
        self.sorted = []
        self.lock = Lock()

    def __call__(self, value):
        with self.lock:
            n = len(self.samples)
            fire = n >= self.warmup and value > self.sorted[ceil(n * self.p / 100) - 1]
            if n == self.samples.maxlen:
                del self.sorted[bisect_left(self.sorted, self.samples[0])]
            self.samples.append(value)
            insort(self.sorted, value)
            return fire


class Category:
    def __init__(self, frequency=0.01, window=1000, warmup=100):
        if not (0 < frequency <= 1 and 1 <= warmup <= window):
            raise ValueError("invalid category frequency or window")
        self.frequency, self.warmup = frequency, warmup
        self.samples = deque(maxlen=window)
        self.counts = Counter()
        self.lock = Lock()

    def __call__(self, label):
        with self.lock:
            n = len(self.samples)
            fire = n >= self.warmup and self.counts[label] < self.frequency * n
            if n == self.samples.maxlen:
                old = self.samples[0]
                self.counts[old] -= 1
                if not self.counts[old]:
                    del self.counts[old]
            self.samples.append(label)
            self.counts[label] += 1
            return fire


class TriggerSet:
    def __init__(self, client, detector, reason, previous=10):
        if not 0 <= previous <= 100:
            raise ValueError("previous must be within 0..100")
        self.client, self.detector, self.reason = client, detector, reason
        self.ids = deque(maxlen=previous)
        self.lock = Lock()

    def sample(self, trace_id, value):
        with self.lock:
            fire = self.detector(value)
            group = tuple(self.ids) if fire else ()
            self.ids.append(trace_id)
        return fire and self.client.trigger(self.reason, trace_id, group)
