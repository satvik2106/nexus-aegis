from datetime import UTC, datetime

import pytest

from app.api.v1 import telemetry as telemetry_api
from app.services import collector
from tests.conftest import bearer, register

API = "/api/v1"


@pytest.fixture
def estate(monkeypatch):
    """Stands in for the network only: the collector, database and API are real."""
    state: dict[str, dict] = {}

    async def fake_pull(_client, key):
        override = state.get(key, {})
        if override.get("unreachable"):
            return False, None
        now = datetime.now(UTC).timestamp()
        metrics = {"ts": now, "cpu_percent": 1.0, "memory_mb": 50.0, "request_rate": 5.0, "error_rate": 0.0,
                   "latency_p50_ms": 4.0, "latency_p95_ms": 9.0, **override.get("metrics", {})}
        spans = [{"trace_id": f"t-{key}", "span_id": "s1", "parent_span_id": None, "name": f"{key} /work",
                  "ts": now, "duration_ms": 9.0, "ok": True}]
        entries = [{"ts": now, "level": "error", "message": f"boom {key}", "trace_id": f"t-{key}", "attributes": {}}]
        return True, {"metrics": metrics, "logs": entries, "spans": spans}

    monkeypatch.setattr(collector, "pull", fake_pull)
    return state


async def connect(client, email="a@example.com", org="Acme"):
    owner = await register(client, email, org)
    assert (await client.post(f"{API}/simulation/connect", headers=bearer(owner))).status_code == 201
    return owner


def test_status_thresholds():
    ok = {"error_rate": 0.0, "latency_p95_ms": 10, "request_rate": 5}
    assert collector.derive_status(True, ok) == "healthy"
    assert collector.derive_status(True, {**ok, "error_rate": 0.2}) == "degraded"
    assert collector.derive_status(True, {**ok, "latency_p95_ms": 2000}) == "degraded"
    assert collector.derive_status(False, ok) == "down"
    idle = {"error_rate": 0.0, "latency_p95_ms": 0, "request_rate": 0}
    assert collector.derive_status(True, idle, previous="degraded") == "degraded"
    assert collector.derive_status(True, idle, previous="healthy") == "healthy"


def test_recovery_needs_consecutive_healthy_readings():
    from uuid import uuid4
    sid = uuid4()
    assert collector.settle(sid, "degraded", "healthy") == "degraded"
    assert collector.settle(sid, "degraded", "degraded") == "degraded"  # streak broken
    assert collector.settle(sid, "degraded", "healthy") == "degraded"
    assert collector.settle(sid, "degraded", "healthy") == "healthy"
    assert collector.settle(sid, "healthy", "down") == "down"  # failures are reported at once


async def test_collection_drives_status_topology_and_events(client, estate):
    owner = await connect(client)
    org = owner["organization"]["id"]
    await collector.collect_environment(None, org)
    services = {s["key"]: s for s in (await client.get(f"{API}/services", headers=bearer(owner))).json()}
    assert len(services) == 8
    assert services["payment-service"]["depends_on"] == ["auth-service", "message-queue", "postgres"]
    assert {s["status"] for s in services.values()} == {"healthy"}
    assert (await client.get(f"{API}/events", headers=bearer(owner))).json() == []

    estate["postgres"] = {"unreachable": True}
    estate["auth-service"] = {"metrics": {"error_rate": 0.6}}
    await collector.collect_environment(None, org)
    titles = {e["title"] for e in (await client.get(f"{API}/events", headers=bearer(owner))).json()}
    assert titles == {"PostgreSQL Database is down", "Authentication Service is degraded"}
    overview = (await client.get(f"{API}/overview", headers=bearer(owner))).json()
    assert overview["counts"] == {"healthy": 6, "degraded": 1, "down": 1, "unknown": 0}
    assert 90 < overview["availability_percent"] < 100
    assert overview["heatmap"]["postgres"][-1]["status"] == "down"

    logs = (await client.get(f"{API}/logs?service_key=auth-service", headers=bearer(owner))).json()
    assert logs[0]["message"] == "boom auth-service"
    spans = (await client.get(f"{API}/traces/t-auth-service", headers=bearer(owner))).json()
    assert spans[0]["service_key"] == "auth-service"
    points = (await client.get(f"{API}/metrics?service_key=user-service", headers=bearer(owner))).json()
    assert points and points[-1]["latency_p95_ms"] == 9.0


async def test_simulator_and_its_data_belong_to_one_organization(client, make_client, estate):
    owner = await connect(client)
    await collector.collect_environment(None, owner["organization"]["id"])
    other_client = make_client()
    other = await register(other_client, "b@example.com", "Beta")
    state = (await other_client.get(f"{API}/simulation", headers=bearer(other))).json()
    assert state["connected"] is False and state["available"] is False
    assert (await other_client.post(f"{API}/simulation/connect", headers=bearer(other))).status_code == 409
    for path in ("services", "logs", "traces", "events"):
        assert (await other_client.get(f"{API}/{path}", headers=bearer(other))).json() == []
    assert (await other_client.get(f"{API}/traces/t-postgres", headers=bearer(other))).status_code == 404
    fault = {"service_key": "postgres", "type": "unavailable"}
    assert (await other_client.post(f"{API}/simulation/faults", headers=bearer(other), json=fault)).status_code == 409


async def test_fault_injection_is_validated_and_audited(client, monkeypatch):
    owner = await connect(client)
    calls = []

    async def fake_control(method, key, body=None):
        calls.append((method, key, body))

    monkeypatch.setattr(telemetry_api, "_control", fake_control)
    bad = {"service_key": "postgres", "type": "traffic_spike"}
    assert (await client.post(f"{API}/simulation/faults", headers=bearer(owner), json=bad)).status_code == 422
    good = {"service_key": "postgres", "type": "unavailable", "duration_s": 30}
    assert (await client.post(f"{API}/simulation/faults", headers=bearer(owner), json=good)).status_code == 202
    assert calls == [("POST", "postgres", {"type": "unavailable", "intensity": None, "duration_s": 30})]
    logs = (await client.get(f"{API}/organizations/current/audit-logs", headers=bearer(owner))).json()
    assert "simulation.fault_injected" in {entry["action"] for entry in logs["items"]}


async def test_disconnect_removes_simulated_data(client, estate):
    owner = await connect(client)
    await collector.collect_environment(None, owner["organization"]["id"])
    assert (await client.delete(f"{API}/simulation/connect", headers=bearer(owner))).status_code == 204
    assert (await client.get(f"{API}/services", headers=bearer(owner))).json() == []
    assert await collector.connected_organizations() == []
