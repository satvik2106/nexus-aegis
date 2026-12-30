"""Attack surface derived from the running application's own routes, not from a hand-written list."""

from fastapi.routing import APIRoute
from starlette.routing import Mount, Route, WebSocketRoute

PUBLIC_ALLOWED = {  # reviewed: these must work before sign-in
    "/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/logout",
    "/api/v1/auth/forgot-password", "/api/v1/auth/reset-password", "/api/v1/auth/invitations/lookup",
    "/api/v1/auth/invitations/accept", "/health/live", "/health/ready", "/.well-known/agent-card.json",
    "/api/docs", "/api/openapi.json",  # API reference, no data
    "/metrics",  # Prometheus scrape: process metrics only, not routed by the edge
}


def _guards(route: APIRoute) -> tuple[bool, str | None]:
    """(requires an authenticated principal, permission required if any) from the dependency tree."""
    authenticated, permission = False, None
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if dep.call is not None:
            if getattr(dep.call, "__name__", "") == "get_principal":
                authenticated = True
            permission = permission or getattr(dep.call, "permission", None)
        stack.extend(dep.dependencies)
    return authenticated, permission


def _flatten(routes, prefix: str = ""):
    """Yields (full path, route). Recent FastAPI keeps included routers as nested objects rather than copies."""
    for route in routes:
        nested = getattr(route, "original_router", None)
        context = getattr(route, "include_context", None)
        if nested is not None and context is not None:
            yield from _flatten(nested.routes, prefix + (context.prefix or ""))
        else:
            yield prefix + getattr(route, "path", ""), route


def attack_surface(app) -> dict:
    endpoints = []
    for path, route in _flatten(app.routes):
        if isinstance(route, APIRoute):
            authenticated, permission = _guards(route)
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                endpoints.append({"method": method, "path": path, "authenticated": authenticated,
                                  "guard": permission or ("principal" if authenticated else None),
                                  "state_changing": method in {"POST", "PUT", "PATCH", "DELETE"},
                                  "reviewed_public": not authenticated and path in PUBLIC_ALLOWED})
        elif isinstance(route, WebSocketRoute):
            endpoints.append({"method": "WS", "path": path, "authenticated": True, "guard": "token query",
                              "state_changing": False, "reviewed_public": False})
        elif isinstance(route, Route):
            for method in sorted((route.methods or {"GET"}) - {"HEAD", "OPTIONS"}):
                endpoints.append({"method": method, "path": path, "authenticated": False, "guard": None,
                                  "state_changing": False, "reviewed_public": path in PUBLIC_ALLOWED})
        elif isinstance(route, Mount):
            endpoints.append({"method": "MOUNT", "path": path, "authenticated": False, "guard": None,
                              "state_changing": False, "reviewed_public": False})
    unauthenticated = [e for e in endpoints if not e["authenticated"] and e["method"] not in ("MOUNT",)]
    unexpected = [e for e in unauthenticated if not e["reviewed_public"]]
    return {
        "endpoints": endpoints, "total": len(endpoints), "unauthenticated": len(unauthenticated),
        "unreviewed_public": unexpected,
        "exposure": [
            {"component": "edge (nginx)", "listens": "127.0.0.1:3000", "note": "Only published port; loopback by default"},
            {"component": "MCP server", "listens": "edge /mcp", "note": "Bearer API token with scopes; DNS-rebinding "
                                                                       "protection"},
            {"component": "simulator", "listens": "internal network", "note": "Control endpoints require a shared token"},
            {"component": "sandbox", "listens": "none", "note": "Containers run with networking disabled"},
        ],
    }
