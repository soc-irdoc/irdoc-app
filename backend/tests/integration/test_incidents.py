"""Integration tests for incident CRUD."""
import uuid

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_create_incident(client: AsyncClient, auth_headers):
    response = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Test Incident", "severity": "high"},
        headers=auth_headers,
    )
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["title"] == "Test Incident"
    assert data["severity"] == "high"
    assert data["incident_ref"].startswith("INC-")

@pytest.mark.asyncio
async def test_list_incidents(client: AsyncClient, auth_headers):
    await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Incident A", "severity": "critical"},
        headers=auth_headers,
    )
    await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Incident B", "severity": "medium"},
        headers=auth_headers,
    )
    response = await client.get("/api/v1/incidents", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["meta"]["total"] == 2

@pytest.mark.asyncio
async def test_get_incident(client: AsyncClient, auth_headers):
    create = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Get Me", "severity": "high"},
        headers=auth_headers,
    )
    iid = create.json()["data"]["id"]
    response = await client.get(f"/api/v1/incidents/{iid}", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["data"]["id"] == iid

@pytest.mark.asyncio
async def test_update_incident(client: AsyncClient, auth_headers):
    create = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Update Me", "severity": "high"},
        headers=auth_headers,
    )
    iid = create.json()["data"]["id"]
    response = await client.put(
        f"/api/v1/incidents/{iid}",
        json={"status": "contained", "executive_summary": "Contained quickly."},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["status"] == "contained"
    assert data["contained_at"] is not None

@pytest.mark.asyncio
@pytest.mark.parametrize("title", ["", "   "])
async def test_blank_title_rejected(client: AsyncClient, auth_headers, title):
    """#125: an incident can be renamed, but never to nothing."""
    create = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Keep Me", "severity": "high"},
        headers=auth_headers,
    )
    iid = create.json()["data"]["id"]

    response = await client.put(f"/api/v1/incidents/{iid}", json={"title": title}, headers=auth_headers)
    assert response.status_code == 422
    create = await client.post("/api/v1/incidents", json={"source": "other", "title": title}, headers=auth_headers)
    assert create.status_code == 422

@pytest.mark.asyncio
async def test_filter_by_status(client: AsyncClient, auth_headers):
    await client.post("/api/v1/incidents", json={"source": "other", "title": "Open", "severity": "high"}, headers=auth_headers)
    r2 = await client.post("/api/v1/incidents", json={"source": "other", "title": "Closed", "severity": "medium"}, headers=auth_headers)
    iid = r2.json()["data"]["id"]
    await client.put(
        f"/api/v1/incidents/{iid}", json={"status": "closed", "disposition": "fp_benign"}, headers=auth_headers
    )

    response = await client.get("/api/v1/incidents?status=closed", headers=auth_headers)
    assert response.json()["meta"]["total"] == 1

@pytest.mark.asyncio
async def test_incident_ref_sequential(client: AsyncClient, auth_headers):
    r1 = await client.post("/api/v1/incidents", json={"source": "other", "title": "A", "severity": "critical"}, headers=auth_headers)
    r2 = await client.post("/api/v1/incidents", json={"source": "other", "title": "B", "severity": "critical"}, headers=auth_headers)
    ref1 = r1.json()["data"]["incident_ref"]
    ref2 = r2.json()["data"]["incident_ref"]
    # Both should be INC-YYYY-NNNN format
    assert ref1 != ref2
    assert ref1.startswith("INC-")

@pytest.mark.asyncio
async def test_rich_text_fields_round_trip(client: AsyncClient, auth_headers):
    """New rich text fields are persisted and returned correctly."""
    # Create incident
    res = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Rich Text Test", "severity": "high"},
        headers=auth_headers,
    )
    assert res.status_code == 201
    inc_id = res.json()["data"]["id"]
    # Verify new fields default to null on creation
    assert res.json()["data"]["notes"] is None
    assert res.json()["data"]["lessons_learned"] is None
    assert res.json()["data"]["actions_todo"] is None

    html_notes = "<p>Test <strong>notes</strong></p>"
    html_lessons = "<p>Lessons <em>learned</em></p>"
    # Include data-type="taskItem" as Tiptap actually serialises it; the
    # sanitiser must preserve both data-type and data-checked on <li>.
    html_actions = '<ul data-type="taskList"><li data-type="taskItem" data-checked="false"><p>Action 1</p></li></ul>'

    # Update with rich text fields
    res = await client.put(
        f"/api/v1/incidents/{inc_id}",
        json={
            "notes": html_notes,
            "lessons_learned": html_lessons,
            "actions_todo": html_actions,
        },
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["notes"] == html_notes
    assert data["lessons_learned"] == html_lessons
    assert data["actions_todo"] == html_actions

    # Verify fields survive a GET
    res = await client.get(f"/api/v1/incidents/{inc_id}", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["notes"] == html_notes
    assert data["lessons_learned"] == html_lessons
    assert data["actions_todo"] == html_actions

@pytest.mark.asyncio
async def test_rich_text_fields_sanitize_xss(client: AsyncClient, auth_headers):
    """Dangerous HTML in rich text fields is stripped by bleach on save."""
    res = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "XSS Test", "severity": "medium"},
        headers=auth_headers,
    )
    assert res.status_code == 201
    inc_id = res.json()["data"]["id"]

    res = await client.put(
        f"/api/v1/incidents/{inc_id}",
        json={
            # <script> tag is stripped; bleach leaves its text content behind
            # as inert plain text (not re-parsed as markup), so this is not
            # executable even though the literal string "alert" survives.
            "notes": "<p>Safe</p><script>alert(1)</script>",
            # Event handler on an allowed tag should be removed
            "lessons_learned": '<p onclick="alert(1)">Click me</p>',
            # <img> is now allowed but dangerous attributes must be stripped
            "actions_todo": '<p>Text</p><img src="x" onerror="alert(1)">',
        },
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert "<script>" not in data["notes"]
    assert 'onclick' not in data["lessons_learned"]
    assert "onerror" not in data["actions_todo"]
    # The src attribute is safe and the tag itself is now allowed
    assert 'src="x"' in data["actions_todo"]

@pytest.mark.asyncio
async def test_rich_text_font_size_round_trip(client: AsyncClient, auth_headers):
    """font-size style on <span> is preserved; other CSS properties are stripped."""
    res = await client.post(
        "/api/v1/incidents",
        json={"source": "other", "title": "Font Size Test", "severity": "medium"},
        headers=auth_headers,
    )
    assert res.status_code == 201
    inc_id = res.json()["data"]["id"]

    res = await client.put(
        f"/api/v1/incidents/{inc_id}",
        json={
            "notes": '<p><span data-font-size="16px">big text</span></p>',
        },
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert 'data-font-size="16px"' in data["notes"]
    # Disallowed attributes on span must be stripped, data-font-size preserved
    res = await client.put(
        f"/api/v1/incidents/{inc_id}",
        json={
            "notes": '<p><span data-font-size="14px" style="color: red">styled</span></p>',
        },
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert "color" not in data["notes"]
    assert "red" not in data["notes"]
    assert 'data-font-size="14px"' in data["notes"]

async def _create(client, headers, title):
    r = await client.post("/api/v1/incidents", json={"source": "other", "title": title, "severity": "high"}, headers=headers)
    return r.json()["data"]

@pytest.mark.asyncio
async def test_search_matches_incident_ref(client: AsyncClient, auth_headers):
    # Regression (#64): search only matched the title.
    a = await _create(client, auth_headers, "Phishing wave")
    await _create(client, auth_headers, "Ransomware on file server")
    for term in (a["incident_ref"], a["incident_ref"].lower(), a["incident_ref"][-4:]):
        r = await client.get("/api/v1/incidents", params={"search": term}, headers=auth_headers)
        refs = [i["incident_ref"] for i in r.json()["data"]]
        assert refs == [a["incident_ref"]], term

@pytest.mark.asyncio
async def test_search_still_matches_title(client: AsyncClient, auth_headers):
    await _create(client, auth_headers, "Phishing wave")
    await _create(client, auth_headers, "Ransomware on file server")
    r = await client.get("/api/v1/incidents", params={"search": "ransom"}, headers=auth_headers)
    assert [i["title"] for i in r.json()["data"]] == ["Ransomware on file server"]

@pytest.mark.asyncio
async def test_search_treats_like_wildcards_literally(client: AsyncClient, auth_headers):
    await _create(client, auth_headers, "Phishing wave")
    for term in ("%", "_"):
        r = await client.get("/api/v1/incidents", params={"search": term}, headers=auth_headers)
        assert r.json()["meta"]["total"] == 0, term

@pytest.mark.asyncio
@pytest.mark.parametrize("legacy, new", [("sev1", "critical"), ("sev2", "high"), ("SEV3", "medium"), ("sev4", "low")])
async def test_legacy_severity_is_mapped(client: AsyncClient, auth_headers, legacy, new):
    r = await client.post("/api/v1/incidents", json={"source": "other", "title": "Legacy", "severity": legacy}, headers=auth_headers)
    assert r.status_code == 201
    assert r.json()["data"]["severity"] == new

@pytest.mark.asyncio
async def test_update_with_legacy_severity(client: AsyncClient, auth_headers):
    r = await client.post("/api/v1/incidents", json={"source": "other", "title": "Bump", "severity": "low"}, headers=auth_headers)
    inc_id = r.json()["data"]["id"]
    r = await client.put(f"/api/v1/incidents/{inc_id}", json={"severity": "sev1"}, headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["data"]["severity"] == "critical"

@pytest.mark.asyncio
async def test_unknown_severity_rejected(client: AsyncClient, auth_headers):
    r = await client.post("/api/v1/incidents", json={"source": "other", "title": "Bad", "severity": "sev5"}, headers=auth_headers)
    assert r.status_code == 422

@pytest.mark.asyncio
async def test_filter_by_legacy_severity(client: AsyncClient, auth_headers):
    await client.post("/api/v1/incidents", json={"source": "other", "title": "Crit", "severity": "critical"}, headers=auth_headers)
    await client.post("/api/v1/incidents", json={"source": "other", "title": "Low", "severity": "low"}, headers=auth_headers)
    for value in ("critical", "sev1"):
        r = await client.get(f"/api/v1/incidents?severity={value}", headers=auth_headers)
        titles = [i["title"] for i in r.json()["data"]]
        assert titles == ["Crit"]

# ── Final disposition (#124) ─────────────────────────────────────────────────

async def _new_incident(client: AsyncClient, auth_headers) -> str:
    create = await client.post(
        "/api/v1/incidents", json={"source": "other", "title": "Dispose Me", "severity": "high"}, headers=auth_headers
    )
    return create.json()["data"]["id"]

@pytest.mark.asyncio
async def test_closing_requires_a_disposition(client: AsyncClient, auth_headers):
    iid = await _new_incident(client, auth_headers)
    response = await client.put(f"/api/v1/incidents/{iid}", json={"status": "closed"}, headers=auth_headers)
    assert response.status_code == 422
    assert response.json()["detail"] == "disposition_required"
    get = await client.get(f"/api/v1/incidents/{iid}", headers=auth_headers)
    assert get.json()["data"]["status"] == "open"

@pytest.mark.asyncio
async def test_close_with_disposition(client: AsyncClient, auth_headers):
    iid = await _new_incident(client, auth_headers)
    response = await client.put(
        f"/api/v1/incidents/{iid}",
        json={"status": "closed", "disposition": "fp_benign"},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["status"] == "closed"
    assert data["disposition"] == "fp_benign"
    assert data["closed_at"] is not None

@pytest.mark.asyncio
async def test_reopen_keeps_the_disposition_and_closing_again_needs_none(client: AsyncClient, auth_headers):
    iid = await _new_incident(client, auth_headers)
    await client.put(
        f"/api/v1/incidents/{iid}",
        json={"status": "closed", "disposition": "tp_remediated"},
        headers=auth_headers,
    )
    reopened = await client.put(f"/api/v1/incidents/{iid}", json={"status": "open"}, headers=auth_headers)
    assert reopened.json()["data"]["disposition"] == "tp_remediated"

    closed = await client.put(f"/api/v1/incidents/{iid}", json={"status": "closed"}, headers=auth_headers)
    assert closed.status_code == 200

@pytest.mark.asyncio
async def test_disposition_can_be_set_before_closing_and_changed(client: AsyncClient, auth_headers):
    iid = await _new_incident(client, auth_headers)

    first = await client.put(
        f"/api/v1/incidents/{iid}", json={"disposition": "inconclusive"}, headers=auth_headers
    )
    second = await client.put(
        f"/api/v1/incidents/{iid}", json={"disposition": "tp_third_party"}, headers=auth_headers
    )
    assert first.status_code == 200
    assert second.json()["data"]["disposition"] == "tp_third_party"

@pytest.mark.asyncio
async def test_unknown_disposition_rejected(client: AsyncClient, auth_headers):
    iid = await _new_incident(client, auth_headers)
    response = await client.put(
        f"/api/v1/incidents/{iid}",
        json={"status": "closed", "disposition": "probably_fine"},
        headers=auth_headers,
    )
    assert response.status_code == 422

# ── Source / investigation trigger (#147) ─────────────────────────────────────

async def _legacy_incident(db_session, auth_headers, client, status: str = "open"):
    """An incident created before Source existed (source is NULL)."""
    iid = await _new_incident(client, auth_headers)
    from app.models.incident import Incident
    inc = await db_session.get(Incident, uuid.UUID(iid))
    inc.source = None
    inc.status = status
    if status == "closed":
        inc.disposition = "fp_benign"
    await db_session.flush()
    return iid

@pytest.mark.asyncio
async def test_create_requires_a_source(client: AsyncClient, auth_headers):
    missing = await client.post("/api/v1/incidents", json={"title": "No source"}, headers=auth_headers)
    unknown = await client.post(
        "/api/v1/incidents", json={"title": "Bad", "source": "carrier_pigeon"}, headers=auth_headers
    )
    assert missing.status_code == 422
    assert unknown.status_code == 422

@pytest.mark.asyncio
async def test_create_stores_the_source(client: AsyncClient, auth_headers):
    r = await client.post(
        "/api/v1/incidents", json={"title": "Phish", "source": "email_security"}, headers=auth_headers
    )
    assert r.status_code == 201
    assert r.json()["data"]["source"] == "email_security"

@pytest.mark.asyncio
async def test_closing_a_legacy_incident_requires_a_source(client, auth_headers, db_session):
    iid = await _legacy_incident(db_session, auth_headers, client)

    r = await client.put(
        f"/api/v1/incidents/{iid}", json={"status": "closed", "disposition": "fp_benign"}, headers=auth_headers
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "source_required"

    ok = await client.put(
        f"/api/v1/incidents/{iid}",
        json={"status": "closed", "disposition": "fp_benign", "source": "user_reported"},
        headers=auth_headers,
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["source"] == "user_reported"

@pytest.mark.asyncio
async def test_closing_with_neither_reports_both_missing(client, auth_headers, db_session):
    iid = await _legacy_incident(db_session, auth_headers, client)
    r = await client.put(f"/api/v1/incidents/{iid}", json={"status": "closed"}, headers=auth_headers)
    assert r.status_code == 422
    assert r.json()["detail"] == "disposition_and_source_required"

@pytest.mark.asyncio
async def test_source_can_be_backfilled_on_a_closed_incident(client, auth_headers, db_session):
    iid = await _legacy_incident(db_session, auth_headers, client, status="closed")
    r = await client.put(f"/api/v1/incidents/{iid}", json={"source": "siem_alert"}, headers=auth_headers)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["source"] == "siem_alert"
    assert data["status"] == "closed"
    from sqlalchemy import select

    from app.models.audit import AuditLog
    entry = (await db_session.execute(
        select(AuditLog).where(AuditLog.action == "incident.source_changed")
    )).scalar_one()
    assert entry.diff == {"from": None, "to": "siem_alert"}

@pytest.mark.asyncio
async def test_list_filters_incidents_without_a_source(client, auth_headers, db_session):
    legacy = await _legacy_incident(db_session, auth_headers, client)
    await _new_incident(client, auth_headers)
    none = await client.get("/api/v1/incidents?source=none", headers=auth_headers)
    other = await client.get("/api/v1/incidents?source=other", headers=auth_headers)
    bad = await client.get("/api/v1/incidents?source=bogus", headers=auth_headers)
    assert [i["id"] for i in none.json()["data"]] == [legacy]
    assert all(i["source"] == "other" for i in other.json()["data"])
    assert bad.status_code == 422


# ─── Summary autosave (#223) ──────────────────────────────────────────────────

async def _autosave_incident(client: AsyncClient, auth_headers) -> dict:
    res = await client.post(
        "/api/v1/incidents", json={"source": "other", "title": "Autosave", "severity": "low"}, headers=auth_headers,
    )
    return res.json()["data"]


@pytest.mark.asyncio
async def test_what_the_editor_writes_survives_a_save(client: AsyncClient, auth_headers):
    """Tiptap's own HTML comes back unchanged, so nothing is lost on reload."""
    inc = await _autosave_incident(client, auth_headers)
    tasks = (
        '<ul data-type="taskList"><li data-checked="true" data-type="taskItem"><label>'
        '<input type="checkbox" checked="checked"><span></span></label><div><p>Block IP</p></div></li></ul>'
    )
    summary = (
        '<p>See <a target="_blank" rel="noopener noreferrer nofollow" href="https://example.com/ioc">the IOC</a>'
        ' and <a target="_blank" rel="noopener noreferrer nofollow" href="mailto:soc@example.com">us</a>,'
        ' run <code>whoami</code></p><hr><pre><code class="language-bash">ls -la</code></pre>'
        '<h4>Detail</h4><ol start="3"><li><p>third</p></li></ol>'
    )
    res = await client.put(
        f"/api/v1/incidents/{inc['id']}", json={"actions_todo": tasks, "executive_summary": summary},
        headers=auth_headers,
    )
    data = res.json()["data"]
    # bleach writes the boolean attribute short, which reads the same
    assert data["actions_todo"] == tasks.replace('checked="checked"', "checked")
    assert data["executive_summary"] == summary


@pytest.mark.asyncio
@pytest.mark.parametrize("href", ["javascript:alert(1)", "data:text/html;base64,PHNjcmlwdD4=", "vbscript:x", "//evil.example"])
async def test_links_only_to_web_and_mail(client: AsyncClient, auth_headers, href):
    inc = await _autosave_incident(client, auth_headers)
    res = await client.put(
        f"/api/v1/incidents/{inc['id']}",
        json={"notes": f'<p><a href="{href}" target="_top" rel="opener" class="x">x</a></p>'}, headers=auth_headers,
    )
    notes = res.json()["data"]["notes"]
    assert "href" not in notes and "_top" not in notes and "opener" not in notes and "class" not in notes


@pytest.mark.asyncio
async def test_a_save_based_on_an_older_version_is_refused(client: AsyncClient, auth_headers):
    inc = await _autosave_incident(client, auth_headers)
    url = f"/api/v1/incidents/{inc['id']}"
    empty = inc["text_versions"]["notes"]
    assert set(inc["text_versions"]) == {"executive_summary", "notes", "lessons_learned", "actions_todo"}

    # Analyst A saves on top of the empty field
    first = await client.put(url, json={"notes": "<p>A</p>", "base_versions": {"notes": empty}}, headers=auth_headers)
    assert first.status_code == 200
    a_version = first.json()["data"]["text_versions"]["notes"]
    assert a_version != empty

    # Analyst B still has the empty field open
    stale = await client.put(url, json={"notes": "<p>B</p>", "base_versions": {"notes": empty}}, headers=auth_headers)
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["code"] == "text_conflict"
    assert (detail["field"], detail["current"], detail["version"]) == ("notes", "<p>A</p>", a_version)
    # Nothing at all was saved, not even other fields of that request
    assert (await client.get(url, headers=auth_headers)).json()["data"]["notes"] == "<p>A</p>"

    # B keeps theirs: saves on top of A's version
    kept = await client.put(url, json={"notes": "<p>B</p>", "base_versions": {"notes": a_version}}, headers=auth_headers)
    assert kept.status_code == 200 and kept.json()["data"]["notes"] == "<p>B</p>"

    # Other fields and saves without a base are not checked
    other = await client.put(
        url, json={"lessons_learned": "<p>L</p>", "base_versions": {"notes": empty}}, headers=auth_headers,
    )
    assert other.status_code == 200
    assert (await client.put(url, json={"notes": "<p>C</p>"}, headers=auth_headers)).status_code == 200
