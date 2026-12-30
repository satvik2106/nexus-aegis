"""Background process: telemetry collection, detection, retention and agent runs. `python -m app.worker`."""

import asyncio
import time
from pathlib import Path

import httpx
import structlog
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.instrumentation.utils import suppress_instrumentation
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.agents.runner import Runner, checkpoint_dsn
from app.core.config import get_settings
from app.core.observability import configure_logging, configure_telemetry
from app.security import detection as security
from app.services import collector, detection

log = structlog.get_logger()
HEARTBEAT = Path("/tmp/worker-heartbeat")  # noqa: S108 - container healthcheck marker
PRUNE_EVERY = 300


async def telemetry_loop() -> None:
    settings = get_settings()
    last_prune = last_detect = 0.0
    model = detection.model_or_none()
    async with httpx.AsyncClient(timeout=1.5) as client:
        while True:
            started = time.monotonic()
            try:
                # Polling every two seconds would bury the traces that matter.
                with suppress_instrumentation():
                    organizations = await collector.connected_organizations()
                    for org_id in organizations:
                        await collector.collect_environment(client, org_id)
                    if started - last_detect >= settings.detect_interval_seconds:
                        for org_id in organizations:
                            await detection.detect_environment(org_id, model)
                            await security.detect_security(org_id)
                        last_detect = started
                    if started - last_prune > PRUNE_EVERY:
                        for org_id in organizations:
                            await collector.prune(org_id)
                        last_prune = started
                    HEARTBEAT.touch()  # noqa: ASYNC240 - a trivial local file write
            except Exception as exc:  # the loop must survive a database or Redis restart
                log.error("collect_failed", exc_info=exc)
            await asyncio.sleep(max(0.2, settings.collect_interval_seconds - (time.monotonic() - started)))


async def main() -> None:
    configure_logging()
    configure_telemetry("nexus-worker")
    settings = get_settings()
    if settings.sim_token is None:
        raise SystemExit("NEXUS_SIM_TOKEN is required")
    log.info("worker_started", interval=settings.collect_interval_seconds, provider=settings.llm_provider)
    # A pool, not one connection, so checkpointing survives a database restart.
    pool = AsyncConnectionPool(checkpoint_dsn(), min_size=1, max_size=4, open=False,
                               kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
    async with pool:
        runner = Runner(AsyncPostgresSaver(pool))
        await runner.recover(await collector.connected_organizations())
        await asyncio.gather(telemetry_loop(), runner.consume())


if __name__ == "__main__":
    asyncio.run(main())
