"""
External API - authenticated via API key (not JWT).
Any tool that can POST JSON can create IRDoc cases; keys with more scopes can
also read and update them (#226).

Authorization: ApiKey irp_key_xxxxx. Every route is limited to the key's
organization. {incident} in a path is the incident's UUID or its INC- ref.
"""
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.incident_source import IncidentSource
from app.core.security import require_scope
from app.core.status import IncidentStatus
from app.schemas.common import Meta
from app.schemas.external import (
    ExternalIncidentCreate,
    ExternalIncidentResponse,
    ExternalIncidentUpdate,
    ExternalTimelineEntryCreate,
)
from app.schemas.incident import (
    ExternalRefCreate,
    ExternalRefOut,
    IncidentOut,
    IncidentSort,
    SortOrder,
)
from app.schemas.ioc import IOCOut
from app.schemas.report import ReportOut
from app.schemas.timeline import EntryType, TimelineEntryCreate, TimelineEntryOut
from app.services import (
    audit_service,
    external_service,
    incident_audit,
    incident_service,
    ioc_service,
    report_service,
    timeline_service,
)
from app.sio import publish_ws

router = APIRouter(prefix="/external", tags=["external"])

# What PATCH returns to a key without incidents:read.
_WRITE_ONLY_FIELDS = {"id", "incident_ref", "title", "severity", "status", "disposition", "source", "updated_at"}


def _actor(api_key) -> dict:
    """Audit fields for a change made with an API key."""
    return {
        "org_id": str(api_key.org_id),
        "actor_label": f"API key: {api_key.name}",
        "api_key_id": str(api_key.id),
    }


async def _regen_reports(db: AsyncSession, incident_id: str, org_id: str) -> None:
    from app.services import report_regen_service
    await report_regen_service.maybe_trigger_report_regen(db, incident_id, org_id)


# ── incidents:create ─────────────────────────────────────────────────────────

@router.post("/incidents", response_model=ExternalIncidentResponse, status_code=201)
async def create_incident_from_external(
    payload: ExternalIncidentCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("incidents:create")),
):
    """
    Create an incident from an external service desk tool (SDP, Jira, ManageEngine, etc.).
    Authenticated via: Authorization: ApiKey irp_key_xxxxx
    """
    # Enforce payload size limit
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Payload exceeds {settings.WEBHOOK_MAX_PAYLOAD_BYTES} bytes",
        )

    incident = await external_service.create_from_webhook(
        db,
        org_id=str(api_key.org_id),
        payload=payload,
        api_key_id=str(api_key.id),
    )

    return ExternalIncidentResponse(
        incident_id=str(incident.id),
        incident_ref=incident.incident_ref,
        external_ref=payload.external_ref,
        workspace_url=f"{settings.BASE_URL}/incidents/{incident.id}",
    )


# ── incidents:read ───────────────────────────────────────────────────────────

@router.get("/incidents")
async def list_incidents(
    status_: IncidentStatus | None = Query(None, alias="status"),
    severity: str | None = Query(None),
    search: str | None = Query(None),
    source: Literal[IncidentSource, "none"] | None = Query(None),
    external_ref: str | None = Query(None, description="Exact ticket number linked to the incident"),
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1, le=100),
    sort: IncidentSort = Query("created"),
    order: SortOrder = Query("desc"),
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("incidents:read")),
):
    incidents, total = await incident_service.list_incidents(
        db,
        org_id=str(api_key.org_id),
        status_filter=status_,
        severity_filter=severity,
        search=search,
        source_filter=source,
        page=page,
        per_page=per_page,
        sort=sort,
        order=order,
        external_ref=external_ref,
    )
    return {
        "data": [IncidentOut.model_validate(i) for i in incidents],
        "meta": Meta(page=page, per_page=per_page, total=total),
        "error": None,
    }


@router.get("/incidents/{incident}")
async def get_incident(
    incident: str,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("incidents:read")),
):
    found = await external_service.resolve_incident(db, str(api_key.org_id), incident)
    return {"data": IncidentOut.model_validate(found), "error": None}


# ── incidents:write ──────────────────────────────────────────────────────────

@router.patch("/incidents/{incident}")
async def update_incident(
    request: Request,
    incident: str,
    data: ExternalIncidentUpdate,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("incidents:write")),
):
    """Change title, severity, status, disposition or source. Closing needs a
    disposition and a source, the same as in the app. The answer holds the
    whole incident only for a key that may also read incidents."""
    changes = data.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="No fields to change")
    org_id = str(api_key.org_id)
    found = await external_service.resolve_incident(db, org_id, incident)
    old = incident_audit.snapshot(found)

    from app.schemas.incident import IncidentUpdate
    updated = await incident_service.update_incident(
        db, found, IncidentUpdate(**changes)
    )

    await incident_audit.log_field_changes(
        db, data, old,
        entity_type="incident",
        entity_id=str(updated.id),
        entity_label=f"{updated.incident_ref} - {updated.title}",
        request=request,
        **_actor(api_key),
    )

    out = IncidentOut.model_validate(updated)
    await publish_ws(str(updated.id), "incident:updated", out.model_dump(mode="json"))
    await _regen_reports(db, str(updated.id), org_id)
    if "incidents:read" in (api_key.scopes or []):
        return {"data": out, "error": None}
    # A write-only key learns only what it wrote.
    return {"data": out.model_dump(include=_WRITE_ONLY_FIELDS, mode="json"), "error": None}


@router.post("/incidents/{incident}/timeline", status_code=201)
async def add_timeline_entry(
    request: Request,
    incident: str,
    data: ExternalTimelineEntryCreate,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("incidents:write")),
):
    """Add a timeline entry, e.g. a comment from the ticket. It has no author;
    its source says where it came from ("api" unless given)."""
    org_id = str(api_key.org_id)
    found = await external_service.resolve_incident(db, org_id, incident)
    incident_id = str(found.id)

    entry = await timeline_service.create_entry(db, incident_id, TimelineEntryCreate(
        entry_type=data.entry_type,
        occurred_at=data.occurred_at or datetime.now(UTC),
        description=data.description,
        source=data.source or "api",
    ))

    # Same IOC suggestions as an entry written in the app (best effort).
    try:
        from app.workers import tasks as worker_tasks
        worker_tasks.auto_detect_iocs_from_entry.delay(str(entry.id))
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Failed to dispatch IOC detection task: %s", exc)

    await audit_service.log(
        db,
        action="incident.comment_added",
        entity_type="incident",
        entity_id=incident_id,
        entity_label=f"{found.incident_ref} - {found.title}",
        request=request,
        **_actor(api_key),
    )

    out = TimelineEntryOut.model_validate(entry)
    await publish_ws(incident_id, "timeline:entry:added", out.model_dump(mode="json"))
    await _regen_reports(db, incident_id, org_id)
    return {"data": out, "error": None}


@router.post("/incidents/{incident}/external-refs", status_code=201)
async def add_external_ref(
    incident: str,
    data: ExternalRefCreate,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("incidents:write")),
):
    """Link another ticket to the incident."""
    found = await external_service.resolve_incident(db, str(api_key.org_id), incident)
    ref = await incident_service.add_external_ref(
        db, str(found.id), data.external_source, data.external_ref, data.external_url
    )
    return {"data": ExternalRefOut.model_validate(ref), "error": None}


# ── timeline:read ────────────────────────────────────────────────────────────

@router.get("/incidents/{incident}/timeline")
async def list_timeline(
    incident: str,
    entry_type: EntryType | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("timeline:read")),
):
    found = await external_service.resolve_incident(db, str(api_key.org_id), incident)
    entries, total = await timeline_service.list_entries(
        db, str(found.id), entry_type=entry_type, page=page, per_page=per_page
    )
    return {
        "data": [TimelineEntryOut.model_validate(e) for e in entries],
        "meta": Meta(page=page, per_page=per_page, total=total),
        "error": None,
    }


# ── iocs:read ────────────────────────────────────────────────────────────────

@router.get("/incidents/{incident}/iocs")
async def list_iocs(
    incident: str,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("iocs:read")),
):
    found = await external_service.resolve_incident(db, str(api_key.org_id), incident)
    iocs = await ioc_service.list_iocs(db, str(found.id))
    return {"data": [IOCOut.model_validate(i) for i in iocs], "error": None}


# ── reports:read ─────────────────────────────────────────────────────────────

@router.get("/incidents/{incident}/reports")
async def list_reports(
    incident: str,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("reports:read")),
):
    found = await external_service.resolve_incident(db, str(api_key.org_id), incident)
    reports = await report_service.list_reports(db, str(found.id))
    return {
        "data": [ReportOut.model_validate(r) for r in reports],
        "meta": {"total": len(reports)},
        "error": None,
    }


@router.get("/reports/{report_id}/download")
async def download_report(
    report_id: str,
    db: AsyncSession = Depends(get_db),
    api_key=Depends(require_scope("reports:read")),
):
    from app.api.v1.reports import report_file_response
    report = await report_service.get_report(db, report_id, str(api_key.org_id))
    return await report_file_response(db, report)
