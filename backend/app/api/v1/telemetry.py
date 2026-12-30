from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import httpx
import structlog
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError

from app.api.deps import Principal, Session, client_ip, require
from app.core import ratelimit
from app.core.config import get_settings
from app.core.db import SYSTEM_RANK, bind_tenant
from app.core.errors import AppError
from app.knowledge import service as knowledge
from app.models import Environment, LogRecord, Metric, Notification, Service, ServiceDependency, Span
from app.schemas.telemetry import (
    EnvironmentOut,
    EventOut,
    FaultIn,
    LogOut,
    OverviewOut,
    Point,
    ServiceOut,
    SpanOut,
    TraceSummary,
)
from app.services.identity import audit
from app.simulation.topology import FAULT_TARGETS, NODES

router = APIRouter(tags=["telemetry"])
log = structlog.get_logger()
ENV_KEY = "local-simulation"
Read = Annotated[Principal, Depends(require("telemetry:read"))]
Operate = Annotated[Principal, Depends(require("simulation:operate"))]
Minutes = Annotated[int, Query(ge=1, le=360)]
METRIC_FIELDS = ["cpu_percent", "memory_mb", "request_rate", "error_rate", "latency_p50_ms", "latency_p95_ms"]


@router.get("/simulation", response_model=EnvironmentOut)
async def environment(principal: Read, session: Session):
    holder = await session.scalar(select(Environment.organization_id).where(Environment.key == ENV_KEY))
    return {"connected": holder == principal.org_id, "available": holder in (None, principal.org_id),
            "fault_targets": FAULT_TARGETS}


@router.post("/simulation/connect", response_model=EnvironmentOut, status_code=201)
async def connect(principal: Operate, request: Request, session: Session):
    session.add(Environment(organization_id=principal.org_id, key=ENV_KEY, source="simulation"))
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError(409, "simulator_in_use", "The local simulator is already connected") from exc
    services = {key: Service(organization_id=principal.org_id, key=key, name=name, kind=kind, status="unknown")
                for key, (name, kind, _) in NODES.items()}
    session.add_all(services.values())
    await session.flush()
    session.add_all(
        ServiceDependency(organization_id=principal.org_id, service_id=services[key].id, depends_on_id=services[d].id)
        for key, (_, _, deps) in NODES.items() for d in deps)
    # Bundled runbooks include restricted documents, so seeding runs at system rank, then drops back.
    await bind_tenant(session, principal.org_id, SYSTEM_RANK)
    await knowledge.seed(session, principal.org_id)
    await bind_tenant(session, principal.org_id, principal.rank)
    await audit(session, principal.org_id, principal.user.id, "simulation.connected", client_ip(request))
    await session.commit()
    return {"connected": True, "available": True, "fault_targets": FAULT_TARGETS}


@router.delete("/simulation/connect", status_code=204)
async def disconnect(principal: Operate, request: Request, session: Session):
    """Releases the simulator and removes this organization's simulated data."""
    holder = await session.scalar(select(Environment).where(
        Environment.key == ENV_KEY, Environment.organization_id == principal.org_id))
    if not holder:
        raise AppError(404, "not_connected", "The simulator is not connected")
    await session.delete(holder)
    await session.execute(delete(Notification))
    await session.execute(delete(Service))  # dependencies and telemetry cascade
    await audit(session, principal.org_id, principal.user.id, "simulation.disconnected", client_ip(request))
    await session.commit()


async def _require_connected(session: Session, principal: Principal) -> None:
    holder = await session.scalar(select(Environment.organization_id).where(Environment.key == ENV_KEY))
    if holder != principal.org_id:
        raise AppError(409, "not_connected", "Connect the simulator first")


async def _control(method: str, key: str, body: dict | None = None, path: str = "/control/faults") -> None:
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.request(
                method, settings.sim_url_template.format(key=key) + path, json=body,
                headers={"x-sim-token": settings.sim_token.get_secret_value()})
        response.raise_for_status()
    except httpx.HTTPError as exc:
        log.error("fault_control_failed", service=key, error=str(exc))
        raise AppError(502, "simulator_unreachable", f"The simulator for {key} did not respond") from exc


@router.post("/simulation/faults", status_code=202)
async def inject_fault(body: FaultIn, principal: Operate, request: Request, session: Session):
    await _require_connected(session, principal)
    if body.service_key not in FAULT_TARGETS[body.type]:
        raise AppError(422, "invalid_target", f"{body.type} cannot be applied to {body.service_key}")
    await ratelimit.hit(f"rl:fault:{principal.org_id}", 60, 60)
    await _control("POST", body.service_key, body.model_dump(exclude={"service_key"}))
    await audit(session, principal.org_id, principal.user.id, "simulation.fault_injected", client_ip(request),
                ("service", body.service_key), fault=body.type, duration_s=body.duration_s)
    service = await session.scalar(select(Service).where(Service.key == body.service_key))
    session.add(Notification(organization_id=principal.org_id, service_id=service.id, severity="info",
                             title=f"Simulated {body.type.replace('_', ' ')} injected into {service.name}"))
    await session.commit()
    return {"status": "injected"}


@router.delete("/simulation/faults", status_code=204)
async def clear_faults(principal: Operate, request: Request, session: Session):
    await _require_connected(session, principal)
    failed = []
    # Clearing returns the estate to its starting state: faults, the payment release, blocks and rate limits.
    resets = [(key, "/control/faults") for key in NODES] + [
        ("payment-service", "/control/release"), ("auth-service", "/control/block"),
        ("api-gateway", "/control/rate-limit")]
    for key, path in resets:
        try:
            await _control("DELETE", key, path=path)
        except AppError:
            failed.append(f"{key}{path}")
    await audit(session, principal.org_id, principal.user.id, "simulation.faults_cleared", client_ip(request))
    await session.commit()
    if failed:
        raise AppError(502, "simulator_unreachable", f"Could not reset: {', '.join(failed)}")


@router.get("/services", response_model=list[ServiceOut])
async def services(principal: Read, session: Session):
    rows = list(await session.scalars(select(Service).order_by(Service.key)))
    keys = {s.id: s.key for s in rows}
    depends: dict = {s.id: [] for s in rows}
    for edge in await session.scalars(select(ServiceDependency)):
        depends[edge.service_id].append(keys[edge.depends_on_id])
    latest = {m.service_id: m for m in await session.scalars(
        select(Metric).where(Metric.ts > datetime.now(UTC) - timedelta(seconds=30))
        .ext(distinct_on(Metric.service_id)).order_by(Metric.service_id, Metric.ts.desc()))}
    return [{
        "id": s.id, "key": s.key, "name": s.name, "kind": s.kind, "status": s.status,
        "last_seen_at": s.last_seen_at, "depends_on": sorted(depends[s.id]),
        "latest": {f: getattr(latest[s.id], f) for f in METRIC_FIELDS} if s.id in latest else None,
    } for s in rows]


def _bucket(seconds: int):
    return func.date_bin(timedelta(seconds=seconds), Metric.ts, datetime(2000, 1, 1, tzinfo=UTC)).label("bucket")


@router.get("/metrics", response_model=list[Point])
async def metrics(principal: Read, session: Session, service_key: str, minutes: Minutes = 15):
    bucket = _bucket(max(2, minutes * 60 // 120))
    rows = await session.execute(
        select(bucket, *[func.avg(getattr(Metric, f)).label(f) for f in METRIC_FIELDS])
        .join(Service, Service.id == Metric.service_id)
        .where(Service.key == service_key, Metric.ts > datetime.now(UTC) - timedelta(minutes=minutes))
        .group_by(bucket).order_by(bucket))
    return [{"ts": r.bucket, **{f: getattr(r, f) for f in METRIC_FIELDS}} for r in rows]


@router.get("/overview", response_model=OverviewOut)
async def overview(principal: Read, session: Session, minutes: Minutes = 15):
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    counts = dict.fromkeys(("healthy", "degraded", "down", "unknown"), 0)
    for status, n in await session.execute(select(Service.status, func.count()).group_by(Service.status)):
        counts[status] = n
    availability = await session.scalar(
        select(100 * func.avg(case((Metric.status != "down", 1.0), else_=0.0))).where(Metric.ts > since))

    # System-wide request figures are those seen at the gateway, the only entry point.
    gateway = select(Service.id).where(Service.key == "api-gateway").scalar_subquery()
    bucket = _bucket(max(2, minutes * 60 // 90))
    rows = (await session.execute(
        select(bucket, func.avg(Metric.request_rate).label("request_rate"),
               func.avg(Metric.error_rate).label("error_rate"),
               func.avg(Metric.latency_p95_ms).label("latency_p95_ms"))
        .where(Metric.service_id == gateway, Metric.ts > since).group_by(bucket).order_by(bucket))).all()
    recent = (await session.execute(
        select(func.avg(Metric.request_rate), func.avg(Metric.error_rate), func.avg(Metric.latency_p95_ms))
        .where(Metric.service_id == gateway, Metric.ts > datetime.now(UTC) - timedelta(seconds=15)))).one()

    cell = _bucket(max(2, minutes * 60 // 45))
    worst = func.max(func.array_position(["healthy", "degraded", "down"], Metric.status)).label("worst")
    heat: dict[str, list] = {}
    for key, ts, level in await session.execute(
            select(Service.key, cell, worst).join(Service, Service.id == Metric.service_id)
            .where(Metric.ts > since).group_by(Service.key, cell).order_by(Service.key, cell)):
        heat.setdefault(key, []).append({"ts": ts, "status": ["healthy", "degraded", "down"][level - 1]})

    return {
        "window_minutes": minutes, "counts": counts, "availability_percent": availability,
        "request_rate": recent[0], "error_rate": recent[1], "latency_p95_ms": recent[2],
        "series": [{"ts": r.bucket, "request_rate": r.request_rate, "error_rate": r.error_rate,
                    "latency_p95_ms": r.latency_p95_ms} for r in rows],
        "heatmap": heat,
    }


@router.get("/logs", response_model=list[LogOut])
async def logs(principal: Read, session: Session, service_key: str | None = None,
               level: Literal["info", "warning", "error"] | None = None,
               limit: Annotated[int, Query(ge=1, le=200)] = 50):
    query = select(LogRecord, Service.key).join(Service, Service.id == LogRecord.service_id)
    if service_key:
        query = query.where(Service.key == service_key)
    if level:
        query = query.where(LogRecord.level == level)
    rows = await session.execute(query.order_by(LogRecord.ts.desc()).limit(limit))
    return [{"id": r.id, "ts": r.ts, "service_key": key, "level": r.level, "message": r.message,
             "trace_id": r.trace_id, "attributes": r.attributes} for r, key in rows]


@router.get("/traces", response_model=list[TraceSummary])
async def traces(principal: Read, session: Session, service_key: str | None = None,
                 failed_only: bool = False, limit: Annotated[int, Query(ge=1, le=50)] = 15):
    query = (select(Span.trace_id, func.min(Span.ts).label("started_at"), func.max(Span.duration_ms),
                    func.count(), func.bool_and(Span.ok))
             .where(Span.ts > datetime.now(UTC) - timedelta(minutes=15)).group_by(Span.trace_id))
    if service_key:
        query = query.where(Span.trace_id.in_(
            select(Span.trace_id).join(Service, Service.id == Span.service_id).where(Service.key == service_key)))
    if failed_only:
        query = query.having(~func.bool_and(Span.ok))
    rows = await session.execute(query.order_by(func.min(Span.ts).desc()).limit(limit))
    return [{"trace_id": t, "started_at": s, "duration_ms": d, "spans": n, "ok": ok} for t, s, d, n, ok in rows]


@router.get("/traces/{trace_id}", response_model=list[SpanOut])
async def trace(trace_id: str, principal: Read, session: Session):
    rows = (await session.execute(
        select(Span, Service.key).join(Service, Service.id == Span.service_id)
        .where(Span.trace_id == trace_id).order_by(Span.ts).limit(200))).all()
    if not rows:
        raise AppError(404, "not_found", "Trace not found")
    return [{"span_id": s.span_id, "parent_span_id": s.parent_span_id, "service_key": key, "name": s.name,
             "ts": s.ts, "duration_ms": s.duration_ms, "ok": s.ok} for s, key in rows]


@router.get("/events", response_model=list[EventOut])
async def events(principal: Read, session: Session, limit: Annotated[int, Query(ge=1, le=100)] = 30):
    rows = await session.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(limit))
    return [EventOut.model_validate(r, from_attributes=True) for r in rows]
