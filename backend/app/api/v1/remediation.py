"""Remediation Lab: plans, sandbox results, approval requests, execution history and rollback."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import Principal, Session, client_ip, require
from app.core import ratelimit
from app.core.errors import AppError
from app.models import Approval, Environment, Incident, RemediationExecution, RemediationPlan, User
from app.remediation import actions, deploy, pipeline, policy
from app.services import incidents as incident_service
from app.services.identity import audit

router = APIRouter(prefix="/remediation", tags=["remediation"])
Read = Annotated[Principal, Depends(require("incidents:read"))]
Run = Annotated[Principal, Depends(require("remediation:run"))]
Decide = Annotated[Principal, Depends(require("approvals:decide"))]


def _summary(p: RemediationPlan) -> dict:
    return {"id": p.id, "title": p.title, "status": p.status, "service_key": p.service_key, "release": p.release,
            "generator": p.generator, "error": p.error, "incident_id": p.incident_id, "approval_id": p.approval_id,
            "deployed_release": p.deployed_release, "created_at": p.created_at, "updated_at": p.updated_at,
            "tests_before": _counts(p.before), "tests_after": _counts(p.after)}


def _counts(run: dict) -> dict | None:
    tests = run.get("tests")
    return {k: tests[k] for k in ("passed", "failed", "total")} if tests else None


def _detail(p: RemediationPlan) -> dict:
    return _summary(p) | {"rationale": p.rationale, "diff": p.diff, "before": p.before, "after": p.after,
                          "security": p.security, "tradeoffs": p.tradeoffs.get("options", []),
                          "original_sha256": p.original_sha256, "patched_fingerprint": p.patched_sha256}


async def _connected(session, principal: Principal) -> None:
    if await session.scalar(select(Environment.id).where(Environment.organization_id == principal.org_id)) is None:
        raise AppError(409, "not_connected", "Connect the simulator first")


async def _plan(session, plan_id: UUID, lock: bool = False) -> RemediationPlan:
    query = select(RemediationPlan).where(RemediationPlan.id == plan_id)
    plan = await session.scalar(query.with_for_update() if lock else query)
    if not plan:
        raise AppError(404, "not_found", "Plan not found")
    return plan


@router.get("/release")
async def release(principal: Read, session: Session):
    """What payment-service is running now, and the builds available."""
    await _connected(session, principal)
    try:
        current = await pipeline.current_release()
    except actions.ActionError as exc:
        raise AppError(502, "simulator_unreachable", str(exc)) from exc
    return {k: current[k] for k in ("version", "module", "source", "tests", "sha256", "fingerprint", "available")}


@router.get("/plans")
async def plans(principal: Read, session: Session, limit: int = Query(50, ge=1, le=200)):
    rows = await session.scalars(select(RemediationPlan).order_by(RemediationPlan.created_at.desc()).limit(limit))
    return [_summary(p) for p in rows]


class PlanIn(BaseModel):
    incident_id: UUID | None = None


@router.post("/plans", status_code=201)
async def create_plan(body: PlanIn, principal: Run, request: Request, session: Session):
    """Reproduces the defect, patches it and tests it in the sandbox. Nothing is deployed."""
    await _connected(session, principal)
    await ratelimit.hit(f"rl:plan:{principal.org_id}", 20, 3600)
    if body.incident_id and not await session.get(Incident, body.incident_id):
        raise AppError(404, "not_found", "Incident not found")
    try:
        plan = await pipeline.build_plan(session, principal.org_id, created_by=principal.user.id,
                                         incident_id=body.incident_id)
    except actions.ActionError as exc:
        raise AppError(502, "simulator_unreachable", str(exc)) from exc
    await audit(session, principal.org_id, principal.user.id, "remediation.plan_created", client_ip(request),
                ("remediation_plan", str(plan.id)), status=plan.status)
    await session.commit()
    await session.refresh(plan)
    return _detail(plan)


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: UUID, principal: Read, session: Session):
    return _detail(await _plan(session, plan_id))


@router.post("/plans/{plan_id}/request-approval")
async def request_approval(plan_id: UUID, principal: Run, request: Request, session: Session):
    await _connected(session, principal)
    plan = await _plan(session, plan_id, lock=True)
    if plan.status != "tested":
        raise AppError(409, "not_tested", "Only a plan that passed the sandbox can be submitted")
    incident = await session.get(Incident, plan.incident_id) if plan.incident_id else None
    if incident is None:
        incident, _ = await incident_service.open_or_attach(
            session, principal.org_id, fingerprint=f"code-defect:{plan.service_key}",
            title=f"Code defect in {plan.service_key}", severity="high", source="manual",
            message="A tested patch is awaiting approval", actor=principal.user.email,
            data={"service": plan.service_key})
        plan.incident_id = incident.id
    option = pipeline.patch_option(plan)
    verdict = await policy.evaluate(option, simulator_connected=True)
    if not verdict.allowed:
        raise AppError(409, "policy_denied", "; ".join(verdict.violations))
    approval = Approval(organization_id=principal.org_id, incident_id=incident.id, run_id=None,
                        requested_by=principal.user.id, action=option["action"], risk=option["risk"],
                        status="pending", subject=option,
                        policy={"checks": verdict.checks, "violations": [], "engine": verdict.engine,
                                "allowed": True, "requires_approval": True, "option_id": option["id"]})
    session.add(approval)
    await session.flush()
    await pipeline.mark_requested(session, option, approval.id)
    await incident_service.add_event(session, incident, "approval_requested", principal.user.email,
                                     f"Approval requested: {option['description']}", {"option": option})
    await audit(session, principal.org_id, principal.user.id, "remediation.approval_requested", client_ip(request),
                ("remediation_plan", str(plan.id)))
    await session.commit()
    await incident_service.publish(principal.org_id, {
        "type": "approval", "approval_id": str(approval.id), "incident_id": str(incident.id), "status": "pending",
        "summary": option["description"]})
    await session.refresh(plan)
    return _detail(plan)


@router.post("/plans/{plan_id}/rollback")
async def rollback(plan_id: UUID, principal: Decide, request: Request, session: Session):
    await _connected(session, principal)
    plan = await _plan(session, plan_id, lock=True)
    if plan.status != "deployed":
        raise AppError(409, "not_deployed", "Only a deployed plan can be rolled back")
    try:
        detail = await deploy.rollback(plan.release)
    except actions.ActionError as exc:
        raise AppError(502, "simulator_unreachable", str(exc)) from exc
    plan.status, plan.updated_at = "rolled_back", datetime.now(UTC)
    session.add(RemediationExecution(
        organization_id=principal.org_id, plan_id=plan.id, action="rollback", target=plan.service_key,
        status="succeeded", actor=principal.user.email[:80], detail={"message": detail}))
    await audit(session, principal.org_id, principal.user.id, "remediation.rolled_back", client_ip(request),
                ("remediation_plan", str(plan.id)), release=plan.release)
    await session.commit()
    await session.refresh(plan)
    return _detail(plan)


@router.get("/executions")
async def executions(principal: Read, session: Session, limit: int = Query(100, ge=1, le=500)):
    rows = list(await session.scalars(
        select(RemediationExecution).order_by(RemediationExecution.created_at.desc()).limit(limit)))
    approvers = {}
    ids = [r.approval_id for r in rows if r.approval_id]
    if ids:
        for approval_id, email in await session.execute(
                select(Approval.id, User.email).join(User, User.id == Approval.decided_by).where(Approval.id.in_(ids))):
            approvers[approval_id] = email
    return [{"id": r.id, "created_at": r.created_at, "action": r.action, "target": r.target, "status": r.status,
             "actor": r.actor, "plan_id": r.plan_id, "message": r.detail.get("message"),
             "approved_by": approvers.get(r.approval_id)} for r in rows]
