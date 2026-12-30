from datetime import UTC, datetime, timedelta

import jwt

from tests.conftest import PASSWORD, bearer, link_token, register

COOKIE = "nexus_refresh"


async def test_register_creates_owner_session(client):
    response = await client.post("/api/v1/auth/register", json={
        "email": "Ada@Example.com", "password": PASSWORD, "full_name": "Ada", "organization_name": "Acme"})
    body = response.json()
    assert response.status_code == 201
    assert body["user"]["email"] == "ada@example.com"
    assert body["organization"]["role"] == "owner"
    assert "members:manage" in body["permissions"]
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    me = await client.get("/api/v1/auth/me", headers=bearer(body))
    assert me.json()["user"]["email"] == "ada@example.com"


async def test_duplicate_email_is_rejected(client):
    await register(client, "a@example.com")
    again = await client.post("/api/v1/auth/register", json={
        "email": "a@example.com", "password": PASSWORD, "full_name": "Bob", "organization_name": "Other"})
    assert again.status_code == 409


async def test_weak_password_is_not_echoed(client):
    response = await client.post("/api/v1/auth/register", json={
        "email": "a@example.com", "password": "lettersonlyhere", "full_name": "Ada", "organization_name": "Acme"})
    assert response.status_code == 422
    assert "lettersonlyhere" not in response.text
    assert response.json()["error"]["request_id"]


async def test_login_failures_are_indistinguishable(client):
    await register(client, "a@example.com")
    wrong = await client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "nope"})
    unknown = await client.post("/api/v1/auth/login", json={"email": "z@example.com", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    good = await client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD})
    assert good.status_code == 200


async def test_refresh_rotates_and_reuse_kills_the_session(client, make_client):
    await register(client, "a@example.com")
    stolen = client.cookies[COOKIE]
    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200
    assert client.cookies[COOKIE] != stolen

    attacker = make_client()
    replay = await attacker.post("/api/v1/auth/refresh", headers={"Cookie": f"{COOKIE}={stolen}"})
    assert replay.status_code == 401
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers=bearer(rotated.json()))).status_code == 401


async def test_logout_invalidates_the_access_token(client):
    body = await register(client, "a@example.com")
    assert (await client.post("/api/v1/auth/logout", headers=bearer(body))).status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=bearer(body))).status_code == 401


async def test_cross_origin_refresh_is_rejected(client):
    await register(client, "a@example.com")
    response = await client.post("/api/v1/auth/refresh", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


async def test_forged_and_expired_tokens_are_rejected(client):
    await register(client, "a@example.com")
    claims = {"sub": "0" * 32, "org": "0" * 32, "sid": "0" * 32, "iss": "nexus-aegis",
              "iat": datetime.now(UTC), "exp": datetime.now(UTC) + timedelta(minutes=5)}
    forged = jwt.encode(claims, "wrong-key-" * 5, algorithm="HS256")
    expired = jwt.encode({**claims, "exp": datetime.now(UTC) - timedelta(minutes=1)},
                         "test-only-secret-" + "x" * 40, algorithm="HS256")
    for token in (forged, expired, "garbage"):
        response = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


async def test_account_login_is_rate_limited(client):
    statuses = [(await client.post("/api/v1/auth/login",
                                   json={"email": "a@example.com", "password": "x"})).status_code
                for _ in range(11)]
    assert statuses == [401] * 10 + [429]


async def test_password_reset_flow(client, mailbox):
    body = await register(client, "a@example.com")
    unknown = await client.post("/api/v1/auth/forgot-password", json={"email": "z@example.com"})
    known = await client.post("/api/v1/auth/forgot-password", json={"email": "a@example.com"})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert [m[0] for m in mailbox] == ["a@example.com"]

    payload = {"token": link_token(mailbox[0]), "password": "Brand-new-pass-7"}
    assert (await client.post("/api/v1/auth/reset-password", json=payload)).status_code == 204
    assert (await client.post("/api/v1/auth/reset-password", json=payload)).status_code == 400
    assert (await client.get("/api/v1/auth/me", headers=bearer(body))).status_code == 401
    old = await client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD})
    new = await client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": payload["password"]})
    assert (old.status_code, new.status_code) == (401, 200)


async def test_change_password_requires_current_and_ends_sessions(client):
    body = await register(client, "a@example.com")
    bad = await client.post("/api/v1/auth/change-password", headers=bearer(body),
                            json={"current_password": "wrong", "new_password": "Another-pass-99"})
    assert bad.status_code == 400
    ok = await client.post("/api/v1/auth/change-password", headers=bearer(body),
                           json={"current_password": PASSWORD, "new_password": "Another-pass-99"})
    assert ok.status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=bearer(body))).status_code == 401
