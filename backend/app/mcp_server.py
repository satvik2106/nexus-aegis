"""MCP server exposing the agents' tools over Streamable HTTP. Run with `python -m app.mcp_server`.

Clients authenticate with an API token created in Settings (`Authorization: Bearer nxa_...`). Each call
re-checks that the token's owner is still a member, binds their organization and role for row-level
security, enforces the token scope and the role's permission, applies the tool's timeout, and is recorded
in agent_tool_calls (caller "mcp"), which the AI Governance page lists.
"""

import inspect
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import structlog
import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select, text, update

from app.agents.tools import REGISTRY, Tool, ToolContext, ToolFailure, call_tool
from app.core.config import get_settings
from app.core.db import bind_tenant, get_sessionmaker
from app.core.observability import configure_logging, configure_telemetry
from app.core.security import hash_token
from app.models import ApiToken, Membership, Role, RolePermission

log = structlog.get_logger()
TOKEN_PREFIX = "nxa_"
LAST_USED_RESOLUTION = timedelta(minutes=1)


class ApiTokenVerifier:
    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.startswith(TOKEN_PREFIX) or len(token) > 100:
            return None
        async with get_sessionmaker()() as session:
            row = (await session.execute(text("SELECT * FROM resolve_api_token(:digest)"),
                                         {"digest": hash_token(token)})).first()
            if row is None:
                return None
            await bind_tenant(session, row.organization_id)
            await session.execute(update(ApiToken).where(
                ApiToken.id == row.token_id,
                (ApiToken.last_used_at.is_(None)) | (ApiToken.last_used_at < datetime.now(UTC) - LAST_USED_RESOLUTION),
            ).values(last_used_at=datetime.now(UTC)))
            await session.commit()
        return AccessToken(token=token, client_id=str(row.token_id), scopes=list(row.scopes),
                           expires_at=int(row.expires_at.timestamp()), subject=str(row.user_id),
                           claims={"org": str(row.organization_id)})


async def _principal(session, org_id: UUID, user_id: UUID) -> tuple[int, frozenset[str]]:
    row = (await session.execute(select(Membership.role, Role.rank).join(Role, Role.name == Membership.role)
                                 .where(Membership.organization_id == org_id, Membership.user_id == user_id))).first()
    if row is None:
        raise ToolError("The token's owner is no longer a member of this organization")
    permissions = frozenset(await session.scalars(select(RolePermission.permission)
                                                  .where(RolePermission.role == row.role)))
    return row.rank, permissions


def _handler(spec: Tool):
    async def handler(**kwargs: Any) -> dict:
        token = get_access_token()
        if token is None or not token.claims:
            raise ToolError("Authentication required")
        if spec.scope not in token.scopes:
            raise ToolError(f"This token lacks the {spec.scope} scope")
        org_id, user_id = UUID(token.claims["org"]), UUID(token.subject)
        async with get_sessionmaker()() as session:
            rank, permissions = await _principal(session, org_id, user_id)
            await bind_tenant(session, org_id, rank)
            ctx = ToolContext(session=session, org_id=org_id, rank=rank, permissions=permissions, caller="mcp",
                              agent=f"mcp:{token.client_id[:8]}")
            arguments = {k: v for k, v in kwargs.items() if v is not None}
            try:
                result = await call_tool(ctx, spec.name, arguments)
            except ToolFailure as exc:
                await session.commit()  # keep the failed call in the audit trail
                log.info("mcp_tool_failed", tool=spec.name, code=exc.code)
                raise ToolError(str(exc)) from exc
            await session.commit()
        log.info("mcp_tool_called", tool=spec.name, token=token.client_id[:8])
        return result

    params = []
    for name, field in spec.input_model.model_fields.items():
        default = inspect.Parameter.empty if field.is_required() else field.default
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default,
                                        annotation=Annotated[field.annotation, field]))
    handler.__signature__ = inspect.Signature(params, return_annotation=dict)
    handler.__name__ = spec.name
    return handler


def build_server() -> MCPServer:
    settings = get_settings()
    server = MCPServer(
        name="nexus-aegis",
        instructions="Read-only operational tools for the NEXUS AEGIS simulated environment. "
                     "All data comes from the local simulator, never from real production systems.",
        token_verifier=ApiTokenVerifier(),
        auth=AuthSettings(issuer_url=settings.public_url, resource_server_url=f"{settings.public_url}/mcp",
                          required_scopes=["mcp:read"], validate_token_resource=False),
    )
    for spec in REGISTRY.values():
        server.add_tool(_handler(spec), name=spec.name, description=spec.description)
    return server


def build_app():
    settings = get_settings()
    origin = settings.public_url.rstrip("/")
    host = origin.split("://", 1)[1]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[host, "localhost:*", "127.0.0.1:*", "mcp:8100", "edge:8080"],
        allowed_origins=[origin, "http://localhost:*", "http://127.0.0.1:*"],
    )
    return build_server().streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True,
                                              transport_security=security, host="0.0.0.0")  # noqa: S104


if __name__ == "__main__":
    configure_logging()
    configure_telemetry("nexus-mcp")
    uvicorn.run(build_app(), host="0.0.0.0", port=8100, proxy_headers=True)  # noqa: S104
