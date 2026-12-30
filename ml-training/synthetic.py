"""Seeded synthetic telemetry, calibrated to the local simulator's healthy readings.

Calibration (healthy samples observed from the running simulator, 3 hours):
request rate 1.5-15 req/s, p95 latency 0.1-21 ms, CPU 1-3 %, memory 64-68 MB, error rate 0.

Anomalies are injected as labelled segments. Every number reported by train.py comes from this data,
not from real production traffic.
"""

from dataclasses import dataclass

import numpy as np

KINDS = ["latency", "error_burst", "memory_leak", "traffic_spike", "outage"]


@dataclass
class Series:
    rows: np.ndarray  # columns: request_rate, error_rate, latency_p95_ms, cpu_percent, memory_mb
    labels: np.ndarray  # "" for normal, otherwise the anomaly kind


def _normal(rng: np.random.Generator, n: int) -> np.ndarray:
    rate = rng.uniform(1.5, 15)
    p95 = rng.uniform(0.5, 22)
    cpu = rng.uniform(0.8, 3.2)
    mem = rng.uniform(63, 69)
    rr = rng.poisson(rate * 2, n) / 2  # counts over a 2 s window
    latency = p95 * rng.lognormal(0, 0.25, n)
    errors = np.where(rng.random(n) < 0.002, rng.uniform(0.01, 0.05, n), 0.0)  # rare stray failures
    return np.column_stack([rr, errors, latency, cpu + rng.normal(0, 0.3, n).clip(-cpu + 0.1), mem + rng.normal(0, 0.05, n)])


def _inject(rng: np.random.Generator, rows: np.ndarray, start: int, length: int, kind: str) -> None:
    seg = slice(start, start + length)
    if kind == "latency":
        rows[seg, 2] += rng.uniform(300, 2500)
    elif kind == "error_burst":
        rows[seg, 1] = rng.uniform(0.08, 0.7, length)
    elif kind == "memory_leak":
        rows[seg, 4] += np.cumsum(np.full(length, rng.uniform(1, 6) * 2))  # 1-6 MB/s
        rows[start + length:, 4] += rows[start + length - 1, 4] - rows[start + length, 4]
    elif kind == "traffic_spike":
        factor = rng.uniform(3, 12)
        rows[seg, 0] *= factor
        rows[seg, 3] += rng.uniform(5, 30)
        rows[seg, 2] *= rng.uniform(1.0, 2.5)
    elif kind == "outage":
        rows[seg, 0] = rng.uniform(0, 0.5, length)
        rows[seg, 1] = 1.0
        rows[seg, 2] = rng.uniform(900, 3000, length)


def generate(seed: int, services: int, samples: int, anomalies_per_service: int) -> list[Series]:
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(services):
        rows = _normal(rng, samples)
        labels = np.full(samples, "", dtype=object)
        for _ in range(anomalies_per_service):
            kind = KINDS[rng.integers(len(KINDS))]
            length = int(rng.integers(30, 120))
            start = int(rng.integers(200, samples - length))
            if labels[start:start + length].any():
                continue
            _inject(rng, rows, start, length, kind)
            labels[start:start + length] = kind
        out.append(Series(rows, labels))
    return out
