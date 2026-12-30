from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import bind_tenant, get_session
from app.core.errors import AppError
from app.core.security import decode_access_token
from app.models import Membership, RefreshToken, Role, RolePermission, User

bearer = HTTPBearer(auto_error=False)
Session = Annotated[AsyncSession, Depends(get_session)]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@dataclass
class Principal:
    user: User
    org_id: UUID
    session_id: UUID
    role: str
    rank: int
    permissions: frozenset[str]


async def get_principal(
    session: Session,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    denied = AppError(401, "unauthorized", "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    if not credentials:
        raise denied
    try:
        claims = decode_access_token(credentials.credentials)
        user_id, org_id, session_id = UUID(claims["sub"]), UUID(claims["org"]), UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise denied from exc
    # Role and session state are read from the database so removal and logout apply immediately.
    row = (await session.execute(
        select(User, Membership.role, Role.rank)
        .join(Membership, Membership.user_id == User.id)
        .join(Role, Role.name == Membership.role)
        .where(User.id == user_id, User.is_active, Membership.organization_id == org_id)
    )).first()
    live = await session.scalar(
        select(RefreshToken.id)
        .where(RefreshToken.family_id == session_id, RefreshToken.revoked_at.is_(None))
        .limit(1)
    )
    if not row or not live:
        raise denied
    user, role, rank = row
    permissions = frozenset(await session.scalars(
        select(RolePermission.permission).where(RolePermission.role == role)
    ))
    await bind_tenant(session, org_id, rank)
    return Principal(user, org_id, session_id, role, rank, permissions)


Auth = Annotated[Principal, Depends(get_principal)]


def require(permission: str):
    async def dependency(principal: Auth) -> Principal:
        if permission not in principal.permissions:
            raise AppError(403, "forbidden", "You do not have permission to do that")
        return principal

    dependency.permission = permission  # read by the attack-surface inventory
    return dependency
