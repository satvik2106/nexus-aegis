import asyncio
import re
import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import text

from app.api.v1 import (
    a2a,
    auth,
    defense,
    incidents,
    intelligence,
    organizations,
    remediation,
    telemetry,
    ws,
)
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import error_response, install_error_handlers
from app.core.observability import configure_logging, configure_telemetry
from app.core.ratelimit import get_redis
from app.services.detection import model_or_none

configure_logging()
log = structlog.get_logger()

REQUESTS = Counter("nexus_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("nexus_http_request_seconds", "HTTP request latency", ["method", "route"])


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Loading scikit-learn and the model takes seconds; do it before serving, not inside a request.
    await asyncio.to_thread(model_or_none)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="NEXUS AEGIS API", version="0.1.0", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
                  swagger_ui_oauth2_redirect_url=None)
    install_error_handlers(app)
    if configure_telemetry("nexus-api"):
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        supplied = request.headers.get("x-request-id", "")
        request_id = supplied if re.fullmatch(r"[A-Za-z0-9-]{8,64}", supplied) else uuid.uuid4().hex
        request.state.request_id = request_id
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:  # keep the error shape and request id on crashes
            log.error("unhandled_exception", path=request.url.path, exc_info=exc)
            response = error_response(request, 500, "internal_error", "Unexpected server error")
        elapsed = time.perf_counter() - started
        route = getattr(request.scope.get("route"), "path", "unmatched")
        REQUESTS.labels(request.method, route, response.status_code).inc()
        LATENCY.labels(request.method, route).observe(elapsed)
        log.info("request", method=request.method, path=request.url.path,
                 status=response.status_code, ms=round(elapsed * 1000, 1))
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        structlog.contextvars.clear_contextvars()
        return response

    app.add_middleware(CORSMiddleware, allow_origins=[settings.web_origin], allow_credentials=True,
                       allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(organizations.router, prefix="/api/v1")
    app.include_router(telemetry.router, prefix="/api/v1")
    app.include_router(ws.router, prefix="/api/v1")
    app.include_router(incidents.router, prefix="/api/v1")
    app.include_router(intelligence.router, prefix="/api/v1")
    app.include_router(defense.router, prefix="/api/v1")
    app.include_router(remediation.router, prefix="/api/v1")
    app.include_router(a2a.router)

    @app.get("/health/live", tags=["health"])
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    async def ready(response: Response):
        checks = {}
        try:
            async with get_sessionmaker()() as session:
                await session.execute(text("SELECT 1 FROM roles LIMIT 1"))
            checks["database"] = "ok"
        except Exception as exc:
            log.error("readiness_database_failed", error=str(exc))
            checks["database"] = "unavailable"
        try:
            await get_redis().ping()
            checks["redis"] = "ok"
        except Exception as exc:
            log.error("readiness_redis_failed", error=str(exc))
            checks["redis"] = "unavailable"
        healthy = all(v == "ok" for v in checks.values())
        response.status_code = 200 if healthy else 503
        return {"status": "ok" if healthy else "degraded", "checks": checks}

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
