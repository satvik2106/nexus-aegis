"""A transparent, heuristic security posture score. Every deduction is listed with its reason.

It is not an industry-standard metric; it summarises signals this platform can actually observe.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import any_, func, select

from app.models import ApiToken, Membership, SecurityAlert, SecurityScan, Vulnerability

ALERT_PENALTY = {"critical": 25, "high": 12, "medium": 5, "low": 1}
VULN_PENALTY = {"critical": (8, 24), "high": (3, 15), "medium": (0.5, 5)}  # per finding, cap
SCAN_MAX_AGE = timedelta(days=7)
TOKEN_MAX_AGE = timedelta(days=90)


async def latest_scans(session) -> dict[str, SecurityScan]:
    out: dict[str, SecurityScan] = {}
    for scan in await session.scalars(select(SecurityScan).order_by(SecurityScan.created_at.desc())):
        out.setdefault(scan.kind, scan)
    return out


async def vulnerability_counts(session) -> dict[str, dict[str, int]]:
    """Severity counts from the most recent Trivy and Semgrep imports."""
    scans = await latest_scans(session)
    out: dict[str, dict[str, int]] = {}
    for kind in ("trivy", "semgrep"):
        if kind not in scans:
            continue
        rows = await session.execute(select(Vulnerability.severity, func.count()).where(
            Vulnerability.scan_id == scans[kind].id).group_by(Vulnerability.severity))
        out[kind] = {severity: n for severity, n in rows}
    return out


async def posture(session) -> dict:
    now = datetime.now(UTC)
    deductions: list[dict] = []

    def deduct(category: str, points: float, reason: str) -> None:
        if points > 0:
            deductions.append({"category": category, "points": round(points, 1), "reason": reason})

    alerts = list(await session.scalars(select(SecurityAlert).where(SecurityAlert.status == "open")))
    alert_points = min(50, sum(ALERT_PENALTY[a.severity] for a in alerts))
    deduct("threats", alert_points, f"{len(alerts)} open security alert(s)")

    scans = await latest_scans(session)
    counts = await vulnerability_counts(session)
    trivy = counts.get("trivy", {})
    for severity, (each, cap) in VULN_PENALTY.items():
        n = trivy.get(severity, 0)
        deduct("dependencies", min(cap, n * each), f"{n} {severity} dependency/image vulnerabilit{'y' if n == 1 else 'ies'}")
    code = counts.get("semgrep", {})
    code_n = code.get("high", 0) + code.get("critical", 0)
    deduct("code", min(10, code_n * 2), f"{code_n} high-severity static-analysis finding(s)")
    for kind in ("trivy", "semgrep"):
        scan = scans.get(kind)
        if scan is None:
            deduct("coverage", 5, f"No {kind} scan imported; exposure unknown")
        elif now - scan.created_at > SCAN_MAX_AGE:
            deduct("coverage", 3, f"Latest {kind} scan is older than {SCAN_MAX_AGE.days} days")
    if "sbom" not in scans:
        deduct("coverage", 2, "No software bill of materials imported")

    owners = await session.scalar(select(func.count()).select_from(Membership).where(Membership.role == "owner"))
    if owners > 2:
        deduct("identity", 5, f"{owners} owners; least privilege suggests at most two")
    stale = await session.scalar(select(func.count()).select_from(ApiToken).where(
        ApiToken.revoked_at.is_(None), ApiToken.created_at < now - TOKEN_MAX_AGE))
    deduct("identity", min(6, stale * 2), f"{stale} active API token(s) older than {TOKEN_MAX_AGE.days} days")
    operate = await session.scalar(select(func.count()).select_from(ApiToken).where(
        ApiToken.revoked_at.is_(None), ApiToken.expires_at > now, "mcp:operate" == any_(ApiToken.scopes)))
    deduct("identity", min(4, operate * 2), f"{operate} active token(s) with the operate scope")

    score = max(0, round(100 - sum(d["points"] for d in deductions)))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else "D" if score >= 40 else "F"
    return {"score": score, "grade": grade, "deductions": deductions, "open_alerts": len(alerts),
            "vulnerabilities": counts, "method": "Heuristic: 100 minus listed deductions. Not an industry benchmark."}
