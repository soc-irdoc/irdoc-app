"""LDAP sign-in without a directory: names, roles and what the admin form accepts (Refs #166)."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.admin import LDAPConfigUpdate
from app.services import ldap_directory, ldap_service

VALID = {
    "preset": "openldap",
    "servers": ["ldap.corp.test"],
    "security": "ldaps",
    "bind_dn": "cn=svc,dc=corp,dc=test",
    "bind_password": "x",
    "base_dn": "dc=corp,dc=test",
    "user_filter": "(uid={username})",
    "email_attribute": "mail",
    "name_attribute": "displayName",
    "id_attribute": "entryUUID",
    "is_enabled": False,
}


@pytest.mark.parametrize(("a", "b"), [
    ("CN=SOC,DC=corp,DC=test", "cn=soc, dc=CORP , dc=test"),
    (r"CN=Smith\, Bob,DC=corp", r"cn=smith\2C bob,dc=corp"),
    ("CN=x=y,DC=corp", r"cn=x\3Dy,dc=corp"),  # AD doesn't escape "="
    (r"CN=Z\C3\BCrich,DC=corp", "cn=zürich,dc=corp"),
])
def test_same_dn_written_differently(a, b):
    assert ldap_directory.normalize_dn(a) == ldap_directory.normalize_dn(b)


@pytest.mark.parametrize(("a", "b"), [
    ("CN=SOC,DC=corp", "CN=SOC,OU=x,DC=corp"),
    (r"CN=a\,OU=b,DC=corp", "CN=a,OU=b,DC=corp"),  # one name with a comma is not two
    ("CN=SOC,DC=corp", "OU=SOC,DC=corp"),
])
def test_different_dns_stay_different(a, b):
    assert ldap_directory.normalize_dn(a) != ldap_directory.normalize_dn(b)


@pytest.mark.parametrize("value", ["SOC Admins", "", "cn=", "=x", "cn=a,", "cn=a,,dc=b", "cn=a,b", "cn=a\\"])
def test_not_a_dn(value):
    with pytest.raises(ValueError):
        ldap_directory.normalize_dn(value)


def test_highest_mapped_role_wins_then_the_default_then_nothing():
    config = SimpleNamespace(
        role_mappings={"cn=a,dc=t": "viewer", "cn=b,dc=t": "senior_analyst", "cn=c,dc=t": "owner"}, default_role=None,
    )
    assert ldap_service.match_role(["CN=A,DC=T", "CN=B,DC=T"], config) == "senior_analyst"
    assert ldap_service.match_role(["CN=C,DC=T"], config) is None
    assert ldap_service.match_role([], config) is None
    assert ldap_service.match_role(["not a DN", "CN=A,DC=T"], config) == "viewer"
    config.default_role = "viewer"
    assert ldap_service.match_role([], config) == "viewer"
    assert ldap_service.match_role(["CN=B,DC=T"], config) == "senior_analyst"


def test_username_cannot_change_the_filter():
    settings = SimpleNamespace(user_filter="(uid={username})")
    assert ldap_directory.user_filter_for(settings, "*)(uid=admin\\") == r"(uid=\2a\29\28uid=admin\5c)"


def test_form_accepts_a_pasted_url_as_server():
    data = LDAPConfigUpdate(**{**VALID, "servers": [" ldaps://dc1.corp.test:3269/ ", "", "[::1]:636"]})
    assert data.servers == ["dc1.corp.test:3269", "[::1]:636"]
    assert [ldap_directory.split_server(s) for s in data.servers] == [("dc1.corp.test", 3269), ("::1", 636)]


@pytest.mark.parametrize("change", [
    {"servers": []},
    {"servers": ["  "]},
    {"servers": ["dc1.corp.test/path"]},
    {"servers": ["dc1.corp.test:port"]},
    {"servers": ["user@dc1.corp.test"]},
    {"security": "none"},  # needs accept_unencrypted
    {"security": "off"},
    {"ca_certificate": "not a certificate"},
    {"base_dn": "corp.test"},
    {"user_filter": "(uid=ada)"},
    {"id_attribute": "entryUUID)(x"},
    {"role_mappings": {"SOC Admins": "admin"}},
    {"role_mappings": {"cn=a,dc=t": "owner"}},
    {"default_role": "owner"},
])
def test_form_refuses(change):
    with pytest.raises(ValidationError):
        LDAPConfigUpdate(**{**VALID, **change})


def test_unencrypted_needs_a_confirmation():
    assert LDAPConfigUpdate(**{**VALID, "security": "none", "accept_unencrypted": True}).security == "none"


def test_settings_do_not_show_the_password_when_logged():
    data = LDAPConfigUpdate(**VALID)
    assert "s3cret" not in repr(ldap_service.directory_settings(data, "s3cret"))


def test_different_ids_never_become_the_same():
    """Lower-casing made RIDs 1089 and 1121 equal: they differ in one byte, "A" and "a"."""
    domain = bytes.fromhex("010500000000000515000000") + bytes(range(1, 13))
    raw = [domain + rid.to_bytes(4, "little") for rid in range(1000, 3000)]
    raw += [b"A", b"a", b"a ", b"hex:61", b"\xff", b"\xfe", b"\x61\x00"]
    ids = [ldap_directory._identifier("objectSid", r) for r in raw]
    assert len(set(ids)) == len(ids)
    entry_uuid = "287c8d32-88f4-1041-8034-d12dad82b19a"
    assert ldap_directory._identifier("entryUUID", entry_uuid.encode()) == entry_uuid
