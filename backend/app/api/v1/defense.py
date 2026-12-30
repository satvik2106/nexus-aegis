"""Cyber defense and digital twin endpoints."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import Principal, Session, client_ip, require
from app.core import ratelimit
from app.core.errors import AppError
from app.models import (
    Membership,
    RolePermission,
    SbomComponent,
    SecurityAlert,
    SecurityEvent,
    SecurityScan,
    Simulation,
    Vulnerability,
)
from app.models.identity import Role
from app.security import owasp, posture, scans, surface
from app.services.identity import audit
from app.simulation.topology import NODES
from app.twin import engine
from app.twin import service as twin

router = APIRouter()
SecurityRead = Annotated[Principal, Depends(require("security:read"))]
SecurityManage = Annotated[Principal, Depends(require("security:manage"))]
TwinRead = Annotated[Principal, Depends(require("telemetry:read"))]
TwinRun = Annotated[Principal, Depends(require("twin:run"))]
MAX_REPORT_BYTES = 20 * 1024 * 1024


# ---- security ------------------------------------------------------------------------------------------

def _alert(a: SecurityAlert) -> dict:
    return {"id": a.id, "rule": a.rule, "source_ip": a.source_ip, "severity": a.severity, "confidence": a.confidence,
            "title": a.title, "detail": a.detail, "mitre": a.mitre, "first_seen": a.first_seen,
            "last_seen": a.last_seen, "event_count": a.event_count, "status": a.status, "incident_id": a.incident_id}


@router.get("/security/overview", tags=["security"])
async def security_overview(principal: SecurityRead, session: Session, minutes: int = Query(15, ge=1, le=360)):
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    outcomes = dict((await session.execute(select(SecurityEvent.outcome, func.count()).where(
        SecurityEvent.ts > since).group_by(SecurityEvent.outcome))).all())
    sources = (await session.execute(
        select(SecurityEvent.source_ip, func.count().label("n"),
               func.count().filter(SecurityEvent.outcome == "failure").label("failures"),
               func.count(func.distinct(SecurityEvent.username)).label("accounts"))
        .where(SecurityEvent.ts > since).group_by(SecurityEvent.source_ip)
        .order_by(func.count().filter(SecurityEvent.outcome == "failure").desc()).limit(10))).all()
    bucket = func.date_bin(timedelta(seconds=max(10, minutes * 60 // 60)), SecurityEvent.ts,
                           datetime(2000, 1, 1, tzinfo=UTC)).label("bucket")
    series = (await session.execute(
        select(bucket, func.count().filter(SecurityEvent.outcome == "failure"),
               func.count().filter(SecurityEvent.outcome == "success"),
               func.count().filter(SecurityEvent.outcome == "blocked"))
        .where(SecurityEvent.ts > since).group_by(bucket).order_by(bucket))).all()
    return {
        "window_minutes": minutes, "outcomes": outcomes, "synthetic": True,
        "top_sources": [{"source_ip": r.source_ip, "events": r.n, "failures": r.failures, "accounts": r.accounts}
                        for r in sources],
        "series": [{"ts": ts, "failure": f, "success": s, "blocked": b} for ts, f, s, b in series],
        "posture": await posture.posture(session),
    }


@router.get("/security/alerts", tags=["security"])
async def list_alerts(principal: SecurityRead, session: Session,
                      status: Literal["open", "resolved", "all"] = "all", limit: int = Query(100, ge=1, le=500)):
    query = select(SecurityAlert).order_by(SecurityAlert.last_seen.desc()).limit(limit)
    if status != "all":
        query = query.where(SecurityAlert.status == status)
    return [_alert(a) for a in await session.scalars(query)]


class AlertUpdate(BaseModel):
    status: Literal["resolved"]


@router.patch("/security/alerts/{alert_id}", tags=["security"])
async def update_alert(alert_id: UUID, body: AlertUpdate, principal: SecurityManage, request: Request,
                       session: Session):
    alert = await session.get(SecurityAlert, alert_id)
    if not alert:
        raise AppError(404, "not_found", "Alert not found")
    alert.status = body.status
    await audit(session, principal.org_id, principal.user.id, "security.alert_resolved", client_ip(request),
                ("security_alert", str(alert.id)), rule=alert.rule, source_ip=alert.source_ip)
    await session.commit()
    return _alert(alert)


@router.get("/security/events", tags=["security"])
async def list_events(principal: SecurityRead, session: Session, minutes: int = Query(15, ge=1, le=360),
                      source_ip: str | None = Query(None, max_length=45),
                      outcome: Literal["success", "failure", "blocked", "throttled"] | None = None,
                      limit: int = Query(200, ge=1, le=1000)):
    query = select(SecurityEvent).where(SecurityEvent.ts > datetime.now(UTC) - timedelta(minutes=minutes))
    if source_ip:
        query = query.where(SecurityEvent.source_ip == source_ip)
    if outcome:
        query = query.where(SecurityEvent.outcome == outcome)
    rows = await session.scalars(query.order_by(SecurityEvent.ts.desc()).limit(limit))
    return [{"id": e.id, "ts": e.ts, "kind": e.kind, "source_ip": e.source_ip, "username": e.username,
             "outcome": e.outcome, "synthetic": e.data.get("synthetic", False)} for e in rows]


@router.get("/security/posture", tags=["security"])
async def security_posture(principal: SecurityRead, session: Session):
    return await posture.posture(session)


@router.post("/security/scans", tags=["security"], status_code=201)
async def import_scan(principal: SecurityManage, request: Request, session: Session):
    """Imports a Trivy JSON, Semgrep JSON or CycloneDX SBOM produced by scripts/security-scan.sh."""
    if int(request.headers.get("content-length") or 0) > MAX_REPORT_BYTES:
        raise AppError(413, "report_too_large", "Reports are limited to 20 MB")
    raw = await request.body()
    if len(raw) > MAX_REPORT_BYTES:
        raise AppError(413, "report_too_large", "Reports are limited to 20 MB")
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise AppError(422, "invalid_json", "The report is not valid JSON") from exc
    await ratelimit.hit(f"rl:scan-import:{principal.org_id}", 30, 3600)
    parsed = scans.parse(doc)
    severity: dict[str, int] = {}
    for f in parsed.findings:
        severity[f["severity"]] = severity.get(f["severity"], 0) + 1
    scan = SecurityScan(organization_id=principal.org_id, uploaded_by=principal.user.id, kind=parsed.kind,
                        target=parsed.target, tool_version=parsed.tool_version,
                        sha256=hashlib.sha256(raw).hexdigest(),
                        summary={"findings": len(parsed.findings), "components": len(parsed.components),
                                 "severity": severity})
    session.add(scan)
    await session.flush()
    session.add_all(Vulnerability(organization_id=principal.org_id, scan_id=scan.id, scanner=parsed.kind, **f)
                    for f in parsed.findings)
    session.add_all(SbomComponent(organization_id=principal.org_id, scan_id=scan.id, **c) for c in parsed.components)
    await audit(session, principal.org_id, principal.user.id, "security.scan_imported", client_ip(request),
                ("security_scan", str(scan.id)), kind=parsed.kind, findings=len(parsed.findings))
    await session.commit()
    return _scan(scan)


def _scan(s: SecurityScan) -> dict:
    return {"id": s.id, "kind": s.kind, "target": s.target, "tool_version": s.tool_version, "sha256": s.sha256,
            "summary": s.summary, "created_at": s.created_at}


@router.get("/security/scans", tags=["security"])
async def list_scans(principal: SecurityRead, session: Session):
    return [_scan(s) for s in await session.scalars(
        select(SecurityScan).order_by(SecurityScan.created_at.desc()).limit(50))]


SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4, "unknown": 5}


@router.get("/security/vulnerabilities", tags=["security"])
async def list_vulnerabilities(principal: SecurityRead, session: Session,
                               scanner: Literal["trivy", "semgrep"] | None = None,
                               severity: Literal["critical", "high", "medium", "low", "info", "unknown"] | None = None,
                               limit: int = Query(500, ge=1, le=2000)):
    """Findings from the most recent scan of each kind."""
    latest = await posture.latest_scans(session)
    ids = [s.id for k, s in latest.items() if k in ("trivy", "semgrep") and (scanner is None or k == scanner)]
    if not ids:
        return []
    query = select(Vulnerability).where(Vulnerability.scan_id.in_(ids))
    if severity:
        query = query.where(Vulnerability.severity == severity)
    rows = sorted(await session.scalars(query.limit(limit)), key=lambda v: SEVERITY_RANK[v.severity])
    return [{"id": v.id, "scanner": v.scanner, "rule_id": v.rule_id, "package": v.package,
             "installed_version": v.installed_version, "fixed_version": v.fixed_version, "severity": v.severity,
             "title": v.title, "location": v.location, "owasp": v.owasp} for v in rows]


@router.get("/security/sbom", tags=["security"])
async def sbom(principal: SecurityRead, session: Session, q: str | None = Query(None, max_length=100),
               limit: int = Query(500, ge=1, le=5000)):
    scan = (await posture.latest_scans(session)).get("sbom")
    if not scan:
        return {"scan": None, "components": [], "total": 0}
    query = select(SbomComponent).where(SbomComponent.scan_id == scan.id)
    if q:
        query = query.where(SbomComponent.name.icontains(q, autoescape=True))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.scalars(query.order_by(SbomComponent.name).limit(limit))
    return {"scan": _scan(scan), "total": total, "components": [
        {"name": c.name, "version": c.version, "type": c.type, "purl": c.purl, "licenses": c.licenses} for c in rows]}


@router.get("/security/attack-surface", tags=["security"])
async def attack_surface(principal: SecurityRead, request: Request):
    return surface.attack_surface(request.app)


@router.get("/security/owasp", tags=["security"])
async def owasp_assessment(principal: SecurityRead, session: Session):
    latest = await posture.latest_scans(session)
    ids = [s.id for k, s in latest.items() if k in ("trivy", "semgrep")]
    counts = dict((await session.execute(select(Vulnerability.owasp, func.count()).where(
        Vulnerability.scan_id.in_(ids)).group_by(Vulnerability.owasp))).all()) if ids else {}
    return {"assessment": owasp.assessment(counts), "note": owasp.__doc__.strip()}


@router.get("/security/rbac", tags=["security"])
async def rbac_matrix(principal: SecurityRead, session: Session):
    roles = list(await session.scalars(select(Role).order_by(Role.rank.desc())))
    grants: dict[str, list[str]] = {r.name: [] for r in roles}
    for rp in await session.scalars(select(RolePermission)):
        grants.setdefault(rp.role, []).append(rp.permission)
    members = dict((await session.execute(select(Membership.role, func.count()).where(
        Membership.organization_id == principal.org_id).group_by(Membership.role))).all())
    permissions = sorted({p for ps in grants.values() for p in ps})
    return {"roles": [{"name": r.name, "rank": r.rank, "description": r.description, "members": members.get(r.name, 0),
                       "permissions": sorted(grants.get(r.name, []))} for r in roles], "permissions": permissions}


# ---- digital twin --------------------------------------------------------------------------------------

class Overrides(BaseModel):
    capacity_rps: dict[str, float] = Field(default_factory=dict)

    def apply(self) -> engine.Estate:
        estate = engine.Estate()
        for key, value in self.capacity_rps.items():
            if key not in NODES or not 1 <= value <= 100_000:
                raise AppError(422, "invalid_override", f"Invalid capacity override for {key}")
            estate.capacity[key] = value
        return estate


class FailureScenario(Overrides):
    kind: Literal["failure"]
    service_key: str = Field(max_length=60)
    duration_s: int = Field(300, ge=10, le=86_400)
    approval_minutes: float = Field(5, ge=0, le=240)


class TrafficScenario(Overrides):
    kind: Literal["traffic"]
    multiplier: float = Field(ge=1, le=100)
    approval_minutes: float = Field(5, ge=0, le=240)


Scenario = Annotated[FailureScenario | TrafficScenario, Field(discriminator="kind")]


@router.get("/twin/model", tags=["digital-twin"])
async def twin_model(principal: TwinRead, session: Session):
    return twin.model_view(engine.Estate(), await twin.context(session))


def _simulation(s: Simulation) -> dict:
    return {"id": s.id, "kind": s.kind, "params": s.params, "result": s.result, "created_at": s.created_at,
            "created_by": s.created_by}


@router.post("/twin/simulations", tags=["digital-twin"], status_code=201)
async def run_simulation(body: Scenario, principal: TwinRun, session: Session):
    await ratelimit.hit(f"rl:twin:{principal.org_id}", 120, 3600)
    estate = body.apply()
    ctx = await twin.context(session)
    if isinstance(body, FailureScenario):
        if body.service_key not in NODES:
            raise AppError(422, "invalid_target", f"Unknown service {body.service_key}")
        result = engine.compare_failure(estate, ctx["entry_rps"], body.service_key, body.duration_s,
                                        body.approval_minutes, ctx["investigate_s"])
    else:
        result = engine.compare_traffic(estate, ctx["entry_rps"], body.multiplier, body.approval_minutes,
                                        ctx["investigate_s"])
    result |= {"projected": True, "label": "Projection from the stated twin model, not an observation",
               "context": {k: v for k, v in ctx.items() if k != "observed"}}
    simulation = Simulation(organization_id=principal.org_id, created_by=principal.user.id, kind=body.kind,
                            params=body.model_dump(), result=json.loads(json.dumps(result, default=str)))
    session.add(simulation)
    await session.commit()
    return _simulation(simulation)


@router.get("/twin/simulations", tags=["digital-twin"])
async def list_simulations(principal: TwinRead, session: Session, limit: int = Query(30, ge=1, le=100)):
    rows = await session.scalars(select(Simulation).order_by(Simulation.created_at.desc()).limit(limit))
    return [{"id": s.id, "kind": s.kind, "params": s.params, "created_at": s.created_at,
             "recommended": s.result.get("recommended")} for s in rows]


@router.get("/twin/simulations/{simulation_id}", tags=["digital-twin"])
async def get_simulation(simulation_id: UUID, principal: TwinRead, session: Session):
    s = await session.get(Simulation, simulation_id)
    if not s:
        raise AppError(404, "not_found", "Simulation not found")
    return _simulation(s)
