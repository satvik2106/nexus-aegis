"""Feature engineering shared by training and live inference, so both see identical inputs.

Services differ by orders of magnitude (a gateway at 6 req/s and 20 ms, a database at 15 req/s and 1 ms),
so every feature is relative to that service's own recent baseline rather than an absolute value.
"""

from dataclasses import dataclass

import numpy as np

FEATURES = ["error_rate", "latency_ratio", "traffic_ratio", "memory_slope_mb_min", "cpu_delta"]
SAMPLE_SECONDS = 2.0
SLOPE_SAMPLES = 30  # one minute at the 2 s collection interval


@dataclass(frozen=True)
class Baseline:
    request_rate: float
    latency_p95_ms: float
    cpu_percent: float
    mad_latency: float
    mad_request_rate: float

    @classmethod
    def from_samples(cls, rows: np.ndarray) -> "Baseline":
        """rows: columns request_rate, error_rate, latency_p95_ms, cpu_percent, memory_mb."""
        rr, p95, cpu = rows[:, 0], rows[:, 2], rows[:, 3]
        return cls(
            request_rate=float(np.median(rr)), latency_p95_ms=float(np.median(p95)), cpu_percent=float(np.median(cpu)),
            mad_latency=float(np.median(np.abs(p95 - np.median(p95)))),
            mad_request_rate=float(np.median(np.abs(rr - np.median(rr)))),
        )


def slope_per_minute(values: np.ndarray, seconds: float = SAMPLE_SECONDS) -> tuple[float, float]:
    """Least-squares slope in units per minute, and R^2 of the fit."""
    if len(values) < 3 or np.ptp(values) == 0:
        return 0.0, 0.0
    t = np.arange(len(values)) * seconds / 60
    slope, intercept = np.polyfit(t, values, 1)
    residual = values - (slope * t + intercept)
    total = np.sum((values - values.mean()) ** 2)
    return float(slope), float(1 - np.sum(residual ** 2) / total) if total else 0.0


def featurize(rows: np.ndarray, baseline: Baseline) -> np.ndarray:
    """One feature vector per row. `rows` is time-ordered with the same columns as `Baseline.from_samples`."""
    rr, err, p95, cpu, mem = (rows[:, i] for i in range(5))
    slopes = np.array([slope_per_minute(mem[max(0, i - SLOPE_SAMPLES + 1): i + 1])[0] for i in range(len(rows))])
    return np.column_stack([
        err,
        np.log((p95 + 1) / (baseline.latency_p95_ms + 1)),
        np.log((rr + 0.5) / (baseline.request_rate + 0.5)),
        slopes,
        cpu - baseline.cpu_percent,
    ])
