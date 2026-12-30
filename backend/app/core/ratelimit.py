from functools import lru_cache

import redis.asyncio as redis
import structlog
from fastapi import Request

from app.core.config import get_settings
from app.core.errors import AppError

log = structlog.get_logger()


@lru_cache
def get_redis() -> redis.Redis:
    return redis.from_url(get_settings().redis_url, decode_responses=True)


async def hit(key: str, limit: int, window_seconds: int) -> None:
    """Fixed-window counter. Fails closed: these guard authentication."""
    try:
        client = get_redis()
        async with client.pipeline(transaction=True) as pipe:
            pipe.set(key, 0, ex=window_seconds, nx=True)
            pipe.incr(key)
            _, count = await pipe.execute()
    except redis.RedisError as exc:
        log.error("rate_limiter_unavailable", error=str(exc))
        raise AppError(503, "unavailable", "Service temporarily unavailable") from exc
    if count > limit:
        raise AppError(429, "rate_limited", "Too many attempts. Try again later.",
                       headers={"Retry-After": str(window_seconds)})


def limit_by_ip(name: str, limit: int, window_seconds: int = 60):
    async def dependency(request: Request) -> None:
        ip = request.client.host if request.client else "unknown"
        await hit(f"rl:{name}:{ip}", limit, window_seconds)

    return dependency
