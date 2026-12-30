"""Live check: a database outage in the running stack degrades dependents and recovers.

Usage: python scripts/verify_outage.py [base-url]
"""

import json
import sys
import time
import urllib.request
import uuid

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:3000") + "/api/v1"
TOKEN = ""


def call(method: str, path: str, body: dict | None = None):
    request = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body else None)
    request.add_header("Content-Type", "application/json")
    if TOKEN:
        request.add_header("Authorization", f"Bearer {TOKEN}")
    with urllib.request.urlopen(request, timeout=10) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def statuses() -> dict[str, str]:
    return {s["key"]: s["status"] for s in call("GET", "/services")}


def wait_for(label: str, predicate, timeout: float = 40) -> dict[str, str]:
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        current = statuses()
        if predicate(current):
            print(f"{label} after {time.monotonic() - started:.1f}s: "
                  + ", ".join(f"{k}={v}" for k, v in current.items()))
            return current
        time.sleep(1)
    raise SystemExit(f"FAILED waiting for {label}: {statuses()}")


TOKEN = call("POST", "/auth/register", {
    "email": f"verify-{uuid.uuid4().hex[:8]}@example.com", "password": f"Verify-{uuid.uuid4().hex}1",
    "full_name": "Verification Run", "organization_name": "Verification"})["access_token"]
call("POST", "/simulation/connect")
try:
    call("DELETE", "/simulation/faults")
    wait_for("all healthy", lambda s: set(s.values()) == {"healthy"})
    call("POST", "/simulation/faults", {"service_key": "postgres", "type": "unavailable", "duration_s": 120})
    wait_for("outage propagated", lambda s: s["postgres"] == "down" and all(
        s[k] != "healthy" for k in ("auth-service", "user-service", "inventory-service", "api-gateway")))
    errors = call("GET", "/logs?service_key=user-service&level=error&limit=2")
    print("sample error log:", errors[0]["message"] if errors else "none")
    # Hold the outage: a service must not be reported as recovered while its dependency is still down.
    time.sleep(25)
    premature = [e["title"] for e in call("GET", "/events?limit=100") if "healthy again" in e["title"]]
    if premature:
        raise SystemExit(f"FAILED: recovery reported during the outage: {premature}")
    print("no premature recovery events during a 25 s outage")
    failed = call("GET", "/traces?failed_only=true&limit=1")
    print("failed trace spans:", [(s["service_key"], s["ok"]) for s in call("GET", f"/traces/{failed[0]['trace_id']}")])
    call("DELETE", "/simulation/faults")
    wait_for("recovered", lambda s: set(s.values()) == {"healthy"}, 90)
    print("events:", [e["title"] for e in call("GET", "/events?limit=8")])
finally:
    call("DELETE", "/simulation/faults")
    call("DELETE", "/simulation/connect")
