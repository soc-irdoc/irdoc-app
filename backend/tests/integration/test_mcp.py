"""AI assistants through MCP (Refs #209). The MCP SDK's own client connects like an
assistant does: discovery, registration, approval by a signed-in user, tools."""
import asyncio
import base64
import hashlib
import json
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
import pytest_asyncio
from fastapi import FastAPI
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.auth.oauth2 import AuthorizationCodeResult
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientMetadata
from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.limiter import limiter
from app.core.security import create_access_token, create_refresh_token
from app.mcp_server import app as mcp_app
from app.mcp_server import vendors
from app.models.ai_config import AiConfig
from app.models.audit import AuditLog
from app.models.incident import Incident
from app.models.ioc import IOC
from app.models.mcp import McpClient, McpConnection, McpToken
from app.models.organization import Organization
from app.models.report import Report
from app.models.template import ReportTemplate
from app.models.timeline import TimelineEntry
from app.models.user import User
from app.services import mcp_service

pytestmark = pytest.mark.asyncio

BASE = "http://localhost:3000"
SERVER = f"{BASE}/api/mcp"
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
CHATGPT = "https://chatgpt.com/connector/oauth/abc-123"
TEAMS = "https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect"


# ─── Setup ───────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def org(db_session):
    org = Organization(name="Corp", slug="default", settings={"mcp": {"enabled": True, "vendors": ["claude"]}})
    db_session.add(org)
    await db_session.flush()
    return org


async def _user(db_session, org, role, email=None):
    user = User(
        org_id=org.id, email=email or f"{role}@example.com", full_name=role.title(), role=role, password_hash="x",
        token_version=0,
    )
    db_session.add(user)
    await db_session.flush()
    return user


def _headers(user) -> dict:
    return {"Authorization": f"Bearer {create_access_token(str(user.id), str(user.org_id))}"}


@pytest_asyncio.fixture
async def analyst(db_session, org):
    return await _user(db_session, org, "analyst")


@pytest_asyncio.fixture
async def incident(db_session, org):
    incident = Incident(org_id=org.id, incident_ref="INC-2026-014", title="Phishing wave", notes="<p>Call &amp; check</p>")
    db_session.add(incident)
    await db_session.flush()
    db_session.add_all([
        IOC(incident_id=incident.id, ioc_type="ip", value="203.0.113.7"),
        *(TimelineEntry(
            incident_id=incident.id, entry_type="note", description=f"<p>Step {i}</p>",
            occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i),
        ) for i in range(105)),
    ])
    await db_session.flush()
    return incident


@pytest_asyncio.fixture
async def web(client, db_session, monkeypatch):
    """The assistant's way to IRDoc: an HTTP client for the MCP and OAuth endpoints."""
    lock = asyncio.Lock()

    @asynccontextmanager
    async def session():
        async with lock:
            yield db_session

    monkeypatch.setattr("app.core.database.AsyncSessionLocal", session)
    monkeypatch.setattr(settings, "BASE_URL", BASE)
    monkeypatch.setattr("app.sio.publish_ws", AsyncMock())
    application = FastAPI()
    application.state.limiter = limiter
    mcp_app.install(application)

    @asynccontextmanager
    async def connect(**kwargs):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(application), base_url=BASE, **kwargs) as http:
            yield http

    running = asyncio.Event()
    stop = asyncio.Event()

    async def serve():  # its own task: the SDK's task group must end in the task it began in
        async with mcp_app.running(application):
            running.set()
            await stop.wait()

    task = asyncio.create_task(serve())
    await running.wait()
    yield connect
    stop.set()
    await task


def _session(user, **change) -> dict:
    """The browser's session cookie, as a sign-in leaves it."""
    now = datetime.now(UTC)
    claims = {"expires_at": now + timedelta(hours=1), "auth_time": now, "token_version": user.token_version, **change}
    return {"refresh_token": create_refresh_token(str(user.id), str(user.org_id), **claims)}


async def _approve(client, user, authorize_location: str, cookies=None, **decision):
    """What the approval page does."""
    page, _, token = authorize_location.partition("#request=")
    assert page == f"{BASE}/connect-assistant"
    client.cookies.clear()
    for name, value in (_session(user) if cookies is None else cookies).items():
        client.cookies.set(name, value)
    return await client.post(
        "/api/v1/mcp/authorize", json={"request": token, "approve": True, "allow_write": True, **decision}, headers=_headers(user),
    )


class Storage:
    tokens = info = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.info

    async def set_client_info(self, info):
        self.info = info


@asynccontextmanager
async def assistant(web, client, user, storage=None, **decision):
    """A connected MCP client, acting for `user`."""
    answer = {}

    async def redirect(url):
        async with web() as browser:
            page = await browser.get(url, follow_redirects=False)
        approved = await _approve(client, user, page.headers["location"], **decision)
        answer.update({k: v[0] for k, v in parse_qs(urlsplit(approved.json()["data"]["redirect_to"]).query).items()})

    async def callback():
        return AuthorizationCodeResult(code=answer["code"], state=answer["state"])

    auth = OAuthClientProvider(
        SERVER, OAuthClientMetadata(redirect_uris=[CLAUDE], client_name="Claude", token_endpoint_auth_method="none"),
        storage or Storage(), redirect, callback,
    )
    async with web(auth=auth) as http, Client(streamable_http_client(SERVER, http_client=http)) as mcp:
        yield mcp


async def _call(mcp, tool, **arguments):
    result = await mcp.call_tool(tool, arguments)
    text = result.content[0].text
    return (not result.is_error), text


async def _data(mcp, tool, **arguments):
    ok, text = await _call(mcp, tool, **arguments)
    assert ok, text
    return json.loads(text)


# ─── An assistant at work ────────────────────────────────────────────────────

async def test_assistant_reads_an_incident_and_saves_what_it_wrote(web, client, db_session, org, analyst, incident):
    db_session.add(AiConfig(org_id=org.id, custom_prompts={
        "legal": {"format": "text", "text": "WRITE FOR OUR LAWYERS", "updated_at": "2026-01-01T00:00:00+00:00"},
    }))
    await db_session.flush()
    async with assistant(web, client, analyst) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert set(tools) == {
            "search_incidents", "get_incident", "get_writing_instructions", "list_report_templates", "save_ai_draft",
            "create_ai_report",
        }
        assert [n for n, t in tools.items() if not t.annotations.read_only_hint] == ["save_ai_draft", "create_ai_report"]

        found = await _data(mcp, "search_incidents", query="phish")
        assert [i["reference"] for i in found["incidents"]] == ["INC-2026-014"]
        read = await _data(mcp, "get_incident", incident="inc-2026-014")
        assert (read["title"], read["notes"], read["iocs"][0]["value"]) == ("Phishing wave", "Call & check", "203.0.113.7")
        assert (read["timeline_total"], len(read["timeline"]), read["timeline"][0]["text"]) == (105, 100, "Step 0")
        rest = await _data(mcp, "get_incident", incident=str(incident.id), timeline_offset=100)
        assert [e["text"] for e in rest["timeline"]] == [f"Step {i}" for i in range(100, 105)]

        _, instructions = await _call(mcp, "get_writing_instructions", kind="legal")
        assert instructions.startswith("WRITE FOR OUR LAWYERS") and "ONLY the evidence" in instructions
        prompt = await mcp.get_prompt("legal_report", {"incident": "INC-2026-014"})
        assert "WRITE FOR OUR LAWYERS" in prompt.messages[0].content.text

        await _data(mcp, "save_ai_draft", incident="INC-2026-014", kind="summary", text=" It was phishing — contained. ")
        hidden = ReportTemplate(org_id=org.id, name="Old", destination="legal", schema_json=[], is_hidden=True)
        db_session.add(hidden)
        await db_session.flush()
        ok, text = await _call(mcp, "create_ai_report", incident="INC-2026-014", text="x", template_id=str(hidden.id))
        assert not ok and "Unknown template" in text
        with patch("app.services.report_service.generate_report.delay") as generate:
            await _data(mcp, "create_ai_report", incident="INC-2026-014", text="The report.")
            assert generate.call_args.args[1] is False  # no AI provider is asked

    await db_session.refresh(incident)
    assert incident.ai_summary == "It was phishing - contained."
    assert incident.notes == "<p>Call &amp; check</p>"
    report = (await db_session.execute(select(Report))).scalar_one()
    assert (report.is_ai_assisted, report.ai_raw_content, report.generated_by) == (True, "The report.", analyst.id)
    logged = (await db_session.execute(select(AuditLog).where(AuditLog.action.like("mcp.%")).order_by(AuditLog.id))).scalars().all()
    assert logged[0].action == "mcp.connected"
    assert [e.diff["tool"] for e in logged[1:]] == [
        "search_incidents", "get_incident", "get_incident", "get_writing_instructions", "save_ai_draft", "create_ai_report",
    ]
    assert {(e.user_id, e.diff["assistant"]) for e in logged[1:]} == {(analyst.id, "claude")}


async def test_role_and_approval_limit_saving(web, client, db_session, org, analyst, incident):
    viewer = await _user(db_session, org, "viewer")
    for user, decision in ((viewer, {}), (analyst, {"allow_write": False})):
        async with assistant(web, client, user, **decision) as mcp:
            assert (await _data(mcp, "get_incident", incident="INC-2026-014"))["title"] == "Phishing wave"
            for tool, arguments in (("save_ai_draft", {"kind": "summary"}), ("create_ai_report", {})):
                ok, text = await _call(mcp, tool, incident="INC-2026-014", text="x", **arguments)
                assert not ok and "only allowed reading" in text

    # A lower role counts at once, whatever was approved before
    async with assistant(web, client, analyst) as mcp:
        analyst.role = "viewer"
        await db_session.flush()
        ok, text = await _call(mcp, "save_ai_draft", incident="INC-2026-014", kind="summary", text="x")
        assert not ok and "role" in text
    await db_session.refresh(incident)
    assert incident.ai_summary is None


async def test_other_orgs_do_not_exist_for_the_assistant(web, client, db_session, analyst, incident):
    other = Organization(name="Other", slug="other")
    db_session.add(other)
    await db_session.flush()
    secret = Incident(org_id=other.id, incident_ref="INC-OTHER-1", title="Phishing secret")
    db_session.add(secret)
    await db_session.flush()
    async with assistant(web, client, analyst) as mcp:
        assert (await _data(mcp, "search_incidents"))["total"] == 1
        for name in ("INC-OTHER-1", str(secret.id), "INC-%", "nope"):
            for tool, arguments in (
                ("get_incident", {}), ("save_ai_draft", {"kind": "summary", "text": "x"}), ("create_ai_report", {"text": "x"}),
            ):
                ok, text = await _call(mcp, tool, incident=name, **arguments)
                assert not ok and "There is no incident" in text


@pytest.mark.parametrize("ended_by", [
    "deactivated", "signed out everywhere", "revoked by the user", "revoked by an admin", "assistant no longer allowed", "expired",
])
async def test_access_ends_at_once(web, client, db_session, org, analyst, incident, ended_by):
    admin = await _user(db_session, org, "admin")
    storage = Storage()
    async with assistant(web, client, analyst, storage) as mcp:
        await _data(mcp, "search_incidents")
    connection = (await db_session.execute(select(McpConnection))).scalar_one()

    if ended_by == "deactivated":
        resp = await client.put(f"/api/v1/users/{analyst.id}/deactivate", headers=_headers(admin))
        assert resp.status_code == 200
        # and reactivating doesn't bring it back
        analyst.is_active = True
    elif ended_by == "signed out everywhere":
        analyst.token_version += 1
    elif ended_by == "expired":
        connection.expires_at = datetime.now(UTC)
    elif ended_by == "assistant no longer allowed":
        resp = await client.put("/api/v1/admin/mcp", json={"enabled": True, "vendors": ["chatgpt"]}, headers=_headers(admin))
        assert resp.status_code == 200
        # Allowing it again doesn't bring the connection back
        org.settings = {**org.settings, "mcp": {"enabled": True, "vendors": ["claude"]}}
    else:
        path, user = ("/mcp", analyst) if ended_by == "revoked by the user" else ("/admin/mcp", admin)
        resp = await client.delete(f"/api/v1{path}/connections/{connection.id}", headers=_headers(user))
        assert resp.status_code == 204
    await db_session.flush()

    async with web() as http:
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        accept = {"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {storage.tokens.access_token}"}
        assert (await http.post("/api/mcp", json=call, headers=accept)).status_code == 401
        refreshed = await http.post("/api/mcp/oauth/token", data={
            "grant_type": "refresh_token", "refresh_token": storage.tokens.refresh_token, "client_id": storage.info.client_id,
        })
        assert refreshed.status_code == 400
        assert refreshed.json()["error"] == "invalid_grant"


# ─── OAuth, step by step ─────────────────────────────────────────────────────

class Flow:
    """The requests an assistant sends, to change them one at a time."""

    def __init__(self, http, client, user):
        self.http, self.client, self.user = http, client, user
        self.verifier = secrets.token_urlsafe(48)
        self.challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip("=")

    async def register(self, *uris, **metadata):
        return await self.http.post("/api/mcp/oauth/register", json={
            "redirect_uris": list(uris or (CLAUDE,)), "client_name": "Claude", "token_endpoint_auth_method": "none", **metadata,
        })

    async def authorize(self, client_id, **change):
        params = {
            "response_type": "code", "client_id": client_id, "redirect_uri": CLAUDE, "code_challenge": self.challenge,
            "code_challenge_method": "S256", "state": "st&te", "resource": SERVER, **change,
        }
        return await self.http.get("/api/mcp/oauth/authorize", params={k: v for k, v in params.items() if v is not None})

    async def code(self, client_id, **change) -> str:
        page = await self.authorize(client_id, **change)
        approved = await _approve(self.client, self.user, page.headers["location"])
        query = parse_qs(urlsplit(approved.json()["data"]["redirect_to"]).query)
        assert query["state"] == ["st&te"]
        return query["code"][0]

    async def token(self, client_id, code, headers=None, **change):
        data = {
            "grant_type": "authorization_code", "code": code, "client_id": client_id, "redirect_uri": CLAUDE,
            "code_verifier": self.verifier, **change,
        }
        return await self.http.post("/api/mcp/oauth/token", data={k: v for k, v in data.items() if v is not None}, headers=headers)

    async def refresh(self, client_id, token, **change):
        return await self.http.post("/api/mcp/oauth/token", data={
            "grant_type": "refresh_token", "refresh_token": token, "client_id": client_id, **change,
        })


@pytest_asyncio.fixture
async def flow(web, client, analyst):
    async with web() as http:
        yield Flow(http, client, analyst)


async def test_discovery(flow):
    unauthorized = await flow.http.post("/api/mcp", json={})
    assert unauthorized.status_code == 401
    metadata_url = f"{BASE}/.well-known/oauth-protected-resource/api/mcp"
    assert f'resource_metadata="{metadata_url}"' in unauthorized.headers["www-authenticate"]
    resource = (await flow.http.get(metadata_url)).json()
    assert resource["resource"] == SERVER
    issuer = resource["authorization_servers"][0]
    for path in (
        "/.well-known/oauth-authorization-server/api/mcp/oauth", "/.well-known/openid-configuration/api/mcp/oauth",
        "/api/mcp/oauth/.well-known/openid-configuration",
    ):
        server = (await flow.http.get(path)).json()
        assert server["issuer"] == issuer
        assert server["code_challenge_methods_supported"] == ["S256"]
        assert "offline_access" in server["scopes_supported"]


@pytest.mark.parametrize("uris", [
    [CHATGPT],  # not allowed by the admin
    ["https://evil.example/api/mcp/auth_callback"],
    ["https://claude.ai.evil.example/api/mcp/auth_callback"],
    ["https://claude.ai@evil.example/api/mcp/auth_callback"],
    ["https://claude.ai/api/mcp/auth_callback?next=https://evil.example"],
    ["https://claude.ai/api/mcp/auth_callback/../../redirect"],
    ["http://claude.ai/api/mcp/auth_callback"],
    ["http://localhost:3000/callback"],
    [CLAUDE, "https://evil.example/"],
    ["javascript:alert(1)"],
])
async def test_only_allowed_assistants_can_register(flow, db_session, uris):
    assert (await flow.register(*uris)).status_code == 400
    assert (await db_session.execute(select(func.count()).select_from(McpClient))).scalar() == 0


async def test_vendors_by_address():
    for uri, vendor in (
        (CLAUDE, "claude"), ("https://claude.com/api/mcp/auth_callback", "claude"), (CHATGPT, "chatgpt"),
        ("https://chatgpt.com/connector_platform_oauth_redirect", "chatgpt"), (TEAMS, "copilot"),
        ("http://localhost:3118/callback", "local"), ("http://127.0.0.1/callback", "local"),
        ("http://localhost.evil.example/callback", None), ("http://localhost:1@evil.example/", None),
        ("https://chatgpt.com/connector/oauth/", None), ("https://chatgpt.com/connector/oauth/a/b", None),
    ):
        assert vendors.vendor_of([uri]) == vendor, uri
    assert vendors.vendor_of([CLAUDE, CHATGPT]) is None
    assert vendors.vendor_of([]) is None


async def test_authorize_refuses(flow):
    client_id = (await flow.register()).json()["client_id"]
    # Unknown client or address: an error page, never a redirect
    for change in ({"client_id": "nope"}, {"redirect_uri": "https://evil.example/"}):
        resp = await flow.authorize(**{"client_id": client_id, **change})
        assert resp.status_code == 400
    # Everything else goes back to the assistant
    for change, error in (
        ({"code_challenge": None}, "invalid_request"), ({"code_challenge": "short"}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"), ({"response_type": "token"}, "unsupported_response_type"),
        ({"resource": "https://other.example/mcp"}, "invalid_target"), ({"scope": "admin"}, "invalid_scope"),
    ):
        resp = await flow.authorize(client_id, **change)
        assert resp.headers["location"].startswith(f"{CLAUDE}?"), change
        assert parse_qs(urlsplit(resp.headers["location"]).query)["error"] == [error]


async def test_approval_page(flow, client, db_session, org, analyst):
    client_id = (await flow.register(client_name="Totally Claude")).json()["client_id"]
    location = (await flow.authorize(client_id)).headers["location"]
    request = {"request": location.split("#request=")[1]}
    assert (await client.post("/api/v1/mcp/authorize/details", json=request)).status_code == 401
    details = (await client.post("/api/v1/mcp/authorize/details", json=request, headers=_headers(analyst))).json()["data"]
    assert details == {
        "vendor": "claude", "assistant": "Claude", "client_name": "Totally Claude", "host": "claude.ai", "can_write": True, "days": 30,
    }
    denied = await _approve(client, analyst, location, approve=False)
    assert denied.json()["data"]["redirect_to"] == f"{CLAUDE}?error=access_denied&state=st%26te"
    assert (await db_session.execute(select(func.count()).select_from(McpConnection))).scalar() == 0

    # Other tokens of IRDoc are not approval requests, and the other way round
    access = create_access_token(str(analyst.id), str(org.id))
    assert (await client.post("/api/v1/mcp/authorize", json={"request": access, "approve": True}, headers=_headers(analyst))).status_code == 400
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {request['request']}"})).status_code == 401
    # No longer allowed while the page was open
    org.settings = {"mcp": {"enabled": False, "vendors": ["claude"]}}
    await db_session.flush()
    assert (await _approve(client, analyst, location)).status_code == 400


async def test_approving_needs_the_browsers_session(flow, client, db_session, org, analyst):
    """A stolen access token outlives "sign out everywhere" by 15 minutes. It must
    not become a 30-day connection."""
    colleague = await _user(db_session, org, "admin", "colleague@example.com")
    client_id = (await flow.register()).json()["client_id"]
    location = (await flow.authorize(client_id)).headers["location"]
    expired = datetime.now(UTC) - timedelta(hours=13)
    for cookies in (
        {}, {"refresh_token": "x"}, _session(colleague), _session(analyst, token_version=analyst.token_version - 1),
        _session(analyst, auth_time=expired),
    ):
        resp = await _approve(client, analyst, location, cookies=cookies)
        assert resp.status_code == 401, cookies
        assert "Sign in again" in resp.json()["detail"]
    analyst.mfa_enabled = True
    await db_session.flush()
    assert (await _approve(client, analyst, location)).status_code == 401
    assert (await _approve(client, analyst, location, cookies=_session(analyst, mfa_verified=True))).status_code == 200
    assert (await db_session.execute(select(func.count()).select_from(McpConnection))).scalar() == 1


async def test_code_works_once_and_only_for_its_request(flow, db_session):
    client_id = (await flow.register()).json()["client_id"]
    other_id = (await flow.register()).json()["client_id"]
    code = await flow.code(client_id)
    assert (await db_session.execute(select(McpToken).where(McpToken.token_hash == code))).first() is None  # only its hash
    for change in (
        {"code_verifier": "wrong"}, {"redirect_uri": "https://claude.com/api/mcp/auth_callback"}, {"client_id": other_id}, {"code": "x"},
    ):
        assert (await flow.token(**{"client_id": client_id, "code": code, **change})).status_code == 400, change
    tokens = await flow.token(client_id, code)
    assert tokens.status_code == 200
    assert tokens.json()["scope"] == "incidents.read incidents.write"
    # Presented again: somebody else has it, so the connection ends
    assert (await flow.token(client_id, code)).status_code == 400
    assert (await db_session.execute(select(func.count()).select_from(McpConnection))).scalar() == 0


async def test_expired_code(flow, db_session):
    client_id = (await flow.register()).json()["client_id"]
    code = await flow.code(client_id)
    await db_session.execute(update(McpToken).values(expires_at=datetime.now(UTC)))
    assert (await flow.token(client_id, code)).json()["error"] == "invalid_grant"


async def test_refresh_tokens_rotate_and_a_stolen_one_ends_the_connection(flow, db_session):
    client_id = (await flow.register()).json()["client_id"]
    first = (await flow.token(client_id, await flow.code(client_id))).json()
    other_id = (await flow.register()).json()["client_id"]
    assert (await flow.refresh(other_id, first["refresh_token"])).status_code == 400
    assert (await flow.refresh(client_id, first["access_token"])).status_code == 400
    second = (await flow.refresh(client_id, first["refresh_token"])).json()
    assert second["refresh_token"] != first["refresh_token"]
    # The answer got lost and the assistant asks again right away
    third = await flow.refresh(client_id, first["refresh_token"])
    assert third.status_code == 200
    # That leaves one chain: the second token is now an old one
    second_again = await flow.refresh(client_id, second["refresh_token"])
    assert second_again.status_code == 200  # still within the grace period
    second = second_again.json()
    # Fewer rights on request, never more
    read_only = await flow.refresh(client_id, second["refresh_token"], scope="incidents.read")
    assert read_only.json()["scope"] == "incidents.read"

    await db_session.execute(update(McpToken).where(McpToken.used_at.is_not(None)).values(used_at=datetime.now(UTC) - timedelta(minutes=5)))
    db_session.expire_all()
    assert (await flow.refresh(client_id, first["refresh_token"])).status_code == 400
    assert (await flow.refresh(client_id, read_only.json()["refresh_token"])).status_code == 400
    assert (await db_session.execute(select(func.count()).select_from(McpConnection))).scalar() == 0


async def test_assistant_can_revoke_its_access(flow, db_session):
    client_id = (await flow.register(token_endpoint_auth_method="client_secret_post")).json()
    secret, client_id = client_id["client_secret"], client_id["client_id"]
    tokens = (await flow.token(client_id, await flow.code(client_id), client_secret=secret)).json()
    revoked = await flow.http.post("/api/mcp/oauth/revoke", data={
        "token": tokens["refresh_token"], "client_id": client_id, "client_secret": secret,
    })
    assert revoked.status_code == 200
    assert (await db_session.execute(select(func.count()).select_from(McpConnection))).scalar() == 0


async def test_client_created_by_an_admin(flow, client, db_session, org, analyst):
    admin = await _user(db_session, org, "admin")
    org.settings = {"mcp": {"enabled": True, "vendors": ["copilot"]}}
    await db_session.flush()

    async def create(user=admin, **change):
        return await client.post("/api/v1/admin/mcp/clients", json={"name": "Copilot", "redirect_uri": TEAMS, **change}, headers=_headers(user))

    assert (await create(analyst)).status_code == 403
    for uri in ("http://teams.microsoft.com/x", "javascript:alert(1)", "https://a@b.example/x", "x", "https://a.example/#x"):
        assert (await create(redirect_uri=uri)).status_code == 422, uri
    created = (await create()).json()["data"]
    client_id, secret = created["client_id"], created["client_secret"]
    stored = (await db_session.execute(select(McpClient))).scalar_one()
    assert secret not in stored.secret_encrypted
    shown = await client.get("/api/v1/admin/mcp", headers=_headers(admin))
    assert shown.json()["data"]["clients"][0]["client_id"] == client_id
    assert secret not in shown.text

    # The secret is needed, in the form or in the header. Copilot sends no resource.
    basic = {"Authorization": "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()}
    bad = {"Authorization": "Basic " + base64.b64encode(f"{client_id}:wrong".encode()).decode()}
    code = await flow.code(client_id, redirect_uri=TEAMS, resource=None)
    assert (await flow.token(client_id, code, redirect_uri=TEAMS)).status_code == 401
    assert (await flow.token(client_id, code, redirect_uri=TEAMS, headers=bad)).status_code == 401
    assert (await flow.token(None, code, redirect_uri=TEAMS, headers=basic)).status_code == 200
    code = await flow.code(client_id, redirect_uri=TEAMS, resource=None)
    assert (await flow.token(client_id, code, redirect_uri=TEAMS, client_secret=secret)).status_code == 200

    connections = (await client.get("/api/v1/admin/mcp", headers=_headers(admin))).json()["data"]["connections"]
    assert [(c["assistant"], c["user_email"]) for c in connections] == [("Microsoft Copilot", analyst.email)]  # the new one replaced the first
    assert (await client.delete(f"/api/v1/admin/mcp/clients/{client_id}", headers=_headers(admin))).status_code == 204
    assert (await db_session.execute(select(func.count()).select_from(McpConnection))).scalar() == 0


async def test_users_see_and_end_only_their_own_connections(flow, client, db_session, org, analyst):
    client_id = (await flow.register()).json()["client_id"]
    await flow.code(client_id)  # approved, but the assistant never came back
    assert (await client.get("/api/v1/mcp/connections", headers=_headers(analyst))).json()["data"] == []
    await flow.token(client_id, await flow.code(client_id))
    mine = (await client.get("/api/v1/mcp/connections", headers=_headers(analyst))).json()["data"]
    assert [c["assistant"] for c in mine] == ["Claude"]
    colleague = await _user(db_session, org, "viewer")
    assert (await client.get("/api/v1/mcp/connections", headers=_headers(colleague))).json()["data"] == []
    url = f"/api/v1/mcp/connections/{mine[0]['id']}"
    assert (await client.delete(url, headers=_headers(colleague))).status_code == 404
    assert (await client.delete(url, headers=_headers(analyst))).status_code == 204


# ─── Switching it on and off ─────────────────────────────────────────────────

async def test_off_by_default(flow, db_session, org):
    org.settings = {}
    await db_session.flush()
    for method, path in (
        ("POST", "/api/mcp"), ("GET", "/.well-known/oauth-protected-resource/api/mcp"), ("POST", "/api/mcp/oauth/register"),
        ("GET", "/.well-known/oauth-authorization-server/api/mcp/oauth"), ("GET", "/api/mcp/oauth/authorize"),
        ("POST", "/api/mcp/oauth/token"),
    ):
        assert (await flow.http.request(method, path, json={} if method == "POST" else None)).status_code == 404, path


async def test_admin_settings(client, db_session, org, analyst, monkeypatch):
    monkeypatch.setattr(settings, "BASE_URL", "https://irdoc.example.com")
    admin = await _user(db_session, org, "admin")

    async def save(user=admin, **data):
        return await client.put("/api/v1/admin/mcp", json=data, headers=_headers(user))

    assert (await save(analyst, enabled=True, vendors=["claude"])).status_code == 403
    assert (await client.get("/api/v1/admin/mcp", headers=_headers(analyst))).status_code == 403
    assert (await save(enabled=True, vendors=[])).status_code == 422
    assert (await save(enabled=True, vendors=["skynet"])).status_code == 422
    org.settings = {"mfa_required": True}
    await db_session.flush()
    data = (await save(enabled=True, vendors=["claude", "local"])).json()["data"]
    assert (data["enabled"], data["vendors"], data["server_url"]) == (True, ["claude", "local"], "https://irdoc.example.com/api/mcp")
    assert (data["connection_days"], data["allow_write"]) == (30, True)
    await db_session.refresh(org)
    assert org.settings["mfa_required"] is True

    for days in (0, 91):
        assert (await save(enabled=True, vendors=["claude"], connection_days=days)).status_code == 422
    data = (await save(enabled=True, vendors=["claude"], connection_days=7, allow_write=False)).json()["data"]
    assert (data["connection_days"], data["allow_write"]) == (7, False)
    # Left out: kept as they are
    data = (await save(enabled=True, vendors=["claude"])).json()["data"]
    assert (data["connection_days"], data["allow_write"]) == (7, False)

    monkeypatch.setattr(settings, "BASE_URL", "http://irdoc.example.com")
    assert "HTTPS" in (await save(enabled=True, vendors=["claude"])).json()["detail"]
    assert (await save(enabled=False, vendors=["claude"])).status_code == 200


async def test_connection_lifetime_follows_the_admin_setting(flow, client, db_session, org, analyst):
    client_id = (await flow.register()).json()["client_id"]
    await flow.token(client_id, await flow.code(client_id))
    first = (await db_session.execute(select(McpConnection))).scalar_one()
    # created_at is when the transaction began, a moment before
    assert timedelta(days=30) <= first.expires_at - first.created_at < timedelta(days=30, minutes=1)

    org.settings = {"mcp": {**org.settings["mcp"], "connection_days": 1}}
    await db_session.flush()
    location = (await flow.authorize(client_id)).headers["location"]
    details = await client.post(
        "/api/v1/mcp/authorize/details", json={"request": location.split("#request=")[1]}, headers=_headers(analyst),
    )
    assert details.json()["data"]["days"] == 1
    await flow.token(client_id, await flow.code(client_id))
    second = (await db_session.execute(select(McpConnection))).scalar_one()  # replaced the first one
    assert timedelta(days=1) <= second.expires_at - second.created_at < timedelta(days=1, minutes=1)


async def test_a_shorter_lifetime_also_shortens_existing_connections(flow, client, db_session, org, monkeypatch):
    client_id = (await flow.register()).json()["client_id"]
    await flow.token(client_id, await flow.code(client_id))
    monkeypatch.setattr(settings, "BASE_URL", "https://irdoc.example.com")  # to save it switched on
    admin = await _user(db_session, org, "admin")
    saved = await client.put(
        "/api/v1/admin/mcp", json={"enabled": True, "vendors": ["claude"], "connection_days": 2}, headers=_headers(admin),
    )
    assert saved.status_code == 200
    connection = (await db_session.execute(select(McpConnection))).scalar_one()
    await db_session.refresh(connection)
    assert connection.expires_at - connection.created_at == timedelta(days=2)


async def test_admin_can_make_assistants_read_only(web, client, db_session, org, analyst, incident):
    async with assistant(web, client, analyst) as mcp:
        org.settings = {"mcp": {**org.settings["mcp"], "allow_write": False}}
        await db_session.flush()
        # Also for a connection that was allowed to save
        assert (await _data(mcp, "get_incident", incident="INC-2026-014"))["title"] == "Phishing wave"
        for tool, arguments in (("save_ai_draft", {"kind": "summary"}), ("create_ai_report", {})):
            ok, text = await _call(mcp, tool, incident="INC-2026-014", text="x", **arguments)
            assert not ok and "admin" in text
    await db_session.refresh(incident)
    assert incident.ai_summary is None
    assert [c["can_write"] for c in await mcp_service.list_connections(db_session, org.id)] == [False]


async def test_read_only_assistants_are_not_offered_saving(flow, client, db_session, org, analyst):
    org.settings = {"mcp": {**org.settings["mcp"], "allow_write": False}}
    await db_session.flush()
    client_id = (await flow.register()).json()["client_id"]
    location = (await flow.authorize(client_id)).headers["location"]
    details = await client.post(
        "/api/v1/mcp/authorize/details", json={"request": location.split("#request=")[1]}, headers=_headers(analyst),
    )
    assert details.json()["data"]["can_write"] is False
    await flow.token(client_id, await flow.code(client_id))  # asks for saving
    connection = (await db_session.execute(select(McpConnection))).scalar_one()
    assert connection.scopes == ["incidents.read"]


async def test_too_large_requests(flow):
    assert (await flow.register(client_name="x" * 70_000)).status_code == 413


async def test_assistants_that_were_never_approved_are_cleaned_up(flow, db_session):
    old = (await flow.register()).json()["client_id"]
    used = (await flow.register()).json()["client_id"]
    await flow.token(used, await flow.code(used))
    await db_session.execute(update(McpClient).values(created_at=datetime.now(UTC) - timedelta(days=2)))
    new = (await flow.register()).json()["client_id"]
    left = set((await db_session.execute(select(McpClient.client_id))).scalars())
    assert left == {used, new} and old not in left
