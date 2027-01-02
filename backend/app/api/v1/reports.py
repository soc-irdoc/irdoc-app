"""
Report endpoints - Phase 3.

POST   /incidents/{id}/reports          → enqueue generation
GET    /incidents/{id}/reports          → list generated reports
GET    /reports/{id}                    → status + metadata
GET    /reports/{id}/download           → stream file
DELETE /reports/{id}                    → delete report
"""
import io

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.permissions import require_permission
from app.models.incident import Incident
from app.models.report import Report
from app.models.template import ReportTemplate
from app.schemas.report import ReportGenerateRequest, ReportOut
from app.services import incident_service, report_service
from app.services.report_filename import build_report_filename, content_disposition
from app.services.storage.resolver import get_storage_backend

router = APIRouter(tags=["reports"])


@router.post("/incidents/{incident_id}/reports", status_code=202)
async def enqueue_report(
    incident_id: str,
    request: ReportGenerateRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("reports.generate")),
):
    report = await report_service.enqueue_report(
        db=db,
        incident_id=incident_id,
        request=request,
        generated_by=str(current_user.id),
        org_id=str(current_user.org_id),
    )
    return {"data": ReportOut.model_validate(report), "error": None}


@router.get("/incidents/{incident_id}/reports")
async def list_reports(
    incident_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("reports.read")),
):
    await incident_service.get_incident(db, incident_id, str(current_user.org_id))
    reports = await report_service.list_reports(db, incident_id)
    return {
        "data": [ReportOut.model_validate(r) for r in reports],
        "meta": {"total": len(reports)},
        "error": None,
    }


@router.get("/reports/{report_id}", response_model=ReportOut)
async def get_report(
    report_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("reports.read")),
):
    report = await report_service.get_report(db, report_id, str(current_user.org_id))
    return ReportOut.model_validate(report)


@router.get("/reports/{report_id}/download")
async def download_report(
    report_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("reports.read")),
):
    report = await report_service.get_report(db, report_id, str(current_user.org_id))
    return await report_file_response(db, report)


async def report_file_response(db: AsyncSession, report: Report) -> StreamingResponse:
    """The report's PDF, named from its template's pattern. Also used by the
    API-key download route."""
    if report.status != "ready" or not report.storage_path:
        raise HTTPException(status_code=404, detail="Report not ready or file not found")

    backend = get_storage_backend()
    file_bytes = await backend.retrieve(report.storage_path)
    filename = await _download_name(db, report)

    return StreamingResponse(
        io.BytesIO(file_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(filename)},
    )


async def _download_name(db: AsyncSession, report: Report) -> str:
    """From the template's file name pattern (#201)."""
    incident = await db.get(Incident, report.incident_id)
    template = await db.get(ReportTemplate, report.report_template_id) if report.report_template_id else None
    return build_report_filename(
        template.filename_pattern if template else None,
        incident_ref=incident.incident_ref if incident else None,
        incident_title=incident.title if incident else None,
        template_name=template.name if template else None,
        severity=incident.severity if incident else None,
        status=report.incident_status or (incident.status if incident else None),
        date=(report.generated_at or report.created_at).strftime("%Y-%m-%d"),
        version=report.version_number,
    )


@router.delete("/reports/{report_id}", status_code=204)
async def delete_report(
    report_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("reports.generate")),
):
    report = await report_service.get_report(db, report_id, str(current_user.org_id))
    await report_service.delete_report(db, report)
