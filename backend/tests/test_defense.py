"""Phase 4: security detections and correlation, scan import and posture, attack surface, digital twin."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select

from app.agents import graph as agent_graph
from app.agents import runner
from app.core.db import bind_tenant, get_sessionmaker
from app.models import Incident, SecurityAlert, SecurityEvent, Service
from app.security import detection
from app.twin import engine
from tests.conftest import bearer, register
from tests.test_intelligence import API, connect, org_of
from tests.test_tenancy import invite, join

ATTACKER = "198.51.100.23"


def _event(ip, outcome, username="alice", seconds_ago=10):
    return SecurityEvent(organization_id=uuid4(), ts=datetime.now(UTC) - timedelta(seconds=seconds_ago),
                         kind=f"auth.{outcome}", source_ip=ip, username=username, outcome=outcome, data={})


def test_rules_detect_brute_force_spraying_and_compromise():
    users = ["alice", "bob", "carol", "admin", "root"]
    events = [_event(ATTACKER, "failure", users[i % 5]) for i in range(30)]
    events += [_event("192.0.2.5", "failure"), _event("192.0.2.5", "success")]  # an ordinary typo
    rules = {(d.rule, d.source_ip) for d in detection.evaluate(events)}
    assert rules == {("brute_force", ATTACKER), ("password_spraying", ATTACKER)}

    compromise = detection.evaluate([*events, _event(ATTACKER, "success", "bob")])
    found = {d.rule: d for d in compromise}
    assert found["account_compromise"].severity == "critical" and "bob" in found["account_compromise"].detail
    assert found["account_compromise"].mitre == "T1078"


def test_auth_log_lines_become_security_events():
    org, service = uuid4(), uuid4()
    now = datetime.now(UTC)
    event = detection.event_from_log(org, service, now, {"event": "auth.failed", "ip": ATTACKER, "username": "root",
                                                         "synthetic": True})
    assert (event.outcome, event.source_ip, event.username, event.data) == ("failure", ATTACKER, "root",
                                                                            {"synthetic": True})
    assert detection.event_from_log(org, service, now, {"event": "heap usage growing"}) is None
    assert detection.event_from_log(org, service, now, {"event": "auth.failed", "ip": 42}) is None


async def _insert(org: UUID, events: list[SecurityEvent]) -> None:
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        auth = await session.scalar(select(Service.id).where(Service.key == "auth-service"))
        for e in events:
            e.organization_id, e.service_id = org, auth
            session.add(e)
        await session.commit()


@pytest.fixture
def enqueued(monkeypatch):
    seen = []

    async def record(org_id, incident_id):
        seen.append(incident_id)

    monkeypatch.setattr(runner, "enqueue_for_new_incident", record)
    return seen


async def test_attack_correlates_into_one_incident_that_escalates_on_compromise(client, make_client, enqueued):
    owner = await connect(client)
    org = org_of(owner)
    await _insert(org, [_event(ATTACKER, "failure", u) for u in ["alice", "bob", "carol", "admin", "root"] * 6])

    created = await detection.detect_security(org)
    assert len(created) == 1 and len(enqueued) == 1
    assert created[0]["source"] == "security" and created[0]["severity"] == "high"

    await _insert(org, [_event(ATTACKER, "success", "bob", seconds_ago=1)])
    assert await detection.detect_security(org) == []  # attaches to the open incident
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        incident = (await session.scalars(select(Incident))).one()
        assert incident.fingerprint == f"security:{ATTACKER}" and incident.severity == "critical"
        alerts = {a.rule: a for a in await session.scalars(select(SecurityAlert))}
        assert set(alerts) == {"brute_force", "password_spraying", "account_compromise"}
        assert all(a.incident_id == incident.id for a in alerts.values())

    listed = (await client.get(f"{API}/security/alerts", headers=bearer(owner), params={"status": "open"})).json()
    assert {a["rule"] for a in listed} == set(alerts)
    overview = (await client.get(f"{API}/security/overview", headers=bearer(owner))).json()
    assert overview["outcomes"] == {"failure": 30, "success": 1} and overview["top_sources"][0]["source_ip"] == ATTACKER
    assert overview["posture"]["score"] < 60 and overview["synthetic"] is True

    other = await register(make_client(), "other@example.com", "Globex")
    assert (await client.get(f"{API}/security/alerts", headers=bearer(other))).json() == []
    assert (await client.get(f"{API}/security/events", headers=bearer(other))).json() == []


async def test_cyber_investigation_recommends_blocking_the_attacker(client, enqueued):
    owner = await connect(client)
    org = org_of(owner)
    await _insert(org, [_event(ATTACKER, "failure", u) for u in ["alice", "bob", "carol", "admin", "root"] * 6])
    incident = (await detection.detect_security(org))[0]
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        run = await runner.create_run(session, org, UUID(incident["id"]), "investigate", requested_by=None)
        await session.commit()
    graph = agent_graph.build(InMemorySaver())
    state = {"run_id": str(run.id), "org_id": str(org), "incident_id": incident["id"], "mode": "investigate",
             "question": None, "challenged": [], "evidence": [], "reports": {}}
    paused = await graph.ainvoke(state, {"configurable": {"thread_id": str(run.id)}})
    assert paused["__interrupt__"]
    assert paused["reports"]["cyber_defense"]["findings"][0]["title"].startswith("Brute-force")
    approvals = (await client.get(f"{API}/approvals", headers=bearer(owner), params={"status": "pending"})).json()
    assert approvals[0]["action"] == "block_source"
    assert approvals[0]["subject"]["parameters"] == {"ip": ATTACKER}


TRIVY = {
    "SchemaVersion": 2, "ArtifactName": "nexus-aegis", "Trivy": {"Version": "0.58.0"},
    "Results": [{"Target": "backend/requirements.txt", "Vulnerabilities": [
        {"VulnerabilityID": "CVE-2026-0001", "PkgName": "examplelib", "InstalledVersion": "1.0", "FixedVersion": "1.1",
         "Severity": "CRITICAL", "Title": "Example remote code execution"},
        {"VulnerabilityID": "CVE-2026-0002", "PkgName": "otherlib", "InstalledVersion": "2.0", "Severity": "MEDIUM"}]}],
}
SEMGREP = {"version": "1.100.0", "errors": [], "results": [
    {"check_id": "python.lang.security.audit.eval", "path": "app/x.py", "start": {"line": 3},
     "extra": {"severity": "ERROR", "message": "eval on untrusted input",
               "metadata": {"owasp": ["A03:2021 - Injection"]}}}]}
SBOM = {"bomFormat": "CycloneDX", "specVersion": "1.6", "metadata": {"component": {"name": "nexus-aegis"}},
        "components": [{"name": "fastapi", "version": "0.120.0", "type": "library", "purl": "pkg:pypi/fastapi@0.120.0",
                        "licenses": [{"license": {"id": "MIT"}}]}]}


async def test_scans_import_into_vulnerabilities_sbom_owasp_and_posture(client, make_client, mailbox):
    owner = await register(client, "owner@example.com")
    before = (await client.get(f"{API}/security/posture", headers=bearer(owner))).json()
    assert {d["category"] for d in before["deductions"]} == {"coverage"}

    viewer = await join(make_client(), await invite(client, owner, mailbox, "v@example.com", "viewer"))
    denied = await client.post(f"{API}/security/scans", headers=bearer(viewer), json=TRIVY)
    assert denied.status_code == 403
    for doc, kind in ((TRIVY, "trivy"), (SEMGREP, "semgrep"), (SBOM, "sbom")):
        response = await client.post(f"{API}/security/scans", headers=bearer(owner), json=doc)
        assert response.status_code == 201 and response.json()["kind"] == kind
    bad = await client.post(f"{API}/security/scans", headers=bearer(owner), json={"hello": "world"})
    assert bad.status_code == 422

    vulns = (await client.get(f"{API}/security/vulnerabilities", headers=bearer(viewer))).json()
    assert [v["severity"] for v in vulns] == ["critical", "high", "medium"]
    assert vulns[0]["fixed_version"] == "1.1"
    sbom = (await client.get(f"{API}/security/sbom", headers=bearer(viewer))).json()
    assert sbom["components"][0]["licenses"] == ["MIT"]
    after = (await client.get(f"{API}/security/posture", headers=bearer(owner))).json()
    categories = {d["category"] for d in after["deductions"]}
    assert {"dependencies", "code"} <= categories and "coverage" not in categories  # unknown exposure replaced by findings
    assert after["score"] == round(100 - sum(d["points"] for d in after["deductions"]))
    owasp = {a["risk"][:3]: a for a in (await client.get(f"{API}/security/owasp", headers=bearer(owner))).json()["assessment"]}
    assert owasp["A03"]["open_findings"] == 1 and owasp["A06"]["open_findings"] == 2


async def test_attack_surface_has_no_unreviewed_public_routes(client):
    owner = await register(client, "owner@example.com")
    surface = (await client.get(f"{API}/security/attack-surface", headers=bearer(owner))).json()
    assert surface["unreviewed_public"] == []
    import_route = next(e for e in surface["endpoints"] if e["path"] == "/api/v1/security/scans" and e["method"] == "POST")
    assert import_route["authenticated"] and import_route["guard"] == "security:manage"


async def test_rbac_matrix_lists_roles_and_permissions(client):
    owner = await register(client, "owner@example.com")
    matrix = (await client.get(f"{API}/security/rbac", headers=bearer(owner))).json()
    roles = {r["name"]: r for r in matrix["roles"]}
    assert roles["owner"]["members"] == 1
    assert "approvals:decide" in roles["admin"]["permissions"] and "approvals:decide" not in roles["engineer"]["permissions"]


# ---- digital twin ---------------------------------------------------------------------------------------

def test_twin_routing_matches_the_simulator():
    v = engine.visits()
    assert v["auth-service"] == 0.5 and v["postgres"] == 1.25 and v["notification-service"] == 0.25


def test_twin_projects_overload_and_prefers_rate_limiting():
    estate = engine.Estate()
    assert engine.evaluate(estate, 6)["success_rate"] == 1.0
    result = engine.compare_traffic(estate, 6, 20, approval_minutes=5, investigate_s=20)
    surge = result["surge"]
    assert surge["success_rate"] == 0.0 and surge["bottleneck"] == "postgres"
    assert result["recommended"] == "rate_limit_gateway"
    limited = next(s for s in result["strategies"] if s["id"] == "rate_limit_gateway")
    assert 0.5 < limited["result"]["success_rate"] < 1 and limited["result"]["latency_ms"] < 500
    scale = next(s for s in result["strategies"] if s["id"] == "scale_out")
    assert scale["executable"] is False


def test_twin_failure_analysis():
    estate = engine.Estate()
    analytics = engine.analytics(estate, 6)
    assert set(analytics["single_points_of_failure"]) == {"api-gateway", "postgres"}
    inventory = engine.compare_failure(estate, 6, "inventory-service", 600, approval_minutes=2, investigate_s=20)
    assert inventory["during_failure"]["success_rate"] == 0.75
    assert [b["service"] for b in inventory["blast_radius"]] == ["api-gateway"]
    assert inventory["recommended"] == "restart_node"


async def test_twin_api_is_labelled_projected_and_permissioned(client, make_client, mailbox):
    owner = await connect(client)
    model = (await client.get(f"{API}/twin/model", headers=bearer(owner))).json()
    assert model["projected"] is True and model["context"]["entry_source"].startswith("simulator default")
    assert len(model["calibration"]) == 8

    viewer = await join(make_client(), await invite(client, owner, mailbox, "v@example.com", "viewer"))
    body = {"kind": "traffic", "multiplier": 20}
    assert (await client.post(f"{API}/twin/simulations", headers=bearer(viewer), json=body)).status_code == 403
    analyst = await join(make_client(), await invite(client, owner, mailbox, "a@example.com", "analyst"))
    run = await client.post(f"{API}/twin/simulations", headers=bearer(analyst), json=body)
    assert run.status_code == 201, run.text
    assert run.json()["result"]["projected"] is True and run.json()["result"]["recommended"] == "rate_limit_gateway"
    bad = await client.post(f"{API}/twin/simulations", headers=bearer(analyst),
                            json={"kind": "failure", "service_key": "mainframe"})
    assert bad.status_code == 422
    listed = (await client.get(f"{API}/twin/simulations", headers=bearer(viewer))).json()
    assert len(listed) == 1


async def test_bad_release_only_targets_payment_service(client):
    owner = await connect(client)
    wrong = await client.post(f"{API}/simulation/faults", headers=bearer(owner),
                              json={"service_key": "auth-service", "type": "bad_release"})
    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "invalid_target"
