"""API-key endpoints for the read/write scopes (#226)."""
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import unquote

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import generate_api_key
from app.models.api_key import APIKey
from app.models.audit import AuditLog
from app.models.incident import Incident
from app.models.report import Report

pytestmark = pytest.mark.asyncio

ALL_SCOPES = ["incidents:create", "incidents:read", "incidents:write", "timeline:read", "iocs:read", "reports:read"]


async def _key(db_session, org, user, scopes, name="Service desk"):
    raw_key, key_prefix, key_hash = generate_api_key()
    key = APIKey(org_id=org.id, created_by=user.id, name=name, key_prefix=key_prefix, key_hash=key_hash, scopes=scopes)
    db_session.add(key)
    await db_session.flush()
    return {"Authorization": f"ApiKey {raw_key}"}, key


@pytest.fixture
async def full_key(db_session, admin_user):
    user, org = admin_user
    headers, _ = await _key(db_session, org, user, ALL_SCOPES)
    return headers


@pytest.fixture
async def create_only_key(db_session, admin_user):
    user, org = admin_user
    headers, _ = await _key(db_session, org, user, ["incidents:create"])
    return headers


@pytest.fixture
async def created(client: AsyncClient, full_key):
    """An incident made through the webhook, linked to ticket SDP-4421."""
    r = await client.post(
        "/api/v1/external/incidents",
        json={"title": "Suspicious login", "severity": "high", "external_ref": "SDP-4421",
              "external_source": "servicedesk_plus", "description": "Reported by the user."},
        headers=full_key,
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
async def other_org_incident(db_session):
    from app.models.organization import Organization
    org = Organization(name="Other Org", slug="other")
    db_session.add(org)
    await db_session.flush()
    incident = Incident(org_id=org.id, incident_ref="INC-2026-9001", title="Not yours", severity="low")
    db_session.add(incident)
    await db_session.flush()
    return incident


# ── auth and scopes ─────────────────────────────────────────────────────────

READ_ROUTES = [
    ("get", "/api/v1/external/incidents"),
    ("get", "/api/v1/external/incidents/{id}"),
    ("get", "/api/v1/external/incidents/{id}/timeline"),
    ("get", "/api/v1/external/incidents/{id}/iocs"),
    ("get", "/api/v1/external/incidents/{id}/reports"),
    ("patch", "/api/v1/external/incidents/{id}"),
    ("post", "/api/v1/external/incidents/{id}/timeline"),
    ("post", "/api/v1/external/incidents/{id}/external-refs"),
]


@pytest.mark.parametrize(("method", "path"), READ_ROUTES)
async def test_new_routes_need_their_scope(client, created, create_only_key, method, path):
    url = path.format(id=created["incident_id"])
    body = {"json": {}} if method != "get" else {}
    r = await getattr(client, method)(url, headers=create_only_key, **body)
    assert r.status_code == 403
    assert "missing required scope" in r.json()["detail"]


@pytest.mark.parametrize(("method", "path"), READ_ROUTES)
async def test_new_routes_need_a_key(client, created, auth_headers, method, path):
    url = path.format(id=created["incident_id"])
    body = {"json": {}} if method != "get" else {}
    assert (await getattr(client, method)(url, **body)).status_code == 401
    # A signed-in user's token is not an API key
    assert (await getattr(client, method)(url, headers=auth_headers, **body)).status_code == 401


async def test_create_only_key_still_creates(client, create_only_key):
    r = await client.post("/api/v1/external/incidents", json={"title": "Still works"}, headers=create_only_key)
    assert r.status_code == 201


# ── incidents:read ──────────────────────────────────────────────────────────

async def test_get_by_id_and_by_ref(client, created, full_key):
    by_id = await client.get(f"/api/v1/external/incidents/{created['incident_id']}", headers=full_key)
    assert by_id.status_code == 200
    data = by_id.json()["data"]
    assert data["incident_ref"] == created["incident_ref"]
    assert data["external_refs"][0]["external_ref"] == "SDP-4421"

    by_ref = await client.get(f"/api/v1/external/incidents/{created['incident_ref'].lower()}", headers=full_key)
    assert by_ref.status_code == 200
    assert by_ref.json()["data"]["id"] == created["incident_id"]


async def test_list_and_find_by_external_ref(client, created, full_key):
    await client.post("/api/v1/external/incidents", json={"title": "Another"}, headers=full_key)
    everything = await client.get("/api/v1/external/incidents", headers=full_key)
    assert everything.json()["meta"]["total"] == 2

    found = await client.get("/api/v1/external/incidents?external_ref=SDP-4421", headers=full_key)
    assert [i["id"] for i in found.json()["data"]] == [created["incident_id"]]
    none = await client.get("/api/v1/external/incidents?external_ref=SDP-44", headers=full_key)
    assert none.json()["meta"]["total"] == 0


async def test_other_orgs_incident_is_not_found(client, full_key, other_org_incident):
    listed = await client.get("/api/v1/external/incidents", headers=full_key)
    assert other_org_incident.incident_ref not in [i["incident_ref"] for i in listed.json()["data"]]
    for ident in (str(other_org_incident.id), other_org_incident.incident_ref):
        for path in ("", "/timeline", "/iocs", "/reports"):
            r = await client.get(f"/api/v1/external/incidents/{ident}{path}", headers=full_key)
            assert r.status_code == 404, (ident, path)
        r = await client.patch(f"/api/v1/external/incidents/{ident}", json={"severity": "critical"}, headers=full_key)
        assert r.status_code == 404


async def test_unknown_incident_is_not_found(client, full_key):
    r = await client.get("/api/v1/external/incidents/INC-1999-0001", headers=full_key)
    assert r.status_code == 404


# ── incidents:write ─────────────────────────────────────────────────────────

async def test_patch_changes_fields_and_is_audited_as_the_key(client, created, full_key, db_session):
    r = await client.patch(
        f"/api/v1/external/incidents/{created['incident_ref']}",
        json={"severity": "critical", "status": "contained", "title": "Confirmed account takeover"},
        headers=full_key,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert (data["severity"], data["status"], data["title"]) == ("critical", "contained", "Confirmed account takeover")

    rows = (await db_session.execute(
        select(AuditLog).where(AuditLog.entity_id == uuid.UUID(created["incident_id"]))
        .where(AuditLog.action.in_(["incident.severity_changed", "incident.status_changed", "incident.title_changed"]))
    )).scalars().all()
    assert {row.action for row in rows} == {
        "incident.severity_changed", "incident.status_changed", "incident.title_changed",
    }
    for row in rows:
        assert row.api_key_id is not None
        assert row.user_id is None
        assert row.actor_label == "API key: Service desk"


async def test_patch_refuses_fields_it_does_not_allow(client, created, full_key):
    for body in ({"executive_summary": "x"}, {"assigned_to": None, "notes": "x"}, {"metadata": {}}):
        r = await client.patch(f"/api/v1/external/incidents/{created['incident_id']}", json=body, headers=full_key)
        assert r.status_code == 422, body


async def test_patch_close_needs_a_disposition(client, created, full_key):
    url = f"/api/v1/external/incidents/{created['incident_id']}"
    r = await client.patch(url, json={"status": "closed"}, headers=full_key)
    assert r.status_code == 422
    r = await client.patch(url, json={"status": "closed", "disposition": "tp_remediated"}, headers=full_key)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "closed"


async def test_add_timeline_entry_with_a_new_type(client, created, full_key, db_session):
    url = f"/api/v1/external/incidents/{created['incident_id']}/timeline"
    r = await client.post(url, json={"entry_type": "recovery", "description": "Mailbox restored"}, headers=full_key)
    assert r.status_code == 201, r.text
    entry = r.json()["data"]
    assert (entry["entry_type"], entry["source"], entry["author_id"]) == ("recovery", "api", None)

    # Defaults to a note; a source can be given
    r = await client.post(url, json={"description": "Ticket comment", "source": "servicedesk_plus"}, headers=full_key)
    assert (r.json()["data"]["entry_type"], r.json()["data"]["source"]) == ("note", "servicedesk_plus")

    assert (await client.post(url, json={"description": "x", "entry_type": "lunch"}, headers=full_key)).status_code == 422
    assert (await client.post(url, json={"description": ""}, headers=full_key)).status_code == 422

    row = (await db_session.execute(
        select(AuditLog).where(AuditLog.action == "incident.comment_added")
    )).scalars().first()
    assert row.actor_label == "API key: Service desk"


async def test_add_external_ref(client, created, full_key):
    r = await client.post(
        f"/api/v1/external/incidents/{created['incident_id']}/external-refs",
        json={"external_source": "jira", "external_ref": "SEC-12", "external_url": "https://jira.example.com/SEC-12"},
        headers=full_key,
    )
    assert r.status_code == 201, r.text
    found = await client.get("/api/v1/external/incidents?external_ref=SEC-12", headers=full_key)
    assert found.json()["data"][0]["id"] == created["incident_id"]


# ── timeline:read, iocs:read ────────────────────────────────────────────────

async def test_read_timeline_with_filter(client, created, full_key):
    base = f"/api/v1/external/incidents/{created['incident_id']}/timeline"
    await client.post(base, json={"entry_type": "impact", "description": "50 mailboxes"}, headers=full_key)
    everything = await client.get(base, headers=full_key)
    assert everything.json()["meta"]["total"] == 2  # + the webhook's description note
    impact = await client.get(f"{base}?entry_type=impact", headers=full_key)
    assert [e["description"] for e in impact.json()["data"]] == ["50 mailboxes"]
    assert (await client.get(f"{base}?entry_type=lunch", headers=full_key)).status_code == 422


async def test_read_iocs(client, created, full_key, auth_headers):
    await client.post(
        f"/api/v1/incidents/{created['incident_id']}/iocs",
        json={"ioc_type": "ip", "value": "203.0.113.7"},
        headers=auth_headers,
    )
    r = await client.get(f"/api/v1/external/incidents/{created['incident_ref']}/iocs", headers=full_key)
    assert r.status_code == 200
    assert [i["value"] for i in r.json()["data"]] == ["203.0.113.7"]


# ── reports:read ────────────────────────────────────────────────────────────

@pytest.fixture
def storage():
    backend = MagicMock()
    backend.retrieve = AsyncMock(return_value=b"%PDF-1.7")
    with patch("app.api.v1.reports.get_storage_backend", return_value=backend):
        yield backend


async def _report(db_session, incident_id, user, **fields):
    report = Report(
        incident_id=incident_id, report_type="pdf", classification="internal", generated_by=user.id,
        version_number=1, generated_at=datetime(2026, 10, 8, 12, tzinfo=UTC), **fields,
    )
    db_session.add(report)
    await db_session.flush()
    return report


async def test_list_and_download_reports(client, created, full_key, admin_user, db_session, storage):
    user, _ = admin_user
    ready = await _report(db_session, created["incident_id"], user, status="ready", storage_path="reports/x.pdf")
    pending = await _report(db_session, created["incident_id"], user, status="pending")

    listed = await client.get(f"/api/v1/external/incidents/{created['incident_id']}/reports", headers=full_key)
    assert listed.json()["meta"]["total"] == 2

    r = await client.get(f"/api/v1/external/reports/{ready.id}/download", headers=full_key)
    assert r.status_code == 200
    assert r.content == b"%PDF-1.7"
    name = unquote(r.headers["content-disposition"].split("filename*=UTF-8''")[1])
    assert name == f"{created['incident_ref']} - Incident Report.pdf"

    assert (await client.get(f"/api/v1/external/reports/{pending.id}/download", headers=full_key)).status_code == 404


async def test_download_needs_scope_and_own_org(client, full_key, create_only_key, admin_user, db_session,
                                                other_org_incident, storage):
    user, _ = admin_user
    theirs = await _report(db_session, other_org_incident.id, user, status="ready", storage_path="reports/y.pdf")
    assert (await client.get(f"/api/v1/external/reports/{theirs.id}/download", headers=full_key)).status_code == 404
    assert (await client.get(f"/api/v1/external/reports/{theirs.id}/download",
                             headers=create_only_key)).status_code == 403


async def test_patch_needs_something_to_change(client, created, full_key):
    r = await client.patch(f"/api/v1/external/incidents/{created['incident_id']}", json={}, headers=full_key)
    assert r.status_code == 422


async def test_write_only_key_gets_back_only_what_it_may_write(client, created, db_session, admin_user):
    """A key without incidents:read must not read the incident through PATCH."""
    user, org = admin_user
    write_only, _ = await _key(db_session, org, user, ["incidents:write"], name="Writer")
    r = await client.patch(
        f"/api/v1/external/incidents/{created['incident_id']}", json={"severity": "low"}, headers=write_only,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["severity"] == "low"
    assert set(data) <= {"id", "incident_ref", "title", "severity", "status", "disposition", "source", "updated_at"}
    assert "executive_summary" not in data and "external_refs" not in data
    # ...nor read it directly
    assert (await client.get(f"/api/v1/external/incidents/{created['incident_id']}",
                             headers=write_only)).status_code == 403
