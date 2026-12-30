"""Capacity and failure model of the estate.

Model, stated plainly so results can be judged:
* Routing mirrors the simulator: the gateway sends each request to one of four services with equal
  probability; payment-service also calls auth-service; every business service runs one database query;
  payment-service publishes one message, which notification-service consumes asynchronously.
* Each node is an M/M/1 queue with an assumed capacity (requests per second it can serve) and an assumed
  base service time. Sojourn time is service_time / (1 - utilisation). At or beyond capacity the queue grows
  without bound, so sustained overload pushes every request past the 3 s client timeout the simulator uses:
  goodput (requests completed within the timeout) through a saturated node is taken as zero, while the
  node's raw throughput is reported separately as served_rps.
* A request succeeds only if every synchronous call on its path succeeds; asynchronous work (the queue
  consumer) never fails the user's request.
Capacities and service times are assumptions, not measurements; the calibration section compares the
model at today's load with observed metrics so the gap is visible.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import networkx as nx

from app.simulation.topology import NODES

TIMEOUT_MS = 3000.0
ENTRY = "api-gateway"

# caller -> [(callee, calls per caller request, synchronous)]
CALLS: dict[str, list[tuple[str, float, bool]]] = {
    "api-gateway": [("auth-service", 0.25, True), ("user-service", 0.25, True),
                    ("payment-service", 0.25, True), ("inventory-service", 0.25, True)],
    "auth-service": [("postgres", 1.0, True)],
    "user-service": [("postgres", 1.0, True)],
    "inventory-service": [("postgres", 1.0, True)],
    "payment-service": [("auth-service", 1.0, True), ("postgres", 1.0, True), ("message-queue", 1.0, True)],
    "message-queue": [("notification-service", 1.0, False)],
    "notification-service": [],
    "postgres": [],
}
# Assumed capacity (rps) and base service time (ms) per node.
CAPACITY = {"api-gateway": 120, "auth-service": 45, "user-service": 60, "payment-service": 30,
            "inventory-service": 60, "notification-service": 50, "postgres": 110, "message-queue": 400}
# Base service times were set from p50 latencies of the local simulator at idle (which include downstream calls,
# so each node's own share is smaller). The calibration table shows how far off they are on this machine.
SERVICE_MS = {"api-gateway": 2, "auth-service": 2, "user-service": 2, "payment-service": 6,
              "inventory-service": 2, "notification-service": 1, "postgres": 1, "message-queue": 1}
# Recovery timeline assumptions (seconds) — the platform's own loop timings plus a human approval wait.
DETECT_S = 2 * 2 + 10      # two consecutive readings at the 2 s collector interval, detector every 10 s
INVESTIGATE_S = 20         # deterministic agent graph; replaced by the measured median when runs exist
ACTION_S = {"restart_node": 10, "rate_limit_gateway": 5, "block_source": 5}
VERIFY_S = 2 * 2


@dataclass
class Estate:
    capacity: dict[str, float] = field(default_factory=lambda: dict(CAPACITY))
    service_ms: dict[str, float] = field(default_factory=lambda: dict(SERVICE_MS))
    down: frozenset[str] = frozenset()
    rate_limit: float | None = None


def visits(entry: str = ENTRY) -> dict[str, float]:
    """Expected calls reaching each node per request at the entry point (sync and async)."""
    out = dict.fromkeys(NODES, 0.0)

    def walk(node: str, weight: float) -> None:
        out[node] += weight
        for callee, n, _sync in CALLS[node]:
            walk(callee, weight * n)

    walk(entry, 1.0)
    return out


def evaluate(estate: Estate, entry_rps: float) -> dict:
    """Steady-state projection for a given offered load at the gateway."""
    admitted = min(entry_rps, estate.rate_limit) if estate.rate_limit else entry_rps
    shed = 1 - admitted / entry_rps if entry_rps else 0.0
    per_visit = visits()
    nodes: dict[str, dict] = {}
    for key in NODES:
        lam = admitted * per_visit[key]
        mu = 0.0 if key in estate.down else estate.capacity[key]
        rho = lam / mu if mu else float("inf")
        if key in estate.down:
            local_ok, latency = 0.0, TIMEOUT_MS
        elif rho < 1:
            local_ok, latency = 1.0, min(TIMEOUT_MS, estate.service_ms[key] / (1 - rho))
        else:
            local_ok, latency = 0.0, TIMEOUT_MS
        nodes[key] = {"offered_rps": round(lam, 2), "capacity_rps": mu, "served_rps": round(min(lam, mu), 2),
                      "utilisation": None if mu == 0 else
                      round(rho, 3), "local_success": round(local_ok, 4), "latency_ms": round(latency, 1),
                      "state": "down" if key in estate.down else "saturated" if rho >= 1 else
                      "stressed" if rho >= 0.8 else "ok"}

    memo: dict[str, tuple[float, float]] = {}

    def path(node: str) -> tuple[float, float]:
        """(probability a request entering node succeeds, expected latency in ms) over synchronous calls."""
        if node in memo:
            return memo[node]
        ok, latency = nodes[node]["local_success"], nodes[node]["latency_ms"]
        if node == ENTRY:
            branches = [(c, n) for c, n, sync in CALLS[node] if sync]
            child_ok = sum(n * path(c)[0] for c, n in branches)
            child_ms = sum(n * path(c)[1] for c, n in branches)
            ok, latency = ok * child_ok, latency + child_ms
        else:
            for callee, n, sync in CALLS[node]:
                if sync:
                    c_ok, c_ms = path(callee)
                    ok *= c_ok ** n
                    latency += n * c_ms
        memo[node] = (ok, min(latency, TIMEOUT_MS))
        return memo[node]

    for key in NODES:
        ok, ms = path(key)
        nodes[key]["path_success"] = round(ok, 4)
        nodes[key]["path_latency_ms"] = round(ms, 1)
    success, latency = path(ENTRY)
    overall = success * (1 - shed)
    bottleneck = max((k for k in NODES if k not in estate.down),
                     key=lambda k: nodes[k]["utilisation"] or 0, default=None)
    return {"entry_rps": round(entry_rps, 2), "admitted_rps": round(admitted, 2), "shed_fraction": round(shed, 4),
            "success_rate": round(overall, 4), "error_rate": round(1 - overall, 4),
            "failed_rps": round(entry_rps * (1 - overall), 2), "latency_ms": round(latency, 1),
            "bottleneck": bottleneck, "nodes": nodes}


def dependency_graph() -> nx.DiGraph:
    """a -> b means a depends on b."""
    g = nx.DiGraph()
    g.add_nodes_from(NODES)
    for key, (_, _, deps) in NODES.items():
        g.add_edges_from((key, d) for d in deps)
    return g


def blast_radius(node: str) -> list[dict]:
    g = dependency_graph()
    lengths = nx.single_source_shortest_path_length(g.reverse(copy=False), node)
    return sorted(({"service": n, "hops": d} for n, d in lengths.items() if n != node),
                  key=lambda x: (x["hops"], x["service"]))


def analytics(estate: Estate, entry_rps: float) -> dict:
    g = dependency_graph()
    centrality = nx.betweenness_centrality(g)
    articulation = sorted(nx.articulation_points(g.to_undirected()))
    critical = _critical_path({k: estate.service_ms[k] for k in NODES})
    impact = []
    for key in NODES:
        result = evaluate(replace(estate, down=frozenset({key})), entry_rps)
        impact.append({"service": key, "success_rate_if_down": result["success_rate"],
                       "blast_radius": len(blast_radius(key))})
    impact.sort(key=lambda x: x["success_rate_if_down"])
    return {
        "betweenness": {k: round(v, 3) for k, v in sorted(centrality.items(), key=lambda kv: -kv[1])},
        "articulation_points": articulation,
        "critical_path": critical,
        "single_points_of_failure": [i["service"] for i in impact if i["success_rate_if_down"] < 0.5],
        "failure_impact": impact,
        "graph": {"nodes": [{"key": k, "name": NODES[k][0], "kind": NODES[k][1]} for k in NODES],
                  "edges": [{"from": a, "to": b} for a, b in g.edges]},
    }


def _critical_path(weights: dict[str, float]) -> dict:
    """Slowest synchronous chain from the entry point by base service time."""
    best: dict[str, tuple[float, list[str]]] = {}

    def longest(node: str) -> tuple[float, list[str]]:
        if node in best:
            return best[node]
        options = [longest(c) for c, _, sync in CALLS[node] if sync]
        tail = max(options, key=lambda o: o[0], default=(0.0, []))
        best[node] = (weights[node] + tail[0], [node, *tail[1]])
        return best[node]

    total, nodes = longest(ENTRY)
    return {"path": nodes, "base_latency_ms": round(total, 1)}


def safe_rate_limit(estate: Estate, target_utilisation: float = 0.8) -> float:
    """The highest gateway rate at which every healthy node stays at or below the target utilisation."""
    per_visit = visits()
    limits = [estate.capacity[k] * target_utilisation / per_visit[k] for k in NODES
              if per_visit[k] > 0 and k not in estate.down]
    return round(min(limits), 1)


def recovery_timeline(action: str, approval_minutes: float, investigate_s: float) -> dict:
    steps = [("detect", DETECT_S), ("investigate", investigate_s), ("human approval", approval_minutes * 60),
             (action.replace("_", " "), ACTION_S.get(action, 10)), ("verify", VERIFY_S)]
    return {"steps": [{"step": s, "seconds": round(v)} for s, v in steps], "total_s": round(sum(v for _, v in steps))}


def compare_failure(estate: Estate, entry_rps: float, node: str, duration_s: int, approval_minutes: float,
                    investigate_s: float) -> dict:
    baseline = evaluate(estate, entry_rps)
    failed = evaluate(replace(estate, down=estate.down | {node}), entry_rps)
    timeline = recovery_timeline("restart_node", approval_minutes, investigate_s)
    restart_s = min(duration_s, timeline["total_s"])
    escalate_s = min(duration_s, DETECT_S + 15 * 60)

    def cost(seconds: float) -> dict:
        lost = failed["failed_rps"] - baseline["failed_rps"]
        return {"outage_s": round(seconds), "failed_requests": round(max(0.0, lost) * seconds)}

    strategies = [
        {"id": "no_action", "label": "Wait for the fault to clear", "executable": True,
         **cost(duration_s), "note": f"Fault lasts {duration_s}s in this scenario"},
        {"id": "restart_node", "label": f"Approved restart of {node}", "executable": True,
         **cost(restart_s), "timeline": timeline},
        {"id": "escalate", "label": "Page on-call, manual fix", "executable": True, **cost(escalate_s),
         "note": "Assumes 15 minutes for a human to diagnose and act"},
    ]
    best = min(strategies, key=lambda s: s["failed_requests"])
    return {"baseline": baseline, "during_failure": failed, "blast_radius": blast_radius(node),
            "strategies": strategies, "recommended": best["id"]}


def compare_traffic(estate: Estate, entry_rps: float, multiplier: float, approval_minutes: float,
                    investigate_s: float) -> dict:
    surge_rps = entry_rps * multiplier
    baseline = evaluate(estate, entry_rps)
    unmitigated = evaluate(estate, surge_rps)
    limit = safe_rate_limit(estate)
    limited = evaluate(replace(estate, rate_limit=limit), surge_rps)
    bottleneck = unmitigated["bottleneck"]
    scaled_capacity = dict(estate.capacity)
    if bottleneck:
        scaled_capacity[bottleneck] *= 2
    scaled = evaluate(replace(estate, capacity=scaled_capacity), surge_rps)
    timeline = recovery_timeline("rate_limit_gateway", approval_minutes, investigate_s)
    strategies = [
        {"id": "no_action", "label": "Absorb the surge", "executable": True, "result": _brief(unmitigated)},
        {"id": "rate_limit_gateway", "label": f"Rate-limit the gateway at {limit} rps", "executable": True,
         "parameters": {"rps": limit}, "result": _brief(limited), "timeline": timeline},
        {"id": "scale_out", "label": f"Double {bottleneck} capacity", "executable": False,
         "result": _brief(scaled), "note": "Hypothetical: the local simulator cannot add replicas"},
    ]
    best = max((s for s in strategies if s["executable"]), key=lambda s: s["result"]["success_rate"])
    return {"baseline": baseline, "surge": unmitigated, "strategies": strategies, "recommended": best["id"]}


def _brief(result: dict) -> dict:
    return {k: result[k] for k in ("success_rate", "error_rate", "failed_rps", "latency_ms", "bottleneck",
                                   "shed_fraction")} | {
        "stressed": [k for k, n in result["nodes"].items() if n["state"] in ("stressed", "saturated", "down")]}
