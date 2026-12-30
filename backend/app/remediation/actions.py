"""Executes approved actions against the local simulator only. Nothing here touches real systems."""

import httpx
import structlog

from app.core.config import get_settings

log = structlog.get_logger()


class ActionError(Exception):
    pass


async def _simulator(method: str, key: str, path: str, body: dict | None = None) -> dict:
    settings = get_settings()
    url = settings.sim_url_template.format(key=key) + path
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.request(method, url, json=body,
                                            headers={"x-sim-token": settings.sim_token.get_secret_value()})
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ActionError(f"The simulator for {key} did not accept the action") from exc
    return response.json() if response.content else {}


async def execute(option: dict) -> str:
    """Returns a description of what was done. Raises ActionError if it could not be done."""
    action, target = option["action"], option.get("target")
    if action == "restart_node":
        # A simulated restart: the node drops its injected faults and leaked memory, as a restart would.
        await _simulator("DELETE", target, "/control/faults")
        return f"Restarted simulated node {target} (injected faults cleared)"
    if action == "rate_limit_gateway":
        await _simulator("POST", "api-gateway", "/control/rate-limit", {"rps": option.get("parameters", {}).get("rps", 8)})
        return "Applied a gateway rate limit"
    if action == "block_source":
        ip = option.get("parameters", {}).get("ip")
        await _simulator("POST", "auth-service", "/control/block", {"ip": ip})
        return f"Blocked source {ip} at the edge of the simulated estate"
    if action == "apply_code_patch":
        from app.remediation.deploy import deploy_patch
        return await deploy_patch(option)
    raise ActionError(f"No executor for {action}")
