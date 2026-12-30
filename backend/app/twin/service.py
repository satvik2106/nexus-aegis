"""Ties the twin model to this organization's observations: calibration, measured timings, persistence."""

from datetime import UTC, datetime, timedelta
from statistics import median

from sqlalchemy import func, select

from app.models import AgentRun, Approval, Metric, Service
from app.twin import engine

DEFAULT_RPS = 6.0  # the simulator's configured base load, used before any metrics exist


async def observed(session, minutes: int = 15) -> dict:
    """Median gateway load and per-service p50 latency over a recent healthy window."""
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    rows = await session.execute(
        select(Service.key, func.percentile_cont(0.5).within_group(Metric.request_rate),
               func.percentile_cont(0.5).within_group(Metric.latency_p50_ms), func.count())
        .join(Service, Service.id == Metric.service_id)
        .where(Metric.ts > since, Metric.status == "healthy").group_by(Service.key))
    out = {key: {"request_rate": rps, "latency_p50_ms": p50, "samples": n} for key, rps, p50, n in rows}
    return out


async def investigate_seconds(session) -> tuple[float, str]:
    """Median time from investigation start to an approval request, when there are enough runs."""
    rows = (await session.execute(
        select(Approval.created_at, AgentRun.created_at).join(AgentRun, AgentRun.id == Approval.run_id)
        .order_by(Approval.created_at.desc()).limit(50))).all()
    durations = [(a - r).total_seconds() for a, r in rows if a and r and a > r]
    if len(durations) >= 3:
        return round(median(durations), 1), f"measured median of {len(durations)} runs"
    return float(engine.INVESTIGATE_S), "assumption (fewer than 3 completed investigations)"


async def context(session) -> dict:
    seen = await observed(session)
    gateway = seen.get(engine.ENTRY, {})
    entry_rps = gateway.get("request_rate") or DEFAULT_RPS
    investigate_s, investigate_source = await investigate_seconds(session)
    return {"entry_rps": round(float(entry_rps), 2),
            "entry_source": "observed median (15 min, healthy readings)" if gateway.get("request_rate")
            else "simulator default (no healthy gateway metrics yet)",
            "investigate_s": investigate_s, "investigate_source": investigate_source, "observed": seen}


def calibration(estate: engine.Estate, ctx: dict) -> list[dict]:
    """Model latency at today's load next to the observed p50, per service, so the model's error is visible."""
    projected = engine.evaluate(estate, ctx["entry_rps"])["nodes"]
    out = []
    for key, node in projected.items():
        seen = ctx["observed"].get(key, {})
        observed_ms = seen.get("latency_p50_ms")
        # Observed latency is measured around the whole request, so it is compared with the model's path latency.
        out.append({"service": key, "model_latency_ms": node["path_latency_ms"],
                    "observed_p50_ms": None if observed_ms is None else round(float(observed_ms), 1),
                    "model_rps": node["offered_rps"],
                    "observed_rps": None if seen.get("request_rate") is None else round(float(seen["request_rate"]), 2)})
    return out


def model_view(estate: engine.Estate, ctx: dict) -> dict:
    return {
        "projected": True,
        "assumptions": {"capacity_rps": estate.capacity, "service_ms": estate.service_ms, "calls": {
            k: [{"to": c, "per_request": n, "synchronous": s} for c, n, s in v] for k, v in engine.CALLS.items()},
            "timeout_ms": engine.TIMEOUT_MS, "detect_s": engine.DETECT_S, "action_s": engine.ACTION_S},
        "method": engine.__doc__.strip(),
        "context": {k: v for k, v in ctx.items() if k != "observed"},
        "current": engine.evaluate(estate, ctx["entry_rps"]),
        "analytics": engine.analytics(estate, ctx["entry_rps"]),
        "calibration": calibration(estate, ctx),
        "safe_rate_limit_rps": engine.safe_rate_limit(estate),
    }
