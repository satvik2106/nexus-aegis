"""Incident lifecycle. Detections attach to the open incident with the same fingerprint instead of duplicating."""

import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import get_redis
from app.models import Incident, IncidentEvent

SEVERITY_ORDER = ["low", "medium", "high", "critical"]
STATUS_FLOW = {"open": {"investigating", "mitigated", "resolved"}, "investigating": {"mitigated", "resolved"},
               "mitigated": {"investigating", "resolved"}, "resolved": set()}


def channel(org_id: UUID) -> str:
    return f"nexus:{org_id}"


def view(incident: Incident) -> dict:
    return {"id": str(incident.id), "number": incident.number, "title": incident.title,
            "severity": incident.severity, "status": incident.status, "source": incident.source}


async def publish(org_id: UUID, payload: dict) -> None:
    await get_redis().publish(channel(org_id), json.dumps(payload, default=str))


async def add_event(session: AsyncSession, incident: Incident, kind: str, actor: str, message: str,
                    data: dict | None = None) -> IncidentEvent:
    event = IncidentEvent(organization_id=incident.organization_id, incident_id=incident.id, kind=kind,
                          actor=actor, message=message[:500], data=data or {})
    session.add(event)
    incident.updated_at = datetime.now(UTC)
    return event


async def open_or_attach(session: AsyncSession, org_id: UUID, *, fingerprint: str, title: str, severity: str,
                         source: str, message: str, service_id: UUID | None = None,
                         data: dict | None = None, actor: str = "detector") -> tuple[Incident, bool]:
    """Returns (incident, needs_investigation): true for a new incident and for a mitigated one that recurred.

    Caller commits.
    """
    # Serialise per organization so numbering and the open-fingerprint check cannot race.
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:org))"), {"org": str(org_id)})
    incident = await session.scalar(select(Incident).where(
        Incident.fingerprint == fingerprint, Incident.status != "resolved"))
    now = datetime.now(UTC)
    if incident:
        if SEVERITY_ORDER.index(severity) > SEVERITY_ORDER.index(incident.severity):
            incident.severity = severity
        recurred = incident.status == "mitigated"
        if recurred:
            incident.status = "investigating"
            incident.mitigated_at = None
            message = f"Recurred: {message}"
        await add_event(session, incident, "signal", actor, message, data)
        return incident, recurred
    number = (await session.scalar(select(func.coalesce(func.max(Incident.number), 0)))) + 1
    incident = Incident(organization_id=org_id, number=number, title=title[:200], severity=severity, status="open",
                        source=source, fingerprint=fingerprint, service_id=service_id, summary=message,
                        detected_at=now, updated_at=now)
    session.add(incident)
    await session.flush()
    await add_event(session, incident, "detected", actor, message, data)
    return incident, True


async def transition(session: AsyncSession, incident: Incident, status: str, actor: str, note: str = "") -> None:
    if status == incident.status:
        return
    if status not in STATUS_FLOW[incident.status]:
        from app.core.errors import AppError
        raise AppError(409, "invalid_transition", f"An incident cannot move from {incident.status} to {status}")
    now = datetime.now(UTC)
    previous, incident.status = incident.status, status
    if status == "mitigated":
        incident.mitigated_at = now
    if status == "resolved":
        incident.resolved_at = now
    await add_event(session, incident, "status", actor, note or f"Status changed from {previous} to {status}",
                    {"from": previous, "to": status})
