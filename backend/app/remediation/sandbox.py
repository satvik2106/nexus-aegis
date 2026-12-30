"""Client for the sandbox runner. Candidate code is only ever executed there, never in this process."""

import httpx

from app.core.config import get_settings


class SandboxError(Exception):
    pass


async def run(files: dict[str, str]) -> dict:
    settings = get_settings()
    if not settings.sandbox_url or settings.sandbox_token is None:
        raise SandboxError("No sandbox is configured; code is never run outside one")
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            response = await client.post(f"{settings.sandbox_url}/run", json={"files": files},
                                         headers={"x-sandbox-token": settings.sandbox_token.get_secret_value()})
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SandboxError("The sandbox did not complete the run") from exc
