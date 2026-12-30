"""Rule-based detections over authentication events, correlated per source address into incidents.

The rules are deliberately simple and explainable; thresholds are listed so analysts can reason about them.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import select, update

from app.core.db import bind_tenant, get_sessionmaker
from app.models import Anomaly, SecurityAlert, SecurityEvent, Service
from app.services import incidents

log = structlog.get_logger()
WINDOW = timedelta(minutes=5)
QUIET_RESOLVE = timedelta(minutes=10)
BRUTE_FORCE_FAILURES = 20
SPRAY_USERNAMES = 4
SPRAY_FAILURES = 10
SEVERITY_ORDER = ["low", "medium", "high", "critical"]
TRAFFIC_SOURCE = "aggregate"


@dataclass
class Detection:
    rule: str
    source_ip: str
    severity: str
    confidence: float
    title: str
    detail: str
    mitre: str | None
    first_seen: datetime
    last_seen: datetime
    event_count: int
    usernames: list[str] = field(default_factory=list)

    def view(self) -> dict:
        return {"rule": self.rule, "source_ip": self.source_ip, "severity": self.severity,
                "confidence": self.confidence, "title": self.title, "detail": self.detail, "mitre": self.mitre,
                "first_seen": self.first_seen.isoformat(), "last_seen": self.last_seen.isoformat(),
                "event_count": self.event_count}


def evaluate(events: list[SecurityEvent]) -> list[Detection]:
    """Pure function over one window of authentication events."""
    by_ip: dict[str, list[SecurityEvent]] = defaultdict(list)
    for event in events:
        by_ip[event.source_ip].append(event)
    out: list[Detection] = []
    for ip, rows in by_ip.items():
        failures = [e for e in rows if e.outcome == "failure"]
        successes = [e for e in rows if e.outcome == "success"]
        if not failures:
            continue
        first, last = min(e.ts for e in rows), max(e.ts for e in rows)
        targeted = sorted({e.username for e in failures if e.username})
        if len(failures) >= BRUTE_FORCE_FAILURES:
            out.append(Detection(
                "brute_force", ip, "high", round(min(0.98, 0.6 + len(failures) / 250), 2),
                f"Brute-force sign-in attempts from {ip}",
                f"{len(failures)} failed sign-ins from {ip} in {int(WINDOW.total_seconds() // 60)} min "
                f"(threshold {BRUTE_FORCE_FAILURES}).", "T1110", first, last, len(failures), targeted))
        if len(targeted) >= SPRAY_USERNAMES and len(failures) >= SPRAY_FAILURES:
            out.append(Detection(
                "password_spraying", ip, "high", round(min(0.95, 0.5 + len(targeted) / 20), 2),
                f"Password spraying across {len(targeted)} accounts from {ip}",
                f"Failed sign-ins for {', '.join(targeted[:8])} from one address.",
                "T1110.003", first, last, len(failures), targeted))
        if successes and len(failures) >= BRUTE_FORCE_FAILURES:
            accounts = sorted({e.username for e in successes if e.username})
            out.append(Detection(
                "account_compromise", ip, "critical", 0.9,
                f"Likely account compromise from {ip}",
                f"{len(successes)} successful sign-in(s) as {', '.join(accounts) or 'unknown'} from an address with "
                f"{len(failures)} recent failures. Treat the account as compromised.",
                "T1078", first, last, len(successes), accounts))
    return out


def traffic_detection(anomalies: list[Anomaly]) -> Detection | None:
    """A statistical request-rate anomaly at the gateway, the only entry point, is abnormal API use."""
    if not anomalies:
        return None
    peak = max(anomalies, key=lambda a: a.value or 0)
    baseline = peak.details.get("baseline")
    ratio = f" ({peak.value / baseline:.1f}x baseline)" if baseline else ""
    return Detection(
        "traffic_anomaly", TRAFFIC_SOURCE, "medium", 0.7, "Abnormal request volume at the API gateway",
        f"Gateway request rate {peak.value:.1f} rps{ratio}. Could be a surge of legitimate use or automated abuse.",
        "T1498", min(a.ts for a in anomalies), max(a.ts for a in anomalies), len(anomalies))


async def window(session, now: datetime | None = None, minutes: int = 5) -> list[SecurityEvent]:
    since = (now or datetime.now(UTC)) - timedelta(minutes=minutes)
    return list(await session.scalars(select(SecurityEvent).where(SecurityEvent.ts > since)))


async def current_detections(session, minutes: int = 5) -> list[Detection]:
    now = datetime.now(UTC)
    found = evaluate(await window(session, now, minutes))
    gateway = select(Service.id).where(Service.key == "api-gateway").scalar_subquery()
    traffic = list(await session.scalars(select(Anomaly).where(
        Anomaly.service_id == gateway, Anomaly.metric == "request_rate", Anomaly.detector == "statistical",
        Anomaly.ts > now - timedelta(minutes=min(minutes, 3)))))
    if t := traffic_detection(traffic):
        found.append(t)
    return found


async def _upsert(session, org_id: UUID, d: Detection) -> tuple[SecurityAlert, bool]:
    """Returns (alert, changed) where changed means new or escalated."""
    alert = await session.scalar(select(SecurityAlert).where(
        SecurityAlert.rule == d.rule, SecurityAlert.source_ip == d.source_ip, SecurityAlert.status == "open"))
    if alert is None:
        alert = SecurityAlert(organization_id=org_id, rule=d.rule, source_ip=d.source_ip, severity=d.severity,
                              confidence=d.confidence, title=d.title, detail=d.detail, mitre=d.mitre,
                              first_seen=d.first_seen, last_seen=d.last_seen, event_count=d.event_count)
        session.add(alert)
        await session.flush()
        return alert, True
    escalated = SEVERITY_ORDER.index(d.severity) > SEVERITY_ORDER.index(alert.severity)
    alert.last_seen = max(alert.last_seen, d.last_seen)
    alert.event_count = max(alert.event_count, d.event_count)
    alert.confidence = max(alert.confidence, d.confidence)
    alert.detail = d.detail
    if escalated:
        alert.severity = d.severity
    return alert, escalated


INCIDENT_SEVERITY = {"low": "low", "medium": "medium", "high": "high", "critical": "critical"}


async def detect_security(org_id: UUID) -> list[dict]:
    """Runs the rules for one organization; returns views of newly opened incidents."""
    created: list[dict] = []
    now = datetime.now(UTC)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org_id)
        detections = await current_detections(session)
        auth = await session.scalar(select(Service.id).where(Service.key == "auth-service"))
        gateway = await session.scalar(select(Service.id).where(Service.key == "api-gateway"))
        for d in sorted(detections, key=lambda x: SEVERITY_ORDER.index(x.severity)):
            alert, changed = await _upsert(session, org_id, d)
            if not changed:
                continue
            # Every alert from one address belongs to one incident; traffic anomalies have their own.
            fingerprint = f"security:{d.source_ip}"
            incident, new = await incidents.open_or_attach(
                session, org_id, fingerprint=fingerprint, title=d.title, severity=INCIDENT_SEVERITY[d.severity],
                source="security", service_id=gateway if d.source_ip == TRAFFIC_SOURCE else auth,
                message=f"{d.title}. {d.detail}", data={"alert": d.view(), "synthetic": True},
                actor="security-detector")
            alert.incident_id = incident.id
            if new:
                created.append(incidents.view(incident))
        await session.execute(update(SecurityAlert).where(
            SecurityAlert.status == "open", SecurityAlert.last_seen < now - QUIET_RESOLVE).values(status="resolved"))
        await session.commit()
    for incident in created:
        await incidents.publish(org_id, {"type": "incident", "incident": incident})
        from app.agents.runner import enqueue_for_new_incident
        await enqueue_for_new_incident(org_id, UUID(incident["id"]))
    return created


AUTH_OUTCOMES = {"auth.failed": "failure", "auth.success": "success", "auth.blocked": "blocked"}


def event_from_log(org_id: UUID, service_id: UUID, ts: datetime, attributes: dict) -> SecurityEvent | None:
    """Authentication log lines become structured security events."""
    outcome = AUTH_OUTCOMES.get(attributes.get("event", ""))
    ip = attributes.get("ip")
    if outcome is None or not isinstance(ip, str) or len(ip) > 45:
        return None
    username = attributes.get("username")
    return SecurityEvent(organization_id=org_id, service_id=service_id, ts=ts, kind=attributes["event"],
                         source_ip=ip, username=username[:80] if isinstance(username, str) else None,
                         outcome=outcome, data={"synthetic": bool(attributes.get("synthetic"))})
