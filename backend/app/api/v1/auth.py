import asyncio

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select

from app.api.deps import Auth, Session, client_ip
from app.core import ratelimit
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import hash_password, hash_token, verify_password
from app.models import Organization, User
from app.schemas.identity import (
    ChangePasswordIn,
    ForgotIn,
    InvitationAcceptIn,
    InvitationPreview,
    InvitationTokenIn,
    LoginIn,
    ProfileIn,
    RegisterIn,
    ResetIn,
    SessionOut,
    SwitchOrgIn,
    TokenOut,
)
from app.services import identity as svc

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE = "nexus_refresh"
COOKIE_PATH = "/api/v1/auth"


def set_cookie(response: Response, raw: str) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE, raw, max_age=settings.refresh_token_days * 86400, path=COOKIE_PATH,
        httponly=True, secure=settings.cookie_secure, samesite="strict",
    )


def check_origin(request: Request) -> None:
    """Cookie-authenticated endpoints reject cross-origin browser requests."""
    origin = request.headers.get("origin")
    if origin and origin != get_settings().web_origin:
        raise AppError(403, "bad_origin", "Cross-origin request rejected")


@router.post("/register", response_model=TokenOut, status_code=201,
             dependencies=[Depends(ratelimit.limit_by_ip("register", 10, 3600))])
async def register(body: RegisterIn, request: Request, response: Response, session: Session):
    result, raw = await svc.register(session, body.email, body.password, body.full_name,
                                     body.organization_name, client_ip(request))
    set_cookie(response, raw)
    return result


@router.post("/login", response_model=TokenOut,
             dependencies=[Depends(ratelimit.limit_by_ip("login", 20))])
async def login(body: LoginIn, request: Request, response: Response, session: Session):
    # Per-account limit as well, so spreading attempts over addresses does not help.
    await ratelimit.hit(f"rl:login-account:{hash_token(body.email)}", 10, 300)
    result, raw = await svc.login(session, body.email, body.password, client_ip(request))
    set_cookie(response, raw)
    return result


@router.post("/refresh", response_model=TokenOut, dependencies=[Depends(check_origin)])
async def refresh(request: Request, response: Response, session: Session):
    raw = request.cookies.get(COOKIE)
    if not raw:
        raise AppError(401, "session_expired", "Please sign in again")
    token, user = await svc.consume_refresh(session, raw, client_ip(request))
    result, new_raw = await svc.issue_tokens(session, user, token.organization_id, token.family_id)
    await session.commit()
    set_cookie(response, new_raw)
    return result


@router.post("/logout", status_code=204, dependencies=[Depends(check_origin)])
async def logout(principal: Auth, request: Request, response: Response, session: Session):
    await svc.revoke_family(session, principal.session_id)
    await svc.audit(session, principal.org_id, principal.user.id, "auth.logout", client_ip(request))
    await session.commit()
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.post("/forgot-password", status_code=202,
             dependencies=[Depends(ratelimit.limit_by_ip("forgot", 5, 900))])
async def forgot(body: ForgotIn, session: Session):
    await ratelimit.hit(f"rl:forgot-account:{hash_token(body.email)}", 3, 900)
    await svc.request_password_reset(session, body.email)
    return {"message": "If an account exists for that email, a reset link has been sent."}


@router.post("/reset-password", status_code=204,
             dependencies=[Depends(ratelimit.limit_by_ip("reset", 10, 900))])
async def reset(body: ResetIn, request: Request, session: Session):
    await svc.reset_password(session, body.token, body.password, client_ip(request))


@router.get("/me", response_model=SessionOut)
async def me(principal: Auth, session: Session):
    return await svc.session_view(session, principal.user, principal.org_id)


@router.patch("/me", response_model=SessionOut)
async def update_profile(body: ProfileIn, principal: Auth, session: Session):
    principal.user.full_name = body.full_name
    await svc.audit(session, principal.org_id, principal.user.id, "user.profile_updated")
    await session.commit()
    return await svc.session_view(session, principal.user, principal.org_id)


@router.post("/change-password", status_code=204)
async def change_password(body: ChangePasswordIn, principal: Auth, request: Request,
                          response: Response, session: Session):
    await ratelimit.hit(f"rl:change-password:{principal.user.id}", 5, 900)
    if not await asyncio.to_thread(verify_password, body.current_password, principal.user.password_hash):
        raise AppError(400, "wrong_password", "Current password is incorrect")
    principal.user.password_hash = await asyncio.to_thread(hash_password, body.new_password)
    await svc.revoke_user_sessions(session, principal.user.id)
    await svc.audit(session, principal.org_id, principal.user.id, "auth.password_changed", client_ip(request))
    await session.commit()
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.post("/switch-organization", response_model=TokenOut)
async def switch_organization(body: SwitchOrgIn, principal: Auth, response: Response, session: Session):
    orgs = await svc.organizations_for(session, principal.user.id)
    if body.organization_id not in {o["id"] for o in orgs}:
        raise AppError(404, "not_found", "Organization not found")
    await svc.revoke_family(session, principal.session_id)
    result, raw = await svc.issue_tokens(session, principal.user, body.organization_id)
    await svc.audit(session, body.organization_id, principal.user.id, "auth.organization_switched")
    await session.commit()
    set_cookie(response, raw)
    return result


@router.post("/invitations/lookup", response_model=InvitationPreview,
             dependencies=[Depends(ratelimit.limit_by_ip("invite-lookup", 30, 900))])
async def lookup_invitation(body: InvitationTokenIn, session: Session):
    invitation = await svc.pending_invitation(session, body.token)
    org = await session.get_one(Organization, invitation.organization_id)
    exists = await session.scalar(select(User.id).where(User.email == invitation.email))
    return {"organization_name": org.name, "email": invitation.email, "role": invitation.role,
            "account_exists": bool(exists)}


@router.post("/invitations/accept", response_model=TokenOut,
             dependencies=[Depends(ratelimit.limit_by_ip("invite-accept", 10, 900))])
async def accept_invitation(body: InvitationAcceptIn, request: Request, response: Response, session: Session):
    result, raw = await svc.accept_invitation(session, body.token, body.password, body.full_name,
                                              client_ip(request))
    set_cookie(response, raw)
    return result
