"""Integration tests for timeline endpoints."""
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient


@pytest.fixture
async def incident_id(client: AsyncClient, auth_headers):
    r = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Timeline Test Incident", "severity": "high"},
        headers=auth_headers,
    )
    return r.json()["data"]["id"]


@pytest.mark.asyncio
async def test_create_timeline_entry(client: AsyncClient, auth_headers, incident_id):
    response = await client.post(
        f"/api/v1/incidents/{incident_id}/timeline",
        json={
            "entry_type": "detection",
            "occurred_at": datetime.now(UTC).isoformat(),
            "description": "SIEM alert triggered for anomalous login.",
            "source": "sentinel",
        },
        headers=auth_headers,
    )
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["entry_type"] == "detection"
    assert data["source"] == "sentinel"


@pytest.mark.asyncio
async def test_list_timeline_entries(client: AsyncClient, auth_headers, incident_id):
    for entry_type in ["detection", "analysis", "containment"]:
        await client.post(
            f"/api/v1/incidents/{incident_id}/timeline",
            json={"entry_type": entry_type, "occurred_at": datetime.now(UTC).isoformat(), "description": f"Step: {entry_type}"},
            headers=auth_headers,
        )
    response = await client.get(f"/api/v1/incidents/{incident_id}/timeline", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["meta"]["total"] == 3


@pytest.mark.asyncio
async def test_filter_timeline_by_type(client: AsyncClient, auth_headers, incident_id):
    for entry_type in ["detection", "analysis", "detection"]:
        await client.post(
            f"/api/v1/incidents/{incident_id}/timeline",
            json={"entry_type": entry_type, "occurred_at": datetime.now(UTC).isoformat(), "description": "entry"},
            headers=auth_headers,
        )
    response = await client.get(
        f"/api/v1/incidents/{incident_id}/timeline?entry_type=detection", headers=auth_headers
    )
    assert response.json()["meta"]["total"] == 2


@pytest.mark.asyncio
async def test_csv_export(client: AsyncClient, auth_headers, incident_id):
    await client.post(
        f"/api/v1/incidents/{incident_id}/timeline",
        json={"entry_type": "note", "occurred_at": datetime.now(UTC).isoformat(), "description": "CSV test entry"},
        headers=auth_headers,
    )
    response = await client.get(
        f"/api/v1/incidents/{incident_id}/timeline/export/csv", headers=auth_headers
    )
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert "CSV test entry" in response.text


NEW_ENTRY_TYPES = ["remediation", "recovery", "validation", "decision", "impact", "closure"]


@pytest.mark.asyncio
@pytest.mark.parametrize("entry_type", NEW_ENTRY_TYPES)
async def test_new_entry_types_can_be_created_and_filtered(client: AsyncClient, auth_headers, incident_id, entry_type):
    """#225: the later-stage types are accepted like the original six."""
    r = await client.post(
        f"/api/v1/incidents/{incident_id}/timeline",
        json={"entry_type": entry_type, "occurred_at": datetime.now(UTC).isoformat(), "description": "later stage"},
        headers=auth_headers,
    )
    assert r.status_code == 201
    assert r.json()["data"]["entry_type"] == entry_type
    listed = await client.get(
        f"/api/v1/incidents/{incident_id}/timeline?entry_type={entry_type}", headers=auth_headers
    )
    assert listed.json()["meta"]["total"] == 1


@pytest.mark.asyncio
async def test_entry_can_be_changed_to_a_new_type(client: AsyncClient, auth_headers, incident_id):
    r = await client.post(
        f"/api/v1/incidents/{incident_id}/timeline",
        json={"entry_type": "note", "occurred_at": datetime.now(UTC).isoformat(), "description": "x"},
        headers=auth_headers,
    )
    entry_id = r.json()["data"]["id"]
    r = await client.put(
        f"/api/v1/incidents/{incident_id}/timeline/{entry_id}",
        json={"entry_type": "closure"},
        headers=auth_headers,
    )
    assert r.status_code == 200
    assert r.json()["data"]["entry_type"] == "closure"


@pytest.mark.asyncio
async def test_unknown_entry_type_is_still_refused(client: AsyncClient, auth_headers, incident_id):
    r = await client.post(
        f"/api/v1/incidents/{incident_id}/timeline",
        json={"entry_type": "lunch", "occurred_at": datetime.now(UTC).isoformat(), "description": "x"},
        headers=auth_headers,
    )
    assert r.status_code == 422
