"""The tool registry shared by the agents and the MCP server.

Every call goes through `call_tool`, which validates input against the tool's schema, checks the caller's
permission, applies a timeout, and records the call in `agent_tool_calls`. Tools only read data or compute
over it; none of them changes the environment. Changes go through approvals (see app/remediation).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

import networkx as nx
import structlog
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.observability import tracer
from app.knowledge import service as knowledge
from app.models import AgentToolCall, Incident, LogRecord, Metric, Service, ServiceDependency, Span

log = structlog.get_logger()
KEY_PATTERN = r"^[a-z][a-z0-9-]{1,59}$"


def ServiceKey(optional: bool = False):  # noqa: N802 - reads like a type in field declarations
    if optional:
        return Field(None, pattern=KEY_PATTERN, description="Service key, e.g. payment-service")
    return Field(pattern=KEY_PATTERN, description="Service key, e.g. payment-service")


@dataclass
class ToolContext:
    session: AsyncSession
    org_id: UUID
    rank: int
    permissions: frozenset[str]
    caller: Literal["agent", "mcp"]
    agent: str = "user"
    run_id: UUID | None = None
    calls: list[dict] = field(default_factory=list)  # filled in for the agent's evidence log


class ToolFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    permission: str
    scope: str  # MCP token scope required
    handler: Callable[[ToolContext, BaseModel], Awaitable[dict]]
    timeout_s: float = 5.0


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, input_model: type[BaseModel], permission: str = "telemetry:read",
         scope: str = "mcp:read", timeout_s: float = 5.0):
    def register(fn):
        REGISTRY[name] = Tool(name, description, input_model, permission, scope, fn, timeout_s)
        return fn
    return register


def _summarise(result: dict) -> str:
    return str(result.get("summary") or "")[:500]


async def call_tool(ctx: ToolContext, name: str, arguments: dict) -> dict:
    spec = REGISTRY.get(name)
    if spec is None:
        raise ToolFailure("unknown_tool", f"No tool named {name}")
    started = time.perf_counter()
    ok, error, result = False, None, {}
    try:
        if spec.permission not in ctx.permissions:
            raise ToolFailure("forbidden", f"{name} requires the {spec.permission} permission")
        try:
            args = spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in exc.errors())
            raise ToolFailure("invalid_arguments", f"Invalid arguments for {name}: {fields}") from exc
        try:
            with tracer.start_as_current_span(f"tool {name}", attributes={"tool.name": name, "tool.caller": ctx.caller}):
                result = await asyncio.wait_for(spec.handler(ctx, args), timeout=spec.timeout_s)
        except TimeoutError as exc:
            raise ToolFailure("timeout", f"{name} did not finish within {spec.timeout_s:.0f}s") from exc
        ok = True
        return result
    except ToolFailure as exc:
        error = f"{exc.code}: {exc}"
        raise
    except Exception as exc:  # report, never leak internals to the caller
        log.error("tool_failed", tool=name, exc_info=exc)
        error = "internal_error"
        raise ToolFailure("internal_error", f"{name} failed") from exc
    finally:
        duration = (time.perf_counter() - started) * 1000
        ctx.session.add(AgentToolCall(
            organization_id=ctx.org_id, run_id=ctx.run_id, agent=ctx.agent, tool=name, caller=ctx.caller,
            arguments=arguments, ok=ok, duration_ms=round(duration, 2),
            result_summary=_summarise(result) if ok else None, error=error[:300] if error else None))
        ctx.calls.append({"tool": name, "arguments": arguments, "ok": ok, "duration_ms": round(duration, 2)})


async def _service(ctx: ToolContext, key: str) -> Service:
    service = await ctx.session.scalar(select(Service).where(Service.key == key))
    if not service:
        raise ToolFailure("not_found", f"Unknown service {key}")
    return service


async def dependency_graph(session: AsyncSession) -> nx.DiGraph:
    """Edge a -> b means a depends on b."""
    graph = nx.DiGraph()
    services = {s.id: s for s in await session.scalars(select(Service))}
    for s in services.values():
        graph.add_node(s.key, name=s.name, kind=s.kind, status=s.status)
    for edge in await session.scalars(select(ServiceDependency)):
        graph.add_edge(services[edge.service_id].key, services[edge.depends_on_id].key)
    return graph


# ---- inputs --------------------------------------------------------------------------------------------

class NoInput(BaseModel):
    pass


class ServiceInput(BaseModel):
    service_key: str = ServiceKey()


class OptionalServiceInput(BaseModel):
    service_key: str | None = ServiceKey(optional=True)


class MetricsInput(BaseModel):
    service_key: str = ServiceKey()
    minutes: int = Field(15, ge=1, le=360)


class LogsInput(BaseModel):
    service_key: str | None = ServiceKey(optional=True)
    level: Literal["info", "warning", "error"] | None = None
    contains: str | None = Field(None, max_length=100)
    minutes: int = Field(15, ge=1, le=360)
    limit: int = Field(20, ge=1, le=100)


class TraceInput(BaseModel):
    trace_id: str | None = Field(None, pattern=r"^[a-f0-9]{8,40}$")
    service_key: str | None = ServiceKey(optional=True)
    failed_only: bool = True


class HistoryInput(BaseModel):
    service_key: str | None = ServiceKey(optional=True)
    limit: int = Field(10, ge=1, le=50)


class DocsInput(BaseModel):
    query: str = Field(min_length=3, max_length=300)
    limit: int = Field(5, ge=1, le=10)


# ---- tools ---------------------------------------------------------------------------------------------

@tool("get_service_health", "Current status and latest metrics of one service, or of all services.",
      OptionalServiceInput)
async def get_service_health(ctx: ToolContext, args: OptionalServiceInput) -> dict:
    query = select(Service).order_by(Service.key)
    if args.service_key:
        query = query.where(Service.key == args.service_key)
    services = list(await ctx.session.scalars(query))
    if args.service_key and not services:
        raise ToolFailure("not_found", f"Unknown service {args.service_key}")
    since = datetime.now(UTC) - timedelta(seconds=20)
    latest = {}
    for m in await ctx.session.scalars(select(Metric).where(Metric.ts > since).order_by(Metric.ts)):
        latest[m.service_id] = m
    rows = [{"service": s.key, "status": s.status, "error_rate": getattr(latest.get(s.id), "error_rate", None),
             "latency_p95_ms": getattr(latest.get(s.id), "latency_p95_ms", None),
             "request_rate": getattr(latest.get(s.id), "request_rate", None),
             "memory_mb": getattr(latest.get(s.id), "memory_mb", None)} for s in services]
    unhealthy = [r["service"] + "=" + r["status"] for r in rows if r["status"] != "healthy"]
    return {"services": rows, "summary": "Unhealthy: " + ", ".join(unhealthy) if unhealthy else "All services healthy"}


@tool("query_metrics", "Aggregated metrics for a service over a recent window (averages, peaks, latest).",
      MetricsInput)
async def query_metrics(ctx: ToolContext, args: MetricsInput) -> dict:
    service = await _service(ctx, args.service_key)
    since = datetime.now(UTC) - timedelta(minutes=args.minutes)
    rows = list(await ctx.session.scalars(
        select(Metric).where(Metric.service_id == service.id, Metric.ts > since).order_by(Metric.ts)))
    if not rows:
        return {"service": service.key, "samples": 0, "summary": f"No metrics for {service.key} in the window"}
    fields = ["request_rate", "error_rate", "latency_p95_ms", "cpu_percent", "memory_mb"]
    stats = {}
    for f in fields:
        values = [getattr(r, f) for r in rows if getattr(r, f) is not None]
        if values:
            stats[f] = {"avg": round(sum(values) / len(values), 3), "max": round(max(values), 3),
                        "latest": round(values[-1], 3)}
    step = max(1, len(rows) // 30)
    series = [{"ts": r.ts.isoformat(), **{f: getattr(r, f) for f in fields}} for r in rows[::step]]
    unhealthy = sum(r.status != "healthy" for r in rows)
    summary = (f"{service.key}: p95 latest {stats.get('latency_p95_ms', {}).get('latest')} ms "
               f"(max {stats.get('latency_p95_ms', {}).get('max')}), error rate latest "
               f"{stats.get('error_rate', {}).get('latest')}, {unhealthy}/{len(rows)} readings unhealthy")
    return {"service": service.key, "samples": len(rows), "stats": stats, "series": series, "summary": summary}


@tool("search_logs", "Recent log lines filtered by service, level and text.", LogsInput)
async def search_logs(ctx: ToolContext, args: LogsInput) -> dict:
    query = (select(LogRecord, Service.key).join(Service, Service.id == LogRecord.service_id)
             .where(LogRecord.ts > datetime.now(UTC) - timedelta(minutes=args.minutes)))
    if args.service_key:
        query = query.where(Service.key == args.service_key)
    if args.level:
        query = query.where(LogRecord.level == args.level)
    if args.contains:
        query = query.where(LogRecord.message.icontains(args.contains, autoescape=True))
    rows = (await ctx.session.execute(query.order_by(LogRecord.ts.desc()).limit(args.limit))).all()
    lines = [{"ts": r.ts.isoformat(), "service": key, "level": r.level, "message": r.message,
              "trace_id": r.trace_id} for r, key in rows]
    counts: dict[str, int] = {}
    for line in lines:
        counts[line["message"]] = counts.get(line["message"], 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
    summary = f"{len(lines)} lines; most frequent: " + "; ".join(f"{m} (x{n})" for m, n in top) if lines \
        else "No matching log lines"
    return {"lines": lines, "summary": summary[:500]}


@tool("inspect_trace", "Spans of one trace (or the latest failing trace through a service) and where it failed.",
      TraceInput)
async def inspect_trace(ctx: ToolContext, args: TraceInput) -> dict:
    trace_id = args.trace_id
    if not trace_id:
        query = select(Span.trace_id).where(Span.ts > datetime.now(UTC) - timedelta(minutes=15))
        if args.service_key:
            query = query.join(Service, Service.id == Span.service_id).where(Service.key == args.service_key)
        if args.failed_only:
            query = query.where(~Span.ok)
        trace_id = await ctx.session.scalar(query.order_by(Span.ts.desc()).limit(1))
        if not trace_id:
            return {"spans": [], "summary": "No matching traces in the last 15 minutes"}
    rows = (await ctx.session.execute(select(Span, Service.key).join(Service, Service.id == Span.service_id)
                                      .where(Span.trace_id == trace_id).order_by(Span.ts).limit(100))).all()
    if not rows:
        raise ToolFailure("not_found", "Trace not found")
    spans = [{"span_id": s.span_id, "parent": s.parent_span_id, "service": key, "name": s.name,
              "duration_ms": round(s.duration_ms, 2), "ok": s.ok} for s, key in rows]
    ids_with_failed_children = {s["parent"] for s in spans if not s["ok"]}
    root_failures = [s for s in spans if not s["ok"] and s["span_id"] not in ids_with_failed_children]
    deepest = root_failures[0] if root_failures else None
    summary = (f"Trace {trace_id}: {len(spans)} spans; first failure at {deepest['service']} "
               f"span '{deepest['name']}'" if deepest else f"Trace {trace_id}: {len(spans)} spans, all succeeded")
    return {"trace_id": trace_id, "spans": spans, "deepest_failure": deepest, "summary": summary}


@tool("get_incident_history", "Previous incidents, optionally for one service, with their recorded root cause.",
      HistoryInput, permission="incidents:read")
async def get_incident_history(ctx: ToolContext, args: HistoryInput) -> dict:
    query = select(Incident, Service.key).outerjoin(Service, Service.id == Incident.service_id)
    if args.service_key:
        query = query.where(Service.key == args.service_key)
    rows = (await ctx.session.execute(query.order_by(Incident.detected_at.desc()).limit(args.limit))).all()
    items = [{"number": i.number, "title": i.title, "status": i.status, "severity": i.severity, "service": key,
              "root_cause": i.root_cause, "detected_at": i.detected_at.isoformat()} for i, key in rows]
    return {"incidents": items, "summary": f"{len(items)} incidents found"}


@tool("inspect_dependencies", "What a service depends on (upstream) and what depends on it (downstream).",
      ServiceInput)
async def inspect_dependencies(ctx: ToolContext, args: ServiceInput) -> dict:
    graph = await dependency_graph(ctx.session)
    if args.service_key not in graph:
        raise ToolFailure("not_found", f"Unknown service {args.service_key}")
    depends_on = sorted(graph.successors(args.service_key))
    dependents = sorted(graph.predecessors(args.service_key))
    status = {n: graph.nodes[n]["status"] for n in graph}
    return {"service": args.service_key, "depends_on": [{"service": d, "status": status[d]} for d in depends_on],
            "dependents": [{"service": d, "status": status[d]} for d in dependents],
            "summary": f"{args.service_key} depends on {', '.join(depends_on) or 'nothing'}; "
                       f"used by {', '.join(dependents) or 'nothing'}"}


@tool("calculate_blast_radius", "Every service that transitively depends on the given one, by hop distance.",
      ServiceInput)
async def calculate_blast_radius(ctx: ToolContext, args: ServiceInput) -> dict:
    graph = await dependency_graph(ctx.session)
    if args.service_key not in graph:
        raise ToolFailure("not_found", f"Unknown service {args.service_key}")
    distances = nx.single_source_shortest_path_length(graph.reverse(copy=False), args.service_key)
    affected = sorted(((n, d) for n, d in distances.items() if n != args.service_key), key=lambda x: (x[1], x[0]))
    total = graph.number_of_nodes() - 1
    return {"service": args.service_key, "affected": [{"service": n, "hops": d} for n, d in affected],
            "share_of_estate": round(len(affected) / total, 3) if total else 0.0,
            "summary": f"A failure of {args.service_key} can reach {len(affected)} of {total} other services"}


@tool("retrieve_documentation", "Search runbooks, postmortems and architecture notes; returns cited passages.",
      DocsInput, permission="knowledge:read")
async def retrieve_documentation(ctx: ToolContext, args: DocsInput) -> dict:
    citations = [c.as_dict() for c in await knowledge.search(ctx.session, args.query, args.limit)]
    return {"citations": citations,
            "summary": f"{len(citations)} passages: " + "; ".join(c["title"] for c in citations[:3])}


class PredictionsInput(BaseModel):
    service_key: str | None = ServiceKey(optional=True)
    minutes: int = Field(15, ge=1, le=360)


@tool("get_predictions", "Recent anomaly detections and memory-exhaustion forecasts (projections, not observations).",
      PredictionsInput)
async def get_predictions(ctx: ToolContext, args: PredictionsInput) -> dict:
    from app.services.predictions import anomalies, forecasts

    found = await anomalies(ctx.session, args.minutes, args.service_key)
    projected = await forecasts(ctx.session, args.service_key)
    summary = f"{len(found)} anomalies, {len(projected)} forecasts" + (
        "; " + ", ".join(f"{f['service']} limit in ~{f['minutes_to_limit']:.0f} min" for f in projected)
        if projected else "")
    return {"anomalies": found[:40], "forecasts": projected, "summary": summary}


class SecurityScanInput(BaseModel):
    minutes: int = Field(15, ge=1, le=60)


@tool("run_security_scan",
      "Analyse recent authentication and gateway telemetry with the detection rules (brute force, password "
      "spraying, account compromise, traffic anomaly) and summarise open dependency vulnerabilities. Read-only; "
      "events are synthetic simulator data.", SecurityScanInput, permission="security:read")
async def run_security_scan(ctx: ToolContext, args: SecurityScanInput) -> dict:
    from app.security.detection import current_detections, window
    from app.security.posture import vulnerability_counts

    detections = [d.view() for d in await current_detections(ctx.session, args.minutes)]
    events = await window(ctx.session, minutes=args.minutes)
    outcomes: dict[str, int] = {}
    for e in events:
        outcomes[e.outcome] = outcomes.get(e.outcome, 0) + 1
    vulns = await vulnerability_counts(ctx.session)
    summary = (f"{len(detections)} detections in {args.minutes} min"
               + (": " + "; ".join(d["title"] for d in detections[:3]) if detections else "")
               + f". Auth events: {outcomes or 'none'}. Open vulnerabilities: {vulns or 'no scan imported'}")
    return {"detections": detections, "auth_outcomes": outcomes, "vulnerabilities": vulns, "summary": summary,
            "synthetic": True}


async def _require_simulator(ctx: ToolContext) -> None:
    from app.models import Environment

    if await ctx.session.scalar(select(Environment.id).where(Environment.organization_id == ctx.org_id)) is None:
        raise ToolFailure("not_found", "The local simulator is not connected to this organization")


@tool("execute_test_suite",
      "Run the payment service's pricing tests and a security scan against the deployed release, inside an isolated "
      "container with no network. Takes no code from the caller.", NoInput, permission="remediation:run",
      scope="mcp:operate", timeout_s=100.0)
async def execute_test_suite(ctx: ToolContext, args: NoInput) -> dict:
    from app.remediation import actions, pipeline, sandbox

    await _require_simulator(ctx)
    try:
        release = await pipeline.current_release()
        result = await sandbox.run({"pricing.py": release["source"], "test_pricing.py": release["tests"]})
    except (actions.ActionError, sandbox.SandboxError) as exc:
        raise ToolFailure("unavailable", str(exc)) from exc
    tests = result["tests"]
    return {"release": release["version"], "tests": tests, "security": result["security"],
            "isolation": result.get("isolation"),
            "summary": f"Release {release['version']}: {tests['passed']}/{tests['total']} tests passed"}


class RemediationPlanInput(BaseModel):
    incident_id: UUID | None = None


@tool("generate_remediation_plan",
      "Reproduce the payment service defect in the sandbox, propose a patch, test and scan it. Creates a plan for "
      "human review; it never deploys.", RemediationPlanInput, permission="remediation:run", scope="mcp:operate",
      timeout_s=200.0)
async def generate_remediation_plan(ctx: ToolContext, args: RemediationPlanInput) -> dict:
    from app.models import Incident
    from app.remediation import actions, pipeline

    await _require_simulator(ctx)
    if args.incident_id and await ctx.session.get(Incident, args.incident_id) is None:
        raise ToolFailure("not_found", "Unknown incident")
    try:
        plan = await pipeline.build_plan(ctx.session, ctx.org_id, incident_id=args.incident_id)
    except actions.ActionError as exc:
        raise ToolFailure("unavailable", str(exc)) from exc
    tested = plan.status != "failed"
    return {"plan_id": str(plan.id), "status": plan.status, "error": plan.error, "generator": plan.generator,
            "option": pipeline.patch_option(plan) if tested else None,
            "summary": (f"Patch tested: {plan.after['tests']['passed']}/{plan.after['tests']['total']} tests pass "
                        f"(before: {plan.before['tests']['passed']}/{plan.before['tests']['total']})") if tested
            else f"No deployable patch: {plan.error}"}
