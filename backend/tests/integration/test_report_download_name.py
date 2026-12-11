"""Downloaded reports are named from the template's file name pattern (#201)."""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import unquote

import pytest

from app.models.incident import Incident
from app.models.report import Report
from app.models.template import ReportTemplate

pytestmark = pytest.mark.asyncio


@pytest.fixture
def storage():
    backend = MagicMock()
    backend.retrieve = AsyncMock(return_value=b"%PDF-1.7")
    with patch("app.api.v1.reports.get_storage_backend", return_value=backend):
        yield backend


async def _report(db_session, org, user, template=None, incident=None, **fields):
    if incident is None:
        incident = Incident(
            org_id=org.id, incident_ref="INC-2026-0021", title="Phishing campaign targeting finance", severity="high",
            status="closed",
        )
        db_session.add(incident)
        await db_session.flush()
    report = Report(
        incident_id=incident.id, report_type="pdf", status="ready", classification="internal", generated_by=user.id,
        storage_path="reports/x.pdf", report_template_id=template.id if template else None, version_number=3,
        generated_at=datetime(2026, 10, 8, 12, tzinfo=UTC), **fields,
    )
    db_session.add(report)
    await db_session.flush()
    return report


async def _template(db_session, org, **fields):
    template = ReportTemplate(org_id=org.id, name="Executive Summary", destination="management", schema_json=[], **fields)
    db_session.add(template)
    await db_session.flush()
    return template


async def _download_name(client, auth_headers, report) -> str:
    resp = await client.get(f"/api/v1/reports/{report.id}/download", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    return unquote(resp.headers["content-disposition"].split("filename*=UTF-8''")[1])


async def test_default_name(client, auth_headers, admin_user, db_session, storage):
    user, org = admin_user
    report = await _report(db_session, org, user, await _template(db_session, org))
    assert await _download_name(client, auth_headers, report) == "INC-2026-0021 - Executive Summary.pdf"


async def test_report_without_template(client, auth_headers, admin_user, db_session, storage):
    user, org = admin_user
    report = await _report(db_session, org, user)
    assert await _download_name(client, auth_headers, report) == "INC-2026-0021 - Incident Report.pdf"


async def test_pattern_with_every_placeholder(client, auth_headers, admin_user, db_session, storage):
    user, org = admin_user
    template = await _template(
        db_session, org,
        filename_pattern="{date} {incident_ref} {incident_title} [{severity}, {status}] {template_name} v{version}",
    )
    report = await _report(db_session, org, user, template, incident_status="contained")
    assert await _download_name(client, auth_headers, report) == (
        "2026-10-08 INC-2026-0021 Phishing campaign targeting finance [high, contained] Executive Summary v3.pdf"
    )
    # Reports from before the upgrade have no saved status: the current one is used
    older = await _report(db_session, org, user, template, await db_session.get(Incident, report.incident_id))
    assert "[high, closed]" in await _download_name(client, auth_headers, older)


async def test_saving_a_pattern(client, auth_headers, admin_user, db_session):
    _, org = admin_user
    template = await _template(db_session, org)
    url = f"/api/v1/report-templates/{template.id}"

    resp = await client.put(url, json={"filename_pattern": " {incident_ref} {sevrity} "}, headers=auth_headers)
    assert resp.status_code == 422
    assert "Unknown placeholder {sevrity}" in resp.text

    resp = await client.put(url, json={"filename_pattern": " {incident_ref} v{version} "}, headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["filename_pattern"] == "{incident_ref} v{version}"

    # Empty goes back to the default
    resp = await client.put(url, json={"filename_pattern": ""}, headers=auth_headers)
    assert resp.json()["data"]["filename_pattern"] == ""

    # A copy keeps the pattern
    await client.put(url, json={"filename_pattern": "{incident_ref}"}, headers=auth_headers)
    resp = await client.post(f"{url}/clone", headers=auth_headers)
    assert resp.status_code in (200, 201), resp.text
    body = resp.json()
    assert (body.get("data") or body)["filename_pattern"] == "{incident_ref}"
