from collections.abc import AsyncIterator
from functools import lru_cache
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings


@lru_cache
def get_engine():
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


@event.listens_for(Session, "after_begin")
def _apply_tenant(session: Session, _transaction, connection) -> None:
    """Re-apply the tenant on every transaction; the setting is transaction-local."""
    org_id = session.info.get("org_id")
    if org_id:
        connection.execute(text(SET_TENANT), {"org": org_id, "rank": session.info.get("rank", "0")})


SYSTEM_RANK = 100  # background work that must see every document, e.g. seeding
SET_TENANT = "SELECT set_config('app.current_org', :org, true), set_config('app.current_rank', :rank, true)"


async def bind_tenant(session: AsyncSession, org_id: UUID, rank: int = 0) -> None:
    """Scope the session to one organization; `rank` limits which knowledge documents are visible."""
    session.info["org_id"] = str(org_id)
    session.info["rank"] = str(rank)
    if session.in_transaction():
        await session.execute(text(SET_TENANT), {"org": str(org_id), "rank": str(rank)})
