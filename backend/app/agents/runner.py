"""Queues agent runs and executes them in the worker with PostgreSQL checkpoints.

The API only records a run and pushes a job onto a Redis list; the worker executes it. Approvals resume
the same LangGraph thread (thread_id = run id) with `Command(resume=...)`. On worker start, runs left
`queued` or `running` are picked up again from their last checkpoint.
"""

import asyncio
import json
from datetime import UTC, datetime
from uuid import UUID

import structlog
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import build
from app.agents.providers import get_provider
from app.core.config import get_settings
from app.core.db import bind_tenant, get_sessionmaker
from app.core.observability import tracer
from app.core.ratelimit import get_redis
from app.models import AgentRun, Incident
from app.services import incidents as incident_service

log = structlog.get_logger()
QUEUE = "nexus:agent-jobs"
MAX_CONCURRENT_RUNS = 2


async def create_run(session: AsyncSession, org_id: UUID, incident_id: UUID, mode: str,
                     requested_by: UUID | None, prompt: str | None = None, parent_run_id: UUID | None = None,
                     challenged: list[str] | None = None) -> AgentRun:
    provider = get_provider()
    run = AgentRun(organization_id=org_id, incident_id=incident_id, mode=mode, status="queued",
                   provider=provider.name, model=provider.model, prompt=prompt, requested_by=requested_by,
                   parent_run_id=parent_run_id, input_tokens=0, output_tokens=0,
                   cost_usd=0, result={"challenged": challenged or []})
    session.add(run)
    await session.flush()
    return run


async def enqueue(run: AgentRun, resume: dict | None = None) -> None:
    await get_redis().rpush(QUEUE, json.dumps({"run_id": str(run.id), "org_id": str(run.organization_id),
                                               "resume": resume}))


async def enqueue_for_new_incident(org_id: UUID, incident_id: UUID) -> None:
    if not get_settings().auto_investigate:
        return
    async with get_sessionmaker()() as session:
        await bind_tenant(session, org_id)
        run = await create_run(session, org_id, incident_id, "investigate", requested_by=None)
        await session.commit()
    await enqueue(run)


def checkpoint_dsn() -> str:
    return make_url(get_settings().database_url).set(drivername="postgresql").render_as_string(hide_password=False)


class Runner:
    def __init__(self, checkpointer: AsyncPostgresSaver):
        self.graph = build(checkpointer)
        self.checkpointer = checkpointer
        self.slots = asyncio.Semaphore(MAX_CONCURRENT_RUNS)
        self.tasks: set[asyncio.Task] = set()

    async def recover(self, organizations: list[UUID]) -> None:
        for org_id in organizations:
            async with get_sessionmaker()() as session:
                await bind_tenant(session, org_id)
                for run in await session.scalars(select(AgentRun).where(AgentRun.status.in_(("queued", "running")))):
                    log.info("agent_run_recovered", run_id=str(run.id), status=run.status)
                    await enqueue(run)

    async def consume(self) -> None:
        redis = get_redis()
        while True:
            try:
                item = await redis.blpop([QUEUE], timeout=1)
            except RedisError as exc:  # a slow or restarting Redis must not take the worker down
                log.error("queue_unavailable", error=str(exc))
                await asyncio.sleep(1)
                continue
            if not item:
                continue
            job = json.loads(item[1])
            await self.slots.acquire()
            task = asyncio.create_task(self._guarded(job))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _guarded(self, job: dict) -> None:
        try:
            with tracer.start_as_current_span("agent run", attributes={"run.id": str(job.get("run_id"))}):
                await self.execute(job)
        finally:
            self.slots.release()

    async def execute(self, job: dict) -> None:
        run_id, org_id = UUID(job["run_id"]), UUID(job["org_id"])
        config = {"configurable": {"thread_id": str(run_id)}}
        async with get_sessionmaker()() as session:
            await bind_tenant(session, org_id)
            run = await session.get(AgentRun, run_id)
            if run is None or run.status in ("completed", "failed"):
                return
            if run.status == "awaiting_approval" and not job.get("resume"):
                return  # still waiting for a human
            run.status = "running"
            await session.commit()
            state = {"run_id": str(run_id), "org_id": str(org_id), "incident_id": str(run.incident_id),
                     "mode": run.mode, "question": run.prompt if run.mode == "followup" else None,
                     "challenged": (run.result or {}).get("challenged", []), "evidence": [], "reports": {}}
        if job.get("resume"):
            payload = Command(resume=job["resume"])
        elif await self.checkpointer.aget_tuple(config) is not None:
            payload = None  # continue from the last checkpoint
        else:
            payload = state
        log.info("agent_run_started", run_id=str(run_id), resumed=payload is not state)
        try:
            result = await self.graph.ainvoke(payload, config)
            if result.get("__interrupt__"):
                log.info("agent_run_waiting", run_id=str(run_id))
        except Exception as exc:
            log.error("agent_run_failed", run_id=str(run_id), exc_info=exc)
            async with get_sessionmaker()() as session:
                await bind_tenant(session, org_id)
                run = await session.get(AgentRun, run_id)
                run.status, run.finished_at = "failed", datetime.now(UTC)
                run.error = f"{type(exc).__name__}: {str(exc)[:400]}"
                incident = await session.get(Incident, run.incident_id)
                await incident_service.add_event(session, incident, "investigation", "agent:orchestrator",
                                                 f"Investigation failed: {type(exc).__name__}")
                await session.commit()
            await incident_service.publish(org_id, {"type": "run", "run_id": str(run_id),
                                                    "incident_id": str(state["incident_id"]), "status": "failed"})
