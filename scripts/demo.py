"""Runs the five demonstration scenarios against the running stack and reports what happened.

    python scripts/demo.py                       # all five, against http://localhost:3000
    python scripts/demo.py code surge            # only these
    python scripts/demo.py --url http://localhost:3001 --approve

It registers a throwaway organization and connects the simulator (which must be free), then releases it.
State changes still need a human: without --approve it stops at each approval request and prints where to
decide it; with --approve it approves as that organization's owner.
Needs `httpx` (pip install httpx).
"""

import argparse
import secrets
import sys
import time

import httpx

SCENARIOS = ("database", "memory", "security", "code", "surge")
password = f"Demo-{secrets.token_urlsafe(12)}1"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", help=f"any of: {', '.join(SCENARIOS)} (default: all)")
    parser.add_argument("--url", default="http://localhost:3000")
    parser.add_argument("--approve", action="store_true", help="approve remediations automatically")
    args = parser.parse_args()
    if unknown := set(args.scenarios) - set(SCENARIOS):
        parser.error(f"unknown scenario: {', '.join(sorted(unknown))}")

    client = httpx.Client(base_url=f"{args.url}/api/v1", timeout=240)
    email = f"demo-{secrets.token_hex(4)}@example.com"

    def call(method: str, path: str, **kwargs):
        response = client.request(method, path, **kwargs)
        if response.is_error:
            raise SystemExit(f"{method} {path} failed: {response.status_code} {response.text}")
        return response.json() if response.content else None

    def wait(label: str, probe, seconds: int):
        started = time.monotonic()
        while time.monotonic() - started < seconds:
            if value := probe():
                print(f"  {label} after {time.monotonic() - started:.0f}s")
                return value
            time.sleep(2)
        raise SystemExit(f"  FAILED: no {label} within {seconds}s")

    def healthy() -> bool:
        return all(s["status"] == "healthy" for s in call("GET", "/services"))

    def inject(service: str, fault: str, **extra) -> None:
        call("POST", "/simulation/faults", json={"service_key": service, "type": fault, **extra})
        print(f"  injected {fault} into {service}")

    def settle() -> None:
        call("DELETE", "/simulation/faults")
        wait("all services healthy", healthy, 90)
        for incident in call("GET", "/incidents", params={"status": "active"}):
            call("PATCH", f"/incidents/{incident['id']}", json={"status": "resolved", "note": "demo step finished"})

    def decide(action: str, seconds: int = 120) -> None:
        approval = wait(f"approval request for {action}", lambda: next(
            (a for a in call("GET", "/approvals", params={"status": "pending"}) if a["action"] == action), None), seconds)
        print(f"  proposed: {approval['subject'].get('description')}")
        if args.approve:
            call("POST", f"/approvals/{approval['id']}/decision", json={"approved": True, "reason": "demo"})
        else:
            print(f"  decide it in the War Room: {args.url}/war-room?incident={approval['incident_id']}")
            print(f"  sign in as {email} / {password}")
        run = wait("investigation finished", lambda: (
            r := call("GET", f"/runs/{approval['run_id']}"))["status"] in ("completed", "failed") and r, 600)
        print(f"  root cause: {run['result'].get('root_cause')}")
        print(f"  executed: {run['result'].get('executed')}; recovered: {run['result'].get('recovered')}")

    def database() -> None:
        inject("postgres", "unavailable", duration_s=600)
        decide("restart_node")

    def memory() -> None:
        inject("inventory-service", "memory_pressure", intensity=1, duration_s=150)
        forecast = wait("exhaustion forecast", lambda: call("GET", "/predictions/forecasts"), 140)[0]
        print(f"  {forecast['service']}: {forecast['limit_mb']} MB in about {forecast['minutes_to_limit']:.0f} min "
              "(a projection, raised before anything has failed)")

    def security() -> None:
        inject("auth-service", "suspicious_logins", intensity=10, duration_s=600)
        decide("block_source", 150)
        for alert in call("GET", "/security/alerts"):
            print(f"  alert [{alert['severity']}] {alert['title']}")
        print(f"  security posture score: {call('GET', '/security/posture')['score']}")

    def code() -> None:
        inject("payment-service", "bad_release")
        wait("tested patch", lambda: next((p for p in call("GET", "/remediation/plans") if p["tests_after"]), None), 180)
        plan = call("GET", "/remediation/plans")[0]
        print(f"  sandbox tests before {plan['tests_before']['passed']}/{plan['tests_before']['total']}, "
              f"after {plan['tests_after']['passed']}/{plan['tests_after']['total']}")
        decide("apply_code_patch", 180)
        print(f"  payment-service now runs release {call('GET', '/remediation/release')['version']}")

    def surge() -> None:
        result = call("POST", "/twin/simulations", json={"kind": "traffic", "multiplier": 20})["result"]
        print("  projected for 20x traffic (a model, nothing was sent to the services):")
        for strategy in result["strategies"]:
            marker = "*" if strategy["id"] == result["recommended"] else " "
            print(f"   {marker} {strategy['label']}: {strategy['result']['success_rate']:.0%} of requests succeed")

    token = client.post("/auth/register", json={"email": email, "password": password, "full_name": "Demo Owner",
                                                "organization_name": "Demo"})
    token.raise_for_status()
    client.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
    call("POST", "/simulation/connect")
    try:
        print("Collecting a 90 s baseline...")
        time.sleep(90)
        for name in args.scenarios or SCENARIOS:
            print(f"\n== {name}")
            # Access tokens are short lived; sign in again for each scenario.
            login = call("POST", "/auth/login", json={"email": email, "password": password})
            client.headers["Authorization"] = f"Bearer {login['access_token']}"
            {"database": database, "memory": memory, "security": security, "code": code, "surge": surge}[name]()
            settle()
    finally:
        client.delete("/simulation/faults")
        client.delete("/simulation/connect")
    return 0


if __name__ == "__main__":
    sys.exit(main())
