"""Change policy for agent-proposed actions. Deterministic and authoritative: a model can propose, never relax.

The same rules are also expressed in Rego (infrastructure/opa/remediation.rego) and evaluated by OPA when it
is configured; if OPA is configured but unreachable the decision fails closed.
"""

from dataclasses import dataclass, field

import httpx
import structlog

from app.core.config import get_settings
from app.simulation.topology import NODES

log = structlog.get_logger()

EXECUTABLE = {"restart_node", "rate_limit_gateway", "block_source", "apply_code_patch"}
NON_CHANGING = {"no_action", "escalate"}
TARGET_RULES = {
    "restart_node": set(NODES),
    "rate_limit_gateway": {"api-gateway"},
    "block_source": {"api-gateway"},
    "apply_code_patch": {"payment-service"},
}


@dataclass
class Decision:
    allowed: bool
    requires_approval: bool
    checks: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    engine: str = "python"


def evaluate_option(option: dict, *, simulator_connected: bool) -> Decision:
    action, target, risk = option.get("action"), option.get("target"), option.get("risk")
    checks, violations = [], []
    if action in NON_CHANGING:
        return Decision(True, False, ["Action changes nothing; no approval needed"], [])
    if action not in EXECUTABLE:
        violations.append(f"Action '{action}' is not on the allowed list")
    else:
        checks.append(f"Action '{action}' is on the allowed list")
    if action in TARGET_RULES and target not in TARGET_RULES[action]:
        violations.append(f"'{target}' is not a permitted target for {action}")
    elif action in TARGET_RULES:
        checks.append(f"Target '{target}' is permitted for {action}")
    if action == "apply_code_patch":
        parameters = option.get("parameters") or {}
        if parameters.get("tested") is True and parameters.get("plan_id") and parameters.get("fingerprint"):
            checks.append("The patch passed its sandbox tests and security check")
        else:
            violations.append("Code changes need a patch that passed the sandbox")
    if risk == "high":
        violations.append("High-risk changes are never executed by agents")
    else:
        checks.append(f"Risk is {risk}")
    if not simulator_connected:
        violations.append("Actions run only against the connected local simulator")
    else:
        checks.append("Target is the local simulated environment")
    checks.append("A human approval is required before execution")
    return Decision(not violations, True, checks, violations)


def approver_allowed(*, requested_by: str | None, approver: str, approver_permissions: frozenset[str]) -> list[str]:
    """Reasons the approver may not decide; empty means allowed."""
    reasons = []
    if "approvals:decide" not in approver_permissions:
        reasons.append("Approver lacks the approvals:decide permission")
    if requested_by is not None and requested_by == approver:
        reasons.append("The person who requested a change cannot approve it")
    return reasons


async def evaluate(option: dict, *, simulator_connected: bool) -> Decision:
    """OPA decides when NEXUS_OPA_URL is set (fail closed if it cannot answer); otherwise the Python rules do."""
    url = get_settings().opa_url
    if not url:
        return evaluate_option(option, simulator_connected=simulator_connected)
    payload = {"input": {"option": option, "simulator_connected": simulator_connected,
                         "allowed_targets": {k: sorted(v) for k, v in TARGET_RULES.items()},
                         "executable": sorted(EXECUTABLE), "non_changing": sorted(NON_CHANGING)}}
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.post(f"{url}/v1/data/nexus/remediation/decision", json=payload)
        response.raise_for_status()
        result = response.json()["result"]
        return Decision(bool(result["allowed"]), bool(result["requires_approval"]), list(result.get("checks", [])),
                        list(result.get("violations", [])), engine="opa")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        log.error("opa_unavailable", error=type(exc).__name__)
        return Decision(False, True, [], ["Policy engine unavailable; failing closed"], engine="opa")
