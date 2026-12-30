"""Detect → reproduce → patch → test → security check → report. Approval and deployment happen afterwards."""

import difflib
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RemediationExecution, RemediationPlan
from app.remediation import actions, patcher, sandbox
from app.remediation.fingerprint import code_fingerprint

SERVICE = "payment-service"
BLOCKING_SEVERITY = {"medium", "high"}


async def current_release() -> dict:
    return await actions._simulator("GET", SERVICE, "/control/release")


async def build_plan(session: AsyncSession, org_id: UUID, *, created_by: UUID | None = None,
                     incident_id: UUID | None = None) -> RemediationPlan:
    """Always returns a persisted plan; a plan that could not be validated says why. Caller commits."""
    release = await current_release()
    source, tests = release["source"], release["tests"]
    if incident_id and (existing := await session.scalar(select(RemediationPlan).where(
            RemediationPlan.incident_id == incident_id, RemediationPlan.original_sha256 == release["sha256"],
            RemediationPlan.status.in_(("tested", "pending_approval"))))):
        return existing
    plan = RemediationPlan(
        organization_id=org_id, incident_id=incident_id, created_by=created_by, service_key=SERVICE,
        title=f"Patch {SERVICE} pricing (release {release['version']})", status="failed", generator="none",
        release=release["version"], original_sha256=release["sha256"], updated_at=datetime.now(UTC))
    session.add(plan)
    try:
        before = await sandbox.run({"pricing.py": source, "test_pricing.py": tests})
        plan.before = before
        failing = [c for c in before["tests"]["cases"] if not c["passed"]]
        if before["tests"]["ok"]:
            plan.error = "All tests pass on the current release; there is no reproduced defect to patch"
        elif not failing:
            plan.error = "The test run failed without reporting a failing case"
        elif (proposal := await patcher.propose(source, failing)) is None:
            plan.error = "No patch rule applies and no language model is configured to propose one"
        else:
            plan.generator, plan.rationale = proposal.generator, proposal.explanation
            plan.patched_source = proposal.patched_source
            plan.diff = "".join(difflib.unified_diff(
                source.splitlines(keepends=True), proposal.patched_source.splitlines(keepends=True),
                f"pricing.py ({release['version']})", "pricing.py (patched)"))
            if problems := patcher.guard(source, proposal.patched_source):
                plan.error = "Rejected before execution: " + "; ".join(problems)
                plan.security = {"guard": problems}
            else:
                after = await sandbox.run({"pricing.py": proposal.patched_source, "test_pricing.py": tests})
                plan.after = after
                plan.patched_sha256 = code_fingerprint(proposal.patched_source)
                new_issues = [i for i in after["security"]["issues"] if i["severity"] in BLOCKING_SEVERITY]
                plan.security = {"guard": [], "scanner": "bandit", "ran": after["security"]["ran"],
                                 "issues": after["security"]["issues"], "isolation": after.get("isolation")}
                if not after["tests"]["ok"]:
                    plan.error = f"{after['tests']['failed']} test(s) still fail with the patch"
                elif not after["security"]["ran"] or new_issues:
                    plan.error = "The security check did not pass"
                else:
                    plan.status = "tested"
    except sandbox.SandboxError as exc:
        plan.error = str(exc)
    plan.tradeoffs = {"options": [
        {"label": "Deploy the tested patch", "pro": "Fixes the defect and keeps the refactor",
         "con": "Changes running code; needs approval and a vetted build"},
        {"label": "Roll back to the previous release", "pro": "Fastest way to known behaviour",
         "con": "Loses everything else in the newer release"},
        {"label": "Escalate to the owning team", "pro": "Full human review", "con": "Errors continue meanwhile"}]}
    await session.flush()
    return plan


def patch_option(plan: RemediationPlan) -> dict:
    after = plan.after.get("tests", {})
    return {
        "id": "opt-patch", "action": "apply_code_patch", "target": SERVICE, "risk": "medium", "reversible": True,
        "expected_recovery_s": 10,
        "description": f"Deploy the tested pricing fix to {SERVICE} ({after.get('passed')}/{after.get('total')} "
                       "tests pass in the sandbox)",
        "tradeoffs": ["Changes running code; reversible by rolling back",
                      "Sandbox tests cover pricing only, not the whole service"],
        "parameters": {"plan_id": str(plan.id), "fingerprint": plan.patched_sha256, "tested": plan.status != "failed",
                       "previous_release": plan.release},
    }


async def record_execution(session: AsyncSession, org_id: UUID, option: dict, *, approval_id: UUID | None,
                           actor: str, succeeded: bool, detail: str) -> None:
    """Every executed (or failed) change leaves a row; a code patch also advances its plan. Caller commits."""
    plan_id = (option.get("parameters") or {}).get("plan_id")
    plan = await session.get(RemediationPlan, UUID(plan_id)) if plan_id else None
    session.add(RemediationExecution(
        organization_id=org_id, plan_id=plan.id if plan else None, approval_id=approval_id, action=option["action"],
        target=option.get("target") or "-", status="succeeded" if succeeded else "failed", actor=actor[:80],
        detail={"message": detail, "parameters": option.get("parameters") or {}}))
    if plan:
        plan.approval_id = approval_id or plan.approval_id
        plan.status = "deployed" if succeeded else "approved"
        plan.error = None if succeeded else detail[:500]
        if succeeded:
            release = await current_release()
            plan.deployed_release = release["version"]
        plan.updated_at = datetime.now(UTC)


async def _plan_of(session: AsyncSession, option: dict) -> RemediationPlan | None:
    plan_id = (option.get("parameters") or {}).get("plan_id")
    return await session.get(RemediationPlan, UUID(plan_id)) if plan_id else None


async def mark_requested(session: AsyncSession, option: dict, approval_id: UUID) -> None:
    if plan := await _plan_of(session, option):
        plan.status, plan.approval_id, plan.updated_at = "pending_approval", approval_id, datetime.now(UTC)


async def mark_rejected(session: AsyncSession, option: dict) -> None:
    if plan := await _plan_of(session, option):
        plan.status, plan.updated_at = "rejected", datetime.now(UTC)
