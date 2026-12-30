"""Phase 3: detection, incidents, knowledge access, the agent workflow, approvals and the MCP server."""

import json
from datetime import UTC, datetime
from uuid import UUID

import numpy as np
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select, update

from app.agents import graph as agent_graph
from app.agents import runner
from app.agents.tools import REGISTRY, ToolContext, ToolFailure, call_tool
from app.core.db import bind_tenant, get_sessionmaker
from app.ml import detectors
from app.ml.features import Baseline
from app.models import AgentMessage, AgentRun, AgentToolCall, AuditLog, Incident, Metric, Service, Span
from app.remediation import actions
from app.services import collector, incidents
from tests.conftest import bearer, register
from tests.test_tenancy import invite, join

API = "/api/v1"


async def connect(client, email="owner@example.com", org="Acme"):
    owner = await register(client, email, org)
    assert (await client.post(f"{API}/simulation/connect", headers=bearer(owner))).status_code == 201
    return owner


def org_of(body) -> UUID:
    return UUID(body["organization"]["id"])


# ---- ML -----------------------------------------------------------------------------------------------

def _rows(n=120, p95=20.0, memory=65.0, slope_per_sample=0.0):
    rng = np.random.default_rng(1)
    return np.column_stack([rng.poisson(10, n) / 2, np.zeros(n), p95 * rng.lognormal(0, 0.1, n),
                            np.full(n, 2.0), memory + slope_per_sample * np.arange(n)])


def test_bundled_model_loads_and_flags_a_latency_spike():
    model = detectors.load_model()
    assert model.metadata["metrics"]["dataset"].startswith("synthetic")
    rows = _rows()
    baseline = Baseline.from_samples(rows[:80])
    assert detectors.detect_latest(rows, baseline, model) == []
    rows[-1, 2] = 1500.0
    found = detectors.detect_latest(rows, baseline, model)
    assert any(d.metric == "latency_p95_ms" and d.detector == "statistical" for d in found)


def test_memory_forecast_is_a_labelled_projection():
    forecast = detectors.memory_forecast(_rows(slope_per_sample=1.0)[:, 4])  # 30 MB/min
    assert forecast["minutes_to_limit"] == pytest.approx((256 - 184) / 30, abs=0.3)
    assert "assumes" in forecast["method"]
    assert detectors.memory_forecast(_rows()[:, 4]) is None
    # A leak that began a minute ago, after four flat minutes, is still caught.
    late = np.concatenate([np.full(120, 65.0), 65.0 + 2.0 * np.arange(1, 31)])
    forecast = detectors.memory_forecast(late)
    assert forecast["window_s"] == 60 and forecast["slope_mb_per_min"] == pytest.approx(60, rel=0.01)


def test_tampered_model_is_refused(monkeypatch, tmp_path):
    version = (detectors.ARTIFACTS / "ACTIVE").read_text().strip()
    source = detectors.ARTIFACTS / version
    fake = tmp_path / "artifacts"
    (fake / version).mkdir(parents=True)
    (fake / version / "model.joblib").write_bytes(b"not the model")
    (fake / version / "metadata.json").write_text((source / "metadata.json").read_text())
    monkeypatch.setattr(detectors, "ARTIFACTS", fake)
    detectors.load_model.cache_clear()
    try:
        with pytest.raises(detectors.ModelIntegrityError):
            detectors.load_model(version)
        with pytest.raises(detectors.ModelIntegrityError):
            detectors.load_model("../outside")
    finally:
        detectors.load_model.cache_clear()


# ---- incidents ------------------------------------------------------------------------------------------

async def test_degradations_correlate_into_one_incident(client):
    owner = await connect(client)
    org = org_of(owner)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        services = list(await session.scalars(select(Service)))
        by_key = {s.key: s for s in services}
        by_key["postgres"].status = "down"
        by_key["auth-service"].status = "degraded"
        created = await collector._track_availability(
            session, org, services, [(by_key["postgres"], "down"), (by_key["auth-service"], "degraded")])
        await session.commit()
        assert created and created["severity"] == "critical"
        assert len(list(await session.scalars(select(Incident)))) == 1
        for s in services:
            s.status = "healthy"
        await collector._track_availability(session, org, services, [])
        await session.commit()
        incident = await session.scalar(select(Incident))
        assert incident.status == "mitigated"
        # A recurrence reopens the same incident instead of creating a new one.
        _, needs_investigation = await incidents.open_or_attach(
            session, org, fingerprint="availability", title="x", severity="high", source="detection", message="again")
        await session.commit()
        assert incident.status == "investigating" and needs_investigation

    listed = (await client.get(f"{API}/incidents", headers=bearer(owner))).json()
    assert [i["number"] for i in listed] == [1]
    detail = (await client.get(f"{API}/incidents/{listed[0]['id']}", headers=bearer(owner))).json()
    assert [e["kind"] for e in detail["events"]][:3] == ["detected", "signal", "status"]
    resolved = await client.patch(f"{API}/incidents/{listed[0]['id']}", headers=bearer(owner),
                                  json={"status": "resolved", "note": "confirmed"})
    assert resolved.json()["status"] == "resolved"
    again = await client.patch(f"{API}/incidents/{listed[0]['id']}", headers=bearer(owner), json={"status": "mitigated"})
    assert again.status_code == 409


# ---- knowledge ------------------------------------------------------------------------------------------

async def test_retrieval_is_hybrid_cited_and_respects_document_access(client, make_client, mailbox):
    owner = await connect(client)
    viewer = await join(make_client(), await invite(client, owner, mailbox, "v@example.com", "viewer"))
    found = (await client.get(f"{API}/knowledge/search", headers=bearer(owner),
                              params={"q": "postgres refuses connections dependents degrade"})).json()["results"]
    assert found[0]["title"].startswith("Runbook - PostgreSQL")
    assert {"vector", "text"} & set(found[0]["retrieval"])
    graph_hits = [r for r in found if r["retrieval"] == ["graph"]]
    assert all(r["path"] for r in graph_hits)

    owner_docs = {d["title"] for d in (await client.get(f"{API}/knowledge/documents", headers=bearer(owner))).json()}
    viewer_docs = {d["title"] for d in (await client.get(f"{API}/knowledge/documents", headers=bearer(viewer))).json()}
    policy = "Policy - Production change management"
    assert policy in owner_docs and policy not in viewer_docs
    hidden = next(d for d in (await client.get(f"{API}/knowledge/documents", headers=bearer(owner))).json()
                  if d["title"] == policy)
    assert (await client.get(f"{API}/knowledge/documents/{hidden['id']}", headers=bearer(viewer))).status_code == 404
    searched = (await client.get(f"{API}/knowledge/search", headers=bearer(viewer),
                                 params={"q": "approver must not be the person who requested the change"})).json()
    assert all(r["title"] != policy for r in searched["results"])

    outsider = await register(make_client(), "x@example.com", "Elsewhere")
    assert (await client.get(f"{API}/knowledge/documents", headers=bearer(outsider))).json() == []


# ---- tools ----------------------------------------------------------------------------------------------

async def test_tool_calls_are_validated_permission_checked_and_recorded(client):
    owner = await connect(client)
    org = org_of(owner)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org, 10)
        ctx = ToolContext(session=session, org_id=org, rank=10, permissions=frozenset({"telemetry:read"}),
                          caller="agent", agent="test")
        result = await call_tool(ctx, "calculate_blast_radius", {"service_key": "postgres"})
        assert {a["service"] for a in result["affected"]} >= {"auth-service", "payment-service", "api-gateway"}
        with pytest.raises(ToolFailure) as bad:
            await call_tool(ctx, "query_metrics", {"service_key": "Not A Key"})
        assert bad.value.code == "invalid_arguments"
        with pytest.raises(ToolFailure) as denied:
            await call_tool(ctx, "retrieve_documentation", {"query": "postgres"})
        assert denied.value.code == "forbidden"
        await session.commit()
        calls = list(await session.scalars(select(AgentToolCall).order_by(AgentToolCall.created_at)))
        assert [(c.tool, c.ok) for c in calls] == [("calculate_blast_radius", True), ("query_metrics", False),
                                                   ("retrieve_documentation", False)]


# ---- agents ---------------------------------------------------------------------------------------------

async def _outage(org: UUID) -> UUID:
    """Postgres down, its dependents degraded, failing traces that end in a database query."""
    now = datetime.now(UTC)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        services = {s.key: s for s in await session.scalars(select(Service))}
        for key, s in services.items():
            s.status = {"postgres": "down", "auth-service": "degraded", "user-service": "degraded",
                        "inventory-service": "degraded", "payment-service": "degraded",
                        "api-gateway": "degraded"}.get(key, "healthy")
            session.add(Metric(organization_id=org, service_id=s.id, ts=now, status=s.status, request_rate=3,
                               error_rate=0.6 if s.status != "healthy" else 0, latency_p95_ms=40, cpu_percent=2,
                               memory_mb=66, latency_p50_ms=10))
        session.add(Span(organization_id=org, service_id=services["api-gateway"].id, ts=now, trace_id="abcdef0123",
                         span_id="root", parent_span_id=None, name="api-gateway /work", duration_ms=30, ok=False))
        session.add(Span(organization_id=org, service_id=services["auth-service"].id, ts=now, trace_id="abcdef0123",
                         span_id="child", parent_span_id="root", name="postgres query", duration_ms=20, ok=False))
        session.add(AuditLog(organization_id=org, action="simulation.fault_injected", target_type="service",
                             target_id="postgres", details={"fault": "unavailable"}))
        incident, _ = await incidents.open_or_attach(
            session, org, fingerprint="availability", title="Service availability degraded", severity="critical",
            source="detection", message="postgres is down", service_id=services["postgres"].id,
            data={"service": "postgres", "affected": ["auth-service"]})
        await session.commit()
        return incident.id


@pytest.fixture
def simulator_actions(monkeypatch):
    executed = []

    async def fake_execute(option):
        executed.append(option)
        async with get_sessionmaker()() as session:  # the simulated node recovers, as the real one would
            await bind_tenant(session, UUID(option["_org"]))
            await session.execute(update(Service).values(status="healthy"))
            await session.commit()
        return f"Restarted simulated node {option['target']}"

    monkeypatch.setattr(actions, "execute", fake_execute)
    monkeypatch.setattr(agent_graph, "RECOVERY_WAIT_S", 6)
    return executed


async def test_investigation_finds_root_cause_waits_for_approval_and_validates(client, make_client, mailbox,
                                                                              simulator_actions, monkeypatch):
    owner = await connect(client)
    org = org_of(owner)
    incident_id = await _outage(org)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        run = await runner.create_run(session, org, incident_id, "investigate", requested_by=None)
        await session.commit()

    graph = agent_graph.build(InMemorySaver())
    config = {"configurable": {"thread_id": str(run.id)}}
    state = {"run_id": str(run.id), "org_id": str(org), "incident_id": str(incident_id), "mode": "investigate",
             "question": None, "challenged": [], "evidence": [], "reports": {}}
    paused = await graph.ainvoke(state, config)
    assert paused["__interrupt__"], "the workflow must stop for a human before changing anything"
    top = paused["reports"]["root_cause"]["hypotheses"][0]
    assert top["service"] == "postgres" and top["evidence_ids"]
    assert not simulator_actions

    approvals = (await client.get(f"{API}/approvals", headers=bearer(owner), params={"status": "pending"})).json()
    assert len(approvals) == 1 and approvals[0]["action"] == "restart_node" and approvals[0]["subject"]["target"] == "postgres"
    viewer = await join(make_client(), await invite(client, owner, mailbox, "v@example.com", "viewer"))
    denied = await client.post(f"{API}/approvals/{approvals[0]['id']}/decision", headers=bearer(viewer),
                               json={"approved": True})
    assert denied.status_code == 403
    queued = []
    monkeypatch.setattr(runner, "enqueue", lambda run, resume=None: _record(queued, run, resume))
    decided = await client.post(f"{API}/approvals/{approvals[0]['id']}/decision", headers=bearer(owner),
                                json={"approved": True, "reason": "matches the runbook"})
    assert decided.status_code == 200 and queued[0][1]["approved"] is True

    original = actions.execute

    async def with_org(option):
        return await original({**option, "_org": str(org)})

    monkeypatch.setattr(actions, "execute", with_org)
    final = await graph.ainvoke(Command(resume=queued[0][1]), config)
    assert final["reports"]["validation"]["executed"] and final["reports"]["validation"]["recovered"]

    detail = (await client.get(f"{API}/runs/{run.id}", headers=bearer(owner))).json()
    assert detail["status"] == "completed"
    agents = {m["agent"] for m in detail["messages"]}
    assert agents >= {"orchestrator", "observability", "predictive", "root_cause", "knowledge", "remediation",
                      "governance", "validation"}
    scores = {e["metric"]: e["score"] for e in detail["evaluations"]}
    assert scores["root_cause_accuracy"] == 1.0
    assert scores["policy_compliance"] == 1.0 and scores["hallucination_rate"] == 0.0
    incident = (await client.get(f"{API}/incidents/{incident_id}", headers=bearer(owner))).json()
    assert incident["status"] == "mitigated" and "postgres" in incident["root_cause"]


async def _record(queue, run, resume):
    queue.append((run, resume))


async def test_requester_cannot_approve_their_own_change(client, monkeypatch, simulator_actions):
    owner = await connect(client)
    org = org_of(owner)
    incident_id = await _outage(org)
    monkeypatch.setattr(runner, "enqueue", lambda run, resume=None: _record([], run, resume))
    started = await client.post(f"{API}/incidents/{incident_id}/runs", headers=bearer(owner), json={"mode": "investigate"})
    assert started.status_code == 202
    run_id = started.json()["id"]
    graph = agent_graph.build(InMemorySaver())
    await graph.ainvoke({"run_id": run_id, "org_id": str(org), "incident_id": str(incident_id), "mode": "investigate",
                         "question": None, "challenged": [], "evidence": [], "reports": {}},
                        {"configurable": {"thread_id": run_id}})
    approval = (await client.get(f"{API}/approvals", headers=bearer(owner))).json()[0]
    denied = await client.post(f"{API}/approvals/{approval['id']}/decision", headers=bearer(owner), json={"approved": True})
    assert denied.status_code == 403
    assert "cannot approve" in denied.json()["error"]["message"]


async def test_challenge_excludes_the_rejected_hypothesis(client, monkeypatch):
    owner = await connect(client)
    org = org_of(owner)
    incident_id = await _outage(org)
    queued = []
    monkeypatch.setattr(runner, "enqueue", lambda run, resume=None: _record(queued, run, resume))
    first = (await client.post(f"{API}/incidents/{incident_id}/runs", headers=bearer(owner),
                               json={"mode": "investigate"})).json()
    challenge = await client.post(f"{API}/incidents/{incident_id}/runs", headers=bearer(owner), json={
        "mode": "challenge", "parent_run_id": first["id"], "challenged_service": "postgres",
        "prompt": "Database metrics look fine to me"})
    assert challenge.status_code == 202
    run_id = challenge.json()["id"]
    graph = agent_graph.build(InMemorySaver())
    out = await graph.ainvoke({"run_id": run_id, "org_id": str(org), "incident_id": str(incident_id),
                               "mode": "challenge", "question": None, "challenged": ["postgres"], "evidence": [],
                               "reports": {}}, {"configurable": {"thread_id": run_id}})
    report = out["reports"]["root_cause"]
    assert all(h["service"] != "postgres" for h in report["hypotheses"])
    assert any(e.startswith("postgres") for e in report["excluded"])


async def test_followup_answers_with_evidence(client, monkeypatch):
    owner = await connect(client)
    org = org_of(owner)
    incident_id = await _outage(org)
    monkeypatch.setattr(runner, "enqueue", lambda run, resume=None: _record([], run, resume))
    asked = (await client.post(f"{API}/incidents/{incident_id}/runs", headers=bearer(owner), json={
        "mode": "followup", "prompt": "How do we confirm the database is the problem?"})).json()
    graph = agent_graph.build(InMemorySaver())
    out = await graph.ainvoke({"run_id": asked["id"], "org_id": str(org), "incident_id": str(incident_id),
                               "mode": "followup", "question": asked["prompt"], "challenged": [], "evidence": [],
                               "reports": {}}, {"configurable": {"thread_id": asked["id"]}})
    answer = out["reports"]["answer"]
    assert answer["evidence_ids"] and answer["citations_detail"]
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        assert (await session.get(AgentRun, UUID(asked["id"]))).status == "completed"
        assert await session.scalar(select(AgentMessage).where(AgentMessage.kind == "answer"))


async def test_invented_evidence_is_removed_and_counted():
    report = agent_graph.s.SpecialistReport(findings=[agent_graph.s.Finding(
        title="x", detail="y", evidence_ids=["OBS-1", "OBS-99"], confidence=0.5)])
    assert agent_graph._strip_unknown(report, {"OBS-1"}) == 1
    assert report.findings[0].evidence_ids == ["OBS-1"]


# ---- MCP ------------------------------------------------------------------------------------------------

async def test_mcp_requires_a_scoped_token_and_runs_tools(client):
    from app.mcp_server import build_app

    owner = await connect(client)
    created = await client.post(f"{API}/tokens", headers=bearer(owner),
                                json={"name": "laptop", "scopes": ["mcp:read"], "expires_days": 7})
    assert created.status_code == 201
    token = created.json()["token"]
    listed_tokens = (await client.get(f"{API}/tokens", headers=bearer(owner))).json()["tokens"]
    assert token.startswith("nxa_") and "token" not in listed_tokens[0]

    app = build_app()
    import httpx

    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
    async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:8100") as mcp:
        anonymous = await mcp.post("/mcp", headers=headers, json=init)
        assert anonymous.status_code == 401
        auth = {**headers, "Authorization": f"Bearer {token}"}
        assert (await mcp.post("/mcp", headers=auth, json=init)).status_code == 200
        listed = await mcp.post("/mcp", headers=auth, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in listed.json()["result"]["tools"]}
        assert names == set(REGISTRY)
        called = await mcp.post("/mcp", headers=auth, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "calculate_blast_radius", "arguments": {"service_key": "postgres"}}})
        payload = json.loads(called.json()["result"]["content"][0]["text"])
        assert payload["share_of_estate"] > 0.5

        revoke = await client.delete(f"{API}/tokens/{created.json()['id']}", headers=bearer(owner))
        assert revoke.status_code == 204
        assert (await mcp.post("/mcp", headers=auth, json=init)).status_code == 401

    calls = (await client.get(f"{API}/governance/tool-calls", headers=bearer(owner), params={"caller": "mcp"})).json()
    assert calls[0]["tool"] == "calculate_blast_radius" and calls[0]["ok"]


async def test_agent_card_lists_skills_and_tools(client):
    card = (await client.get("/.well-known/agent-card.json")).json()
    assert {s["id"] for s in card["skills"]} == {"investigate_incident", "answer_followup"}
    assert set(card["mcp"]["tools"]) == set(REGISTRY)

