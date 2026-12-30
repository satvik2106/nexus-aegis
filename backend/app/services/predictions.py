"""Read side of the predictive layer: recorded anomalies and on-demand memory forecasts."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ml.detectors import memory_forecast
from app.models import Anomaly, Metric, Service

FORECAST_WINDOW = timedelta(minutes=5)


async def anomalies(session: AsyncSession, minutes: int, service_key: str | None = None) -> list[dict]:
    query = (select(Anomaly, Service.key).join(Service, Service.id == Anomaly.service_id)
             .where(Anomaly.ts > datetime.now(UTC) - timedelta(minutes=minutes)))
    if service_key:
        query = query.where(Service.key == service_key)
    rows = await session.execute(query.order_by(Anomaly.ts.desc()).limit(200))
    return [{"id": str(a.id), "ts": a.ts.isoformat(), "service": key, "detector": a.detector, "metric": a.metric,
             "score": a.score, "value": a.value, "model_version": a.model_version, "details": a.details}
            for a, key in rows]


async def forecasts(session: AsyncSession, service_key: str | None = None) -> list[dict]:
    query = (select(Metric.memory_mb, Service.key).join(Service, Service.id == Metric.service_id)
             .where(Metric.ts > datetime.now(UTC) - FORECAST_WINDOW).order_by(Metric.ts))
    if service_key:
        query = query.where(Service.key == service_key)
    series: dict[str, list[float]] = {}
    for memory, key in await session.execute(query):
        if memory is not None:
            series.setdefault(key, []).append(memory)
    import numpy as np

    out = []
    for key, values in series.items():
        if len(values) >= 15:
            forecast = memory_forecast(np.array(values))
            if forecast:
                out.append({"service": key, **forecast})
    return sorted(out, key=lambda f: f["minutes_to_limit"])
