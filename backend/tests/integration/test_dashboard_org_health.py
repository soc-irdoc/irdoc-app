"""Overview "Org health": users who sign in with SSO are not part of the MFA
total, because the identity provider handles their MFA."""
import pytest

from app.models.user import User


def _user(org, name: str, **kw) -> User:
    return User(
        org_id=org.id, email=f"{name}@corp.test", full_name=name, role="analyst",
        password_hash="x", avatar_initials="XX", **kw,
    )


async def _org_health(client, auth_headers) -> dict:
    resp = await client.get("/api/v1/dashboard/stats", headers=auth_headers)
    assert resp.status_code == 200
    return resp.json()["data"]["org_health"]


@pytest.mark.asyncio
async def test_sso_users_are_left_out_of_the_mfa_total(client, db_session, admin_user, auth_headers):
    admin, org = admin_user
    admin.mfa_enabled = True
    db_session.add_all([_user(org, f"sso{i}", auth_provider="oidc") for i in range(5)])
    await db_session.flush()

    health = await _org_health(client, auth_headers)

    assert health["active_users"] == 6
    assert health["mfa_enabled_count"] == 1
    assert health["mfa_eligible_users"] == 1
    assert health["sso_users"] == 5


@pytest.mark.asyncio
async def test_totp_left_over_from_before_sso_is_not_counted(client, db_session, admin_user, auth_headers):
    _, org = admin_user
    db_session.add_all([
        _user(org, "linked", auth_provider="oidc", mfa_enabled=True),
        _user(org, "local", mfa_enabled=True),
        _user(org, "gone", mfa_enabled=True, is_active=False),
        _user(org, "gone-sso", auth_provider="oidc", is_active=False),
    ])
    await db_session.flush()

    health = await _org_health(client, auth_headers)

    assert health["mfa_enabled_count"] == 1
    assert health["mfa_eligible_users"] == 2  # the admin and "local"
    assert health["sso_users"] == 1
