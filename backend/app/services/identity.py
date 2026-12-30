import asyncio
import re
import secrets
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from uuid import UUID, uuid4

import structlog
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import bind_tenant
from app.core.errors import AppError
from app.core.security import (
    DUMMY_HASH,
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    verify_password,
)
from app.models import (
    AuditLog,
    Invitation,
    Membership,
    Organization,
    PasswordResetToken,
    RefreshToken,
    RolePermission,
    User,
)
from app.schemas.identity import check_password

log = structlog.get_logger()


def now() -> datetime:
    return datetime.now(UTC)


async def audit(session: AsyncSession, org_id: UUID, actor_id: UUID | None, action: str,
                ip: str | None = None, target: tuple[str, str] | None = None, **details) -> None:
    if session.info.get("org_id") != str(org_id):  # keep an existing binding (and its rank) intact
        await bind_tenant(session, org_id)
    session.add(AuditLog(
        organization_id=org_id, actor_user_id=actor_id, action=action, ip_address=ip,
        target_type=target[0] if target else None, target_id=target[1] if target else None,
        details=details,
    ))
    # Flush now so the row is checked against the tenant bound above.
    await session.flush()


def slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:100] or "org"
    return f"{base}-{secrets.token_hex(3)}"


async def permissions_for(session: AsyncSession, role: str) -> list[str]:
    rows = await session.scalars(select(RolePermission.permission).where(RolePermission.role == role))
    return sorted(rows)


async def organizations_for(session: AsyncSession, user_id: UUID) -> list[dict]:
    rows = await session.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at)
    )
    return [{"id": o.id, "name": o.name, "slug": o.slug, "role": role} for o, role in rows]


async def session_view(session: AsyncSession, user: User, org_id: UUID) -> dict:
    orgs = await organizations_for(session, user.id)
    current = next(o for o in orgs if o["id"] == org_id)
    return {
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name},
        "organization": current,
        "organizations": orgs,
        "permissions": await permissions_for(session, current["role"]),
    }


async def issue_tokens(session: AsyncSession, user: User, org_id: UUID, family_id: UUID | None = None):
    """Returns (response body, raw refresh token). Caller commits."""
    settings = get_settings()
    family_id = family_id or uuid4()
    raw = new_opaque_token()
    session.add(RefreshToken(
        user_id=user.id, organization_id=org_id, family_id=family_id, token_hash=hash_token(raw),
        expires_at=now() + timedelta(days=settings.refresh_token_days),
    ))
    await session.flush()
    body = await session_view(session, user, org_id)
    body["access_token"] = create_access_token(user.id, org_id, family_id)
    body["expires_in"] = settings.access_token_minutes * 60
    return body, raw


async def register(session: AsyncSession, email: str, password: str, full_name: str,
                   organization_name: str, ip: str | None):
    password_hash = await asyncio.to_thread(hash_password, password)
    user = User(email=email, full_name=full_name, password_hash=password_hash)
    org = Organization(name=organization_name, slug=slugify(organization_name))
    session.add_all([user, org])
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError(409, "email_taken", "An account with this email already exists") from exc
    session.add(Membership(organization_id=org.id, user_id=user.id, role="owner"))
    await session.flush()
    await audit(session, org.id, user.id, "organization.created", ip)
    result = await issue_tokens(session, user, org.id)
    await session.commit()
    return result


async def login(session: AsyncSession, email: str, password: str, ip: str | None):
    user = await session.scalar(select(User).where(User.email == email))
    valid = await asyncio.to_thread(verify_password, password, user.password_hash if user else DUMMY_HASH)
    membership = None
    if user:
        membership = await session.scalar(
            select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at).limit(1)
        )
    if not (user and valid and user.is_active and membership):
        if user and membership:
            await audit(session, membership.organization_id, user.id, "auth.login_failed", ip)
            await session.commit()
        raise AppError(401, "invalid_credentials", "Incorrect email or password")
    await audit(session, membership.organization_id, user.id, "auth.login", ip)
    result = await issue_tokens(session, user, membership.organization_id)
    await session.commit()
    return result


async def revoke_family(session: AsyncSession, family_id: UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now())
    )


async def revoke_user_sessions(session: AsyncSession, user_id: UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now())
    )


async def consume_refresh(session: AsyncSession, raw: str, ip: str | None) -> tuple[RefreshToken, User]:
    """Validates and marks a refresh token used. Row lock makes rotation single-use."""
    expired = AppError(401, "session_expired", "Please sign in again")
    token = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)).with_for_update()
    )
    if not token or token.revoked_at or token.expires_at <= now():
        raise expired
    if token.used_at:
        await revoke_family(session, token.family_id)
        await audit(session, token.organization_id, token.user_id, "auth.refresh_reuse_detected", ip)
        await session.commit()
        raise expired
    user = await session.get(User, token.user_id)
    member = await session.scalar(select(Membership).where(
        Membership.user_id == token.user_id, Membership.organization_id == token.organization_id
    ))
    if not user or not user.is_active or not member:
        raise expired
    token.used_at = now()
    return token, user


def send_mail(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = settings.mail_from, to, subject
    message.set_content(body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.send_message(message)


async def request_password_reset(session: AsyncSession, email: str) -> None:
    user = await session.scalar(select(User).where(User.email == email, User.is_active))
    if not user:
        return
    settings = get_settings()
    raw = new_opaque_token()
    session.add(PasswordResetToken(
        user_id=user.id, token_hash=hash_token(raw),
        expires_at=now() + timedelta(minutes=settings.reset_token_minutes),
    ))
    await session.commit()
    # Token travels in the URL fragment so it is not written to server access logs.
    link = f"{settings.web_origin}/reset-password#token={raw}"
    try:
        await asyncio.to_thread(
            send_mail, user.email, "Reset your NEXUS AEGIS password",
            f"Use this link within {settings.reset_token_minutes} minutes:\n\n{link}\n",
        )
    except (OSError, smtplib.SMTPException) as exc:
        # Logged, not returned: a different response would reveal that the account exists.
        log.error("password_reset_mail_failed", error=str(exc))


async def reset_password(session: AsyncSession, raw: str, password: str, ip: str | None) -> None:
    token = await session.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(raw)).with_for_update()
    )
    if not token or token.used_at or token.expires_at <= now():
        raise AppError(400, "invalid_token", "This reset link is invalid or has expired")
    user = await session.get_one(User, token.user_id)
    user.password_hash = await asyncio.to_thread(hash_password, password)
    token.used_at = now()
    await session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now())
    )
    await revoke_user_sessions(session, user.id)
    for org in await organizations_for(session, user.id):
        await audit(session, org["id"], user.id, "auth.password_reset", ip)
    await session.commit()


INVITATION_DAYS = 3


async def create_invitation(session: AsyncSession, org_id: UUID, actor_id: UUID, email: str, role: str,
                            ip: str | None) -> Invitation:
    member = await session.scalar(
        select(Membership.id).join(User, User.id == Membership.user_id)
        .where(User.email == email, Membership.organization_id == org_id))
    if member:
        raise AppError(409, "already_member", "That user is already a member")
    org = await session.get_one(Organization, org_id)
    # A new invitation replaces any pending one for the same address.
    await session.execute(delete(Invitation).where(
        Invitation.organization_id == org_id, Invitation.email == email, Invitation.accepted_at.is_(None)))
    raw = new_opaque_token()
    invitation = Invitation(organization_id=org_id, invited_by=actor_id, email=email, role=role,
                            token_hash=hash_token(raw), expires_at=now() + timedelta(days=INVITATION_DAYS))
    session.add(invitation)
    await session.flush()
    await audit(session, org_id, actor_id, "member.invited", ip, ("invitation", str(invitation.id)), role=role)
    link = f"{get_settings().web_origin}/accept-invite#token={raw}"
    try:
        await asyncio.to_thread(
            send_mail, email, f"You have been invited to {org.name} on NEXUS AEGIS",
            f"Accept within {INVITATION_DAYS} days:\n\n{link}\n")
    except (OSError, smtplib.SMTPException) as exc:
        log.error("invitation_mail_failed", error=str(exc))
        await session.rollback()
        raise AppError(502, "mail_unavailable", "The invitation email could not be sent") from exc
    await session.commit()
    await session.refresh(invitation)
    return invitation


async def pending_invitation(session: AsyncSession, raw: str, lock: bool = False) -> Invitation:
    query = select(Invitation).where(Invitation.token_hash == hash_token(raw))
    invitation = await session.scalar(query.with_for_update() if lock else query)
    if not invitation or invitation.accepted_at or invitation.expires_at <= now():
        raise AppError(400, "invalid_token", "This invitation is invalid or has expired")
    return invitation


async def accept_invitation(session: AsyncSession, raw: str, password: str, full_name: str | None,
                            ip: str | None):
    invitation = await pending_invitation(session, raw, lock=True)
    user = await session.scalar(select(User).where(User.email == invitation.email))
    if user:
        if not user.is_active or not await asyncio.to_thread(verify_password, password, user.password_hash):
            raise AppError(401, "invalid_credentials", "Incorrect password")
    else:
        if not full_name:
            raise AppError(422, "name_required", "Your name is required")
        try:
            check_password(password)
        except ValueError as exc:
            raise AppError(422, "weak_password", str(exc)) from exc
        user = User(email=invitation.email, full_name=full_name,
                    password_hash=await asyncio.to_thread(hash_password, password))
        session.add(user)
        await session.flush()
    session.add(Membership(organization_id=invitation.organization_id, user_id=user.id, role=invitation.role))
    invitation.accepted_at = now()
    await session.flush()
    await audit(session, invitation.organization_id, user.id, "member.joined", ip, role=invitation.role)
    result = await issue_tokens(session, user, invitation.organization_id)
    await session.commit()
    return result
