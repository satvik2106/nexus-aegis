import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import bind_tenant, get_sessionmaker
from tests.conftest import PASSWORD, bearer, link_token, register

BASE = "/api/v1/organizations/current"


async def invite(client, owner, mailbox, email, role) -> str:
    response = await client.post(f"{BASE}/invitations", headers=bearer(owner), json={"email": email, "role": role})
    assert response.status_code == 201, response.text
    return link_token(mailbox[-1])


async def join(client, token, password=PASSWORD):
    response = await client.post("/api/v1/auth/invitations/accept",
                                 json={"token": token, "password": password, "full_name": "Invited Person"})
    assert response.status_code == 200, response.text
    return response.json()


async def test_invitation_onboards_with_the_granted_role(client, make_client, mailbox):
    owner = await register(client, "owner@example.com")
    token = await invite(client, owner, mailbox, "viewer@example.com", "viewer")
    guest = make_client()
    preview = (await guest.post("/api/v1/auth/invitations/lookup", json={"token": token})).json()
    assert preview == {"organization_name": "Acme", "email": "viewer@example.com", "role": "viewer",
                       "account_exists": False}
    viewer = await join(guest, token)
    assert viewer["organization"]["role"] == "viewer"
    reuse = await guest.post("/api/v1/auth/invitations/accept", json={"token": token, "password": PASSWORD})
    assert reuse.status_code == 400


async def test_existing_account_must_prove_its_password(client, make_client, mailbox):
    other_client = make_client()
    await register(other_client, "them@example.com", "Theirs")
    owner = await register(client, "owner@example.com")
    token = await invite(client, owner, mailbox, "them@example.com", "analyst")
    guest = make_client()
    wrong = await guest.post("/api/v1/auth/invitations/accept", json={"token": token, "password": "Wrong-pass-123"})
    assert wrong.status_code == 401
    joined = await join(guest, token)
    assert {o["name"] for o in joined["organizations"]} == {"Theirs", "Acme"}
    theirs = next(o for o in joined["organizations"] if o["name"] == "Theirs")
    switched = await guest.post("/api/v1/auth/switch-organization", headers=bearer(joined),
                                json={"organization_id": theirs["id"]})
    assert switched.json()["organization"]["role"] == "owner"


async def test_permissions_are_enforced(client, make_client, mailbox):
    owner = await register(client, "owner@example.com")
    viewer = await join(make_client(), await invite(client, owner, mailbox, "v@example.com", "viewer"))
    admin = await join(make_client(), await invite(client, owner, mailbox, "a@example.com", "admin"))
    attempt = {"email": "x@example.com", "role": "viewer"}
    assert (await client.post(f"{BASE}/invitations", headers=bearer(viewer), json=attempt)).status_code == 403
    assert (await client.get(f"{BASE}/audit-logs", headers=bearer(viewer))).status_code == 403
    escalate = await client.post(f"{BASE}/invitations", headers=bearer(admin),
                                 json={"email": "x@example.com", "role": "owner"})
    assert escalate.status_code == 403
    demote_owner = await client.patch(f"{BASE}/members/{owner['user']['id']}", headers=bearer(admin),
                                      json={"role": "viewer"})
    assert demote_owner.status_code == 403


async def test_last_owner_cannot_be_removed_or_demoted(client):
    owner = await register(client, "owner@example.com")
    url = f"{BASE}/members/{owner['user']['id']}"
    assert (await client.delete(url, headers=bearer(owner))).status_code == 409
    assert (await client.patch(url, headers=bearer(owner), json={"role": "admin"})).status_code == 409


async def test_removed_member_loses_access_immediately(client, make_client, mailbox):
    owner = await register(client, "owner@example.com")
    member = await join(make_client(), await invite(client, owner, mailbox, "m@example.com", "engineer"))
    removed = await client.delete(f"{BASE}/members/{member['user']['id']}", headers=bearer(owner))
    assert removed.status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=bearer(member))).status_code == 401


async def test_tenants_cannot_see_or_touch_each_other(client, make_client):
    a = await register(client, "a@example.com", "Alpha")
    b = await register(make_client(), "b@example.com", "Beta")
    members = (await client.get(f"{BASE}/members", headers=bearer(a))).json()
    assert [m["email"] for m in members["items"]] == ["a@example.com"]
    logs = (await client.get(f"{BASE}/audit-logs", headers=bearer(a))).json()
    assert {entry["actor_email"] for entry in logs["items"]} == {"a@example.com"}
    url = f"{BASE}/members/{b['user']['id']}"
    assert (await client.delete(url, headers=bearer(a))).status_code == 404
    assert (await client.patch(url, headers=bearer(a), json={"role": "viewer"})).status_code == 404


async def test_row_level_security_holds_without_application_filters(client, make_client):
    a = await register(client, "a@example.com", "Alpha")
    b = await register(make_client(), "b@example.com", "Beta")
    async with get_sessionmaker()() as session:
        assert await session.scalar(text("SELECT count(*) FROM audit_logs")) == 0  # no tenant bound
        await bind_tenant(session, a["organization"]["id"])
        orgs = (await session.execute(text("SELECT DISTINCT organization_id::text FROM audit_logs"))).scalars().all()
        assert orgs == [a["organization"]["id"]]
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.execute(
                text("INSERT INTO audit_logs (id, organization_id, action) VALUES (gen_random_uuid(), :o, 'x')"),
                {"o": b["organization"]["id"]})


async def test_audit_log_is_append_only_for_the_application(client):
    a = await register(client, "a@example.com")
    for statement in ("DELETE FROM audit_logs", "UPDATE audit_logs SET action = 'x'"):
        async with get_sessionmaker()() as session:
            await bind_tenant(session, a["organization"]["id"])
            with pytest.raises(DBAPIError, match="permission denied"):
                await session.execute(text(statement))
