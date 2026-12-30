from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select

from app.api.deps import Principal, Session, client_ip, require
from app.core import ratelimit
from app.core.errors import AppError
from app.models import AuditLog, Invitation, Membership, Organization, RefreshToken, Role, User
from app.schemas.identity import (
    AuditOut,
    InvitationIn,
    InvitationOut,
    MemberOut,
    MemberUpdateIn,
    OrganizationIn,
    OrganizationOut,
    Page,
)
from app.services import identity as svc

router = APIRouter(prefix="/organizations/current", tags=["organizations"])

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.patch("", response_model=OrganizationOut)
async def update_organization(body: OrganizationIn, request: Request, session: Session,
                              principal: Principal = Depends(require("org:update"))):
    org = await session.get_one(Organization, principal.org_id)
    previous, org.name = org.name, body.name
    await svc.audit(session, org.id, principal.user.id, "organization.updated", client_ip(request),
                    previous_name=previous, name=body.name)
    await session.commit()
    return {"id": org.id, "name": org.name, "slug": org.slug, "role": principal.role}


def _members(org_id: UUID):
    return (select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.organization_id == org_id))


def _member_out(user: User, membership: Membership) -> dict:
    return {"user_id": user.id, "email": user.email, "full_name": user.full_name,
            "role": membership.role, "joined_at": membership.created_at}


@router.get("/members", response_model=Page[MemberOut])
async def list_members(session: Session, limit: Limit = 25, offset: Offset = 0,
                       principal: Principal = Depends(require("members:read"))):
    query = _members(principal.org_id)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.execute(query.order_by(Membership.created_at).limit(limit).offset(offset))
    return {"items": [_member_out(u, m) for u, m in rows], "total": total, "limit": limit, "offset": offset}


async def _ensure_can_grant(session: Session, principal: Principal, role: str) -> None:
    rank = await session.scalar(select(Role.rank).where(Role.name == role))
    if rank > principal.rank:
        raise AppError(403, "forbidden", "You cannot grant a role above your own")


@router.get("/invitations", response_model=list[InvitationOut])
async def list_invitations(session: Session, principal: Principal = Depends(require("members:manage"))):
    rows = await session.scalars(select(Invitation).where(
        Invitation.organization_id == principal.org_id, Invitation.accepted_at.is_(None),
        Invitation.expires_at > svc.now()).order_by(Invitation.created_at.desc()).limit(100))
    return [InvitationOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/invitations", response_model=InvitationOut, status_code=201)
async def invite_member(body: InvitationIn, request: Request, session: Session,
                        principal: Principal = Depends(require("members:manage"))):
    await ratelimit.hit(f"rl:invite:{principal.org_id}", 30, 3600)
    await _ensure_can_grant(session, principal, body.role)
    invitation = await svc.create_invitation(session, principal.org_id, principal.user.id, body.email,
                                             body.role, client_ip(request))
    return InvitationOut.model_validate(invitation, from_attributes=True)


@router.delete("/invitations/{invitation_id}", status_code=204)
async def revoke_invitation(invitation_id: UUID, request: Request, session: Session,
                            principal: Principal = Depends(require("members:manage"))):
    invitation = await session.scalar(select(Invitation).where(
        Invitation.id == invitation_id, Invitation.organization_id == principal.org_id,
        Invitation.accepted_at.is_(None)))
    if not invitation:
        raise AppError(404, "not_found", "Invitation not found")
    await _ensure_can_grant(session, principal, invitation.role)
    await session.delete(invitation)
    await svc.audit(session, principal.org_id, principal.user.id, "member.invitation_revoked",
                    client_ip(request), ("invitation", str(invitation_id)))
    await session.commit()


async def _manageable(session: Session, principal: Principal, user_id: UUID) -> tuple[User, Membership]:
    # Serialise membership changes so two owners cannot remove each other concurrently.
    await session.execute(select(Organization.id).where(Organization.id == principal.org_id).with_for_update())
    row = (await session.execute(_members(principal.org_id).where(User.id == user_id))).first()
    if not row:
        raise AppError(404, "not_found", "Member not found")
    user, membership = row
    await _ensure_can_grant(session, principal, membership.role)
    return user, membership


async def _keep_an_owner(session: Session, org_id: UUID) -> None:
    owners = await session.scalar(select(func.count()).select_from(Membership).where(
        Membership.organization_id == org_id, Membership.role == "owner"))
    if owners <= 1:
        raise AppError(409, "last_owner", "An organization must keep at least one owner")


@router.patch("/members/{user_id}", response_model=MemberOut)
async def change_role(user_id: UUID, body: MemberUpdateIn, request: Request, session: Session,
                      principal: Principal = Depends(require("members:manage"))):
    user, membership = await _manageable(session, principal, user_id)
    await _ensure_can_grant(session, principal, body.role)
    if membership.role == "owner" and body.role != "owner":
        await _keep_an_owner(session, principal.org_id)
    previous, membership.role = membership.role, body.role
    await svc.audit(session, principal.org_id, principal.user.id, "member.role_changed", client_ip(request),
                    ("user", str(user_id)), previous=previous, role=body.role)
    await session.commit()
    return _member_out(user, membership)


@router.delete("/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, request: Request, session: Session,
                        principal: Principal = Depends(require("members:manage"))):
    _, membership = await _manageable(session, principal, user_id)
    if membership.role == "owner":
        await _keep_an_owner(session, principal.org_id)
    await session.delete(membership)
    await session.execute(RefreshToken.__table__.delete().where(
        RefreshToken.user_id == user_id, RefreshToken.organization_id == principal.org_id))
    await svc.audit(session, principal.org_id, principal.user.id, "member.removed", client_ip(request),
                    ("user", str(user_id)))
    await session.commit()


@router.get("/audit-logs", response_model=Page[AuditOut])
async def audit_logs(session: Session, limit: Limit = 50, offset: Offset = 0,
                     principal: Principal = Depends(require("audit:read"))):
    where = AuditLog.organization_id == principal.org_id
    total = await session.scalar(select(func.count()).select_from(AuditLog).where(where))
    rows = await session.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(where)
        .order_by(AuditLog.created_at.desc())
        .limit(limit).offset(offset)
    )
    items = [{
        "id": a.id, "created_at": a.created_at, "action": a.action, "actor_email": email,
        "target_type": a.target_type, "target_id": a.target_id, "ip_address": a.ip_address,
        "details": a.details,
    } for a, email in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}
