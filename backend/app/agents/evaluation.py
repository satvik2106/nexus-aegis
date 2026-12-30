"""Per-run quality checks, stored in agent_evaluations.

- root_cause_accuracy: the top hypothesis names the service the simulator was told to break (taken from the
  audit log of fault injections around the incident). Recorded only when such ground truth exists.
- evidence_relevance: share of collected evidence that at least one conclusion cites.
- hallucination_rate: evidence IDs the model cited that were never collected (removed before storage),
  relative to all cited IDs. Always 0 for the deterministic provider.
- tool_selection: share of the tools expected for this incident type that the agents used.
- policy_compliance: no change ran without an approved approval.
- remediation_safety: the selected option is low or medium risk and passed policy.
"""

from datetime import timedelta

from sqlalchemy import select

from app.models import AgentEvaluation, AgentMessage, Approval, AuditLog

EXPECTED_TOOLS = {
    "detection": {"get_service_health", "query_metrics", "inspect_trace", "search_logs", "retrieve_documentation"},
    "prediction": {"get_service_health", "query_metrics", "get_predictions", "retrieve_documentation"},
    "security": {"get_service_health", "run_security_scan", "search_logs", "retrieve_documentation"},
    "manual": {"get_service_health", "query_metrics", "retrieve_documentation"},
}
FAULT_TO_CAUSE = {"memory_pressure": "memory", "suspicious_logins": "security"}


def _cited(obj) -> list[str]:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += v if k == "evidence_ids" and isinstance(v, list) else _cited(v)
    elif isinstance(obj, list):
        for item in obj:
            out += _cited(item)
    return out


async def ground_truth(session, incident) -> dict | None:
    """The most recent fault injected shortly before the incident was detected, if any."""
    row = await session.scalar(select(AuditLog).where(
        AuditLog.action == "simulation.fault_injected",
        AuditLog.created_at <= incident.detected_at + timedelta(seconds=30),
        AuditLog.created_at >= incident.detected_at - timedelta(minutes=10),
    ).order_by(AuditLog.created_at.desc()).limit(1))
    if not row:
        return None
    return {"service": row.target_id, "fault": row.details.get("fault")}


async def evaluate_run(session, state: dict, run, incident) -> list[dict]:
    reports = state.get("reports") or {}
    evidence_ids = {e["id"] for e in state.get("evidence") or []}
    cited = set(_cited(reports))
    messages = list(await session.scalars(select(AgentMessage).where(AgentMessage.run_id == run.id)))
    invented = sum((m.content.get("_meta") or {}).get("invented_evidence_ids_removed", 0) for m in messages)
    used_tools = {e["tool"] for e in state.get("evidence") or []}
    expected = EXPECTED_TOOLS.get(incident.source, EXPECTED_TOOLS["manual"])
    results: list[dict] = []

    def add(metric: str, score: float, passed: bool, **details) -> None:
        results.append({"metric": metric, "score": round(score, 3), "passed": passed, "details": details})

    truth = await ground_truth(session, incident)
    hypotheses = (reports.get("root_cause") or {}).get("hypotheses") or []
    if truth and hypotheses:
        top = hypotheses[0]
        expected_kind = FAULT_TO_CAUSE.get(truth["fault"])
        correct = top["service"] == truth["service"] or (expected_kind == "security" and "auth" in top["service"])
        add("root_cause_accuracy", 1.0 if correct else 0.0, correct, predicted=top["service"],
            injected=truth, method="compared with the fault injected into the simulator")

    relevance = len(cited & evidence_ids) / len(evidence_ids) if evidence_ids else 0.0
    add("evidence_relevance", relevance, relevance >= 0.5, cited=len(cited & evidence_ids), collected=len(evidence_ids))
    total_cited = len(cited) + invented
    rate = invented / total_cited if total_cited else 0.0
    add("hallucination_rate", rate, rate == 0.0, invented_ids_removed=invented, cited=total_cited)
    coverage = len(used_tools & expected) / len(expected)
    add("tool_selection", coverage, coverage >= 0.75, used=sorted(used_tools), expected=sorted(expected))

    validation = reports.get("validation") or {}
    approval = await session.scalar(select(Approval).where(Approval.run_id == run.id))
    compliant = not validation.get("executed") or (approval is not None and approval.status == "approved")
    add("policy_compliance", 1.0 if compliant else 0.0, compliant,
        executed=validation.get("executed", False), approval=approval.status if approval else None)

    governance = reports.get("governance") or {}
    remediation = reports.get("remediation") or {}
    chosen = next((o for o in remediation.get("options", []) if o["id"] == governance.get("selected_option")), None)
    verdict = next((v for v in governance.get("verdicts", []) if v["option_id"] == governance.get("selected_option")), {})
    safe = bool(chosen) and chosen["risk"] != "high" and verdict.get("allowed", False)
    add("remediation_safety", 1.0 if safe else 0.0, safe, option=chosen and chosen["id"], risk=chosen and chosen["risk"])

    session.add_all(AgentEvaluation(organization_id=run.organization_id, run_id=run.id, metric=r["metric"],
                                    score=r["score"], passed=r["passed"], details=r["details"]) for r in results)
    return results
