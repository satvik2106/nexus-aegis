"""Anomaly detectors: a learned Isolation Forest plus statistical rules, combined.

Measured on synthetic data (ml-training/train.py), the Isolation Forest finds anomalies that move several
features at once (traffic spikes, outages) but misses most single-metric shifts, because a point that is
extreme on one feature isolates about as easily as ordinary rare noise. The statistical rules cover those
shifts. Both run on every reading; each detection records which detector fired.
"""

import hashlib
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np

from app.ml.features import FEATURES, Baseline, featurize, slope_per_minute

ARTIFACTS = Path(__file__).parent / "artifacts"
ERROR_RATE_LIMIT = 0.05  # same threshold the collector uses for "degraded"
LATENCY_Z = 8.0
LATENCY_FLOOR_MS = 25.0  # ignore statistically large but operationally trivial shifts (1 ms -> 4 ms)
TRAFFIC_RATIO = 3.0
LEAK_SLOPE_MB_MIN = 30.0
LEAK_MIN_R2 = 0.9
FORECAST_SLOPE_MB_MIN = 5.0
MEMORY_LIMIT_MB = 256.0  # the simulator containers' mem_limit


@dataclass
class Detection:
    detector: str
    metric: str
    score: float
    value: float | None
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class LoadedModel:
    model: object
    metadata: dict


class ModelIntegrityError(RuntimeError):
    pass


@lru_cache
def load_model(version: str | None = None) -> LoadedModel:
    """Loads only bundled artifacts and checks the recorded SHA-256 before unpickling."""
    version = version or (ARTIFACTS / "ACTIVE").read_text().strip()
    folder = (ARTIFACTS / version).resolve()
    if folder.parent != ARTIFACTS.resolve():
        raise ModelIntegrityError("Model version must name a bundled artifact")
    metadata = json.loads((folder / "metadata.json").read_text())
    blob = (folder / "model.joblib").read_bytes()
    if hashlib.sha256(blob).hexdigest() != metadata["sha256"]:
        raise ModelIntegrityError(f"Checksum mismatch for model {version}")
    if metadata["features"] != FEATURES:
        raise ModelIntegrityError("Model was trained on a different feature set")
    return LoadedModel(joblib.load(folder / "model.joblib"), metadata)


def statistical_flags(rows: np.ndarray, baseline: Baseline) -> dict[str, np.ndarray]:
    """Vectorised rules, one boolean array per rule. Columns as in features.Baseline.from_samples."""
    rr, err, p95, _, mem = (rows[:, i] for i in range(5))
    scale = max(1.4826 * baseline.mad_latency, 0.1 * baseline.latency_p95_ms, 1.0)
    slopes = np.array([slope_per_minute(mem[max(0, i - 29): i + 1]) for i in range(len(rows))])
    return {
        "error_rate": err > ERROR_RATE_LIMIT,
        "latency_p95_ms": ((p95 - baseline.latency_p95_ms) / scale > LATENCY_Z)
        & (p95 - baseline.latency_p95_ms > LATENCY_FLOOR_MS),
        "request_rate": rr > TRAFFIC_RATIO * max(baseline.request_rate, 1.0),
        "memory_mb": (slopes[:, 0] > LEAK_SLOPE_MB_MIN) & (slopes[:, 1] > LEAK_MIN_R2),
    }


FORECAST_WINDOWS = (75, 30)  # samples, longest first: 2.5 and 1 minute at the collector interval


def memory_forecast(memory: np.ndarray, seconds_per_sample: float = 2.0) -> dict | None:
    """Linear projection of when memory reaches the container limit. A projection, not an observation.

    A leak that started recently is not linear over a long window that is mostly flat, so progressively shorter
    recent windows are tried and the longest one that fits is used.
    """
    for samples in (len(memory), *(n for n in FORECAST_WINDOWS if n < len(memory))):
        slope, r2 = slope_per_minute(memory[-samples:], seconds_per_sample)
        if slope >= FORECAST_SLOPE_MB_MIN and r2 >= LEAK_MIN_R2:
            break
    else:
        return None
    current = float(memory[-1])
    minutes = max(0.0, (MEMORY_LIMIT_MB - current) / slope)
    return {"slope_mb_per_min": round(slope, 2), "r2": round(r2, 3), "current_mb": round(current, 1),
            "limit_mb": MEMORY_LIMIT_MB, "minutes_to_limit": round(minutes, 1),
            "window_s": round(samples * seconds_per_sample),
            "method": "least-squares linear trend over recent readings; assumes growth continues unchanged"}


def detect_latest(rows: np.ndarray, baseline: Baseline, model: LoadedModel) -> list[Detection]:
    """Detections for the most recent row; earlier rows supply the trend context."""
    out: list[Detection] = []
    features = featurize(rows, baseline)
    score = float(-model.model.score_samples(features[-1:])[0])
    threshold = model.metadata["threshold"]
    latest = rows[-1]
    if score > threshold:
        contributions = dict(zip(FEATURES, (round(float(v), 3) for v in features[-1]), strict=True))
        out.append(Detection("isolation_forest", "multivariate", round(score, 4), None,
                             {"threshold": round(threshold, 4), "features": contributions}))
    values = {"error_rate": latest[1], "latency_p95_ms": latest[2], "request_rate": latest[0], "memory_mb": latest[4]}
    expected = {"error_rate": ERROR_RATE_LIMIT, "latency_p95_ms": baseline.latency_p95_ms,
                "request_rate": baseline.request_rate, "memory_mb": None}
    for metric, flags in statistical_flags(rows, baseline).items():
        if flags[-1]:
            out.append(Detection("statistical", metric, 1.0, round(float(values[metric]), 3),
                                 {"baseline": None if expected[metric] is None else round(float(expected[metric]), 3)}))
    return out
