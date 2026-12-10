"""SSO sign-in end to end through /auth/oidc/callback, the Graph group lookup,
and the admin SSO config rules: secret on every save, enabling only after a
passing connection test (Refs #172)."""
import logging

import pyotp
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.api.v1 import admin as admin_api
from app.api.v1 import oidc
from app.core.security import hash_password
from app.models.audit import AuditLog
from app.models.organization import Organization
from app.models.sso_config import SSOConfig
from app.models.user import User
from app.services import mfa_service, sso_service

GROUP_SENIOR = "44444444-4444-4444-4444-444444444444"
TENANT = "55555555-5555-5555-5555-555555555555"
CLIENT = "66666666-6666-6666-6666-666666666666"
TOTP_SECRET = pyotp.random_base32()


# ─── /auth/oidc/callback ─────────────────────────────────────────────────────

class _FakeTokenResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"id_token": "header.payload.sig", "access_token": "graph-token"}


class _FakeTokenClient:
    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, *a, **kw):
        return _FakeTokenResponse()


@pytest_asyncio.fixture
async def default_org_sso(db_session):
    org = Organization(name="Default Org", slug="default")
    db_session.add(org)
    await db_session.flush()
    cfg = SSOConfig(
        org_id=org.id, tenant_id=TENANT, client_id=CLIENT,
        client_secret=sso_service.encrypt_client_secret("s3cret"),
        role_mappings={GROUP_SENIOR: "senior_analyst"}, is_enabled=True,
    )
    db_session.add(cfg)
    await db_session.flush()
    return org, cfg


def _sign_in_with(monkeypatch, claims: dict):
    monkeypatch.setattr(oidc, "check_feature", lambda f: True)
    monkeypatch.setattr(oidc.httpx, "AsyncClient", _FakeTokenClient)

    async def fake_jwks(tenant_id):
        return {"keys": []}

    monkeypatch.setattr(oidc, "_fetch_jwks", fake_jwks)
    monkeypatch.setattr(oidc, "_verify_id_token", lambda *a, **kw: {"nonce": "n0nce", **claims})


async def _callback(client):
    client.cookies.set(oidc.STATE_COOKIE_NAME, "st4te|n0nce")
    return await client.get("/api/v1/auth/oidc/callback", params={"code": "c", "state": "st4te"})


async def _user(db_session, email):
    return (await db_session.execute(select(User).where(User.email == email))).scalar_one()


@pytest.mark.asyncio
async def test_new_user_in_mapped_group_signs_in_as_senior_analyst(
    client, db_session, default_org_sso, monkeypatch, caplog,
):
    _sign_in_with(monkeypatch, {"email": "new.senior@corp.test", "name": "New Senior", "groups": [GROUP_SENIOR]})

    with caplog.at_level(logging.INFO, logger="app.api.v1.oidc"):
        resp = await _callback(client)

    assert resp.status_code == 302
    assert (await _user(db_session, "new.senior@corp.test")).role == "senior_analyst"
    assert f"mapping {GROUP_SENIOR} -> senior_analyst" in caplog.text


OID = "77777777-7777-7777-7777-777777777777"
OTHER_OID = "88888888-8888-8888-8888-888888888888"


async def _totp_user(db_session, org, email="linked@corp.test", **kw):
    user = User(
        org_id=org.id, email=email, full_name="Linked", role="admin",
        password_hash=hash_password("TestPass123!"), avatar_initials="LI", mfa_enabled=True,
        totp_secret=mfa_service.encrypt_secret(TOTP_SECRET), **kw,
    )
    db_session.add(user)
    await db_session.flush()
    return user


def _challenge(resp) -> str:
    assert resp.status_code == 302
    url, _, token = resp.headers["location"].partition("#mfa_challenge=")
    assert url.endswith("/login") and token, resp.headers["location"]
    assert "refresh_token" not in resp.cookies
    return token


@pytest.mark.asyncio
async def test_first_sso_signin_of_a_totp_user_asks_for_the_code_once(
    client, db_session, default_org_sso, monkeypatch,
):
    org, _ = default_org_sso
    user = await _totp_user(db_session, org)
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Linked", "oid": OID})

    token = _challenge(await _callback(client))
    resp = await client.post(
        "/api/v1/auth/mfa/verify", json={"code": pyotp.TOTP(TOTP_SECRET).now()},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    await db_session.refresh(user)
    assert user.external_id == f"oidc:{TENANT}:{OID}"
    assert user.auth_provider == "oidc"

    # From now on Entra handles MFA: straight in, and the session keeps refreshing
    client.cookies.clear()
    again = await _callback(client)
    assert "mfa_challenge" not in again.headers["location"]
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200

    # The password still needs the second factor
    login = await client.post(
        "/api/v1/auth/login", json={"email": "linked@corp.test", "password": "TestPass123!"},
    )
    assert login.json()["data"]["mfa_challenge_token"]
    assert not login.json()["data"]["access_token"]


@pytest.mark.asyncio
async def test_another_entra_identity_with_the_same_email_does_not_get_past_totp(
    client, db_session, default_org_sso, monkeypatch,
):
    org, _ = default_org_sso
    user = await _totp_user(db_session, org)
    _sign_in_with(monkeypatch, {
        "email": "linked@corp.test", "name": "Somebody Else", "oid": OTHER_OID, "groups": [GROUP_SENIOR],
    })

    for _ in range(2):  # trying again changes nothing
        token = _challenge(await _callback(client))
        assert (await client.post("/api/v1/auth/refresh")).status_code == 401
        wrong = await client.post(
            "/api/v1/auth/mfa/verify", json={"code": "000000"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert wrong.status_code == 401

    await db_session.refresh(user)
    assert (user.external_id, user.full_name, user.role) == (None, "Linked", "admin")


@pytest.mark.asyncio
async def test_challenge_link_only_works_in_the_browser_that_signed_in(
    client, db_session, default_org_sso, monkeypatch,
):
    """Sending the link to the account's owner must not link the sender's identity."""
    org, _ = default_org_sso
    user = await _totp_user(db_session, org)
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Somebody Else", "oid": OTHER_OID})
    token = _challenge(await _callback(client))

    for cookie in (None, "guessed"):
        client.cookies.clear()
        if cookie:
            client.cookies.set(sso_service.LINK_COOKIE_NAME, cookie)
        resp = await client.post(
            "/api/v1/auth/mfa/verify", json={"code": pyotp.TOTP(TOTP_SECRET).now()},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 401

    await db_session.refresh(user)
    assert user.external_id is None
    assert user.last_otp_counter is None  # the owner's code was not used up


@pytest.mark.asyncio
@pytest.mark.parametrize("mfa_enabled", [True, False])
@pytest.mark.parametrize("claims", [{"oid": OTHER_OID}, {}])
async def test_linked_account_refuses_any_other_identity_until_an_admin_resets_it(
    client, db_session, default_org_sso, monkeypatch, mfa_enabled, claims,
):
    org, _ = default_org_sso
    user = await _totp_user(db_session, org, external_id=f"oidc:{TENANT}:{OID}", auth_provider="oidc")
    user.mfa_enabled = mfa_enabled
    admin = await _totp_user(db_session, org, email="boss@corp.test")
    admin.mfa_enabled = False
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Somebody Else", **claims})

    resp = await _callback(client)
    assert resp.headers["location"].endswith("/login?sso_error=identity_mismatch")
    assert "refresh_token" not in resp.cookies
    await db_session.refresh(user)
    assert (user.external_id, user.full_name) == (f"oidc:{TENANT}:{OID}", "Linked")

    login = await client.post(
        "/api/v1/auth/login", json={"email": "boss@corp.test", "password": "TestPass123!"},
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}
    url = f"/api/v1/users/{user.id}/sso/reset"
    assert (await client.post(url)).status_code in (401, 403)
    assert (await client.post(url, headers=headers)).status_code == 200
    assert (await client.post(url, headers=headers)).status_code == 409
    await db_session.refresh(user)
    assert user.external_id is None

    location = (await _callback(client)).headers["location"]
    assert ("mfa_challenge" in location) is mfa_enabled
    assert "sso_error" not in location


def _link_token(resp) -> str:
    assert resp.status_code == 302
    url, _, token = resp.headers["location"].partition("#sso_link=")
    assert url.endswith("/login") and token, resp.headers["location"]
    assert "refresh_token" not in resp.cookies
    return token


async def _confirm(client, token, password="TestPass123!"):
    return await client.post(
        "/api/v1/auth/oidc/link", json={"password": password}, headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.asyncio
async def test_first_sso_signin_of_a_local_user_asks_for_the_password_once(
    client, db_session, default_org_sso, monkeypatch,
):
    org, _ = default_org_sso
    user = await _totp_user(db_session, org)
    user.mfa_enabled = False
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Linked", "oid": OID})

    token = _link_token(await _callback(client))
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    assert (await _confirm(client, token, "wrong")).status_code == 401
    await db_session.refresh(user)
    assert (user.external_id, user.auth_provider) == (None, "local")

    resp = await _confirm(client, token)
    assert resp.status_code == 200
    assert resp.json()["data"]["access_token"]
    await db_session.refresh(user)
    assert (user.external_id, user.auth_provider) == (f"oidc:{TENANT}:{OID}", "oidc")

    client.cookies.clear()
    assert "#" not in (await _callback(client)).headers["location"]
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200


@pytest.mark.asyncio
async def test_password_confirmation_is_tied_to_the_browser_and_the_account_state(
    client, db_session, default_org_sso, monkeypatch,
):
    org, _ = default_org_sso
    user = await _totp_user(db_session, org)
    user.mfa_enabled = False
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Somebody Else", "oid": OTHER_OID})
    token = _link_token(await _callback(client))

    # TOTP was set up in the meantime: the password alone is no longer enough
    user.mfa_enabled = True
    await db_session.flush()
    assert (await _confirm(client, token)).status_code == 401
    user.mfa_enabled = False
    user.is_active = False
    await db_session.flush()
    assert (await _confirm(client, token)).status_code == 401
    user.is_active = True
    await db_session.flush()

    client.cookies.clear()
    assert (await _confirm(client, token)).status_code == 401
    await db_session.refresh(user)
    assert user.external_id is None


@pytest.mark.asyncio
async def test_local_account_is_not_taken_over_without_an_object_id(
    client, db_session, default_org_sso, monkeypatch,
):
    org, _ = default_org_sso
    user = await _totp_user(db_session, org)
    user.mfa_enabled = False
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Somebody Else"})
    resp = await _callback(client)
    assert resp.status_code == 400
    assert "refresh_token" not in resp.cookies


@pytest.mark.asyncio
async def test_existing_sso_account_links_without_a_password(client, db_session, default_org_sso, monkeypatch):
    """SSO users from before 0.3.0 have a random password nobody knows."""
    org, _ = default_org_sso
    user = await _totp_user(db_session, org, auth_provider="oidc")
    user.mfa_enabled = False
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "linked@corp.test", "name": "Linked", "oid": OID})
    assert "#" not in (await _callback(client)).headers["location"]
    await db_session.refresh(user)
    assert user.external_id == f"oidc:{TENANT}:{OID}"


@pytest.mark.asyncio
async def test_sso_account_is_found_by_its_identity_after_an_email_change(
    client, db_session, default_org_sso, monkeypatch,
):
    _sign_in_with(monkeypatch, {"email": "maiden@corp.test", "name": "A", "oid": OID})
    await _callback(client)
    _sign_in_with(monkeypatch, {"email": "married@corp.test", "name": "A", "oid": OID})
    await _callback(client)

    users = (await db_session.execute(
        select(User).where(User.external_id == f"oidc:{TENANT}:{OID}")
    )).scalars().all()
    assert [u.email for u in users] == ["maiden@corp.test"]
    assert (await db_session.execute(
        select(User).where(User.email == "married@corp.test")
    )).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_on_prem_group_names_in_token_warn_and_fall_back_to_analyst(
    client, db_session, default_org_sso, monkeypatch, caplog,
):
    _sign_in_with(monkeypatch, {"email": "onprem@corp.test", "name": "On Prem", "groups": ["SOC-Senior"]})

    with caplog.at_level(logging.INFO, logger="app.api.v1.oidc"):
        await _callback(client)

    assert (await _user(db_session, "onprem@corp.test")).role == "analyst"
    assert "names or SIDs, not Object IDs" in caplog.text


@pytest.mark.asyncio
async def test_graph_lookup_finds_the_group_the_token_names_differently(
    client, db_session, default_org_sso, monkeypatch,
):
    _, cfg = default_org_sso
    cfg.graph_group_lookup = True
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "graph@corp.test", "name": "Via Graph", "groups": ["SOC-Senior"]})
    seen = {}

    async def fake_member_groups(access_token, group_ids):
        seen["token"], seen["ids"] = access_token, group_ids
        return {GROUP_SENIOR}

    monkeypatch.setattr(sso_service, "fetch_member_groups", fake_member_groups)

    await _callback(client)

    assert seen == {"token": "graph-token", "ids": [GROUP_SENIOR]}
    assert (await _user(db_session, "graph@corp.test")).role == "senior_analyst"


@pytest.mark.asyncio
async def test_graph_failure_does_not_block_sign_in(client, db_session, default_org_sso, monkeypatch, caplog):
    _, cfg = default_org_sso
    cfg.graph_group_lookup = True
    await db_session.flush()
    _sign_in_with(monkeypatch, {"email": "nograph@corp.test", "name": "No Graph", "groups": []})

    async def failing(access_token, group_ids):
        raise RuntimeError("403 Forbidden")

    monkeypatch.setattr(sso_service, "fetch_member_groups", failing)

    with caplog.at_level(logging.WARNING, logger="app.api.v1.oidc"):
        resp = await _callback(client)

    assert resp.status_code == 302
    assert (await _user(db_session, "nograph@corp.test")).role == "analyst"
    assert "Graph group lookup failed" in caplog.text


@pytest.mark.asyncio
async def test_login_url_asks_for_graph_scope_only_when_lookup_is_on(client, db_session, default_org_sso, monkeypatch):
    monkeypatch.setattr(oidc, "check_feature", lambda f: True)
    _, cfg = default_org_sso

    url = (await client.get("/api/v1/auth/oidc/login")).json()["data"]["redirect_url"]
    assert "User.Read" not in url

    cfg.graph_group_lookup = True
    await db_session.flush()
    url = (await client.get("/api/v1/auth/oidc/login")).json()["data"]["redirect_url"]
    assert "graph.microsoft.com/User.Read" in url


# ─── /admin/sso ──────────────────────────────────────────────────────────────

@pytest.fixture
def sso_licensed(monkeypatch):
    monkeypatch.setattr(admin_api, "check_feature", lambda f: True)


def _fake_check(ok: bool, calls: list | None = None):
    async def check(tenant_id, client_id, client_secret):
        if calls is not None:
            calls.append((tenant_id, client_id, client_secret))
        if ok:
            return {"ok": True, "step": "done", "message": "valid"}
        return {"ok": False, "step": "credentials", "message": "Invalid client secret. (AADSTS7000215)"}
    return check


BASE = {"tenant_id": TENANT, "client_id": CLIENT, "role_mappings": {GROUP_SENIOR: "senior_analyst"}}


@pytest.mark.asyncio
async def test_save_without_secret_is_rejected(client, auth_headers, sso_licensed):
    resp = await client.put("/api/v1/admin/sso", json={**BASE, "is_enabled": False}, headers=auth_headers)
    assert resp.status_code == 422

    resp = await client.put(
        "/api/v1/admin/sso", json={**BASE, "is_enabled": False, "client_secret": "  "}, headers=auth_headers,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_saving_disabled_does_not_run_the_test(client, auth_headers, sso_licensed, monkeypatch):
    calls: list = []
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(False, calls))

    resp = await client.put(
        "/api/v1/admin/sso", json={**BASE, "is_enabled": False, "client_secret": "s"}, headers=auth_headers,
    )

    assert resp.status_code == 200
    assert calls == []


@pytest.mark.asyncio
async def test_enabling_with_failing_test_is_refused_and_saves_nothing(
    client, db_session, auth_headers, admin_user, sso_licensed, monkeypatch,
):
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(False))

    resp = await client.put(
        "/api/v1/admin/sso", json={**BASE, "is_enabled": True, "client_secret": "bad"}, headers=auth_headers,
    )

    assert resp.status_code == 400
    assert "AADSTS7000215" in resp.json()["detail"]
    _, org = admin_user
    saved = (await db_session.execute(select(SSOConfig).where(SSOConfig.org_id == org.id))).scalar_one_or_none()
    assert saved is None


@pytest.mark.asyncio
async def test_enabling_with_passing_test_saves(client, auth_headers, sso_licensed, monkeypatch):
    calls: list = []
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(True, calls))

    resp = await client.put(
        "/api/v1/admin/sso", json={**BASE, "is_enabled": True, "client_secret": "good"}, headers=auth_headers,
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["is_enabled"] is True
    assert "client_secret" not in data
    assert data["redirect_uri"].endswith("/api/v1/auth/oidc/callback")
    assert calls == [(TENANT, CLIENT, "good")]


@pytest.mark.asyncio
async def test_mapping_change_on_live_config_re_tests_credentials(client, auth_headers, sso_licensed, monkeypatch):
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(True))
    await client.put(
        "/api/v1/admin/sso", json={**BASE, "is_enabled": True, "client_secret": "good"}, headers=auth_headers,
    )

    # is_enabled omitted: SSO stays on, so the credentials are checked again
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(False))
    resp = await client.put(
        "/api/v1/admin/sso",
        json={"role_mappings": {GROUP_SENIOR: "admin"}, "client_secret": "rotated-wrong"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_invalid_role_in_mapping_is_rejected(client, auth_headers, sso_licensed):
    resp = await client.put(
        "/api/v1/admin/sso",
        json={**BASE, "role_mappings": {GROUP_SENIOR: "Senior Analyst"}, "client_secret": "s"},
        headers=auth_headers,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_tenant_id_must_be_a_guid_or_domain(client, auth_headers, sso_licensed, monkeypatch):
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(True))
    for bad in ("../common", "x/y", "a?b=c", "tenant id"):
        resp = await client.post(
            "/api/v1/admin/sso/test",
            json={"tenant_id": bad, "client_id": CLIENT, "client_secret": "s"},
            headers=auth_headers,
        )
        assert resp.status_code == 422, bad
    ok = await client.post(
        "/api/v1/admin/sso/test",
        json={"tenant_id": "contoso.onmicrosoft.com", "client_id": CLIENT, "client_secret": "s"},
        headers=auth_headers,
    )
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_connection_test_endpoint_reports_and_audits(
    client, db_session, auth_headers, sso_licensed, monkeypatch,
):
    monkeypatch.setattr(sso_service, "check_connection", _fake_check(False))

    resp = await client.post(
        "/api/v1/admin/sso/test",
        json={"tenant_id": TENANT, "client_id": CLIENT, "client_secret": "bad-secret-value"},
        headers=auth_headers,
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ok"] is False and data["step"] == "credentials"
    assert data["redirect_uri"].endswith("/api/v1/auth/oidc/callback")
    audit = (await db_session.execute(
        select(AuditLog).where(AuditLog.action == "sso.connection_tested")
    )).scalar_one()
    assert "bad-secret-value" not in str(audit.diff)


# ─── check_connection: Entra error mapping ───────────────────────────────────

class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _entra(token_status=200, token_body=None, disco_status=200):
    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **kw):
            if "openid-configuration" in url:
                return _Resp(disco_status, {"error_description": "AADSTS90002: Tenant 'x' not found."})
            return _Resp(200, {"keys": [{"kid": "k"}]})

        async def post(self, url, **kw):
            return _Resp(token_status, token_body or {"access_token": "t"})
    return Client


@pytest.mark.asyncio
async def test_check_connection_maps_invalid_secret(monkeypatch):
    body = {
        "error": "invalid_client",
        "error_description": "AADSTS7000215: Invalid client secret provided.\r\nTrace ID: abc",
    }
    monkeypatch.setattr(sso_service.httpx, "AsyncClient", _entra(token_status=401, token_body=body))

    result = await sso_service.check_connection(TENANT, CLIENT, "bad")

    assert result["ok"] is False and result["step"] == "credentials"
    assert "Invalid client secret" in result["message"] and "Trace ID" not in result["message"]


@pytest.mark.asyncio
async def test_check_connection_maps_unknown_tenant(monkeypatch):
    monkeypatch.setattr(sso_service.httpx, "AsyncClient", _entra(disco_status=400))

    result = await sso_service.check_connection(TENANT, CLIENT, "s")

    assert result == {
        "ok": False, "step": "tenant",
        "message": "Tenant not found. Check the Directory (Tenant) ID. (AADSTS90002)",
    }


@pytest.mark.asyncio
async def test_check_connection_ok(monkeypatch):
    monkeypatch.setattr(sso_service.httpx, "AsyncClient", _entra())
    assert (await sso_service.check_connection(TENANT, CLIENT, "s"))["ok"] is True
