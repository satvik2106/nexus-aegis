"""Buffered measurements that the platform collector drains."""

import os
import time
import uuid
from collections import deque


def now() -> float:
    return time.time()


def rss_mb() -> float:
    """Resident memory of this process (Linux)."""
    try:
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


class Telemetry:
    def __init__(self, service: str):
        self.service = service
        self.logs: deque[dict] = deque(maxlen=500)
        self.spans: deque[dict] = deque(maxlen=500)
        self._latencies: list[float] = []
        self._requests = 0
        self._errors = 0
        self.throttled = 0
        self._since = time.monotonic()
        self._cpu = time.process_time()

    def record(self, latency_ms: float, ok: bool) -> None:
        self._requests += 1
        self._errors += 0 if ok else 1
        self._latencies.append(latency_ms)

    def log(self, level: str, message: str, trace_id: str | None = None, **attributes) -> None:
        self.logs.append({"ts": now(), "level": level, "message": message[:500], "trace_id": trace_id,
                          "attributes": attributes})

    def span(self, trace_id: str, parent: str | None, name: str, started: float, ok: bool,
             span_id: str | None = None) -> str:
        span_id = span_id or uuid.uuid4().hex[:16]
        self.spans.append({"trace_id": trace_id, "span_id": span_id, "parent_span_id": parent, "name": name,
                           "ts": started, "duration_ms": (now() - started) * 1000, "ok": ok})
        return span_id

    def drain(self) -> dict:
        elapsed = max(time.monotonic() - self._since, 0.001)
        cpu_now = time.process_time()
        metrics = {
            "ts": now(),
            "cpu_percent": round(100 * (cpu_now - self._cpu) / elapsed, 2),
            "memory_mb": round(rss_mb(), 1),
            "request_rate": round(self._requests / elapsed, 2),
            "error_rate": round(self._errors / self._requests, 4) if self._requests else 0.0,
            "latency_p50_ms": round(percentile(self._latencies, 0.50), 2),
            "latency_p95_ms": round(percentile(self._latencies, 0.95), 2),
        }
        payload = {"service": self.service, "pid": os.getpid(), "metrics": metrics,
                   "logs": list(self.logs), "spans": list(self.spans), "throttled": self.throttled}
        self.logs.clear()
        self.spans.clear()
        self._latencies, self._requests, self._errors, self.throttled = [], 0, 0, 0
        self._since, self._cpu = time.monotonic(), cpu_now
        return payload
