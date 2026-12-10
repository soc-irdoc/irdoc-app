"""AI providers, the admin configuration and customizable prompts (Refs #207, #208, #212).

The real SDKs run; only the network below them is replaced. So every request that
would leave IRDoc is recorded, whichever library sends it."""
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import httpx2
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.config import settings
from app.models.ai_config import AiConfig
from app.models.audit import AuditLog
from app.models.incident import Incident
from app.models.ioc import IOC
from app.models.report import Report
from app.models.template import ReportTemplate
from app.services import ai_prompts, ai_service
from app.workers import tasks

pytestmark = pytest.mark.asyncio

FOUNDRY = "https://corp-ai.openai.azure.com"
HOSTS = {
    "anthropic": "api.anthropic.com", "openai": "api.openai.com",
    "foundry": "corp-ai.openai.azure.com", "ollama": "ollama",
}


def _claude(text="Written by AI.", **change):
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "stop_reason": "end_turn",
        "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
        "content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": text}], **change,
    }


def _openai(text="Written by AI.", **change):
    content = [{"type": "output_text", "text": text, "annotations": []}]
    return {
        "id": "resp_1", "object": "response", "created_at": 1, "model": "m", "status": "completed",
        "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "output": [{"id": "m1", "type": "message", "role": "assistant", "status": "completed", "content": content}], **change,
    }


class Network:
    """Answers like the providers do, and remembers what was asked."""

    def __init__(self):
        self.requests: list[SimpleNamespace] = []
        self.status = 200
        self.answers = {
            "/v1/messages": _claude(), "/v1/responses": _openai(), "/openai/v1/responses": _openai(),
            "/api/generate": {"response": "Written by AI.", "done_reason": "stop"},
            "/api/tags": {"models": [{"name": "llama3.2:latest"}]},
        }

    def answer(self, request):
        body = request.content
        self.requests.append(SimpleNamespace(
            host=request.url.host, path=request.url.path, headers=request.headers,
            json=json.loads(body) if body else None,
        ))
        if self.status != 200:
            return self.status, {"error": {"type": "x", "message": "key sk-secret is wrong"}}
        if request.url.path == "/v1/models":
            ids = ["claude-opus-5-5"] if "anthropic" in request.url.host else [
                "gpt-6.2-sol", "gpt-image-2", "text-embedding-4", "o5", "gpt-realtime-2",
            ]
            return 200, {"object": "list", "has_more": False, "first_id": None, "last_id": None, "data": [
                {"id": i, "object": "model", "created": 1, "owned_by": "x", "type": "model", "display_name": i,
                 "created_at": "2026-01-01T00:00:00Z"} for i in ids
            ]}
        return 200, self.answers[request.url.path]

    @property
    def last(self):
        return self.requests[-1]


@pytest.fixture
def network(monkeypatch):
    net = Network()
    for lib in (httpx, httpx2):
        async def handle(self, request, lib=lib):
            await request.aread()
            status, body = net.answer(request)
            return lib.Response(status, json=body, request=request)

        monkeypatch.setattr(lib.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(ai_service.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("172.20.0.5", port))])
    monkeypatch.setattr(ai_service, "_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    return net


def _form(provider="anthropic", **change) -> dict:
    return {
        "is_enabled": True, "provider": provider, "model_name": "llama3.2" if provider == "ollama" else "claude-opus-5-5",
        "api_key": None if provider == "ollama" else "sk-secret", "endpoint_url": FOUNDRY if provider == "foundry" else None,
        "ollama_base_url": "http://ollama:11434", "debounce_seconds": 600, "max_timeline_events": 20, **change,
    }


@pytest_asyncio.fixture
async def save(client, auth_headers):
    async def _save(provider="anthropic", **change):
        return await client.put("/api/v1/admin/ai", json=_form(provider, **change), headers=auth_headers)
    return _save


@pytest_asyncio.fixture
async def incident(client, auth_headers, db_session):
    resp = await client.post(
        "/api/v1/incidents", json={"source": "other", "title": "Phishing wave", "severity": "high"}, headers=auth_headers,
    )
    return (await db_session.execute(select(Incident).where(Incident.id == resp.json()["data"]["id"]))).scalar_one()


@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(tasks, "_emit_ws", lambda incident_id, event, data: seen.append((event, data)))
    return seen


def _factory(db_session):
    @asynccontextmanager
    async def factory():
        yield db_session
    return factory


async def _generate(db_session, incident, feature="summary"):
    return await tasks._generate_incident_text(str(incident.id), None, feature, _factory(db_session))


async def _narrative(db_session, incident, template=None, **change):
    """What generate_report asks the AI for."""
    report = Report(**{
        "incident_id": incident.id, "report_type": "pdf", "status": "generating", "is_ai_assisted": True,
        "version_number": 1, "classification": "internal", "generated_by": incident.created_by,
        "report_template_id": template.id if template else None, **change,
    })
    db_session.add(report)
    await db_session.flush()
    await db_session.refresh(report)
    payload = SimpleNamespace(
        incident=incident, entries=[], iocs=[], iocs_by_status={}, ioc_count=0, severity_label="High", duration_str="1h",
        status_label="Open", disposition_label=None, source_label=None, task_completion_pct=0,
    )
    report.ai_raw_content = await tasks._report_narrative(db_session, report, payload)
    report.status = "ready"
    await db_session.flush()
    return report


def _system(request) -> str:
    return request.json.get("system") or request.json["instructions"]


# ─── Only the selected provider (#208) ───────────────────────────────────────

@pytest.mark.parametrize("provider", list(HOSTS))
async def test_every_feature_uses_only_the_selected_provider(
    db_session, incident, save, network, events, monkeypatch, provider,
):
    # Keys for the others are on the server, and must not matter
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-env")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-env")
    assert (await save(provider)).status_code == 200

    assert await _generate(db_session, incident, "summary") == "Written by AI."
    assert await _generate(db_session, incident, "recommendations") == "Written by AI."
    assert (await _narrative(db_session, incident)).ai_raw_content == "Written by AI."
    ioc = IOC(incident_id=incident.id, ioc_type="ip", value="203.0.113.7", enrichment={"vt": 3})
    db_session.add(ioc)
    await db_session.flush()
    await tasks._generate_ioc_narrative(str(ioc.id), None, _factory(db_session))

    assert len(network.requests) == 4
    assert {r.host for r in network.requests} == {HOSTS[provider]}
    assert all("sk-env" not in str(r.headers) for r in network.requests)
    assert ioc.enrichment == {"vt": 3, "ai_narrative": "Written by AI."}
    await db_session.refresh(incident)
    assert incident.ai_summary == incident.ai_recommendations == "Written by AI."
    logged = (await db_session.execute(select(AuditLog.diff).where(AuditLog.action == "ai.requested"))).scalars().all()
    assert [d["feature"] for d in logged] == ["summary", "recommendations", "report", "ioc_narrative"]
    assert {d["provider"] for d in logged} == {provider}


async def test_nothing_is_sent_while_ai_is_disabled(
    client, auth_headers, db_session, incident, save, network, events, monkeypatch,
):
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-env")
    assert await _generate(db_session, incident) is None
    assert (await save(is_enabled=False)).status_code == 200
    assert await _generate(db_session, incident) is None
    assert [e for e, _ in events] == ["ai:summary_failed"] * 2
    with pytest.raises(ai_service.AIError, match="disabled"):
        await _narrative(db_session, incident)
    resp = await client.post(
        f"/api/v1/incidents/{incident.id}/reports", json={"format": "pdf", "include_ai": True}, headers=auth_headers,
    )
    assert resp.status_code in (404, 409), resp.text
    assert network.requests == []


# ─── Requests and answers ────────────────────────────────────────────────────

async def _complete(provider="anthropic", model="claude-opus-5-5"):
    return await ai_service.build_provider(
        provider, model=model, api_key="sk-secret", endpoint_url=FOUNDRY, ollama_base_url="http://ollama:11434",
    ).complete("SYSTEM", "USER")


async def test_claude_request(network):
    assert await _complete() == "Written by AI."
    assert network.last.json["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in network.last.headers["anthropic-beta"]
    assert network.last.json["system"].startswith("SYSTEM")
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(network.last.json)
    await _complete(model="claude-haiku-5-5")
    assert "fallbacks" not in network.last.json


@pytest.mark.parametrize(("provider", "path"), [("openai", "/v1/responses"), ("foundry", "/openai/v1/responses")])
async def test_openai_and_foundry_do_not_store_the_request(network, provider, path):
    assert await _complete(provider, "my-model") == "Written by AI."
    assert (network.last.host, network.last.path) == (HOSTS[provider], path)
    assert network.last.json["store"] is False
    assert network.last.json["model"] == "my-model"


async def test_environment_does_not_redirect_the_request(network, monkeypatch):
    for name in ("ANTHROPIC_BASE_URL", "OPENAI_BASE_URL"):
        monkeypatch.setenv(name, "https://elsewhere.example")
    await _complete("anthropic")
    await _complete("openai")
    assert [r.host for r in network.requests] == ["api.anthropic.com", "api.openai.com"]


async def test_ollama_gets_enough_context_for_the_whole_prompt(network):
    await _complete("ollama", "llama3.2")
    assert network.last.json["options"]["num_ctx"] >= 4096
    provider = ai_service.OllamaProvider("http://ollama:11434", "llama3.2")
    await provider.complete("S" * 8000, "U" * 8000)
    assert network.last.json["options"]["num_ctx"] >= 16_000 // 3 + ai_service.OLLAMA_MAX_OUTPUT_TOKENS


@pytest.mark.parametrize(("provider", "answer", "message"), [
    ("anthropic", _claude(stop_reason="refusal", content=[]), "declined"),
    ("anthropic", _claude("Half a sen", stop_reason="max_tokens"), "cut off"),
    ("anthropic", _claude(content=[]), "empty"),
    ("openai", _openai("Half", status="incomplete", incomplete_details={"reason": "max_output_tokens"}), "cut off"),
    ("openai", _openai("", status="incomplete", incomplete_details={"reason": "content_filter"}), "declined"),
    ("openai", _openai(output=[{"id": "m", "type": "message", "role": "assistant", "status": "completed",
                                "content": [{"type": "refusal", "refusal": "No"}]}]), "declined"),
    ("openai", _openai(" "), "empty"),
    ("ollama", {"response": "Half", "done_reason": "length"}, "cut off"),
])
async def test_unusable_answers_are_errors_not_text(network, provider, answer, message):
    network.answers = dict.fromkeys(network.answers, answer)
    with pytest.raises(ai_service.AIError, match=message):
        await _complete(provider)


@pytest.mark.parametrize("provider", ["anthropic", "openai", "foundry"])
@pytest.mark.parametrize(("status", "message", "temporary"), [
    (401, "refused the API key", False), (404, "does not know this model", False), (400, "error 400", False),
    (429, "too many requests", True), (500, "Try again later", True),
])
async def test_errors_are_readable_and_never_show_the_key(network, provider, status, message, temporary):
    network.status = status
    with pytest.raises(ai_service.AIError, match=message) as err:
        await _complete(provider)
    assert err.value.temporary is temporary
    assert "sk-" not in str(err.value)


async def test_a_failure_keeps_the_old_text_and_tells_the_user(db_session, incident, save, network, events):
    await save()
    incident.ai_summary = "Earlier text"
    await db_session.flush()
    network.status = 401
    assert await _generate(db_session, incident) is None
    await db_session.refresh(incident)
    assert incident.ai_summary == "Earlier text"
    assert events[0][0] == "ai:summary_failed"
    assert "refused the API key" in events[0][1]["message"]


# ─── Addresses ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("address", [
    "127.0.0.1", "::1", "169.254.169.254", "fe80::1%eth0", "0.0.0.0", "224.0.0.1", "::ffff:127.0.0.1",
    "::ffff:169.254.169.254", "fd00:ec2::254", "100.100.100.200", "168.63.129.16",
])
async def test_ollama_address_must_not_be_loopback_or_metadata(monkeypatch, network, address):
    monkeypatch.setattr(ai_service.socket, "getaddrinfo", lambda h, p: [(2, 1, 6, "", (address, p))])
    with pytest.raises(ValueError, match="not allowed"):
        ai_service.validate_ollama_url("http://ollama:11434")
    with pytest.raises(ai_service.AIError):  # also checked at the time of use
        await _complete("ollama")
    assert network.requests == []


@pytest.mark.parametrize("address", ["172.20.0.5", "10.0.0.8", "192.168.65.254", "203.0.113.4", "fd12::5"])
async def test_ollama_in_the_own_network_is_fine(monkeypatch, address):
    monkeypatch.setattr(ai_service.socket, "getaddrinfo", lambda h, p: [(2, 1, 6, "", (address, p))])
    ai_service.validate_ollama_url("http://ollama:11434")


async def test_ollama_host_must_be_ascii():
    """"fa\u00df" is "fass" for the resolver and "xn--fa-hia" for httpx."""
    with pytest.raises(ValueError, match="plain letters"):
        ai_service.validate_ollama_url("http://fa\u00df.example.com:11434")


async def test_ollama_url_must_not_carry_credentials(save, network):
    resp = await save("ollama", ollama_base_url="http://user:hunter2@ollama:11434")
    assert resp.status_code == 422
    assert "hunter2" not in resp.text


@pytest.mark.parametrize("endpoint", [
    "https://corp-ai.openai.azure.com", "https://corp-ai.openai.azure.com/openai/v1/responses", "https://Corp-AI.openai.azure.com:443/?x=1",
])
async def test_foundry_endpoint_as_copied_from_the_portal(endpoint):
    assert ai_service.foundry_base_url(endpoint) == "https://corp-ai.openai.azure.com/openai/v1/"


@pytest.mark.parametrize("endpoint", [
    "", "corp-ai.openai.azure.com", "http://corp-ai.openai.azure.com", "https://evil.example", "https://openai.azure.com.evil.example",
    "https://evil.example/corp.openai.azure.com", "https://corp.openai.azure.com@evil.example", "https://corp.openai.azure.com:8443",
    "https://a.b.openai.azure.com", "https://169.254.169.254", "https://corp.openai.azure.com:x",
])
async def test_foundry_endpoint_must_be_microsoft(endpoint):
    with pytest.raises(ValueError):
        ai_service.foundry_base_url(endpoint)


# ─── Configuration ───────────────────────────────────────────────────────────

async def test_key_is_encrypted_and_never_returned(client, auth_headers, db_session, save, network):
    resp = await save()
    assert resp.json()["data"]["has_api_key"] is True
    shown = await client.get("/api/v1/admin/ai", headers=auth_headers)
    assert "sk-secret" not in resp.text + shown.text
    config = (await db_session.execute(select(AiConfig))).scalar_one()
    assert "sk-secret" not in config.api_key_encrypted
    logged = (await db_session.execute(select(AuditLog.diff).where(AuditLog.action == "ai.config_updated"))).scalar_one()
    assert "sk-secret" not in json.dumps(logged)


async def test_saved_key_stays_with_its_provider_and_endpoint(client, auth_headers, save, network):
    await save("foundry")
    assert (await save("foundry", api_key=None, max_timeline_events=5)).status_code == 200
    for form in (
        _form("openai", api_key=None), _form("anthropic", api_key=None),
        _form("foundry", api_key=None, endpoint_url="https://other.openai.azure.com"),
    ):
        assert (await client.put("/api/v1/admin/ai", json=form, headers=auth_headers)).status_code == 422
        test = {k: form[k] for k in ("provider", "model_name", "api_key", "endpoint_url", "ollama_base_url")}
        assert (await client.post("/api/v1/admin/ai/test", json=test, headers=auth_headers)).status_code == 422
    assert network.requests == []

    # Switching away forgets the key
    assert (await save("ollama")).json()["data"]["has_api_key"] is False
    assert (await save("foundry", api_key=None)).status_code == 422


async def test_key_from_the_environment_is_used_for_the_selected_provider(db_session, incident, save, network, events, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-env")
    assert (await save("anthropic", api_key=None)).status_code == 422
    resp = await save("openai", api_key=None)
    assert resp.json()["data"]["environment_keys"] == ["openai"]
    await _generate(db_session, incident)
    assert network.last.headers["authorization"] == "Bearer sk-env"


@pytest.mark.parametrize(("provider", "models"), [
    ("anthropic", ["claude-opus-5-5"]), ("openai", ["o5", "gpt-6.2-sol"]), ("ollama", ["llama3.2:latest"]),
])
async def test_connection_test_lists_models_then_tries_one(client, auth_headers, network, provider, models):
    test = {k: _form(provider)[k] for k in ("provider", "api_key", "endpoint_url", "ollama_base_url")}
    listed = await client.post("/api/v1/admin/ai/test", json=test, headers=auth_headers)
    assert listed.json()["data"] == {"success": True, "error": None, "available_models": models}
    tried = await client.post(
        "/api/v1/admin/ai/test", json={**test, "model_name": models[0].split(":")[0]}, headers=auth_headers,
    )
    assert tried.json()["data"]["success"] is True

    network.status = 401
    failed = (await client.post("/api/v1/admin/ai/test", json=test, headers=auth_headers)).json()["data"]
    assert failed["success"] is False and "sk-" not in failed["error"]


async def test_only_admins(client, db_session, admin_user, network):
    from app.core.security import create_access_token, hash_password
    from app.models.user import User

    analyst = User(org_id=admin_user[1].id, email="a@example.com", full_name="A", role="analyst", password_hash=hash_password("x"))
    db_session.add(analyst)
    await db_session.flush()
    headers = {"Authorization": f"Bearer {create_access_token(str(analyst.id), str(analyst.org_id))}"}
    for method, path, body in (
        ("GET", "", None), ("PUT", "", _form()), ("POST", "/test", {"provider": "ollama"}), ("GET", "/prompts", None),
        ("PUT", "/prompts/legal", {"format": "text", "text": "x"}), ("DELETE", "/prompts/legal", None),
    ):
        resp = await client.request(method, f"/api/v1/admin/ai{path}", json=body, headers=headers)
        assert resp.status_code == 403, (method, path)


# ─── Customizable prompts (#212) ─────────────────────────────────────────────

@pytest_asyncio.fixture
async def customize(client, auth_headers):
    async def _customize(key, text, fmt="text"):
        return await client.put(
            f"/api/v1/admin/ai/prompts/{key}", json={"format": fmt, "text": text}, headers=auth_headers,
        )
    return _customize


async def _template(db_session, org_id, destination):
    template = ReportTemplate(org_id=org_id, name=destination, destination=destination, schema_json=[])
    db_session.add(template)
    await db_session.flush()
    return template


async def test_each_feature_uses_its_own_prompt(db_session, incident, save, customize, network, events):
    await save()
    for key in ai_prompts.DEFAULT_PROMPTS:
        assert (await customize(key, f"MY {key} PROMPT")).status_code == 200

    async def sent(call):
        await call
        system = _system(network.last)
        assert all(rule in system for rule in ai_prompts.FIXED_RULES)
        assert not any(default in system for default in ai_prompts.DEFAULT_PROMPTS.values())
        return system.split("\n")[0]

    assert await sent(_generate(db_session, incident, "summary")) == "MY management PROMPT"
    assert await sent(_generate(db_session, incident, "recommendations")) == "MY recommendations PROMPT"
    assert await sent(_narrative(db_session, incident)) == "MY management PROMPT"
    for destination, key in (("management", "management"), ("analyst", "analyst"), ("legal", "legal"), ("custom", "management")):
        template = await _template(db_session, incident.org_id, destination)
        assert await sent(_narrative(db_session, incident, template)) == f"MY {key} PROMPT"


async def test_built_in_prompts_without_customization_and_after_a_reset(
    client, auth_headers, db_session, incident, save, customize, network, events,
):
    await save()
    await _generate(db_session, incident)
    assert _system(network.last).startswith(ai_prompts.DEFAULT_PROMPTS["management"])
    await customize("management", "MINE")
    reset = await client.delete("/api/v1/admin/ai/prompts/management", headers=auth_headers)
    prompt = reset.json()["data"]["prompts"][0]
    assert (prompt["key"], prompt["customized"], prompt["text"]) == ("management", False, prompt["default"])
    await _generate(db_session, incident)
    assert _system(network.last).startswith(ai_prompts.DEFAULT_PROMPTS["management"])


async def test_json_prompt_is_sent_as_written(db_session, incident, save, customize, network, events):
    await save()
    text = '{\n  "tone": "formal",\n  "language": "Română"\n}'
    saved = (await customize("management", text, "json")).json()["data"]["prompts"][0]
    assert (saved["format"], saved["text"], saved["customized"]) == ("json", text, True)
    await _generate(db_session, incident)
    assert text in _system(network.last)


@pytest.mark.parametrize(("text", "fmt", "message"), [
    ("  ", "text", "Enter the instructions"),
    ("x" * 8001, "text", "at most 8000"),
    ('{"tone": }', "json", "line 1, column 10"),
    ('"just text"', "json", "object"),
    ("{}", "json", "at least one entry"),
    ("[" * 5000, "json", "Not valid JSON"),
])
async def test_prompt_that_cannot_be_saved(client, auth_headers, customize, text, fmt, message):
    resp = await customize("legal", text, fmt)
    assert resp.status_code == 422
    assert message in resp.json()["detail"]
    shown = (await client.get("/api/v1/admin/ai/prompts", headers=auth_headers)).json()["data"]["prompts"]
    assert not any(p["customized"] for p in shown)


async def test_unknown_prompt(customize):
    assert (await customize("poem", "x")).status_code == 422


async def test_changed_prompt_rewrites_the_report_once_then_updates_again(
    db_session, incident, save, customize, network, events,
):
    await save()
    template = await _template(db_session, incident.org_id, "legal")
    start = datetime.now(UTC)

    async def next_version(number, minutes) -> bool:
        """Whether the AI was asked to update the previous version."""
        created_at = start + timedelta(minutes=minutes)
        await _narrative(db_session, incident, template, created_at=created_at, version_number=number)
        return "PREVIOUS REPORT NARRATIVE" in network.last.json["messages"][0]["content"]

    assert await next_version(1, -30) is False  # the first one
    assert await next_version(2, -20) is True
    await customize("analyst", "Not for this report")
    assert await next_version(3, -10) is True
    await customize("legal", "MINE")
    assert await next_version(4, 10) is False  # written from scratch
    assert await next_version(5, 20) is True
    config = (await db_session.execute(select(AiConfig))).scalar_one()
    changed = ai_prompts.with_custom_prompt(config.custom_prompts, "legal", None)
    changed["legal"]["updated_at"] = (start + timedelta(minutes=25)).isoformat()
    config.custom_prompts = changed
    await db_session.flush()
    assert await next_version(6, 30) is False  # a reset counts as a change


async def test_saving_the_connection_keeps_the_prompts(client, auth_headers, save, customize, network):
    await customize("legal", "MINE")
    await save()
    shown = (await client.get("/api/v1/admin/ai/prompts", headers=auth_headers)).json()["data"]["prompts"]
    assert [p["key"] for p in shown if p["customized"]] == ["legal"]
