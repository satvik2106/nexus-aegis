"""The investigation workflow as a LangGraph state graph.

    orchestrator ─┬─ observability ─┐
                  ├─ cyber_defense ─┼─ root_cause ─ knowledge ─ remediation ─ governance ─ approval ─ validation ─ evaluate
                  └─ predictive ────┘
    orchestrator ── answer   (follow-up questions)

Each node computes a deterministic draft from tool results, passes it through the configured provider,
removes any cited evidence ID that does not exist, persists its structured output, and publishes it to the
War Room. State is checkpointed in PostgreSQL after every step, so a run survives a worker restart and the
approval step can wait indefinitely for a human (`interrupt`).
"""

import asyncio
import functools
import json
import operator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, TypedDict
from uuid import UUID

import structlog
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, interrupt
from pydantic import BaseModel
from sqlalchemy import select

from app.agents import schemas as s
from app.agents import tools as t
from app.agents.providers import Usage, get_provider
from app.core.db import bind_tenant, get_sessionmaker
from app.core.observability import tracer
from app.models import AgentMessage, AgentRun, Approval, AuditLog, Environment, Incident, IncidentEvent, Service
from app.remediation import actions, pipeline, policy
from app.services import incidents as incident_service

log = structlog.get_logger()
AGENT_RANK = 10  # agents cite only documents every incident reader may see
# remediation:run lets the agent build and test a plan; it never deploys
AGENT_PERMISSIONS = frozenset({"telemetry:read", "incidents:read", "knowledge:read", "security:read", "remediation:run"})
RECOVERY_WAIT_S = 45
SPAN_TARGETS = {"postgres query": "postgres", "queue push": "message-queue"}


def _merge(a: dict, b: dict) -> dict:
    return {**a, **b}


class State(TypedDict, total=False):
    run_id: str
    org_id: str
    incident_id: str
    mode: str
    question: str | None
    challenged: list[str]
    incident: dict
    plan: dict
    evidence: Annotated[list[dict], operator.add]
    reports: Annotated[dict, _merge]
    decision: dict | None


# ---- shared helpers ------------------------------------------------------------------------------------

@asynccontextmanager
async def scoped(state: State):
    async with get_sessionmaker()() as session:
        await bind_tenant(session, UUID(state["org_id"]), AGENT_RANK)
        yield session


class Collector:
    """Runs tools for one agent and numbers the evidence they produce."""

    def __init__(self, session, state: State, agent: str, prefix: str):
        self.ctx = t.ToolContext(session=session, org_id=UUID(state["org_id"]), rank=AGENT_RANK,
                                 permissions=AGENT_PERMISSIONS, caller="agent", agent=agent,
                                 run_id=UUID(state["run_id"]))
        self.prefix, self.items = prefix, []
        session.info["collector"] = self  # record() attaches this node's evidence to its message

    async def run(self, tool: str, **arguments) -> tuple[str | None, dict]:
        try:
            result = await t.call_tool(self.ctx, tool, arguments)
        except t.ToolFailure as exc:
            self.items.append({"id": None, "tool": tool, "error": f"{exc.code}: {exc}"})
            return None, {}
        evidence_id = f"{self.prefix}-{len([i for i in self.items if i.get('id')]) + 1}"
        self.items.append({"id": evidence_id, "tool": tool, "arguments": arguments,
                           "summary": result.get("summary", ""), "data": _trim(result)})
        return evidence_id, result

    @property
    def evidence(self) -> list[dict]:
        return [i for i in self.items if i.get("id")]


def _trim(result: dict, limit: int = 6000) -> dict:
    raw = json.dumps(result, default=str)
    return result if len(raw) <= limit else {"summary": result.get("summary"), "truncated": True}


def _evidence_text(evidence: list[dict]) -> str:
    return "\n".join(f"[{e['id']}] ({e['tool']}) {e['summary']}\n{json.dumps(e['data'], default=str)[:1500]}"
                     for e in evidence)


def _known_ids(state: State, extra: list[dict] | None = None) -> set[str]:
    return {e["id"] for e in (state.get("evidence") or []) + (extra or [])}


def _strip_unknown(model: BaseModel, known: set[str]) -> int:
    """Removes evidence IDs that were not collected; returns how many were removed."""
    removed = 0

    def walk(obj: Any) -> None:
        nonlocal removed
        if isinstance(obj, BaseModel):
            for name, value in obj:
                if name == "evidence_ids" and isinstance(value, list):
                    kept = [v for v in value if v in known]
                    removed += len(value) - len(kept)
                    setattr(obj, name, kept)
                else:
                    walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(model)
    return removed


async def reason(state: State, agent: str, instructions: str, draft: BaseModel,
                 evidence: list[dict]) -> tuple[BaseModel, Usage, int]:
    provider = get_provider()
    output, usage = await provider.generate(agent, instructions, _evidence_text(evidence), draft)
    invented = _strip_unknown(output, _known_ids(state, evidence))
    return output, usage, invented


async def record(session, state: State, agent: str, kind: str, summary: str, output: BaseModel | dict,
                 usage: Usage | None = None, confidence: float | None = None, invented: int = 0) -> None:
    usage = usage or Usage()
    content = output.model_dump() if isinstance(output, BaseModel) else output
    collector = session.info.pop("collector", None)
    content = {**content, "_meta": {"invented_evidence_ids_removed": invented,
                                    "provider_fallback": usage.fallback_reason,
                                    "evidence": [{"id": e["id"], "tool": e["tool"], "summary": e["summary"][:300]}
                                                 for e in (collector.evidence if collector else [])]}}
    session.add(AgentMessage(organization_id=UUID(state["org_id"]), run_id=UUID(state["run_id"]), agent=agent,
                             kind=kind, summary=summary[:500], confidence=confidence, content=content,
                             input_tokens=usage.input_tokens, output_tokens=usage.output_tokens))
    run = await session.get(AgentRun, UUID(state["run_id"]))
    run.input_tokens += usage.input_tokens
    run.output_tokens += usage.output_tokens
    if usage.cost_usd is not None and run.cost_usd is not None:
        run.cost_usd += usage.cost_usd
    elif usage.cost_usd is None:
        run.cost_usd = None  # an unpriced call makes the total unknown rather than understated
    await session.commit()
    await incident_service.publish(UUID(state["org_id"]), {
        "type": "agent", "run_id": state["run_id"], "incident_id": state["incident_id"], "agent": agent,
        "kind": kind, "summary": summary[:500], "confidence": confidence})


def _report(state: State, agent: str) -> dict:
    return (state.get("reports") or {}).get(agent) or {}


def _evidence_by_tool(state: State, tool: str) -> list[dict]:
    return [e for e in state.get("evidence") or [] if e["tool"] == tool]


# ---- nodes ---------------------------------------------------------------------------------------------

async def orchestrator(state: State) -> dict:
    async with scoped(state) as session:
        incident = await session.get(Incident, UUID(state["incident_id"]))
        events = list(await session.scalars(select(IncidentEvent).where(
            IncidentEvent.incident_id == incident.id).order_by(IncidentEvent.created_at)))
        focus: list[str] = []
        for event in events:
            for key in [event.data.get("service"), *event.data.get("affected_keys", [])]:
                if key and key not in focus:
                    focus.append(key)
        unhealthy = [svc.key for svc in await session.scalars(select(Service).where(Service.status != "healthy"))]
        focus += [k for k in unhealthy if k not in focus]
        specialists = ["observability", "predictive"]
        if incident.source == "security" or "auth-service" in focus:
            specialists.append("cyber_defense")
        draft = s.InvestigationPlan(
            objective=f"Find the root cause of incident #{incident.number} ({incident.title}) and a safe remedy",
            specialists=specialists, focus_services=focus[:6],
            rationale=("Observability and predictive analysis always run; cyber defense joins when the incident "
                       "is security-related or involves auth-service."
                       + (" Re-investigation after a challenged hypothesis: gather wider evidence."
                          if state["mode"] == "challenge" else "")))
        plan, usage, _ = await reason(state, "orchestrator", "Plan which specialists to involve.", draft, [])
        if incident.status == "open":
            await incident_service.transition(session, incident, "investigating", "agent:orchestrator",
                                              "Agent investigation started")
        snapshot = {"number": incident.number, "title": incident.title, "severity": incident.severity,
                    "source": incident.source, "summary": incident.summary,
                    "detected_at": incident.detected_at.isoformat(),
                    "signals": [e.data for e in events if e.kind in ("detected", "signal")][-20:]}
        await record(session, state, "orchestrator", "plan", plan.objective, plan, usage)
    return {"incident": snapshot, "plan": plan.model_dump()}


async def observability(state: State) -> dict:
    async with scoped(state) as session:
        c = Collector(session, state, "observability", "OBS")
        health_id, health = await c.run("get_service_health")
        unhealthy = [r["service"] for r in health.get("services", []) if r["status"] != "healthy"]
        targets = list(dict.fromkeys(unhealthy + state["plan"]["focus_services"]))[:4]
        if state["mode"] == "challenge":
            targets = list(dict.fromkeys(targets + [r["service"] for r in health.get("services", [])]))[:8]
        metric_ids = {}
        for key in targets:
            metric_ids[key], _ = await c.run("query_metrics", service_key=key, minutes=10)
        trace_id, trace = await c.run("inspect_trace", service_key="api-gateway", failed_only=True)
        extra_traces = []
        if state["mode"] == "challenge":
            for key in unhealthy[:3]:
                eid, data = await c.run("inspect_trace", service_key=key, failed_only=True)
                extra_traces.append((eid, data))
        logs_id, logs = await c.run("search_logs", level="error", minutes=10, limit=50)
        mismatch_id, mismatch = None, {}
        if "payment-service" in unhealthy:
            mismatch_id, mismatch = await c.run("search_logs", service_key="payment-service", level="error",
                                                contains="ledger mismatch", minutes=10, limit=3)
        findings = []
        if unhealthy:
            findings.append(s.Finding(title=f"{len(unhealthy)} services unhealthy", confidence=0.95,
                                      detail="; ".join(f"{r['service']}={r['status']}" for r in health["services"]
                                                       if r["status"] != "healthy"),
                                      evidence_ids=[health_id] + [metric_ids[k] for k in unhealthy if metric_ids.get(k)]))
        for eid, data in [(trace_id, trace), *extra_traces]:
            failure = data.get("deepest_failure") if data else None
            if failure:
                findings.append(s.Finding(
                    title=f"Traces fail first at {failure['service']} ({failure['name']})", confidence=0.8,
                    detail=data["summary"], evidence_ids=[eid]))
        if logs.get("lines"):
            findings.append(s.Finding(title="Error logs in the last 10 minutes", detail=logs["summary"],
                                      confidence=0.7, evidence_ids=[logs_id]))
        if mismatch.get("lines"):
            findings.append(s.Finding(title="payment-service totals disagree with the ledger", confidence=0.95,
                                      detail=mismatch["lines"][0]["message"], evidence_ids=[mismatch_id]))
        if not findings:
            findings.append(s.Finding(title="No observable failure right now", confidence=0.6,
                                      detail=health.get("summary", "No data"), evidence_ids=[i for i in [health_id] if i]))
        report, usage, invented = await reason(
            state, "observability", "Summarise what the telemetry shows.", s.SpecialistReport(findings=findings),
            c.evidence)
        await record(session, state, "observability", "findings",
                     "; ".join(f.title for f in report.findings), report, usage, invented=invented)
    return {"evidence": c.evidence, "reports": {"observability": report.model_dump()}}


async def cyber_defense(state: State) -> dict:
    if "cyber_defense" not in state["plan"]["specialists"]:
        return {"reports": {"cyber_defense": {"findings": [], "skipped": True}}}
    async with scoped(state) as session:
        c = Collector(session, state, "cyber_defense", "SEC")
        scan_id, scan = await c.run("run_security_scan", minutes=15)
        findings = [s.Finding(title=d["title"], detail=d["detail"], confidence=d["confidence"],
                              evidence_ids=[scan_id]) for d in scan.get("detections", [])]
        if not findings:
            findings.append(s.Finding(title="No suspicious authentication activity", confidence=0.7,
                                      detail=scan.get("summary", "Scan returned no detections"),
                                      evidence_ids=[i for i in [scan_id] if i]))
        report, usage, invented = await reason(
            state, "cyber_defense", "Assess whether the incident involves malicious activity.",
            s.SpecialistReport(findings=findings), c.evidence)
        await record(session, state, "cyber_defense", "findings",
                     "; ".join(f.title for f in report.findings), report, usage, invented=invented)
    return {"evidence": c.evidence, "reports": {"cyber_defense": report.model_dump()}}


async def predictive(state: State) -> dict:
    async with scoped(state) as session:
        c = Collector(session, state, "predictive", "PRD")
        pred_id, pred = await c.run("get_predictions", minutes=15)
        findings = []
        for f in pred.get("forecasts", []):
            findings.append(s.Finding(
                title=f"Projected memory exhaustion on {f['service']} in ~{f['minutes_to_limit']:.0f} min",
                detail=f"Memory growing {f['slope_mb_per_min']} MB/min (R² {f['r2']}). Linear projection.",
                confidence=min(0.9, f["r2"]), evidence_ids=[pred_id]))
        by_service: dict[str, list[str]] = {}
        for a in pred.get("anomalies", []):
            by_service.setdefault(a["service"], []).append(f"{a['detector']}:{a['metric']}")
        for key, kinds in by_service.items():
            findings.append(s.Finding(title=f"Anomalies on {key}", detail=", ".join(sorted(set(kinds))),
                                      confidence=0.75, evidence_ids=[pred_id]))
        if not findings:
            findings.append(s.Finding(title="No anomalies or forecasts", detail=pred.get("summary", ""),
                                      confidence=0.6, evidence_ids=[i for i in [pred_id] if i]))
        report, usage, invented = await reason(
            state, "predictive", "Interpret anomaly detections and forecasts.", s.SpecialistReport(findings=findings),
            c.evidence)
        await record(session, state, "predictive", "findings",
                     "; ".join(f.title for f in report.findings), report, usage, invented=invented)
    return {"evidence": c.evidence, "reports": {"predictive": report.model_dump()}}


DEFECT_CAUSE = "Defective payment-service release: pricing disagrees with the ledger"


def rank_root_causes(state: State, graph_edges: dict[str, list[str]]) -> list[s.Hypothesis]:
    """Scores unhealthy services by how much of the outage each one explains."""
    health_ev = _evidence_by_tool(state, "get_service_health")
    statuses = {r["service"]: r["status"] for e in health_ev[:1] for r in e["data"].get("services", [])}
    unhealthy = {k for k, v in statuses.items() if v != "healthy"}
    traces = _evidence_by_tool(state, "inspect_trace")
    trace_points: dict[str, list[str]] = {}
    for e in traces:
        failure = e["data"].get("deepest_failure")
        if failure:
            target = SPAN_TARGETS.get(failure["name"], failure["service"])
            trace_points.setdefault(target, []).append(e["id"])
    predictions = _evidence_by_tool(state, "get_predictions")
    forecasts = {f["service"]: e["id"] for e in predictions for f in e["data"].get("forecasts", [])}
    security = [e for e in _evidence_by_tool(state, "run_security_scan") if e["data"].get("detections")]

    def dependents(key: str) -> set[str]:
        seen, stack = set(), [key]
        while stack:
            for parent, deps in graph_edges.items():
                if stack[-1] in deps and parent not in seen:
                    seen.add(parent)
                    stack.append(parent)
            stack.pop()
        return seen

    health_id = health_ev[0]["id"] if health_ev else None
    hypotheses = []
    for key in unhealthy | set(trace_points):
        deps_ok = all(statuses.get(d) == "healthy" for d in graph_edges.get(key, []))
        explained = dependents(key) & unhealthy
        coverage = (len(explained) + (1 if key in unhealthy else 0)) / max(1, len(unhealthy))
        score = 0.35 * coverage + (0.3 if deps_ok else 0.0) + (0.25 if key in trace_points else 0.0)
        score += 0.1 if statuses.get(key) == "down" else 0.0
        ids = [i for i in [health_id, *trace_points.get(key, [])] if i]
        reason_parts = [f"explains {len(explained)} of {len(unhealthy)} unhealthy services through dependencies"]
        if deps_ok:
            reason_parts.append("its own dependencies are healthy")
        if key in trace_points:
            reason_parts.append("failing traces first fail on it")
        status = statuses.get(key, "unreachable from traces")
        hypotheses.append(s.Hypothesis(service=key, cause=f"{key} is {status} and failing requests that depend on it",
                                       confidence=round(min(0.95, score), 2), evidence_ids=ids,
                                       rationale="; ".join(reason_parts)))
    for e in _evidence_by_tool(state, "search_logs"):
        if e.get("arguments", {}).get("contains") == "ledger mismatch" and e["data"].get("lines"):
            hypotheses.append(s.Hypothesis(
                service="payment-service", cause=DEFECT_CAUSE, confidence=0.95, evidence_ids=[e["id"]],
                rationale="The service's own reconciliation rejects totals: a code defect, not an outage"))
    for key, eid in forecasts.items():
        hypotheses.append(s.Hypothesis(service=key, cause=f"Memory leak in {key}", confidence=0.8,
                                       evidence_ids=[eid], rationale="Sustained linear memory growth with flat traffic"))
    for e in security:
        top = e["data"]["detections"][0]
        hypotheses.append(s.Hypothesis(service="auth-service", cause=top["title"], confidence=top["confidence"],
                                       evidence_ids=[e["id"]], rationale=top["detail"][:300]))
    return sorted(hypotheses, key=lambda h: -h.confidence)


async def root_cause(state: State) -> dict:
    async with scoped(state) as session:
        graph = await t.dependency_graph(session)
        edges = {n: list(graph.successors(n)) for n in graph}
        ranked = rank_root_causes(state, edges)
        challenged = set(state.get("challenged") or [])
        kept = [h for h in ranked if h.service not in challenged]
        excluded = [f"{h.service}: {h.cause}" for h in ranked if h.service in challenged]
        draft = s.RootCauseReport(hypotheses=kept[:5], excluded=excluded)
        report, usage, invented = await reason(
            state, "root_cause", "Rank root-cause hypotheses. Hypotheses a human rejected must stay excluded.",
            draft, state.get("evidence") or [])
        report.hypotheses = [h for h in report.hypotheses if h.service not in challenged]
        top = report.hypotheses[0] if report.hypotheses else None
        summary = f"Most likely: {top.cause} (confidence {top.confidence:.0%})" if top else "No hypothesis supported"
        await record(session, state, "root_cause", "hypotheses", summary, report, usage,
                     confidence=top.confidence if top else None, invented=invented)
    return {"reports": {"root_cause": report.model_dump()}}


async def knowledge(state: State) -> dict:
    hypotheses = _report(state, "root_cause").get("hypotheses") or []
    query = f"{hypotheses[0]['service']} {hypotheses[0]['cause']} mitigate" if hypotheses \
        else state["incident"]["title"]
    async with scoped(state) as session:
        c = Collector(session, state, "knowledge", "KNW")
        docs_id, docs = await c.run("retrieve_documentation", query=query, limit=5)
        citations = docs.get("citations", [])
        guidance = [s.Guidance(step=f"{c_['title']} — {c_['heading']}: {c_['snippet'][:220]}", citation=i)
                    for i, c_ in enumerate(citations[:4])]
        report, usage, invented = await reason(
            state, "knowledge", "Turn the cited passages into guidance; every step must point to a citation index.",
            s.KnowledgeReport(guidance=guidance), c.evidence)
        report.guidance = [g for g in report.guidance if 0 <= g.citation < len(citations)]
        content = {**report.model_dump(), "citations": citations, "evidence_id": docs_id}
        await record(session, state, "knowledge", "guidance",
                     f"{len(report.guidance)} steps from {len({c_['document_id'] for c_ in citations})} documents",
                     content, usage, invented=invented)
    return {"evidence": c.evidence, "reports": {"knowledge": content}}


def remediation_options(top: dict | None, incident: dict, security: list[dict]) -> s.RemediationPlan:
    options: list[s.RemediationOption] = []
    if top and top["cause"].startswith("Memory leak"):
        options.append(s.RemediationOption(
            id="opt-restart", action="restart_node", target=top["service"], risk="low", reversible=False,
            expected_recovery_s=10, description=f"Restart {top['service']} to release leaked memory",
            tradeoffs=["Drops in-flight requests on that node", "Buys time; does not fix the leak's cause"]))
    elif top and top["cause"] == DEFECT_CAUSE:
        pass  # a restart would not fix code; the tested patch option is attached by the remediation node
    elif security:
        ip = security[0].get("source_ip")
        options.append(s.RemediationOption(
            id="opt-block", action="block_source", target="api-gateway", risk="low", reversible=True,
            expected_recovery_s=5, description=f"Block traffic from {ip} at the gateway",
            tradeoffs=["Legitimate users behind that address are blocked too", "Attacker may rotate addresses"]))
    elif top:
        options.append(s.RemediationOption(
            id="opt-restart", action="restart_node", target=top["service"], risk="low", reversible=False,
            expected_recovery_s=10, description=f"Restart {top['service']} (the most likely root cause)",
            tradeoffs=["Brief interruption of that node", "If the hypothesis is wrong, the outage continues"]))
        options.append(s.RemediationOption(
            id="opt-ratelimit", action="rate_limit_gateway", target="api-gateway", risk="medium", reversible=True,
            expected_recovery_s=None, description="Rate-limit the gateway to shed load while the cause is fixed",
            tradeoffs=["Some user requests are rejected", "Reduces pressure but does not repair the fault"]))
    options.append(s.RemediationOption(
        id="opt-escalate", action="escalate", target=None, risk="low", reversible=True,
        description="Hand over to the on-call engineer without automated change",
        tradeoffs=["Slower recovery", "No risk from automation"]))
    return s.RemediationPlan(options=options, recommended=options[0].id)


async def remediation(state: State) -> dict:
    hypotheses = _report(state, "root_cause").get("hypotheses") or []
    top = hypotheses[0] if hypotheses and hypotheses[0]["confidence"] >= 0.4 else None
    security = [d for e in _evidence_by_tool(state, "run_security_scan") for d in e["data"].get("detections", [])
                if d.get("source_ip")]
    draft = remediation_options(top, state["incident"], security)
    async with scoped(state) as session:
        c = Collector(session, state, "remediation", "FIX")
        patch = None
        if top and top["cause"] == DEFECT_CAUSE:
            _, built = await c.run("generate_remediation_plan", incident_id=state["incident_id"])
            if patch := built.get("option"):
                draft.options.insert(0, s.RemediationOption.model_validate(patch))
                draft.recommended = patch["id"]
        plan, usage, invented = await reason(
            state, "remediation", "Propose remediation options from the allowed actions, with trade-offs.",
            draft, (state.get("evidence") or []) + c.evidence)
        if plan.recommended not in {o.id for o in plan.options}:
            plan.recommended = plan.options[0].id
        content = plan.model_dump()
        if security:
            for option in content["options"]:
                if option["action"] == "block_source":
                    option["parameters"] = {"ip": security[0]["source_ip"]}
        for option in content["options"]:  # parameters come from the pipeline, never from a model
            if option["action"] == "apply_code_patch":
                option["parameters"] = patch["parameters"] if patch else {}
        chosen = next(o for o in content["options"] if o["id"] == plan.recommended)
        await record(session, state, "remediation", "plan", f"Recommended: {chosen['description']}", content,
                     usage, invented=invented)
    return {"evidence": c.evidence, "reports": {"remediation": content}}


async def governance(state: State) -> dict:
    plan = _report(state, "remediation")
    async with scoped(state) as session:
        connected = await session.scalar(select(Environment.id).where(
            Environment.organization_id == UUID(state["org_id"]))) is not None
        verdicts = []
        for option in plan["options"]:
            decision = await policy.evaluate(option, simulator_connected=connected)
            verdicts.append(s.PolicyVerdict(option_id=option["id"], allowed=decision.allowed,
                                            requires_approval=decision.requires_approval,
                                            checks=decision.checks, violations=decision.violations).model_dump()
                            | {"engine": decision.engine})
        chosen_id = plan["recommended"]
        if not next(v for v in verdicts if v["option_id"] == chosen_id)["allowed"]:
            chosen_id = next(v["option_id"] for v in verdicts if v["allowed"])
        content = {"verdicts": verdicts, "selected_option": chosen_id}
        chosen = next(v for v in verdicts if v["option_id"] == chosen_id)
        summary = (f"{chosen_id}: allowed, " + ("requires human approval" if chosen["requires_approval"]
                                                 else "no approval needed")) if chosen["allowed"] else "Nothing allowed"
        await record(session, state, "governance", "verdict", summary, content)
    return {"reports": {"governance": content}}


async def approval(state: State) -> dict:
    gov = _report(state, "governance")
    option = next(o for o in _report(state, "remediation")["options"] if o["id"] == gov["selected_option"])
    verdict = next(v for v in gov["verdicts"] if v["option_id"] == option["id"])
    if not verdict["requires_approval"]:
        return {"decision": {"approved": False, "skipped": True, "option": option}}
    async with scoped(state) as session:
        run = await session.get(AgentRun, UUID(state["run_id"]))
        existing = await session.scalar(select(Approval).where(Approval.run_id == run.id))
        if existing is None:
            existing = Approval(organization_id=run.organization_id, incident_id=run.incident_id, run_id=run.id,
                                requested_by=run.requested_by, action=option["action"], risk=option["risk"],
                                status="pending", subject=option, policy=verdict)
            session.add(existing)
            run.status = "awaiting_approval"
            await session.flush()
            await pipeline.mark_requested(session, option, existing.id)
            incident = await session.get(Incident, run.incident_id)
            await incident_service.add_event(session, incident, "approval_requested", "agent:governance",
                                             f"Approval requested: {option['description']}", {"option": option})
            await session.commit()
            await incident_service.publish(run.organization_id, {
                "type": "approval", "approval_id": str(existing.id), "incident_id": str(run.incident_id),
                "status": "pending", "summary": option["description"]})
        approval_id = str(existing.id)
    decision = interrupt({"approval_id": approval_id, "option": option})
    return {"decision": {**decision, "option": option, "approval_id": approval_id}}


def _uuid(value: str | None) -> UUID | None:
    return UUID(value) if value else None


async def validation(state: State) -> dict:
    decision = state.get("decision") or {}
    option = decision.get("option") or {}
    async with scoped(state) as session:
        run = await session.get(AgentRun, UUID(state["run_id"]))
        run.status = "running"
        incident = await session.get(Incident, UUID(state["incident_id"]))
        c = Collector(session, state, "validation", "VAL")
        checks, executed, recovered = [], False, None
        if decision.get("approved"):
            try:
                outcome = await actions.execute(option)
                executed = True
                checks.append(outcome)
                await incident_service.add_event(session, incident, "remediation", "agent:validation", outcome,
                                                 {"option": option, "approved_by": decision.get("by")})
                session.add(AuditLog(organization_id=run.organization_id, actor_user_id=None,
                                     action="remediation.executed", target_type="incident",
                                     target_id=str(incident.id), details={"option": option,
                                                                           "approval_id": decision.get("approval_id")}))
                await pipeline.record_execution(session, run.organization_id, option,
                                                approval_id=_uuid(decision.get("approval_id")),
                                                actor="agent:validation", succeeded=True, detail=outcome)
                await session.commit()
            except actions.ActionError as exc:
                checks.append(f"Execution failed: {exc}")
                await pipeline.record_execution(session, run.organization_id, option,
                                                approval_id=_uuid(decision.get("approval_id")),
                                                actor="agent:validation", succeeded=False, detail=str(exc))
                await session.commit()
            if executed:
                deadline = asyncio.get_running_loop().time() + RECOVERY_WAIT_S
                while True:
                    await asyncio.sleep(4)
                    session.expire_all()
                    statuses = [svc.status for svc in await session.scalars(select(Service))]
                    if statuses and all(st == "healthy" for st in statuses):
                        recovered = True
                        break
                    if asyncio.get_running_loop().time() > deadline:
                        recovered = False
                        break
                eid, health = await c.run("get_service_health")
                checks.append(health.get("summary", ""))
                checks.append("All services healthy after the action" if recovered
                              else f"Not all services recovered within {RECOVERY_WAIT_S}s")
        elif decision.get("skipped"):
            checks.append("No change required approval; nothing was executed")
        else:
            await pipeline.mark_rejected(session, option)
            checks.append(f"Change rejected by approver: {decision.get('reason') or 'no reason given'}")
        report = s.ValidationReport(executed=executed, recovered=recovered, checks=checks,
                                    evidence_ids=[e["id"] for e in c.evidence])
        summary = ("Action executed; " + ("services recovered" if recovered else "recovery not confirmed")) \
            if executed else checks[-1]
        await record(session, state, "validation", "validation", summary, report,
                     confidence=1.0 if recovered else None)
    return {"evidence": c.evidence, "reports": {"validation": report.model_dump()}}


async def answer(state: State) -> dict:
    question = state.get("question") or ""
    async with scoped(state) as session:
        run = await session.get(AgentRun, UUID(state["run_id"]))
        parent = await session.get(AgentRun, run.parent_run_id) if run.parent_run_id else None
        c = Collector(session, state, "knowledge", "ANS")
        health_id, health = await c.run("get_service_health")
        docs_id, docs = await c.run("retrieve_documentation", query=question, limit=4)
        prior = (parent.result or {}).get("root_cause") if parent else None
        parts = [f"Current state: {health.get('summary', 'unknown')} [{health_id}]."]
        if prior:
            parts.append(f"The investigation concluded: {prior}.")
        citations = docs.get("citations", [])
        if citations:
            parts.append(f"Relevant guidance: {citations[0]['title']} — {citations[0]['snippet'][:300]} [{docs_id}]")
        draft = s.Answer(answer=" ".join(parts)[:1200], evidence_ids=[i for i in [health_id, docs_id] if i],
                         citations=list(range(min(len(citations), 3))))
        result, usage, invented = await reason(
            state, "knowledge", f"Answer the operator's question: {question}", draft, c.evidence)
        content = {**result.model_dump(), "question": question, "citations_detail": citations}
        await record(session, state, "knowledge", "answer", result.answer[:500], content, usage, invented=invented)
        run.status, run.finished_at = "completed", datetime.now(UTC)
        run.result = {"answer": result.answer}
        await session.commit()
    return {"evidence": c.evidence, "reports": {"answer": content}}


async def evaluate(state: State) -> dict:
    from app.agents.evaluation import evaluate_run

    async with scoped(state) as session:
        run = await session.get(AgentRun, UUID(state["run_id"]))
        incident = await session.get(Incident, run.incident_id)
        results = await evaluate_run(session, state, run, incident)
        hypotheses = _report(state, "root_cause").get("hypotheses") or []
        top = hypotheses[0] if hypotheses else None
        validation_report = _report(state, "validation")
        if top and top["confidence"] >= 0.5:
            incident.root_cause = f"{top['cause']} (agent confidence {top['confidence']:.0%})"
        if validation_report.get("recovered") and incident.status in ("open", "investigating"):
            await incident_service.transition(session, incident, "mitigated", "agent:validation",
                                              "Remediation verified; services healthy. Resolution needs a human.")
        await incident_service.add_event(session, incident, "investigation", "agent:orchestrator",
                                         f"Investigation completed. {incident.root_cause or 'Root cause not established.'}",
                                         {"run_id": state["run_id"]})
        run.status, run.finished_at = "completed", datetime.now(UTC)
        run.result = {"root_cause": top["cause"] if top else None,
                      "confidence": top["confidence"] if top else None,
                      "evaluation": {r["metric"]: r["score"] for r in results},
                      "executed": validation_report.get("executed", False),
                      "recovered": validation_report.get("recovered")}
        await session.commit()
        await incident_service.publish(run.organization_id, {
            "type": "run", "run_id": state["run_id"], "incident_id": state["incident_id"], "status": "completed"})
    return {}


# ---- graph ---------------------------------------------------------------------------------------------

RETRY = RetryPolicy(max_attempts=3, initial_interval=1.0, backoff_factor=2.0,
                    retry_on=lambda exc: not isinstance(exc, (ValueError, KeyError, TypeError)))


def traced(name: str, node):
    """One span per agent step. An approval pause raises inside the node, so it is not marked as an error."""
    @functools.wraps(node)
    async def step(state: State):
        with tracer.start_as_current_span(f"agent {name}", attributes={"agent.name": name},
                                          record_exception=False, set_status_on_exception=False):
            return await node(state)
    return step


def build(checkpointer=None):
    graph = StateGraph(State)
    for name, fn in [("orchestrator", orchestrator), ("observability", observability),
                     ("cyber_defense", cyber_defense), ("predictive", predictive), ("root_cause", root_cause),
                     ("knowledge", knowledge), ("remediation", remediation), ("governance", governance),
                     ("approval", approval), ("validation", validation), ("evaluate", evaluate),
                     ("answer", answer)]:
        graph.add_node(name, traced(name, fn), retry_policy=RETRY if name not in ("approval", "validation") else None)
    graph.add_edge(START, "orchestrator")
    graph.add_conditional_edges(
        "orchestrator",
        lambda st: ["answer"] if st["mode"] == "followup" else ["observability", "cyber_defense", "predictive"],
        ["answer", "observability", "cyber_defense", "predictive"])
    graph.add_edge(["observability", "cyber_defense", "predictive"], "root_cause")
    for a, b in [("root_cause", "knowledge"), ("knowledge", "remediation"), ("remediation", "governance"),
                 ("governance", "approval"), ("approval", "validation"), ("validation", "evaluate"),
                 ("evaluate", END), ("answer", END)]:
        graph.add_edge(a, b)
    return graph.compile(checkpointer=checkpointer)


def ground_truth_window() -> timedelta:
    return timedelta(minutes=30)
