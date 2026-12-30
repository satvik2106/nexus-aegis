"""Deploys a tested patch to the simulated payment service.

The platform never ships generated code into a running service. It deploys a build from the service's
artifact registry only when that build's code fingerprint equals the patch that passed the sandbox.
"""

from app.remediation import actions
from app.remediation.actions import ActionError

SERVICE = "payment-service"


async def deploy_patch(option: dict) -> str:
    fingerprint = (option.get("parameters") or {}).get("fingerprint")
    if not fingerprint:
        raise ActionError("No tested patch is attached to this action")
    registry = await actions._simulator("GET", SERVICE, "/control/releases")
    match = next((r for r in registry if r["fingerprint"] == fingerprint), None)
    if match is None:
        raise ActionError("No vetted build matches this patch; a person has to review and release it")
    await actions._simulator("POST", SERVICE, "/control/release", {"version": match["version"]})
    return f"Deployed release {match['version']} to {SERVICE} (its code matches the tested patch)"


async def rollback(version: str) -> str:
    await actions._simulator("POST", SERVICE, "/control/release", {"version": version})
    return f"Rolled {SERVICE} back to release {version}"
