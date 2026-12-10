from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.permissions import require_permission
from app.schemas.ioc import (
    IOCBulkImport,
    IOCCreate,
    IOCDetected,
    IOCOut,
    IOCTimelineLinkOut,
    IOCUpdate,
)
from app.services import audit_service, incident_service, ioc_service

router = APIRouter(tags=["iocs"])


@router.get("/incidents/{incident_id}/iocs")
async def list_iocs(
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.read")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    iocs = await ioc_service.list_iocs(db, incident_id)
    return {"data": [IOCOut.model_validate(i) for i in iocs], "error": None}


@router.post("/incidents/{incident_id}/iocs", status_code=201)
async def create_ioc(
    incident_id: str,
    data: IOCCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.create")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    ioc = await ioc_service.create_ioc(db, incident_id, data, str(current_user.id))
    from app.services import report_regen_service
    from app.services.enrichment_service import trigger_enrichment_for_new_ioc
    enrichment_queued = await trigger_enrichment_for_new_ioc(str(ioc.id), str(current_user.org_id), db)
    await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))
    return {"data": IOCOut.model_validate(ioc), "meta": {"enrichment_queued": enrichment_queued}, "error": None}


@router.post("/incidents/{incident_id}/iocs/bulk", status_code=201)
async def bulk_import_iocs(
    incident_id: str,
    data: IOCBulkImport,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.create")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    iocs = await ioc_service.bulk_import(db, incident_id, data.text, str(current_user.id))
    from app.services import report_regen_service
    from app.services.integration_service import get_enabled_plugins_for_org
    plugins = await get_enabled_plugins_for_org(str(current_user.org_id), "ti", db)
    enrichment_queued = False
    if plugins:
        from app.workers.tasks import enrich_ioc as enrich_task
        for ioc in iocs:
            enrich_task.delay(str(ioc.id))
        enrichment_queued = True
    await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))
    return {"data": [IOCOut.model_validate(i) for i in iocs], "meta": {"enrichment_queued": enrichment_queued}, "error": None}


@router.post("/incidents/{incident_id}/iocs/detect", response_model=list[IOCDetected])
async def detect_iocs(
    incident_id: str,
    data: IOCBulkImport,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.read")),
):
    """Detect IOCs in text without saving. Used by the auto-detect modal."""
    return ioc_service.auto_detect(data.text)


@router.put("/incidents/{incident_id}/iocs/{ioc_id}")
async def update_ioc(
    incident_id: str,
    ioc_id: str,
    data: IOCUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.update")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    ioc = await ioc_service.get_ioc(db, ioc_id, incident_id)
    updated = await ioc_service.update_ioc(db, ioc, data)

    from app.services import report_regen_service
    await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))

    return {"data": IOCOut.model_validate(updated), "error": None}


@router.delete("/incidents/{incident_id}/iocs/{ioc_id}", status_code=204)
async def delete_ioc(
    incident_id: str,
    ioc_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.delete")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    ioc = await ioc_service.get_ioc(db, ioc_id, incident_id)
    await ioc_service.delete_ioc(db, ioc)

    from app.services import report_regen_service
    await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))


@router.post("/iocs/{ioc_id}/enrich", status_code=202)
async def enrich_ioc(
    ioc_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.create")),
):
    """Manually trigger re-enrichment for an IOC. Only queues Celery task if TI plugins are enabled."""
    from app.services.integration_service import get_enabled_plugins_for_org
    await ioc_service.require_ioc_in_org(db, ioc_id, str(current_user.org_id))
    plugins = await get_enabled_plugins_for_org(str(current_user.org_id), "ti", db)
    if not plugins:
        return {"data": {"ioc_id": ioc_id, "enrichment_queued": False}, "meta": {}, "error": None}
    from app.workers.tasks import enrich_ioc as enrich_task
    enrich_task.delay(ioc_id)
    return {"data": {"ioc_id": ioc_id, "enrichment_queued": True}, "meta": {}, "error": None}


@router.post("/iocs/{ioc_id}/ai/narrative", status_code=202)
async def ioc_ai_narrative(
    ioc_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.create")),
):
    """Generate an AI plain-English enrichment narrative for an IOC (premium)."""
    from fastapi import HTTPException

    from app.core.feature_flags import check_feature
    if not check_feature("ai_summaries"):
        raise HTTPException(status_code=403, detail="AI narratives require premium plan")
    from app.api.v1.ai import require_ai_enabled
    from app.workers.tasks import generate_ai_ioc_narrative
    await ioc_service.require_ioc_in_org(db, ioc_id, str(current_user.org_id))
    await require_ai_enabled(db, str(current_user.org_id))
    generate_ai_ioc_narrative.delay(ioc_id, str(current_user.id))
    return {"data": {"ioc_id": ioc_id, "status": "narrative_queued"}, "meta": {}, "error": None}


# ── IOC <-> timeline entry links (#152) ───────────────────────────────────────

@router.get("/incidents/{incident_id}/ioc-links")
async def list_ioc_links(
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.read")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    links = await ioc_service.list_timeline_links(db, incident_id)
    return {"data": [IOCTimelineLinkOut.model_validate(link) for link in links], "error": None}


async def _audit_link(db, request, current_user, action: str, ioc, entry) -> None:
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        actor_label=current_user.email,
        action=action,
        entity_type="ioc",
        entity_id=str(ioc.id),
        entity_label=f"{ioc.ioc_type}: {ioc.value}",
        diff={"incident_id": str(ioc.incident_id), "timeline_entry_id": str(entry.id)},
        request=request,
    )


@router.post("/incidents/{incident_id}/iocs/{ioc_id}/links/{entry_id}", status_code=201)
async def link_ioc_to_entry(
    request: Request,
    incident_id: str,
    ioc_id: str,
    entry_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.update")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    ioc, entry, created = await ioc_service.link_to_timeline(db, incident_id, ioc_id, entry_id)
    if created:
        await _audit_link(db, request, current_user, "ioc.linked", ioc, entry)
        from app.services import report_regen_service
        await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))
    await db.commit()
    return {"data": {"ioc_id": str(ioc.id), "timeline_entry_id": str(entry.id), "created": created},
            "error": None}


@router.delete("/incidents/{incident_id}/iocs/{ioc_id}/links/{entry_id}", status_code=204)
async def unlink_ioc_from_entry(
    request: Request,
    incident_id: str,
    ioc_id: str,
    entry_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("iocs.update")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    ioc, entry, removed = await ioc_service.unlink_from_timeline(db, incident_id, ioc_id, entry_id)
    if removed:
        await _audit_link(db, request, current_user, "ioc.unlinked", ioc, entry)
        from app.services import report_regen_service
        await report_regen_service.maybe_trigger_report_regen(db, incident_id, str(current_user.org_id))
    await db.commit()
