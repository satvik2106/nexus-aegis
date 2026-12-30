"""One codebase for every simulated node; SERVICE_ROLE selects behaviour."""

import ast
import asyncio
import hashlib
import importlib
import inspect
import os
import random
import secrets
import uuid
from contextlib import asynccontextmanager

import asyncpg
import httpx
import redis.asyncio as redis
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from sim.faults import CATALOG, Faults
from sim.proxy import FaultProxy
from sim.telemetry import Telemetry, now

QUEUE = "events"
ROLES = {
    "api-gateway": {"calls": ["auth-service", "user-service", "payment-service", "inventory-service"]},
    "auth-service": {"db": True},
    "user-service": {"db": True},
    "payment-service": {"db": True, "calls": ["auth-service"], "publish": True},
    "inventory-service": {"db": True},
    "notification-service": {"consume": True},
    "postgres": {"proxy": (5432, "sim-db:5432")},
    "message-queue": {"proxy": (6379, "sim-redis:6379")},
}
MAX_LEAK_MB = 140
BASE_RPS = float(os.environ.get("BASE_RPS", "6"))
RELEASES = ["1.4.2", "1.4.3", "1.4.4"]  # payment-service builds bundled in this image
DEFAULT_RELEASE = "1.4.2"
ATTACKER_IP = "198.51.100.23"  # documentation range (RFC 5737)


def release_module(version: str):
    return importlib.import_module(f"sim.releases.pricing_{version.replace('.', '_')}")


def release_source(version: str) -> str:
    return inspect.getsource(release_module(version))


def code_fingerprint(source: str) -> str:
    """SHA-256 of a module without its docstring, so a tested patch matches the build made from it.

    Mirrored in backend/app/remediation/fingerprint.py; both must stay identical.
    """
    body = ast.parse(source).body
    lines = source.splitlines(keepends=True)
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        lines = lines[body[0].end_lineno:]
    return hashlib.sha256(("".join(lines).strip() + "\n").encode()).hexdigest()


def ledger_total(items: list[tuple[int, int]], discount_percent: int) -> int:
    """Independent reconciliation used to catch pricing errors."""
    return sum(price * qty - price * qty * discount_percent // 100 for price, qty in items)


class FaultIn(BaseModel):
    type: str
    intensity: float | None = None
    duration_s: int = Field(default=60, ge=5, le=600)


class ReleaseIn(BaseModel):
    version: str


class BlockIn(BaseModel):
    ip: str = Field(pattern=r"^\d{1,3}(\.\d{1,3}){3}$")


class RateLimitIn(BaseModel):
    rps: float = Field(ge=1, le=100)


class Node:
    def __init__(self, role: str):
        self.role, self.spec = role, ROLES[role]
        self.faults, self.telemetry = Faults(), Telemetry(role)
        self.leak: list[bytearray] = []
        self.pool: asyncpg.Pool | None = None
        self.queue: redis.Redis | None = None
        self.http = httpx.AsyncClient(timeout=3)
        self.release = DEFAULT_RELEASE
        self.blocked: set[str] = set()
        self.rate_limit: float | None = None
        self.proxy = FaultProxy(*self.spec["proxy"], self.faults, self.telemetry) if "proxy" in self.spec else None

    async def database(self) -> asyncpg.Pool:
        if self.pool is None:
            self.pool = await asyncpg.create_pool(os.environ["SIM_DB_URL"], min_size=1, max_size=5,
                                                  timeout=2, command_timeout=2)
        return self.pool

    async def work(self, trace_id: str, parent: str | None) -> bool:
        """One unit of business work: real SQL, queue and HTTP calls to dependencies."""
        started, span_id, ok = now(), uuid.uuid4().hex[:16], True
        try:
            if delay := self.faults.get("latency"):
                await asyncio.sleep(delay / 1000)
            if (rate := self.faults.get("error_rate")) and random.random() * 100 < rate:
                raise RuntimeError("unhandled exception while processing request")
            if self.spec.get("db"):
                db_started = now()
                try:
                    pool = await self.database()
                    async with pool.acquire(timeout=2) as conn:
                        await conn.fetchval("SELECT count(*) FROM generate_series(1, $1::int)", random.randint(50, 500))
                except Exception:
                    self.telemetry.span(trace_id, span_id, "postgres query", db_started, ok=False)
                    raise
                self.telemetry.span(trace_id, span_id, "postgres query", db_started, ok=True)
            if calls := self.spec.get("calls"):
                target = random.choice(calls)
                response = await self.http.post(f"http://sim-{target}:8080/work",
                                                headers={"x-trace-id": trace_id, "x-parent-span": span_id})
                if response.status_code >= 500:
                    raise RuntimeError(f"{target} returned {response.status_code}")
            if self.role == "payment-service":
                self.check_order(trace_id)
            if self.spec.get("publish"):
                await self.queue.lpush(QUEUE, trace_id)
                await self.queue.ltrim(QUEUE, 0, 999)
        except Exception as exc:
            ok = False
            reason = str(exc) or type(exc).__name__
            self.telemetry.log("error", f"request failed: {reason}", trace_id, exception=type(exc).__name__)
        self.telemetry.span(trace_id, parent, f"{self.role} /work", started, ok, span_id=span_id)
        self.telemetry.record((now() - started) * 1000, ok)
        if ok and (now() - started) > 1:
            self.telemetry.log("warning", "slow request", trace_id, duration_ms=round((now() - started) * 1000))
        return ok

    def check_order(self, trace_id: str) -> None:
        """Prices a synthetic order with the deployed release and reconciles it against the ledger."""
        items = [(random.choice([499, 1000, 1999, 250]), random.randint(1, 4)) for _ in range(random.randint(1, 3))]
        discount = random.choice([0, 0, 10, 20])
        total = release_module(self.release).compute_total(items, discount)
        expected = ledger_total(items, discount)
        if abs(total - expected) > len(items):
            raise RuntimeError(f"ledger mismatch in pricing {self.release}: total {total} != expected {expected}")

    # Background behaviour

    async def generate_load(self) -> None:
        pending: set[asyncio.Task] = set()
        while True:
            rate = BASE_RPS * (self.faults.get("traffic_spike") or 1)
            if self.rate_limit and rate > self.rate_limit and random.random() > self.rate_limit / rate:
                self.telemetry.throttled += 1  # rejected at the gateway; never reaches downstream services
                await asyncio.sleep(random.expovariate(rate))
                continue
            if len(pending) < 200:
                task = asyncio.create_task(self.work(uuid.uuid4().hex, None))
                pending.add(task)
                task.add_done_callback(pending.discard)
            await asyncio.sleep(random.expovariate(rate))

    async def consume(self) -> None:
        while True:
            try:
                # Non-blocking pop: a blocking pop would show an idle queue as a slow one.
                trace_id = await self.queue.rpop(QUEUE)
                if trace_id is None:
                    await asyncio.sleep(0.2)
                else:
                    started = now()
                    if delay := self.faults.get("latency"):
                        await asyncio.sleep(delay / 1000)
                    ok = not ((rate := self.faults.get("error_rate")) and random.random() * 100 < rate)
                    self.telemetry.span(trace_id, None, "notification deliver", started, ok)
                    self.telemetry.record((now() - started) * 1000, ok)
                    if not ok:
                        self.telemetry.log("error", "notification delivery failed", trace_id)
            except redis.RedisError as exc:
                self.telemetry.record(0, ok=False)
                self.telemetry.log("error", f"message queue unavailable: {type(exc).__name__}")
                await asyncio.sleep(1)

    async def leak_memory(self) -> None:
        while True:
            await asyncio.sleep(1)
            step = self.faults.get("memory_pressure")
            if step is None:
                self.leak.clear()
            elif len(self.leak) < MAX_LEAK_MB:
                for _ in range(min(int(step), MAX_LEAK_MB - len(self.leak))):
                    self.leak.append(bytearray(b"x") * (1024 * 1024))
                self.telemetry.log("warning", "heap usage growing", retained_mb=len(self.leak))

    async def logins(self) -> None:
        """Ordinary sign-ins, plus a brute-force pattern when injected. Synthetic data only."""
        users = ["alice", "bob", "carol", "dan", "erin"]
        while True:
            burst = self.faults.get("suspicious_logins")
            if burst and ATTACKER_IP in self.blocked:
                self.telemetry.log("info", "connection refused by block list", event="auth.blocked", ip=ATTACKER_IP,
                                   synthetic=True)
                await asyncio.sleep(1)
            elif burst:
                # A guessed password succeeds occasionally: the compromise the detections must surface.
                success = random.random() < 0.02
                self.telemetry.log("warning" if not success else "info",
                                   "authentication succeeded" if success else "authentication failed",
                                   event="auth.success" if success else "auth.failed", ip=ATTACKER_IP,
                                   username="bob" if success else random.choice([*users, "admin", "root"]),
                                   synthetic=True)
                await asyncio.sleep(1 / burst)
            else:
                ok = random.random() > 0.05
                self.telemetry.log("info" if ok else "warning",
                                   "authentication succeeded" if ok else "authentication failed",
                                   event="auth.success" if ok else "auth.failed",
                                   ip=f"192.0.2.{random.randint(2, 40)}", username=random.choice(users), synthetic=True)
                await asyncio.sleep(random.uniform(0.5, 2))


def create_app(role: str) -> FastAPI:
    token = os.environ["SIM_TOKEN"]
    node = Node(role)

    def authorised(x_sim_token: str = Header(default="")) -> None:
        if not secrets.compare_digest(x_sim_token, token):
            raise HTTPException(401, "invalid simulator token")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks = [asyncio.create_task(node.leak_memory())]
        if node.proxy:
            await node.proxy.start()
        if "publish" in node.spec or "consume" in node.spec:
            node.queue = redis.from_url(os.environ["SIM_QUEUE_URL"], decode_responses=True,
                                        socket_connect_timeout=2, socket_timeout=3)
        if "consume" in node.spec:
            tasks.append(asyncio.create_task(node.consume()))
        if role == "api-gateway":
            tasks.append(asyncio.create_task(node.generate_load()))
        if role == "auth-service":
            tasks.append(asyncio.create_task(node.logins()))
        yield
        for task in tasks:
            task.cancel()
        await node.http.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health():
        if node.faults.get("unavailable"):
            raise HTTPException(503, "service unavailable")
        if node.proxy and not await node.proxy.probe():
            raise HTTPException(503, "upstream unreachable")
        return {"status": "ok", "service": role}

    @app.post("/work")
    async def work(request: Request):
        if node.faults.get("unavailable"):
            node.telemetry.record(0, ok=False)
            raise HTTPException(503, "service unavailable")
        ok = await node.work(request.headers.get("x-trace-id") or uuid.uuid4().hex,
                             request.headers.get("x-parent-span"))
        if not ok:
            raise HTTPException(500, "request failed")
        return {"ok": True}

    @app.get("/telemetry", dependencies=[Depends(authorised)])
    async def telemetry():
        return {**node.telemetry.drain(), "faults": node.faults.view()}

    @app.post("/control/faults", dependencies=[Depends(authorised)])
    async def inject(body: FaultIn):
        if body.type == "bad_release":
            if role != "payment-service":
                raise HTTPException(422, "bad_release applies to payment-service only")
            node.release = "1.4.3"
            node.telemetry.log("warning", "release 1.4.3 deployed", simulated=True)
            return {"faults": node.faults.view(), "release": node.release}
        if body.type not in CATALOG:
            raise HTTPException(422, "unknown fault type")
        default, low, high, _unit = CATALOG[body.type]
        intensity = min(max(body.intensity if body.intensity is not None else default, low), high)
        node.faults.set(body.type, intensity, body.duration_s)
        node.telemetry.log("warning", f"fault injected: {body.type}", intensity=intensity, simulated=True)
        if node.proxy and body.type == "unavailable":
            node.proxy.drop_all()
        return {"faults": node.faults.view()}

    @app.delete("/control/faults", dependencies=[Depends(authorised)])
    async def clear():
        node.faults.clear()
        node.leak.clear()
        node.telemetry.log("info", "faults cleared", simulated=True)
        return {"faults": []}

    @app.get("/control/state", dependencies=[Depends(authorised)])
    async def state():
        return {"faults": node.faults.view(), "release": node.release if role == "payment-service" else None,
                "blocked": sorted(node.blocked), "rate_limit": node.rate_limit}

    @app.get("/control/release", dependencies=[Depends(authorised)])
    async def current_release():
        if role != "payment-service":
            raise HTTPException(404, "no releases on this node")
        source = release_source(node.release)
        return {"version": node.release, "module": "pricing.py", "source": source,
                "sha256": hashlib.sha256(source.encode()).hexdigest(), "fingerprint": code_fingerprint(source),
                "available": RELEASES, "tests": _test_source()}

    @app.get("/control/releases", dependencies=[Depends(authorised)])
    async def registry():
        """The artifact registry: every build of payment-service this image carries, by code fingerprint."""
        if role != "payment-service":
            raise HTTPException(404, "no releases on this node")
        return [{"version": v, "fingerprint": code_fingerprint(release_source(v)),
                 "current": v == node.release} for v in RELEASES]

    @app.post("/control/release", dependencies=[Depends(authorised)])
    async def deploy(body: ReleaseIn):
        if role != "payment-service" or body.version not in RELEASES:
            raise HTTPException(422, "unknown release")
        node.release = body.version
        node.telemetry.log("info", f"release {body.version} deployed", simulated=True)
        return {"version": node.release}

    @app.delete("/control/release", dependencies=[Depends(authorised)])
    async def reset_release():
        node.release = DEFAULT_RELEASE
        return {"version": node.release}

    @app.post("/control/block", dependencies=[Depends(authorised)])
    async def block(body: BlockIn):
        node.blocked.add(body.ip)
        node.telemetry.log("info", f"source {body.ip} blocked", simulated=True)
        return {"blocked": sorted(node.blocked)}

    @app.delete("/control/block", dependencies=[Depends(authorised)])
    async def unblock():
        node.blocked.clear()
        return {"blocked": []}

    @app.post("/control/rate-limit", dependencies=[Depends(authorised)])
    async def limit(body: RateLimitIn):
        node.rate_limit = body.rps
        node.telemetry.log("info", f"rate limit set to {body.rps} rps", simulated=True)
        return {"rate_limit": node.rate_limit}

    @app.delete("/control/rate-limit", dependencies=[Depends(authorised)])
    async def unlimit():
        node.rate_limit = None
        return {"rate_limit": None}

    return app


def _test_source() -> str:
    from pathlib import Path

    return (Path(__file__).parent / "releases" / "test_pricing.py").read_text()
