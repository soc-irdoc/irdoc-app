"""Reports, IOC actions and live updates only for the incident's own org (Refs #213)."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio

from app import sio as sio_module
from app.core.security import create_access_token
from app.models.incident import Incident
from app.models.ioc import IOC
from app.models.organization import Organization
from app.models.report import Report
from app.models.user import User

pytestmark = pytest.mark.asyncio


async def _incident_with_data(db_session, org, user):
    incident = Incident(org_id=org.id, incident_ref=f"INC-{org.slug}", title="Secret")
    db_session.add(incident)
    await db_session.flush()
    report = Report(
        incident_id=incident.id, report_type="pdf", status="pending", classification="internal", generated_by=user.id,
        version_number=1,
    )
    ioc = IOC(incident_id=incident.id, ioc_type="ip", value="203.0.113.7")
    db_session.add_all([report, ioc])
    await db_session.flush()
    return incident, report, ioc


@pytest_asyncio.fixture
async def foreign(db_session, admin_user):
    org = Organization(name="Other", slug="other")
    db_session.add(org)
    await db_session.flush()
    return await _incident_with_data(db_session, org, admin_user[0])


async def test_data_of_another_org_is_not_found(client, auth_headers, foreign):
    incident, report, ioc = foreign
    with (
        patch("app.services.report_service.generate_report.delay") as generate,
        patch("app.workers.tasks.generate_ai_ioc_narrative.delay") as narrative,
        patch("app.workers.tasks.enrich_ioc.delay") as enrich,
    ):
        for method, path, body in (
            ("GET", f"/incidents/{incident.id}/reports", None),
            ("POST", f"/incidents/{incident.id}/reports", {"format": "pdf", "include_ai": False}),
            ("GET", f"/reports/{report.id}", None),
            ("GET", f"/reports/{report.id}/download", None),
            ("DELETE", f"/reports/{report.id}", None),
            ("POST", f"/iocs/{ioc.id}/enrich", None),
            ("POST", f"/iocs/{ioc.id}/ai/narrative", None),
        ):
            resp = await client.request(method, f"/api/v1{path}", json=body, headers=auth_headers)
            assert resp.status_code == 404, (method, path, resp.text)
        assert not (generate.called or narrative.called or enrich.called)


async def test_own_reports_still_work(client, auth_headers, db_session, admin_user):
    user, org = admin_user
    incident, report, _ = await _incident_with_data(db_session, org, user)
    listed = await client.get(f"/api/v1/incidents/{incident.id}/reports", headers=auth_headers)
    assert [r["id"] for r in listed.json()["data"]] == [str(report.id)]
    assert (await client.get(f"/api/v1/reports/{report.id}", headers=auth_headers)).status_code == 200
    assert (await client.delete(f"/api/v1/reports/{report.id}", headers=auth_headers)).status_code == 204


@pytest.fixture
def live(db_session, monkeypatch):
    """The Socket.IO handlers with the server itself replaced."""
    @asynccontextmanager
    async def session():
        yield db_session

    sio = AsyncMock()
    sio.get_session.side_effect = lambda sid: {"incident_rooms": []}
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", session)
    monkeypatch.setattr(sio_module, "sio", sio)
    monkeypatch.setattr(sio_module, "_connections", {})
    monkeypatch.setattr(sio_module, "_set_presence", AsyncMock())
    monkeypatch.setattr(sio_module, "_get_presence", AsyncMock(return_value=[]))
    return sio


def _token(user, **kw) -> dict:
    return {"token": create_access_token(str(user.id), str(user.org_id), **kw)}


async def test_live_updates_only_for_incidents_the_user_may_view(db_session, admin_user, foreign, live):
    user, org = admin_user
    own, _, _ = await _incident_with_data(db_session, org, user)
    await sio_module.connect("sid", {}, _token(user))

    async def joins(sid, incident_id) -> bool:
        live.enter_room.reset_mock()
        # The name shown to others is the real one, whatever the browser sends
        await sio_module.handle_join_incident(sid, {"incident_id": incident_id, "user": {"full_name": "The CEO"}})
        return live.enter_room.called

    assert await joins("sid", str(own.id)) is True
    assert sio_module._set_presence.call_args.args[2]["full_name"] == user.full_name
    assert await joins("sid", str(foreign[0].id)) is False
    assert await joins("sid", "not-an-id") is False
    assert await joins("never-connected", str(own.id)) is False
    user.is_active = False
    await db_session.flush()
    assert await joins("sid", str(own.id)) is False


async def test_connecting_needs_a_valid_token_of_an_active_user(db_session, admin_user, live):
    user, _ = admin_user
    expired = _token(user, expires_at=datetime.now(UTC) - timedelta(minutes=1))
    for auth in (None, {}, {"token": "x"}, expired):
        with pytest.raises(ConnectionRefusedError):
            await sio_module.connect("sid", {}, auth)
    user.is_active = False
    await db_session.flush()
    with pytest.raises(ConnectionRefusedError):
        await sio_module.connect("sid", {}, _token(user))
    assert sio_module._connections == {}


@pytest.mark.parametrize("ended_by", ["deactivated", "signed out everywhere", "token expired"])
async def test_open_connection_ends_with_the_access(db_session, admin_user, live, ended_by):
    user, _ = admin_user
    await sio_module.connect("sid", {}, _token(user))
    await sio_module.close_ended_connections()
    live.disconnect.assert_not_called()

    if ended_by == "deactivated":
        user.is_active = False
    elif ended_by == "signed out everywhere":
        user.token_version += 1
    else:
        sio_module._connections["sid"].expires_at = 1
    await db_session.flush()
    await sio_module.close_ended_connections()
    live.disconnect.assert_awaited_once_with("sid")


async def test_new_token_keeps_the_connection_open(db_session, admin_user, live):
    user, org = admin_user
    other = User(org_id=org.id, email="o@example.com", full_name="O", role="viewer", password_hash="x")
    db_session.add(other)
    await db_session.flush()
    await sio_module.connect("sid", {}, _token(user))
    sio_module._connections["sid"].expires_at = 1
    for token in ({"token": "x"}, _token(other)):
        await sio_module.handle_auth_refresh("sid", token)
        assert sio_module._connections["sid"].expires_at == 1
    await sio_module.handle_auth_refresh("sid", _token(user))
    await sio_module.close_ended_connections()
    live.disconnect.assert_not_called()
