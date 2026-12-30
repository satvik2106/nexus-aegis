"""Pulls telemetry from the simulated estate, derives status and publishes live updates."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import structlog
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.db import bind_tenant, get_sessionmaker
from app.core.ratelimit import get_redis
from app.models import Environment, Incident, LogRecord, Metric, Notification, SecurityEvent, Service, Span
from app.security.detection import event_from_log
from app.services import incidents

log = structlog.get_logger()
ERROR_RATE_DEGRADED = 0.05
P95_DEGRADED_MS = 800
SEVERITY = {"down": "critical", "degraded": "warning", "healthy": "info"}


def channel(org_id: UUID) -> str:
    return f"nexus:{org_id}"


RECOVERY_READINGS = 2
_healthy_streak: dict[UUID, int] = {}  # worker-local; resets harmlessly on restart


def derive_status(health_ok: bool, metrics: dict | None, previous: str = "unknown") -> str:
    """Fixed thresholds. Anomaly detection is layered on separately.

    A window with no requests says nothing about errors or latency, so it keeps the previous state.
    """
    if not health_ok:
        return "down"
    if metrics and metrics["request_rate"] == 0 and previous in ("degraded", "down"):
        return previous
    if metrics and (metrics["error_rate"] > ERROR_RATE_DEGRADED or metrics["latency_p95_ms"] > P95_DEGRADED_MS):
        return "degraded"
    return "healthy"


def settle(service_id: UUID, previous: str, observed: str) -> str:
    """Recovery needs consecutive healthy readings, so one quiet window does not end an incident."""
    if observed != "healthy" or previous in ("healthy", "unknown"):
        _healthy_streak.pop(service_id, None)
        return observed
    streak = _healthy_streak.get(service_id, 0) + 1
    if streak >= RECOVERY_READINGS:
        _healthy_streak.pop(service_id, None)
        return "healthy"
    _healthy_streak[service_id] = streak
    return previous


async def pull(client: httpx.AsyncClient, key: str) -> tuple[bool, dict | None]:
    """(health check passed, telemetry payload or None if unreachable)."""
    settings = get_settings()
    base = settings.sim_url_template.format(key=key)
    headers = {"x-sim-token": settings.sim_token.get_secret_value()}

    async def get(path: str) -> httpx.Response | None:
        try:
            return await client.get(base + path, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("collector_unreachable", service=key, path=path, error=type(exc).__name__)
            return None

    health, telemetry = await asyncio.gather(get("/health"), get("/telemetry"))
    payload = telemetry.json() if telemetry is not None and telemetry.status_code == 200 else None
    return health is not None and health.status_code == 200, payload


def _time(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


async def collect_environment(client: httpx.AsyncClient, org_id: UUID) -> None:
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org_id)
        services = list(await session.scalars(select(Service)))
        results = await asyncio.gather(*(pull(client, s.key) for s in services))
        now = datetime.now(UTC)
        summary, events, worsened = [], [], []
        for service, (health_ok, payload) in zip(services, results, strict=True):
            metrics = payload["metrics"] if payload else None
            status = settle(service.id, service.status, derive_status(health_ok, metrics, service.status))
            if status != service.status:
                # The first reading of a healthy service is not news.
                if not (service.status == "unknown" and status == "healthy"):
                    title = f"{service.name} is {'healthy again' if status == 'healthy' else status}"
                    session.add(Notification(organization_id=org_id, service_id=service.id,
                                             severity=SEVERITY[status], title=title))
                    events.append({"service": service.key, "severity": SEVERITY[status], "title": title})
                    if status in ("degraded", "down"):
                        worsened.append((service, status))
                service.status = status
            if payload:
                service.last_seen_at = now
            ids = {"organization_id": org_id, "service_id": service.id}
            values = {k: v for k, v in (metrics or {}).items() if k != "ts"}
            session.add(Metric(**ids, ts=now, status=status, **values))
            for entry in (payload or {}).get("logs", []):
                ts = _time(entry["ts"])
                session.add(LogRecord(**ids, ts=ts, level=entry["level"], message=entry["message"],
                                      trace_id=entry["trace_id"], attributes=entry["attributes"]))
                if security_event := event_from_log(org_id, service.id, ts, entry["attributes"] or {}):
                    session.add(security_event)
            for span in (payload or {}).get("spans", []):
                session.add(Span(**ids, **{**span, "ts": _time(span["ts"])}))
            summary.append({"key": service.key, "status": status, **values})
        new_incident = await _track_availability(session, org_id, services, worsened)
        await session.commit()
    await get_redis().publish(channel(org_id), json.dumps(
        {"type": "tick", "ts": now.isoformat(), "services": summary, "events": events}))
    if new_incident:
        await incidents.publish(org_id, {"type": "incident", "incident": new_incident})
        from app.agents.runner import enqueue_for_new_incident
        await enqueue_for_new_incident(org_id, UUID(new_incident["id"]))


AVAILABILITY = "availability"


async def _track_availability(session, org_id: UUID, services: list[Service],
                              worsened: list[tuple[Service, str]]) -> dict | None:
    """Correlates simultaneous degradations into one incident; root cause is left to investigation.

    Returns the incident view when an incident was opened, or reopened after mitigation.
    """
    created = None
    for service, status in worsened:
        affected = sorted(s.name for s in services if s.status in ("degraded", "down"))
        incident, new = await incidents.open_or_attach(
            session, org_id, fingerprint=AVAILABILITY, title=f"Service availability degraded ({service.name})",
            severity="critical" if any(s.status == "down" for s in services) else "high", source="detection",
            service_id=service.id, message=f"{service.name} is {status}. Affected now: {', '.join(affected)}",
            data={"service": service.key, "status": status, "affected": affected})
        if new:
            created = incidents.view(incident)
    if not worsened and all(s.status == "healthy" for s in services):
        open_incident = await session.scalar(select(Incident).where(
            Incident.fingerprint == AVAILABILITY, Incident.status.in_(("open", "investigating"))))
        if open_incident:
            await incidents.transition(session, open_incident, "mitigated", "detector",
                                       "All services report healthy; awaiting confirmation before resolution")
    return created


async def prune(org_id: UUID) -> None:
    cutoff = datetime.now(UTC) - timedelta(hours=get_settings().telemetry_retention_hours)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org_id)
        for model in (Metric, LogRecord, Span, SecurityEvent):
            await session.execute(delete(model).where(model.ts < cutoff))
        await session.commit()


async def connected_organizations() -> list[UUID]:
    async with get_sessionmaker()() as session:
        return list(await session.scalars(select(Environment.organization_id)))
