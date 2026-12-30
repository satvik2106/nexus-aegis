"""Incidents, agent runs (investigate / challenge / follow-up) and approvals."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agents import runner
from app.api.deps import Principal, Session, client_ip, require
from app.core import ratelimit
from app.core.errors import AppError
from app.models import (
    AgentEvaluation,
    AgentMessage,
    AgentRun,
    AgentToolCall,
    Approval,
    Incident,
    IncidentEvent,
    Service,
    User,
)
from app.remediation import actions, pipeline
from app.remediation.policy import approver_allowed
from app.services import incidents as incident_service
from app.services.identity import audit

router = APIRouter(tags=["incidents"])
Read = Annotated[Principal, Depends(require("incidents:read"))]
Manage = Annotated[Principal, Depends(require("incidents:manage"))]
RunAgents = Annotated[Principal, Depends(require("agents:run"))]
Decide = Annotated[Principal, Depends(require("approvals:decide"))]


class IncidentIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    severity: Literal["critical", "high", "medium", "low"]
    service_key: str | None = Field(None, max_length=60)
    summary: str = Field("", max_length=2000)


class IncidentPatch(BaseModel):
    status: Literal["investigating", "mitigated", "resolved"]
    note: str = Field("", max_length=500)


class RunIn(BaseModel):
    mode: Literal["investigate", "challenge", "followup"]
    parent_run_id: UUID | None = None
    challenged_service: str | None = Field(None, max_length=60)
    prompt: str | None = Field(None, min_length=3, max_length=1000)


class DecisionIn(BaseModel):
    approved: bool
    reason: str = Field("", max_length=500)


def _incident(i: Incident, service_key: str | None) -> dict:
    return {"id": i.id, "number": i.number, "title": i.title, "severity": i.severity, "status": i.status,
            "source": i.source, "service_key": service_key, "summary": i.summary, "root_cause": i.root_cause,
            "detected_at": i.detected_at, "mitigated_at": i.mitigated_at, "resolved_at": i.resolved_at,
            "updated_at": i.updated_at}


def _run(r: AgentRun) -> dict:
    return {"id": r.id, "incident_id": r.incident_id, "parent_run_id": r.parent_run_id, "mode": r.mode,
            "status": r.status, "provider": r.provider, "model": r.model, "prompt": r.prompt,
            "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
            "cost_usd": float(r.cost_usd) if r.cost_usd is not None else None, "error": r.error,
            "result": r.result, "created_at": r.created_at, "finished_at": r.finished_at,
            "requested_by": r.requested_by}


def _approval(a: Approval, emails: dict) -> dict:
    return {"id": a.id, "incident_id": a.incident_id, "run_id": a.run_id, "action": a.action, "risk": a.risk,
            "status": a.status, "subject": a.subject, "policy": a.policy, "reason": a.reason,
            "requested_by": emails.get(a.requested_by, "agent investigation (system)" if not a.requested_by else None),
            "decided_by": emails.get(a.decided_by), "created_at": a.created_at, "decided_at": a.decided_at}


async def _emails(session, ids) -> dict:
    ids = [i for i in ids if i]
    if not ids:
        return {}
    return dict((await session.execute(select(User.id, User.email).where(User.id.in_(ids)))).all())


async def _get(session, incident_id: UUID) -> Incident:
    incident = await session.get(Incident, incident_id)
    if not incident:
        raise AppError(404, "not_found", "Incident not found")
    return incident


@router.get("/incidents")
async def list_incidents(principal: Read, session: Session,
                         status: Literal["open", "investigating", "mitigated", "resolved", "active"] | None = None,
                         limit: Annotated[int, Query(ge=1, le=200)] = 50):
    query = select(Incident, Service.key).outerjoin(Service, Service.id == Incident.service_id)
    if status == "active":
        query = query.where(Incident.status != "resolved")
    elif status:
        query = query.where(Incident.status == status)
    rows = await session.execute(query.order_by(Incident.detected_at.desc()).limit(limit))
    return [_incident(i, key) for i, key in rows]


@router.post("/incidents", status_code=201)
async def create_incident(body: IncidentIn, principal: Manage, request: Request, session: Session):
    service = None
    if body.service_key:
        service = await session.scalar(select(Service).where(Service.key == body.service_key))
        if not service:
            raise AppError(422, "invalid_service", "Unknown service")
    incident, _ = await incident_service.open_or_attach(
        session, principal.org_id, fingerprint=f"manual:{datetime.now(UTC).timestamp()}", title=body.title,
        severity=body.severity, source="manual", service_id=service.id if service else None,
        message=body.summary or "Opened manually", actor=principal.user.email)
    await audit(session, principal.org_id, principal.user.id, "incident.created", client_ip(request),
                ("incident", str(incident.id)))
    await session.commit()
    await incident_service.publish(principal.org_id, {"type": "incident", "incident": incident_service.view(incident)})
    return _incident(incident, body.service_key)


@router.get("/incidents/{incident_id}")
async def get_incident(incident_id: UUID, principal: Read, session: Session):
    incident = await _get(session, incident_id)
    key = await session.scalar(select(Service.key).where(Service.id == incident.service_id)) \
        if incident.service_id else None
    events = list(await session.scalars(select(IncidentEvent).where(IncidentEvent.incident_id == incident_id)
                                        .order_by(IncidentEvent.created_at)))
    runs = list(await session.scalars(select(AgentRun).where(AgentRun.incident_id == incident_id)
                                      .order_by(AgentRun.created_at)))
    approvals = list(await session.scalars(select(Approval).where(Approval.incident_id == incident_id)
                                           .order_by(Approval.created_at)))
    emails = await _emails(session, [a.requested_by for a in approvals] + [a.decided_by for a in approvals])
    return {**_incident(incident, key),
            "events": [{"id": e.id, "kind": e.kind, "actor": e.actor, "message": e.message, "data": e.data,
                        "created_at": e.created_at} for e in events],
            "runs": [_run(r) for r in runs], "approvals": [_approval(a, emails) for a in approvals]}


@router.patch("/incidents/{incident_id}")
async def update_incident(incident_id: UUID, body: IncidentPatch, principal: Manage, request: Request,
                          session: Session):
    incident = await _get(session, incident_id)
    await incident_service.transition(session, incident, body.status, principal.user.email, body.note)
    await audit(session, principal.org_id, principal.user.id, f"incident.{body.status}", client_ip(request),
                ("incident", str(incident.id)))
    await session.commit()
    await incident_service.publish(principal.org_id, {"type": "incident", "incident": incident_service.view(incident)})
    return _incident(incident, None)


@router.post("/incidents/{incident_id}/runs", status_code=202)
async def start_run(incident_id: UUID, body: RunIn, principal: RunAgents, request: Request, session: Session):
    incident = await _get(session, incident_id)
    await ratelimit.hit(f"rl:runs:{principal.org_id}", 30, 3600)
    parent = None
    if body.parent_run_id:
        parent = await session.get(AgentRun, body.parent_run_id)
        if not parent or parent.incident_id != incident.id:
            raise AppError(404, "not_found", "Run not found for this incident")
    challenged: list[str] = []
    if body.mode == "challenge":
        if not parent or not body.challenged_service:
            raise AppError(422, "invalid_challenge", "A challenge names the run and the hypothesis service it rejects")
        challenged = list({*(parent.result or {}).get("challenged", []), body.challenged_service})
        for message in await session.scalars(select(AgentMessage).where(
                AgentMessage.run_id == parent.id, AgentMessage.agent == "root_cause")):
            message.challenged = True
        await incident_service.add_event(session, incident, "challenge", principal.user.email,
                                         f"Challenged hypothesis on {body.challenged_service}: "
                                         f"{body.prompt or 'no reason given'}",
                                         {"run_id": str(parent.id), "service": body.challenged_service})
    if body.mode == "followup":
        if not body.prompt:
            raise AppError(422, "question_required", "A follow-up needs a question")
        if parent is None:
            parent = await session.scalar(select(AgentRun).where(
                AgentRun.incident_id == incident.id, AgentRun.mode != "followup", AgentRun.status == "completed")
                .order_by(AgentRun.created_at.desc()).limit(1))
    if incident.status == "resolved" and body.mode != "followup":
        raise AppError(409, "incident_resolved", "Resolved incidents are not re-investigated")
    run = await runner.create_run(session, principal.org_id, incident.id, body.mode, principal.user.id,
                                  prompt=body.prompt, parent_run_id=parent.id if parent else None,
                                  challenged=challenged)
    await audit(session, principal.org_id, principal.user.id, f"agent_run.{body.mode}", client_ip(request),
                ("incident", str(incident.id)), run_id=str(run.id))
    await session.commit()
    await runner.enqueue(run)
    return _run(run)


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, principal: Read, session: Session):
    run = await session.get(AgentRun, run_id)
    if not run:
        raise AppError(404, "not_found", "Run not found")
    messages = await session.scalars(select(AgentMessage).where(AgentMessage.run_id == run_id)
                                     .order_by(AgentMessage.created_at))
    calls = await session.scalars(select(AgentToolCall).where(AgentToolCall.run_id == run_id)
                                  .order_by(AgentToolCall.created_at))
    evaluations = await session.scalars(select(AgentEvaluation).where(AgentEvaluation.run_id == run_id))
    return {**_run(run),
            "messages": [{"id": m.id, "agent": m.agent, "kind": m.kind, "summary": m.summary,
                          "confidence": m.confidence, "content": m.content, "challenged": m.challenged,
                          "input_tokens": m.input_tokens, "output_tokens": m.output_tokens,
                          "created_at": m.created_at} for m in messages],
            "tool_calls": [{"id": c.id, "agent": c.agent, "tool": c.tool, "arguments": c.arguments, "ok": c.ok,
                            "duration_ms": c.duration_ms, "result_summary": c.result_summary, "error": c.error,
                            "created_at": c.created_at} for c in calls],
            "evaluations": [{"metric": e.metric, "score": e.score, "passed": e.passed, "details": e.details}
                            for e in evaluations]}


@router.get("/approvals")
async def list_approvals(principal: Read, session: Session,
                         status: Literal["pending", "approved", "rejected"] | None = None):
    query = select(Approval)
    if status:
        query = query.where(Approval.status == status)
    approvals = list(await session.scalars(query.order_by(Approval.created_at.desc()).limit(100)))
    emails = await _emails(session, [a.requested_by for a in approvals] + [a.decided_by for a in approvals])
    return [_approval(a, emails) for a in approvals]


async def _apply_direct(session, principal: Principal, approval: Approval) -> None:
    """No agent run is waiting, so the approved change is executed here and recorded the same way."""
    option = approval.subject
    if approval.status != "approved":
        await pipeline.mark_rejected(session, option)
        return
    try:
        detail, ok = await actions.execute(option), True
    except actions.ActionError as exc:
        detail, ok = str(exc), False
    await pipeline.record_execution(session, principal.org_id, option, approval_id=approval.id,
                                    actor=principal.user.email, succeeded=ok, detail=detail)
    incident = await session.get(Incident, approval.incident_id)
    await incident_service.add_event(session, incident, "remediation", principal.user.email, detail,
                                     {"option": option, "succeeded": ok})


@router.post("/approvals/{approval_id}/decision")
async def decide(approval_id: UUID, body: DecisionIn, principal: Decide, request: Request, session: Session):
    approval = await session.scalar(select(Approval).where(Approval.id == approval_id).with_for_update())
    if not approval:
        raise AppError(404, "not_found", "Approval not found")
    if approval.status != "pending":
        raise AppError(409, "already_decided", f"This request was already {approval.status}")
    reasons = approver_allowed(requested_by=str(approval.requested_by) if approval.requested_by else None,
                               approver=str(principal.user.id), approver_permissions=principal.permissions)
    if reasons:
        raise AppError(403, "approval_not_allowed", "; ".join(reasons))
    approval.status = "approved" if body.approved else "rejected"
    approval.decided_by, approval.decided_at, approval.reason = principal.user.id, datetime.now(UTC), body.reason or None
    incident = await session.get(Incident, approval.incident_id)
    await incident_service.add_event(session, incident, "approval", principal.user.email,
                                     f"{approval.status.capitalize()}: {approval.subject.get('description', approval.action)}"
                                     + (f" — {body.reason}" if body.reason else ""),
                                     {"approval_id": str(approval.id), "status": approval.status})
    await audit(session, principal.org_id, principal.user.id, f"approval.{approval.status}", client_ip(request),
                ("approval", str(approval.id)), change=approval.action)
    run = await session.get(AgentRun, approval.run_id) if approval.run_id else None
    if run is None and approval.action == "apply_code_patch":  # requested from the Remediation Lab
        await _apply_direct(session, principal, approval)
    await session.commit()
    if run:
        await runner.enqueue(run, resume={"approved": body.approved, "by": principal.user.email, "reason": body.reason})
    await incident_service.publish(principal.org_id, {"type": "approval", "approval_id": str(approval.id),
                                                      "incident_id": str(approval.incident_id),
                                                      "status": approval.status})
    emails = await _emails(session, [approval.requested_by, approval.decided_by])
    return _approval(approval, emails)
