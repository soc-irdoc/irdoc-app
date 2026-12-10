"""LDAP sign-in against a real OpenLDAP and a real AD domain (Samba), over LDAPS
with a private CA (Refs #166). Start them with tests/ldap/start.sh; without them
these tests are skipped."""
import os
import socket
import time

import pyotp
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.security import hash_password
from app.models.audit import AuditLog
from app.models.ldap_config import LDAPConfig
from app.models.organization import Organization
from app.models.user import User
from app.services import ldap_directory, ldap_service

CA = os.getenv("LDAP_TEST_CA", "")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not CA, reason="needs the directories from tests/ldap/start.sh"),
]

OPENLDAP_GROUPS = "ou=groups,dc=corp,dc=test"
AD_GROUPS = "CN=Users,DC=corp,DC=test"


class Directory:
    """One of the two servers, and the admin form filled in for it."""

    def __init__(self, preset: str):
        address = os.environ["LDAP_TEST_AD" if preset == "ad" else "LDAP_TEST_OPENLDAP"]
        self.host, self.ldaps_port, self.ldap_port = address.split(":")
        self.groups = AD_GROUPS if preset == "ad" else OPENLDAP_GROUPS
        self.analysts = f"CN=SOC Analysts,{self.groups}"
        self.all = f"CN=SOC All,{self.groups}"  # contains SOC Analysts
        self.form = {
            "preset": preset,
            "servers": [f"{self.host}:{self.ldaps_port}"],
            "security": "ldaps",
            "ca_certificate": CA,
            "bind_password": "Passw0rd!svc",
            "base_dn": "dc=corp,dc=test",
            "email_attribute": "mail",
            "name_attribute": "displayName",
            "role_mappings": {self.analysts: "analyst"},
            "default_role": None,
            "is_enabled": True,
        }
        if preset == "ad":
            self.form |= {
                "bind_dn": "svc@corp.test",
                "id_attribute": "objectGUID",
                "user_filter": "(&(objectCategory=person)(objectClass=user)"
                               "(|(sAMAccountName={username})(userPrincipalName={username})(mail={username})))",
            }
        else:
            self.form |= {
                "bind_dn": "cn=svc,dc=corp,dc=test",
                "id_attribute": "entryUUID",
                "user_filter": "(&(objectClass=inetOrgPerson)(|(uid={username})(mail={username})))",
            }


@pytest.fixture(params=["openldap", "ad"])
def directory(request):
    return Directory(request.param)


@pytest_asyncio.fixture
async def org(db_session):
    org = Organization(name="Default Org", slug="default")
    db_session.add(org)
    await db_session.flush()
    return org


@pytest_asyncio.fixture
async def admin(client, db_session, org):
    """Headers of a signed-in local admin of the default org."""
    await _local_user(db_session, org, "boss@corp.test", role="admin")
    return {"Authorization": f"Bearer {(await _login(client, 'boss@corp.test', 'Local123!')).json()['data']['access_token']}"}


@pytest_asyncio.fixture
async def ldap(client, admin, directory):
    """Saves the directory's config, optionally changed, through the API."""
    async def save(**changes):
        return await client.put("/api/v1/admin/ldap", json={**directory.form, **changes}, headers=admin)

    resp = await save()
    assert resp.status_code == 200, resp.text
    return save


async def _local_user(db_session, org, email, role="analyst", **kw):
    user = User(
        org_id=org.id, email=email, full_name="Local", role=role, password_hash=hash_password("Local123!"), **kw,
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _login(client, email, password):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def _find(db_session, email):
    return (await db_session.execute(
        select(User).where(User.email == email).execution_options(populate_existing=True)
    )).scalar_one_or_none()


# ─── Signing in ──────────────────────────────────────────────────────────────

async def test_first_signin_creates_the_account_and_later_ones_find_it(client, db_session, directory, ldap):
    for name in ("ada", "ADA@corp.test", " ada "):
        resp = await _login(client, name, "Passw0rd!ada")
        assert resp.status_code == 200, resp.text
        user = resp.json()["data"]["user"]
        assert (user["email"], user["full_name"], user["role"]) == ("ada@corp.test", "Ada Lovelace", "analyst")
        assert user["auth_provider"] == "ldap"
    rows = (await db_session.execute(select(User).where(User.auth_provider == "ldap"))).scalars().all()
    assert len(rows) == 1
    assert rows[0].external_id.startswith("ldap:") and len(rows[0].external_id) == len("ldap:") + 36


async def test_special_characters_in_the_dn(client, ldap):
    resp = await _login(client, "bob", "Passw0rd!bob")
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["user"]["role"] == "analyst"


@pytest.mark.parametrize(("name", "password"), [
    ("ada", "wrong"),
    ("ada", ""),  # the OpenLDAP server accepts this bind as anonymous
    ("", "Passw0rd!ada"),
    ("*", "Passw0rd!ada"),
    ("ad*", "Passw0rd!ada"),
    ("ada)(uid=*", "Passw0rd!ada"),
    ("nobody", "Passw0rd!ada"),
])
async def test_wrong_credentials(client, db_session, ldap, name, password):
    resp = await _login(client, name, password)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid email or password"
    assert await _find(db_session, "ada@corp.test") is None


async def test_only_mapped_groups_unless_there_is_a_default_role(client, db_session, ldap):
    refused = await _login(client, "eve", "Passw0rd!eve")
    assert refused.status_code == 403
    assert "mapped groups" in refused.json()["detail"]
    assert await _find(db_session, "eve@corp.test") is None

    assert (await ldap(default_role="viewer")).status_code == 200
    assert (await _login(client, "eve", "Passw0rd!eve")).json()["data"]["user"]["role"] == "viewer"
    # Taking the default away again also stops people who signed in before
    assert (await ldap()).status_code == 200
    assert (await _login(client, "eve", "Passw0rd!eve")).status_code == 403


async def test_nested_groups_and_role_changes(client, db_session, directory, ldap):
    assert (await ldap(role_mappings={directory.all: "senior_analyst"})).status_code == 200
    assert (await _login(client, "ada", "Passw0rd!ada")).json()["data"]["user"]["role"] == "senior_analyst"

    # Written differently, and the higher of two matching roles
    mappings = {directory.all.lower().replace(",", ", "): "viewer", directory.analysts.upper(): "admin"}
    assert (await ldap(role_mappings=mappings)).status_code == 200
    assert (await _login(client, "ada", "Passw0rd!ada")).json()["data"]["user"]["role"] == "admin"
    changes = (await db_session.execute(
        select(AuditLog.diff).where(AuditLog.action == "user.role_changed")
    )).scalars().all()
    assert changes == [{"old_role": "senior_analyst", "new_role": "admin", "via": "ldap"}]


async def test_disabled_and_expired_ad_accounts(client, admin):
    ad = Directory("ad")
    assert (await client.put("/api/v1/admin/ldap", json=ad.form, headers=admin)).status_code == 200
    assert (await _login(client, "off", "Passw0rd!off")).status_code == 401
    expired = await _login(client, "expired", "Passw0rd!expired")
    assert expired.status_code == 403
    assert "expired" in expired.json()["detail"]
    assert (await _login(client, "expired", "wrong")).status_code == 401


async def test_account_without_an_email(client, admin):
    openldap = Directory("openldap")
    assert (await client.put("/api/v1/admin/ldap", json=openldap.form, headers=admin)).status_code == 200
    resp = await _login(client, "nomail", "Passw0rd!nomail")
    assert resp.status_code == 403
    assert "no email address" in resp.json()["detail"]


async def test_deactivated_in_irdoc(client, db_session, ldap):
    await _login(client, "ada", "Passw0rd!ada")
    (await _find(db_session, "ada@corp.test")).is_active = False
    await db_session.flush()
    assert (await _login(client, "ada", "Passw0rd!ada")).status_code == 403


# ─── MFA works as for local accounts ─────────────────────────────────────────

async def test_enforced_mfa_then_the_code_at_every_signin(client, db_session, org, ldap):
    org.settings = {"mfa_required": True}
    await db_session.flush()
    data = (await _login(client, "ada", "Passw0rd!ada")).json()["data"]
    assert data["mfa_setup_token"] and not data["access_token"]

    setup = {"Authorization": f"Bearer {data['mfa_setup_token']}"}
    uri = (await client.get("/api/v1/auth/mfa/setup", headers=setup)).json()["data"]["secret_uri"]
    code = pyotp.parse_uri(uri).now()
    done = await client.post("/api/v1/auth/mfa/setup/complete", json={"code": code}, headers=setup)
    assert done.status_code == 200

    data = (await _login(client, "ada", "Passw0rd!ada")).json()["data"]
    assert data["mfa_challenge_token"] and not data["access_token"]


async def test_password_is_changed_in_the_directory_only(client, ldap):
    token = (await _login(client, "ada", "Passw0rd!ada")).json()["data"]["access_token"]
    resp = await client.post(
        "/api/v1/auth/change-password", json={"current_password": "Passw0rd!ada", "new_password": "Another123!"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 409


# ─── Existing accounts ───────────────────────────────────────────────────────

@pytest.mark.parametrize("existing", [
    {"auth_provider": "local"},
    {"auth_provider": "oidc", "external_id": "oidc:t:o"},
    {"auth_provider": "ldap", "external_id": "ldap:somebody-else"},
])
async def test_never_takes_over_an_account_with_the_same_email(client, db_session, org, ldap, existing):
    user = await _local_user(db_session, org, "ada@corp.test", role="admin", **existing)
    before = (user.auth_provider, user.external_id)
    resp = await _login(client, "ada", "Passw0rd!ada")
    assert resp.status_code == 403
    assert "already exists" in resp.json()["detail"]
    user = await _find(db_session, "ada@corp.test")
    assert (user.auth_provider, user.external_id, user.role) == (*before, "admin")


async def test_local_account_never_signs_in_with_the_directory_password(client, db_session, org, ldap):
    await _local_user(db_session, org, "ada@corp.test")
    assert (await _login(client, "ada@corp.test", "Passw0rd!ada")).status_code == 401
    assert (await _login(client, "ada@corp.test", "Local123!")).status_code == 200


async def test_admin_switches_a_local_user_to_ldap_and_back(client, db_session, org, admin, ldap):
    user = await _local_user(db_session, org, "ada@corp.test")
    url = f"/api/v1/users/{user.id}/sign-in-method"
    session = (await _login(client, "ada@corp.test", "Local123!")).json()["data"]["access_token"]
    assert (await client.put(url, json={"method": "ldap"}, headers={"Authorization": f"Bearer {session}"})).status_code == 403

    assert (await client.put(url, json={"method": "ldap"}, headers=admin)).status_code == 200
    user = await _find(db_session, "ada@corp.test")
    assert user.auth_provider == "ldap" and user.external_id.startswith("ldap:")
    assert (await _login(client, "ada@corp.test", "Local123!")).status_code == 401
    signed_in = await _login(client, "ada", "Passw0rd!ada")
    assert signed_in.json()["data"]["user"]["id"] == str(user.id)

    assert (await client.put(url, json={"method": "local"}, headers=admin)).status_code == 200
    assert (await _login(client, "ada@corp.test", "Local123!")).status_code == 200
    assert (await _login(client, "ada@corp.test", "Passw0rd!ada")).status_code == 401


async def test_switching_needs_a_matching_directory_user_and_another_admin(client, db_session, org, admin, ldap):
    stranger = await _local_user(db_session, org, "stranger@corp.test")
    resp = await client.put(f"/api/v1/users/{stranger.id}/sign-in-method", json={"method": "ldap"}, headers=admin)
    assert resp.status_code == 404
    resp = await client.put(f"/api/v1/users/{stranger.id}/sign-in-method", json={"method": "oidc"}, headers=admin)
    assert resp.status_code == 409  # SSO is not enabled
    boss = await _find(db_session, "boss@corp.test")
    resp = await client.put(f"/api/v1/users/{boss.id}/sign-in-method", json={"method": "ldap"}, headers=admin)
    assert resp.status_code == 400


# ─── Directory problems ──────────────────────────────────────────────────────

async def test_directory_down_says_so_and_local_admins_still_get_in(client, db_session, ldap):
    config = (await db_session.execute(select(LDAPConfig))).scalar_one()
    config.servers = ["localhost:1"]
    await db_session.flush()
    resp = await _login(client, "ada", "Passw0rd!ada")
    assert resp.status_code == 503
    assert "directory can't be reached" in resp.json()["detail"]
    assert (await _login(client, "boss@corp.test", "Local123!")).status_code == 200


async def test_second_server_is_used_when_the_first_is_down(client, directory, ldap):
    assert (await ldap(servers=["localhost:1", *directory.form["servers"]])).status_code == 200
    assert (await _login(client, "ada", "Passw0rd!ada")).status_code == 200


@pytest.mark.parametrize("security", ["ldaps", "starttls", "none"])
async def test_server_that_never_answers_does_not_block(directory, security, monkeypatch):
    monkeypatch.setattr(ldap_directory, "CONNECT_TIMEOUT", 1)
    monkeypatch.setattr(ldap_directory, "RECEIVE_TIMEOUT", 1)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        port = silent.getsockname()[1]
        config = LDAPConfig(**{k: v for k, v in directory.form.items() if k != "bind_password"})
        config.servers, config.security = [f"localhost:{port}"], security
        started = time.monotonic()
        result = await ldap_service.check_connection(config, "x")
    assert (result["ok"], result["step"]) == (False, "network")
    assert time.monotonic() - started < 5


# ─── Configuration ───────────────────────────────────────────────────────────

async def _check(client, admin, directory, **changes):
    resp = await client.post("/api/v1/admin/ldap/test", json={**directory.form, **changes}, headers=admin)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def test_connection_test_names_the_problem(client, admin, directory):
    address = socket.gethostbyname(directory.host)
    for changes, step, text in [
        ({"ca_certificate": None}, "certificate", "not trusted"),
        ({"servers": [f"{address}:{directory.ldaps_port}"]}, "certificate", "is not for"),
        ({"servers": [f"{directory.host}:1"]}, "network", "refused the connection"),
        ({"servers": ["no-such-host.invalid"]}, "network", "could not be resolved"),
        ({"bind_password": "wrong"}, "credentials", "service account"),
        ({"base_dn": "dc=nope,dc=test"}, "search", "Base DN"),
        ({"group_base_dn": "ou=nope,dc=corp,dc=test"}, "search", "Group base DN"),
        ({"user_filter": "(uid={username}"}, "search", "not a valid LDAP filter"),
        ({"test_username": "nobody"}, "user", "nobody"),
    ]:
        result = await _check(client, admin, directory, **changes)
        assert (result["ok"], result["step"]) == (False, step), (changes, result)
        assert text in result["message"], result


async def test_starttls_checks_the_certificate_too(client, admin, directory):
    starttls = {"security": "starttls", "servers": [f"{directory.host}:{directory.ldap_port}"]}
    assert (await _check(client, admin, directory, **starttls))["ok"] is True
    assert (await _check(client, admin, directory, **starttls, ca_certificate=None))["step"] == "certificate"
    address = socket.gethostbyname(directory.host)
    by_address = {**starttls, "servers": [f"{address}:{directory.ldap_port}"]}
    assert (await _check(client, admin, directory, **by_address))["step"] == "certificate"


async def test_test_user_shows_groups_and_role(client, admin, directory):
    user = (await _check(client, admin, directory, test_username="ada"))["user"]
    assert user["email"] == "ada@corp.test"
    assert user["role"] == "analyst"
    names = {g.split(",")[0].lower() for g in user["groups"]}
    assert names >= {"cn=soc analysts", "cn=soc all", "cn=soc loop"}
    assert (await _check(client, admin, directory, test_username="eve"))["user"]["role"] is None


async def test_saving_enabled_needs_a_working_connection_and_some_role(client, admin, directory):
    async def save(**changes):
        return await client.put("/api/v1/admin/ldap", json={**directory.form, **changes}, headers=admin)

    assert (await save(bind_password="wrong")).status_code == 400
    assert (await save(role_mappings={})).status_code == 400
    assert (await client.get("/api/v1/admin/ldap", headers=admin)).json()["data"] is None
    assert (await client.get("/api/v1/auth/setup-status")).json()["data"]["ldap_enabled"] is False

    assert (await save(role_mappings={}, default_role="viewer")).status_code == 200
    saved = (await client.get("/api/v1/admin/ldap", headers=admin)).json()["data"]
    assert saved["is_enabled"] is True
    assert "bind_password" not in saved
    assert (await client.get("/api/v1/auth/setup-status")).json()["data"]["ldap_enabled"] is True
    assert (await save(is_enabled=False)).status_code == 200
    assert (await _login(client, "ada", "Passw0rd!ada")).status_code == 401


async def test_saved_password_is_only_reused_for_the_same_server_and_account(client, db_session, admin, directory, ldap):
    config = (await db_session.execute(select(LDAPConfig))).scalar_one()
    assert "Passw0rd!svc" not in config.bind_password
    assert (await ldap(bind_password=None, default_role="viewer")).status_code == 200
    for changes in (
        {"servers": ["attacker.test"]},
        {"servers": [*directory.form["servers"], "attacker.test"]},
        {"security": "none", "accept_unencrypted": True},
        {"ca_certificate": None},
        {"bind_dn": "cn=other,dc=corp,dc=test"},
    ):
        for method, path in (("PUT", "/api/v1/admin/ldap"), ("POST", "/api/v1/admin/ldap/test")):
            resp = await client.request(
                method, path, json={**directory.form, "bind_password": None, **changes}, headers=admin,
            )
            assert resp.status_code == 400, changes
            assert "password of the service account" in resp.json()["detail"]


async def test_only_admins_see_or_change_the_config(client, ldap):
    token = (await _login(client, "ada", "Passw0rd!ada")).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/api/v1/admin/ldap", headers=headers)).status_code == 403
    assert (await client.get("/api/v1/admin/ldap")).status_code in (401, 403)
