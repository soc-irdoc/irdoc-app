from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.incident_source import IncidentSource
from app.core.permissions import require_permission
from app.core.status import IncidentStatus
from app.schemas.common import Meta
from app.schemas.incident import (
    ExternalRefCreate,
    ExternalRefOut,
    IncidentBulkResult,
    IncidentBulkSource,
    IncidentCreate,
    IncidentOut,
    IncidentSort,
    IncidentStats,
    IncidentUpdate,
    SortOrder,
)
from app.services import audit_service, incident_audit, incident_service
from app.sio import publish_ws

router = APIRouter(prefix="/incidents", tags=["incidents"])


@router.get("")
async def list_incidents(
    status: IncidentStatus | None = Query(None),
    severity: str | None = Query(None),
    search: str | None = Query(None),
    # An IncidentSource value, or "none" for incidents with no source (#147)
    source: Literal[IncidentSource, "none"] | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1, le=100),
    # Server-side sorting over the whole filtered result (#128)
    sort: IncidentSort = Query("created"),
    order: SortOrder = Query("desc"),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.read")),
):
    incidents, total = await incident_service.list_incidents(
        db,
        org_id=str(current_user.org_id),
        status_filter=status,
        severity_filter=severity,
        search=search,
        source_filter=source,
        page=page,
        per_page=per_page,
        sort=sort,
        order=order,
    )
    return {
        "data": [IncidentOut.model_validate(i) for i in incidents],
        "meta": Meta(page=page, per_page=per_page, total=total),
        "error": None,
    }


@router.post("", status_code=201)
async def create_incident(
    request: Request,
    data: IncidentCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.create")),
):
    incident = await incident_service.create_incident(
        db, str(current_user.org_id), data, created_by=str(current_user.id)
    )
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        action="incident.created",
        entity_type="incident",
        entity_id=str(incident.id),
        actor_label=current_user.email,
        entity_label=f"{incident.incident_ref} - {incident.title}",
        diff={"title": incident.title, "severity": incident.severity, "source": incident.source},
        user_id=str(current_user.id),
        request=request,
    )
    return {"data": IncidentOut.model_validate(incident), "error": None}


@router.post("/bulk/source")
async def bulk_set_source(
    request: Request,
    data: IncidentBulkSource,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.update")),
):
    """Set Source on many incidents (#153). Only incidents with no source are
    changed unless `overwrite` is true. Each change is audited on its own."""
    org_id = str(current_user.org_id)
    changed, skipped, not_found = await incident_service.bulk_set_source(
        db, org_id, data.ids, data.source, data.overwrite,
    )
    for incident, old_source in changed:
        await audit_service.log(
            db=db,
            org_id=org_id,
            action="incident.source_changed",
            entity_type="incident",
            entity_id=str(incident.id),
            actor_label=current_user.email,
            entity_label=f"{incident.incident_ref} - {incident.title}",
            user_id=str(current_user.id),
            request=request,
            diff={"from": old_source, "to": data.source, "bulk": True},
        )
    await db.commit()

    # Source shows on report covers; regenerate like a single edit does.
    from app.services import report_regen_service
    for incident, _ in changed:
        await publish_ws(str(incident.id), "incident:updated",
                         IncidentOut.model_validate(incident).model_dump(mode="json"))
        await report_regen_service.maybe_trigger_report_regen(db, str(incident.id), org_id)

    result = IncidentBulkResult(updated=len(changed), skipped=skipped, not_found=not_found)
    return {"data": result, "error": None}


@router.get("/{incident_id}")
async def get_incident(
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.read")),
):
    incident = await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    return {"data": IncidentOut.model_validate(incident), "error": None}


@router.put("/{incident_id}")
async def update_incident(
    request: Request,
    incident_id: str,
    data: IncidentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.update")),
):
    incident = await incident_service.get_incident(db, incident_id, str(current_user.org_id))

    # Capture significant field values before the service modifies them
    old = incident_audit.snapshot(incident)

    updated = await incident_service.update_incident(db, incident, data)

    await incident_audit.log_field_changes(
        db, data, old,
        org_id=str(current_user.org_id),
        entity_type="incident",
        entity_id=str(updated.id),
        actor_label=current_user.email,
        entity_label=f"{updated.incident_ref} - {updated.title}",
        user_id=str(current_user.id),
        request=request,
    )

    out = IncidentOut.model_validate(updated)
    await publish_ws(incident_id, "incident:updated", out.model_dump(mode="json"))

    from app.services import report_regen_service
    await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))

    return {"data": out, "error": None}


@router.delete("/{incident_id}", status_code=204)
async def delete_incident(
    request: Request,
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.delete")),
):
    incident = await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        action="incident.deleted",
        entity_type="incident",
        entity_id=str(incident.id),
        actor_label=current_user.email,
        entity_label=f"{incident.incident_ref} - {incident.title}",
        risk_level="high",
        user_id=str(current_user.id),
        request=request,
    )
    await incident_service.delete_incident(db, incident)


@router.get("/{incident_id}/stats", response_model=IncidentStats)
async def get_incident_stats(
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.read")),
):
    # Verify access
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    return await incident_service.get_stats(db, incident_id)


@router.get("/{incident_id}/external-refs", response_model=list[ExternalRefOut])
async def list_external_refs(
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.read")),
):
    incident = await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    return [ExternalRefOut.model_validate(r) for r in incident.external_refs]


@router.post("/{incident_id}/external-refs", status_code=201)
async def add_external_ref(
    incident_id: str,
    data: ExternalRefCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("incidents.update")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    ref = await incident_service.add_external_ref(
        db, incident_id, data.external_source, data.external_ref, data.external_url
    )
    return {"data": ExternalRefOut.model_validate(ref), "error": None}
