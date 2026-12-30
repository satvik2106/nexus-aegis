"""Phase 5: patch proposal and guard rails, sandbox isolation settings, approval, deploy gate, rollback, policy."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select, update

from app.agents import graph as agent_graph
from app.agents import runner
from app.core.db import bind_tenant, get_sessionmaker
from app.models import AuditLog, LogRecord, Metric, RemediationExecution, RemediationPlan, Service, Span
from app.remediation import actions, patcher, policy, sandbox
from app.remediation.fingerprint import code_fingerprint
from app.services import incidents
from tests.conftest import bearer, register
from tests.test_intelligence import API, connect, org_of
from tests.test_tenancy import invite, join

ROOT = Path(__file__).resolve().parents[2]
RELEASES = ROOT / "simulator" / "sim" / "releases"
SOURCES = {v: (RELEASES / f"pricing_{v.replace('.', '_')}.py").read_text(encoding="utf-8")
           for v in ("1.4.2", "1.4.3", "1.4.4")}
TESTS = (RELEASES / "test_pricing.py").read_text(encoding="utf-8")
FAILING = [{"name": "test_discount_applies_to_every_unit", "message": "assert 2900 == 2700"}]


def _local_run(tmp_path: Path, files: dict[str, str]) -> dict:
    """Stands in for the container in tests. Only ever runs this repository's own release files."""
    work = tmp_path / str(len(list(tmp_path.iterdir())))
    work.mkdir()
    for name, content in files.items():
        (work / name).write_text(content, encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", ".", "-c",
                           os.devnull, "."], cwd=work, capture_output=True, text=True, timeout=60, check=False,
                          env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    ok = done.returncode == 0
    return {"tests": {"ok": ok, "total": 8, "passed": 8 if ok else 6, "failed": 0 if ok else 2,
                      "cases": [{"name": "t", "passed": ok, "message": None if ok else "assert failed"}]},
            "security": {"ran": True, "issues": []}, "isolation": {"network": "none"}}


@pytest.fixture
def estate(monkeypatch, tmp_path):
    """An in-memory payment-service registry plus a local sandbox."""
    state = {"version": "1.4.3", "calls": []}

    async def simulator(method, key, path, body=None):
        state["calls"].append((method, path, body))
        if (method, path) == ("GET", "/control/release"):
            source = SOURCES[state["version"]]
            return {"version": state["version"], "module": "pricing.py", "source": source, "tests": TESTS,
                    "sha256": code_fingerprint(source), "fingerprint": code_fingerprint(source),
                    "available": list(SOURCES)}
        if (method, path) == ("GET", "/control/releases"):
            return [{"version": v, "fingerprint": code_fingerprint(s), "current": v == state["version"]}
                    for v, s in SOURCES.items()]
        if (method, path) == ("POST", "/control/release"):
            state["version"] = body["version"]
        return {}

    async def run(files):
        return _local_run(tmp_path, files)

    monkeypatch.setattr(actions, "_simulator", simulator)
    monkeypatch.setattr(sandbox, "run", run)
    return state


# ---- patching ------------------------------------------------------------------------------------------

def test_rule_patch_is_identical_in_code_to_the_vetted_release():
    proposal = patcher.missing_quantity(SOURCES["1.4.3"])
    assert proposal.generator == "rule:missing-quantity"
    assert code_fingerprint(proposal.patched_source) == code_fingerprint(SOURCES["1.4.4"])
    assert code_fingerprint(proposal.patched_source) != code_fingerprint(SOURCES["1.4.3"])
    assert patcher.missing_quantity(SOURCES["1.4.4"]) is None
    assert patcher.guard(SOURCES["1.4.3"], proposal.patched_source) == []


def test_simulator_registry_fingerprints_the_same_way():
    sys.path.insert(0, str(ROOT / "simulator"))
    try:
        from sim.app import code_fingerprint as simulator_fingerprint
    finally:
        sys.path.remove(str(ROOT / "simulator"))
    for source in SOURCES.values():
        assert simulator_fingerprint(source) == code_fingerprint(source)


@pytest.mark.parametrize("patched,reason", [
    ("import os\n" + SOURCES["1.4.3"], "imports"),
    (SOURCES["1.4.3"] + "\nx = eval('1')\n", "forbidden"),
    (SOURCES["1.4.3"] + "\ny = ().__class__\n", "dunder"),
    ("def other():\n    pass\n", "Removes functions"),
    ("def compute_total(:\n", "parse"),
])
def test_guard_rejects_dangerous_patches(patched, reason):
    assert any(reason in p for p in patcher.guard(SOURCES["1.4.3"], patched))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sandbox_runner_fixes_isolation_and_rejects_unsafe_input(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "t")
    r = _load("sandbox_runner", ROOT / "sandbox" / "runner.py")
    spec = r.container_spec({"pricing.py": "x = 1"})
    host = spec["HostConfig"]
    assert host["NetworkMode"] == "none" and host["ReadonlyRootfs"] and host["CapDrop"] == ["ALL"]
    assert host["PidsLimit"] == 64 and host["Memory"] == 256 * 1024 * 1024 and spec["User"] == "10001:10001"
    assert "Binds" not in host and "Privileged" not in host
    for files in ({"../escape.py": "x"}, {"a.sh": "x"}, {"big.py": "x" * 200_000}, {}):
        with pytest.raises(ValueError):
            r.RunIn(files=files)
    frame = lambda text: b"\x01\x00\x00\x00" + len(text).to_bytes(4, "big") + text  # noqa: E731
    logs = r.demux(frame(b"noise\n") + frame(b'SANDBOX_RESULT {"tests": 1}\n'))
    assert r.parse_result(logs) == {"tests": 1}
    assert r.parse_result("nothing here") is None


# ---- end to end ------------------------------------------------------------------------------------------

async def _defect(org: UUID) -> UUID:
    now = datetime.now(UTC)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        services = {s.key: s for s in await session.scalars(select(Service))}
        for key, s in services.items():
            s.status = "degraded" if key in ("payment-service", "api-gateway") else "healthy"
            session.add(Metric(organization_id=org, service_id=s.id, ts=now, status=s.status, request_rate=3,
                               error_rate=0.4 if s.status != "healthy" else 0, latency_p95_ms=40, cpu_percent=2,
                               memory_mb=66, latency_p50_ms=10))
        payment = services["payment-service"].id
        session.add(LogRecord(organization_id=org, service_id=payment, ts=now, level="error", trace_id="abcdef0123",
                              message="request failed: ledger mismatch in pricing 1.4.3: total 2900 != 2700",
                              attributes={}))
        session.add(Span(organization_id=org, service_id=payment, ts=now, trace_id="abcdef0123", span_id="root",
                         parent_span_id=None, name="payment-service /work", duration_ms=30, ok=False))
        session.add(AuditLog(organization_id=org, action="simulation.fault_injected", target_type="service",
                             target_id="payment-service", details={"fault": "bad_release"}))
        incident, _ = await incidents.open_or_attach(
            session, org, fingerprint="availability", title="payment-service degraded", severity="high",
            source="detection", message="payment errors", service_id=payment,
            data={"service": "payment-service"})
        await session.commit()
        return incident.id


async def test_agents_patch_test_and_wait_before_deploying(client, estate, monkeypatch):
    owner = await connect(client)
    org = org_of(owner)
    incident_id = await _defect(org)
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        run = await runner.create_run(session, org, incident_id, "investigate", requested_by=None)
        await session.commit()
    graph = agent_graph.build(InMemorySaver())
    config = {"configurable": {"thread_id": str(run.id)}}
    state = {"run_id": str(run.id), "org_id": str(org), "incident_id": str(incident_id), "mode": "investigate",
             "question": None, "challenged": [], "evidence": [], "reports": {}}
    paused = await graph.ainvoke(state, config)
    assert paused["reports"]["root_cause"]["hypotheses"][0]["cause"] == agent_graph.DEFECT_CAUSE
    assert estate["version"] == "1.4.3", "nothing may be deployed before approval"

    approval = (await client.get(f"{API}/approvals", headers=bearer(owner), params={"status": "pending"})).json()[0]
    assert approval["action"] == "apply_code_patch"
    plan = (await client.get(f"{API}/remediation/plans", headers=bearer(owner))).json()[0]
    assert plan["status"] == "pending_approval" and plan["tests_before"]["failed"] and not plan["tests_after"]["failed"]

    monkeypatch.setattr(agent_graph, "RECOVERY_WAIT_S", 6)

    async def recover():
        async with get_sessionmaker()() as session:
            await bind_tenant(session, org)
            await session.execute(update(Service).values(status="healthy"))
            await session.commit()

    real_execute = actions.execute

    async def execute(option):
        outcome = await real_execute(option)
        await recover()
        return outcome

    monkeypatch.setattr(actions, "execute", execute)
    final = await graph.ainvoke(Command(resume={"approved": True, "by": "owner@example.com",
                                                "approval_id": approval["id"]}), config)
    assert final["reports"]["validation"]["recovered"] and estate["version"] == "1.4.4"
    plan = (await client.get(f"{API}/remediation/plans/{plan['id']}", headers=bearer(owner))).json()
    assert plan["status"] == "deployed" and plan["deployed_release"] == "1.4.4" and "price * qty" in plan["diff"]


async def test_lab_flow_requires_a_second_person_and_can_roll_back(client, make_client, mailbox, estate):
    owner = await connect(client)
    admin = await join(make_client(), await invite(client, owner, mailbox, "ad@example.com", "admin"))
    engineer = await join(make_client(), await invite(client, owner, mailbox, "e@example.com", "engineer"))
    created = await client.post(f"{API}/remediation/plans", headers=bearer(engineer), json={})
    assert created.status_code == 201 and created.json()["status"] == "tested", created.text
    plan_id = created.json()["id"]
    submitted = await client.post(f"{API}/remediation/plans/{plan_id}/request-approval", headers=bearer(owner))
    assert submitted.json()["status"] == "pending_approval"
    approval_id = submitted.json()["approval_id"]
    own = await client.post(f"{API}/approvals/{approval_id}/decision", headers=bearer(owner), json={"approved": True})
    assert own.status_code == 403 and estate["version"] == "1.4.3"
    too_junior = await client.post(f"{API}/approvals/{approval_id}/decision", headers=bearer(engineer),
                                   json={"approved": True})
    assert too_junior.status_code == 403
    decided = await client.post(f"{API}/approvals/{approval_id}/decision", headers=bearer(admin),
                                json={"approved": True})
    assert decided.status_code == 200 and estate["version"] == "1.4.4"
    history = (await client.get(f"{API}/remediation/executions", headers=bearer(owner))).json()
    assert history[0]["status"] == "succeeded" and history[0]["approved_by"] == "ad@example.com"

    assert (await client.post(f"{API}/remediation/plans/{plan_id}/rollback", headers=bearer(engineer))).status_code == 403
    rolled = await client.post(f"{API}/remediation/plans/{plan_id}/rollback", headers=bearer(admin))
    assert rolled.json()["status"] == "rolled_back" and estate["version"] == "1.4.3"


async def test_an_unvetted_patch_is_never_deployed(client, estate):
    owner = await connect(client)
    org = org_of(owner)
    option = {"action": "apply_code_patch", "target": "payment-service",
              "parameters": {"fingerprint": code_fingerprint("def compute_total():\n    return 0\n")}}
    with pytest.raises(actions.ActionError, match="person has to review"):
        await actions.execute(option)
    assert estate["version"] == "1.4.3"
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org)
        assert list(await session.scalars(select(RemediationExecution))) == []


async def test_without_a_sandbox_nothing_runs_and_the_plan_says_why(client, estate, monkeypatch):
    owner = await connect(client)

    async def unavailable(files):
        raise sandbox.SandboxError("No sandbox is configured; code is never run outside one")

    monkeypatch.setattr(sandbox, "run", unavailable)
    plan = (await client.post(f"{API}/remediation/plans", headers=bearer(owner), json={})).json()
    assert plan["status"] == "failed" and "never run outside" in plan["error"] and plan["patched_fingerprint"] is None
    submit = await client.post(f"{API}/remediation/plans/{plan['id']}/request-approval", headers=bearer(owner))
    assert submit.status_code == 409
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org_of(owner))
        assert (await session.scalars(select(RemediationPlan))).one().status == "failed"


async def test_plans_are_tenant_isolated_and_need_the_simulator(client, make_client, estate):
    owner = await connect(client)
    await client.post(f"{API}/remediation/plans", headers=bearer(owner), json={})
    other = await register(make_client(), "other@example.com", "Globex")
    assert (await client.get(f"{API}/remediation/plans", headers=bearer(other))).json() == []
    denied = await client.post(f"{API}/remediation/plans", headers=bearer(other), json={})
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "not_connected"


# ---- policy ---------------------------------------------------------------------------------------------

POLICY_CASES = [
    ({"action": "restart_node", "target": "postgres", "risk": "low"}, True),
    ({"action": "restart_node", "target": "mainframe", "risk": "low"}, True),
    ({"action": "rate_limit_gateway", "target": "postgres", "risk": "medium"}, True),
    ({"action": "restart_node", "target": "postgres", "risk": "high"}, True),
    ({"action": "restart_node", "target": "postgres", "risk": "low"}, False),
    ({"action": "drop_database", "target": "postgres", "risk": "low"}, True),
    ({"action": "escalate", "target": None, "risk": "low"}, False),
    ({"action": "apply_code_patch", "target": "payment-service", "risk": "medium", "parameters": {}}, True),
    ({"action": "apply_code_patch", "target": "payment-service", "risk": "medium",
      "parameters": {"tested": True, "plan_id": "p", "fingerprint": "f"}}, True),
]


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs Docker to evaluate the Rego policy")
def test_rego_policy_agrees_with_the_python_policy():
    for option, connected in POLICY_CASES:
        expected = policy.evaluate_option(option, simulator_connected=connected)
        payload = {"option": option, "simulator_connected": connected,
                   "allowed_targets": {k: sorted(v) for k, v in policy.TARGET_RULES.items()},
                   "executable": sorted(policy.EXECUTABLE), "non_changing": sorted(policy.NON_CHANGING)}
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "-v", f"{ROOT / 'infrastructure' / 'opa'}:/p:ro",
             "openpolicyagent/opa:1.10.1", "eval", "-d", "/p", "-I", "-f", "json", "data.nexus.remediation.decision"],
            input=json.dumps(payload), capture_output=True, text=True, timeout=60, check=False)
        assert done.returncode == 0, done.stderr
        got = json.loads(done.stdout)["result"][0]["expressions"][0]["value"]
        assert (got["allowed"], got["requires_approval"], len(got["violations"])) == (
            expected.allowed, expected.requires_approval, len(expected.violations)), (option, got, expected)
