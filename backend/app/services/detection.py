"""Runs the anomaly detectors over recent telemetry and turns findings into anomalies and incidents."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import numpy as np
import structlog
from sqlalchemy import select

from app.core.db import bind_tenant, get_sessionmaker
from app.core.ratelimit import get_redis
from app.ml.detectors import LoadedModel, ModelIntegrityError, detect_latest, load_model, memory_forecast
from app.ml.features import Baseline
from app.models import Anomaly, Metric, Service
from app.services import incidents

log = structlog.get_logger()
COLUMNS = ("request_rate", "error_rate", "latency_p95_ms", "cpu_percent", "memory_mb")
HISTORY = timedelta(minutes=15)
CONTEXT_SAMPLES = 60  # two minutes of readings for trend features
BASELINE_GAP = timedelta(seconds=60)  # the baseline excludes the most recent minute
MIN_BASELINE = 30
FORECAST_SAMPLES = 150  # five minutes
FORECAST_HORIZON_MIN = 60
DEDUPE_SECONDS = 30


def model_or_none() -> LoadedModel | None:
    try:
        return load_model()
    except (OSError, ModelIntegrityError) as exc:
        log.error("model_unavailable", error=str(exc))
        return None


def rows_for(metrics: list[Metric]) -> np.ndarray:
    return np.array([[getattr(m, c) or 0.0 for c in COLUMNS] for m in metrics], dtype=float)


async def recent_metrics(session, since: datetime) -> dict[UUID, list[Metric]]:
    grouped: dict[UUID, list[Metric]] = {}
    for m in await session.scalars(select(Metric).where(Metric.ts > since).order_by(Metric.ts)):
        grouped.setdefault(m.service_id, []).append(m)
    return grouped


def baseline_for(metrics: list[Metric], now: datetime) -> Baseline | None:
    healthy = [m for m in metrics if m.status == "healthy" and m.ts < now - BASELINE_GAP]
    if len(healthy) < MIN_BASELINE:
        return None
    return Baseline.from_samples(rows_for(healthy))


async def _first_time(key: str) -> bool:
    return bool(await get_redis().set(key, "1", nx=True, ex=DEDUPE_SECONDS))


async def detect_environment(org_id: UUID, model: LoadedModel | None) -> int:
    """Returns how many anomalies were recorded."""
    now = datetime.now(UTC)
    recorded = 0
    created: list[dict] = []
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org_id)
        services = {s.id: s for s in await session.scalars(select(Service))}
        for service_id, metrics in (await recent_metrics(session, now - HISTORY)).items():
            service = services[service_id]
            baseline = baseline_for(metrics, now)
            if baseline is None or len(metrics) < CONTEXT_SAMPLES // 2:
                continue
            context = rows_for(metrics[-CONTEXT_SAMPLES:])
            # Scoring is CPU-bound; off the event loop so agent runs and collection are not stalled by it.
            findings = await asyncio.to_thread(detect_latest, context, baseline, model) if model else []
            for finding in findings:
                if not await _first_time(f"anom:{org_id}:{service.key}:{finding.detector}:{finding.metric}"):
                    continue
                session.add(Anomaly(organization_id=org_id, service_id=service_id, ts=metrics[-1].ts,
                                    detector=finding.detector, metric=finding.metric, score=finding.score,
                                    value=finding.value, details=finding.details,
                                    model_version=model.metadata["version"] if model else None))
                recorded += 1
            forecast = memory_forecast(rows_for(metrics[-FORECAST_SAMPLES:])[:, 4])
            if forecast and forecast["minutes_to_limit"] <= FORECAST_HORIZON_MIN \
                    and await _first_time(f"forecast:{org_id}:{service.key}"):
                minutes = forecast["minutes_to_limit"]
                incident, new = await incidents.open_or_attach(
                    session, org_id, fingerprint=f"memory-exhaustion:{service.key}",
                    title=f"Predicted memory exhaustion on {service.name}",
                    severity="high" if minutes <= 15 else "medium", source="prediction", service_id=service_id,
                    message=f"Projected to reach {forecast['limit_mb']:.0f} MB in about {minutes:.0f} min "
                            f"(growing {forecast['slope_mb_per_min']} MB/min). Projection, not an observation.",
                    data={"forecast": forecast, "service": service.key}, actor="predictive-model")
                if new:
                    created.append(incidents.view(incident))
        await session.commit()
    for incident in created:
        await incidents.publish(org_id, {"type": "incident", "incident": incident})
        from app.agents.runner import enqueue_for_new_incident
        await enqueue_for_new_incident(org_id, UUID(incident["id"]))
    return recorded
