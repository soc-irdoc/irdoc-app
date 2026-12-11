"""
Celery tasks.
Phase 1: verify_file_hash and auto_detect_iocs_from_entry are functional.
Phase 3: generate_report, generate_ai_summary, generate_ai_recommendations - fully implemented.
Phase 4: enrich_ioc, sync_to_sharepoint, send_notification.
"""
import asyncio
import hashlib
import logging

from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def run_async(coro):
    """Run an async coroutine from a sync Celery task.

    asyncio.run() creates a fresh event loop, runs the coroutine, and waits for
    all pending callbacks before closing the loop.  The worker engine pool is
    disposed *inside* the coroutine (while the loop is still active) so asyncpg
    can properly close connections - calling dispose() outside the loop left stale
    connections attached to the old loop, causing the next task to fail with
    "Future attached to a different loop".
    """
    async def _with_pool_cleanup():
        try:
            return await coro
        finally:
            from app.workers.db import dispose_worker_engine
            await dispose_worker_engine()

    return asyncio.run(_with_pool_cleanup())


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def verify_file_hash(self, attachment_id: str):
    """
    Re-verify SHA-256 after storage write.
    Logs and flags any mismatch as a security event.
    """
    async def _run():
        from sqlalchemy import select

        from app.models.attachment import Attachment
        from app.services.attachment_service import backend_for_attachment
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Attachment).where(Attachment.id == attachment_id))
            attachment = result.scalar_one_or_none()
            if not attachment:
                logger.warning("verify_file_hash: attachment %s not found", attachment_id)
                return

            backend = await backend_for_attachment(db, attachment)
            try:
                data = await backend.retrieve(attachment.stored_path)
            except FileNotFoundError:
                logger.error("verify_file_hash: file not found in storage: %s", attachment.stored_path)
                return

            computed = hashlib.sha256(data).hexdigest()
            if computed != attachment.sha256:
                logger.critical(
                    "INTEGRITY VIOLATION: attachment %s sha256 mismatch. "
                    "DB=%s computed=%s",
                    attachment_id, attachment.sha256, computed,
                )
            else:
                logger.debug("verify_file_hash: attachment %s OK (%s)", attachment_id, computed[:16])

    run_async(_run())


@celery_app.task(bind=True, max_retries=2)
def auto_detect_iocs_from_entry(self, entry_id: str):
    """
    Scan timeline entry description for IOC patterns.
    Logs detections - surface to UI in a future iteration.
    """
    async def _run():
        from sqlalchemy import select

        from app.models.timeline import TimelineEntry
        from app.services.ioc_service import auto_detect
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(TimelineEntry).where(TimelineEntry.id == entry_id))
            entry = result.scalar_one_or_none()
            if not entry:
                return

            detected = auto_detect(entry.description)
            if detected:
                logger.info(
                    "auto_detect: entry %s - found %d IOC(s): %s",
                    entry_id,
                    len(detected),
                    [d.value for d in detected[:5]],
                )

    run_async(_run())


async def _report_narrative(db, report, payload) -> str:
    """The AI text of a report. The org comes from the incident: passing org_id to
    generate_report would also start SharePoint uploads for manual reports."""
    from sqlalchemy import select

    from app.models.report import Report
    from app.models.template import ReportTemplate
    from app.services import ai_generation_service, ai_prompts
    from app.services.ai_config_service import get_ai_config

    config = await get_ai_config(db, payload.incident.org_id)
    custom_prompts = config.custom_prompts if config else None

    # Audience from template destination (management/analyst/legal/custom)
    audience = None
    if report.report_template_id:
        audience = (await db.execute(
            select(ReportTemplate.destination).where(ReportTemplate.id == report.report_template_id)
        )).scalar_one_or_none()
    key = ai_prompts.report_prompt_key(audience)

    # Delta context from the previous AI version of the same template. Not after
    # the prompt changed: an update keeps the old wording, so the new
    # instructions would have no effect (#212).
    previous = (await db.execute(
        select(Report)
        .where(
            Report.incident_id == report.incident_id,
            Report.report_template_id == report.report_template_id,
            Report.is_ai_assisted.is_(True),
            Report.status == "ready",
            Report.id != report.id,
        )
        .order_by(Report.version_number.desc())
        .limit(1)
    )).scalar_one_or_none()
    previous_narrative = previous.ai_raw_content if previous else None
    if previous and ai_prompts.changed_since(custom_prompts, key, previous.created_at):
        previous_narrative = None

    return await ai_generation_service.generate(
        db,
        config,
        ai_prompts.report_prompt(
            payload, key=key, custom_prompts=custom_prompts, previous_narrative=previous_narrative or None,
            max_timeline_events=config.max_timeline_events if config else 20,
        ),
        feature="report",
        entity_type="report",
        entity_id=str(report.id),
        user_id=str(report.generated_by) if report.generated_by else None,
    )


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def generate_report(self, report_id: str, include_ai: bool = False, org_id: str | None = None, trigger_sharepoint: bool = False):
    async def _run():
        from datetime import datetime, timezone

        from sqlalchemy import select

        from app.models.pdf_template import PdfTemplate
        from app.models.report import Report
        from app.models.template import ReportTemplate
        from app.models.user import User
        from app.services.ai_service import AIError
        from app.services.graph_renderer import render_graph_svg
        from app.services.graph_service import build_graph
        from app.services.report_renderer import (
            build_report_payload,
            render_incident_pdf,
            render_incident_pdf_from_schema,
        )
        from app.services.storage.resolver import get_storage_backend
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Report).where(Report.id == report_id))
            report = result.scalar_one_or_none()
            if not report:
                logger.error("generate_report: report %s not found", report_id)
                return

            report.status = "generating"
            await db.commit()

            try:
                user_result = await db.execute(select(User).where(User.id == report.generated_by))
                analyst = user_result.scalar_one_or_none()
                if not analyst:
                    user_result = await db.execute(select(User).where(User.role == "admin").limit(1))
                    analyst = user_result.scalar_one()

                payload = await build_report_payload(
                    incident_id=str(report.incident_id),
                    analyst=analyst,
                    db=db,
                )
                report.incident_status = payload.incident.status
                graph_data = await build_graph(str(report.incident_id), db)
                payload.graph_svg = render_graph_svg(graph_data)

                if include_ai:
                    from app.core.feature_flags import check_feature
                    if check_feature("ai_summaries"):
                        report.ai_raw_content = await _report_narrative(db, report, payload)
                        payload.ai_executive_summary = report.ai_raw_content
                elif report.ai_raw_content:
                    payload.ai_executive_summary = report.ai_raw_content  # written by an AI assistant (#209)

                if report.report_template_id:
                    rt_result = await db.execute(
                        select(ReportTemplate).where(ReportTemplate.id == report.report_template_id)
                    )
                    report_template = rt_result.scalar_one_or_none()
                    if not report_template:
                        raise RuntimeError(f"ReportTemplate {report.report_template_id} not found")

                    schema_json = report_template.schema_json or []
                    brand = {
                        "logo_data_uri": report_template.logo_data_uri,
                        "primary_colour": report_template.primary_colour or "#F97316",
                        "company_name": report_template.company_name,
                    }
                    file_bytes = render_incident_pdf_from_schema(
                        payload=payload,
                        schema_json=schema_json,
                        brand=brand,
                        classification=report.classification.upper(),
                    )
                else:
                    pdf_template = None
                    if report.pdf_template_id:
                        pt_result = await db.execute(
                            select(PdfTemplate).where(PdfTemplate.id == report.pdf_template_id)
                        )
                        pdf_template = pt_result.scalar_one_or_none()

                    file_bytes = render_incident_pdf(
                        payload=payload,
                        pdf_template=pdf_template,
                        classification=report.classification.upper(),
                    )

                backend = get_storage_backend()
                storage_path = f"reports/{report.incident_id}/{report_id}.pdf"
                await backend.store(file_bytes, storage_path)

                report.status = "ready"
                report.storage_path = storage_path
                report.generated_at = datetime.now(timezone.utc)
                await db.commit()

                logger.info(
                    "generate_report: %s completed - %d bytes at %s",
                    report_id, len(file_bytes), storage_path,
                )

                try:
                    _emit_ws(str(report.incident_id), "report:ready", {"report_id": report_id})
                except Exception as ws_err:
                    logger.warning("generate_report: WS emit failed: %s", ws_err)

                if (report.is_ai_assisted or trigger_sharepoint) and org_id:
                    push_report_to_sharepoint.delay(report_id, org_id)

            except Exception as exc:
                if isinstance(exc, AIError):
                    logger.warning("generate_report: no AI text for %s: %s", report_id, exc)
                else:
                    logger.exception("generate_report: failed for %s: %s", report_id, exc)
                try:
                    report.status = "failed"
                    report.error_message = str(exc)[:500]
                    await db.commit()
                except Exception:
                    logger.warning("generate_report: could not persist failed status for %s", report_id)
                if isinstance(exc, AIError) and not exc.temporary:
                    return  # a wrong key or model doesn't fix itself
                raise self.retry(exc=exc)

    run_async(_run())


def _emit_ws(incident_id: str, event: str, data: dict):
    """Best-effort Socket.io event emission from worker context via Redis pub/sub."""
    import json

    import redis as redis_sync

    from app.core.config import settings

    r = redis_sync.from_url(settings.REDIS_URL)
    payload = json.dumps({"incident_id": incident_id, "event": event, "data": data})
    r.publish(f"irp:ws:{incident_id}", payload)
    r.close()


async def _auto_regenerate_reports(incident_id: str, org_id: str, token: str, session_factory=None):
    """Body of auto_regenerate_reports; split out so tests can pass a session factory."""
    from app.services import report_regen_service as regen

    r = regen._redis_client()
    try:
        if not regen.is_latest_token(r, incident_id, token):
            logger.info("auto_regenerate_reports: superseded by a newer change for %s", incident_id)
            return
    finally:
        r.close()

    if session_factory is None:
        from app.workers.db import WorkerSessionLocal
        session_factory = WorkerSessionLocal

    async with session_factory() as db:
        jobs = await regen.create_regeneration_reports(db, incident_id, org_id)

    for job in jobs:
        generate_report.apply_async(
            args=[job.report_id],
            kwargs={
                "include_ai": job.include_ai,
                "org_id": org_id,
                "trigger_sharepoint": job.trigger_sharepoint,
            },
        )


@celery_app.task(bind=True, max_retries=2)
def auto_regenerate_reports(self, incident_id: str, org_id: str, token: str):
    """Debounced regeneration of every report already generated for an incident.

    Scheduled by report_regen_service.maybe_trigger_report_regen on each incident
    change; runs are skipped when a newer change has re-armed the debounce.
    """
    run_async(_auto_regenerate_reports(incident_id, org_id, token))


async def _generate_incident_text(incident_id: str, user_id: str | None, feature: str, session_factory=None) -> str | None:
    """Body of the summary and recommendations tasks: write the text, save it on
    the incident and tell the people who have it open, also when it fails."""
    from sqlalchemy import select

    from app.core.feature_flags import check_feature
    from app.models.incident import Incident
    from app.models.user import User
    from app.services import ai_generation_service, ai_prompts
    from app.services.ai_config_service import get_ai_config
    from app.services.ai_service import AIError
    from app.services.report_renderer.payload import build_report_payload

    if not check_feature("ai_summaries"):
        logger.warning("AI %s: ai_summaries feature not enabled", feature)
        return None
    if session_factory is None:
        from app.workers.db import WorkerSessionLocal
        session_factory = WorkerSessionLocal

    try:
        async with session_factory() as db:
            incident = (await db.execute(select(Incident).where(Incident.id == incident_id))).scalar_one_or_none()
            if not incident:
                return None
            analyst = (await db.execute(
                select(User).where(User.org_id == incident.org_id, User.role == "admin").limit(1)
            )).scalar_one_or_none()
            if not analyst:
                return None
            payload = await build_report_payload(incident_id=incident_id, analyst=analyst, db=db)
            config = await get_ai_config(db, incident.org_id)
            build = ai_prompts.report_prompt if feature == "summary" else ai_prompts.recommendations_prompt
            text = await ai_generation_service.generate(
                db,
                config,
                build(
                    payload, custom_prompts=config.custom_prompts if config else None,
                    max_timeline_events=config.max_timeline_events if config else 20,
                ),
                feature=feature,
                entity_type="incident",
                entity_id=incident_id,
                user_id=user_id,
            )
            # Loaded again: the incident may have been edited while the AI was writing
            incident = (await db.execute(
                select(Incident).where(Incident.id == incident_id).execution_options(populate_existing=True)
            )).scalar_one_or_none()
            if incident is None:
                return None
            setattr(incident, f"ai_{feature}", text)
            await db.commit()
    except Exception as exc:
        message = str(exc) if isinstance(exc, AIError) else "Something went wrong. Check the worker log."
        logger.warning("AI %s for incident %s failed: %s", feature, incident_id, exc)
        _emit_ai_event(incident_id, f"ai:{feature}_failed", {"incident_id": incident_id, "message": message})
        if isinstance(exc, AIError):
            return None
        raise
    logger.info("AI %s: completed for incident %s", feature, incident_id)
    _emit_ai_event(incident_id, f"ai:{feature}_ready", {"incident_id": incident_id, feature: text})
    return text


def _emit_ai_event(incident_id: str, event: str, data: dict) -> None:
    try:
        _emit_ws(incident_id, event, data)
    except Exception as ws_err:
        logger.warning("%s: WS emit failed: %s", event, ws_err)


@celery_app.task(bind=True, max_retries=2, soft_time_limit=300, time_limit=360)
def generate_ai_summary(self, incident_id: str, user_id: str | None = None) -> str | None:
    """Generate AI executive summary for an incident (standalone, not tied to a report)."""
    return run_async(_generate_incident_text(incident_id, user_id, "summary"))


@celery_app.task(bind=True, max_retries=2, soft_time_limit=300, time_limit=360)
def generate_ai_recommendations(self, incident_id: str, user_id: str | None = None) -> str | None:
    """Generate AI recommendations for an incident."""
    return run_async(_generate_incident_text(incident_id, user_id, "recommendations"))


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def enrich_ioc(self, ioc_id: str):
    """
    Multi-provider IOC enrichment (VT, AbuseIPDB, Shodan).
    Runs all enabled TI plugins, merges results, recalculates confidence.
    Emits ioc:enriched WebSocket event on completion.
    """
    async def _run():
        # Ensure all plugins are loaded
        import app.plugins  # noqa: F401 - triggers auto-registration
        from app.services.enrichment_service import enrich_ioc as do_enrich
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            enrichment = await do_enrich(ioc_id, db)
            if enrichment:
                # Reload ioc for confidence value
                from sqlalchemy import select

                from app.models.ioc import IOC
                result = await db.execute(select(IOC).where(IOC.id == ioc_id))
                ioc = result.scalar_one_or_none()
                if ioc:
                    try:
                        _emit_ws(
                            str(ioc.incident_id),
                            "ioc:enriched",
                            {"ioc_id": ioc_id, "enrichment": enrichment, "confidence": ioc.confidence},
                        )
                    except Exception as ws_err:
                        logger.warning("enrich_ioc: WS emit failed: %s", ws_err)

    try:
        run_async(_run())
    except Exception as exc:
        logger.exception("enrich_ioc: failed for %s: %s", ioc_id, exc)
        raise self.retry(exc=exc)


@celery_app.task(bind=True, max_retries=3, default_retry_delay=120)
def sync_to_sharepoint(self, incident_id: str, policy_id: str):
    """
    Debounced SharePoint sync. Renders a PDF report and uploads to SharePoint
    using the policy's linked report template and destination_config credentials.
    """
    async def _run():
        from datetime import datetime, timezone

        from sqlalchemy import select

        import app.plugins  # noqa: F401 - loads SharePointPlugin
        from app.models.report import SyncPolicy
        from app.plugins.registry import PLUGINS
        from app.services.integration_service import decrypt_config
        from app.services.report_renderer import build_report_payload, render_incident_pdf
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(SyncPolicy).where(SyncPolicy.id == policy_id))
            policy = result.scalar_one_or_none()
            if not policy or not policy.is_active:
                logger.info("sync_to_sharepoint: policy %s inactive or missing", policy_id)
                return

            # Load analyst (admin user for background renders)
            from app.models.user import User
            result = await db.execute(select(User).where(User.role == "admin").limit(1))
            analyst = result.scalar_one_or_none()
            if not analyst:
                return

            payload = await build_report_payload(incident_id=incident_id, analyst=analyst, db=db)
            report_bytes = render_incident_pdf(payload=payload)

            from app.services.report_filename import build_report_filename
            filename = build_report_filename(
                policy.destination_config.get("filename_pattern", "{incident_ref}.pdf"),
                incident_ref=payload.incident.incident_ref,
                incident_title=payload.incident.title,
                severity=payload.incident.severity,
                status=payload.incident.status,
            )

            # Decrypt destination config + upload
            config = decrypt_config(dict(policy.destination_config))
            sp_plugin = PLUGINS.get("sharepoint")
            if not sp_plugin:
                raise RuntimeError("SharePoint plugin not loaded")

            # payload.incident is guaranteed non-None - build_report_payload raises on missing incident
            sharepoint_url = await sp_plugin().push_report(
                report_bytes, filename, {**config, "_incident_ref": payload.incident.incident_ref}
            )

            policy.last_synced_at = datetime.now(timezone.utc)
            policy.last_sync_status = "success"
            policy.last_error = None
            await db.commit()

            logger.info("sync_to_sharepoint: incident %s → %s", incident_id, sharepoint_url)

            try:
                _emit_ws(incident_id, "sync:complete", {"policy_id": policy_id, "url": sharepoint_url})
            except Exception as ws_err:
                logger.warning("sync_to_sharepoint: WS emit failed: %s", ws_err)

            # Also fire notifications
            send_notification.delay(
                str(analyst.org_id), "sync.complete",
                {"ref": payload.incident.incident_ref, "url": sharepoint_url}
            )

    try:
        run_async(_run())
    except Exception as exc:
        logger.exception("sync_to_sharepoint: failed incident=%s policy=%s: %s", incident_id, policy_id, exc)
        # `except ... as exc` unbinds `exc` once this block exits, so capture the
        # message now rather than referencing `exc` from the nested closure below.
        error_message = str(exc)[:500]

        async def _mark_failed():
            from sqlalchemy import select

            from app.models.report import SyncPolicy
            from app.workers.db import WorkerSessionLocal as AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(SyncPolicy).where(SyncPolicy.id == policy_id))
                policy = result.scalar_one_or_none()
                if policy:
                    policy.last_sync_status = "failed"
                    policy.last_error = error_message
                    await db.commit()
        run_async(_mark_failed())
        raise self.retry(exc=exc)


@celery_app.task(bind=True, max_retries=2)
def send_notification(self, org_id: str, event: str, payload: dict):
    """
    Send event notification to all enabled comms plugins (Slack, Teams) for the org.
    """
    async def _run():
        import app.plugins  # noqa: F401
        from app.services.integration_service import get_enabled_plugins_for_org
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            plugins = await get_enabled_plugins_for_org(org_id, "comms", db)
            for plugin, config in plugins:
                try:
                    ok = await plugin.send_notification(event, payload, config)
                    logger.debug("send_notification: %s → %s = %s", plugin.name, event, ok)
                except Exception as exc:
                    logger.warning("send_notification: %s failed: %s", plugin.name, exc)

    run_async(_run())


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def push_report_to_sharepoint(self, report_id: str, org_id: str):
    """Push an already-generated report PDF to SharePoint and store the returned webUrl."""
    async def _run():
        from sqlalchemy import select

        import app.plugins  # noqa: F401 - loads SharePointPlugin
        from app.models.incident import Incident
        from app.models.report import Report
        from app.models.template import ReportTemplate
        from app.plugins.registry import PLUGINS
        from app.services.integration_service import decrypt_config, get_integration
        from app.services.storage.resolver import get_storage_backend
        from app.workers.db import WorkerSessionLocal as AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            report = (await db.execute(select(Report).where(Report.id == report_id))).scalar_one_or_none()
            if not report or report.status != "ready" or not report.storage_path:
                logger.info("push_report_to_sharepoint: skipping %s - not ready or no storage_path", report_id)
                return

            sp_record = await get_integration(org_id, "sharepoint", db)
            if not sp_record or not sp_record.is_enabled:
                return

            config = decrypt_config(sp_record.config)
            backend = get_storage_backend()
            file_bytes = await backend.retrieve(report.storage_path)

            template_name = "Incident Report"
            if report.report_template_id:
                tmpl = (await db.execute(
                    select(ReportTemplate).where(ReportTemplate.id == report.report_template_id)
                )).scalar_one_or_none()
                if tmpl:
                    template_name = tmpl.name

            incident = (await db.execute(
                select(Incident).where(Incident.id == report.incident_id)
            )).scalar_one_or_none()

            from app.services.report_filename import build_report_filename
            filename = build_report_filename(
                config.get("filename_pattern"),
                incident_ref=incident.incident_ref if incident else None,
                incident_title=incident.title if incident else None,
                severity=incident.severity if incident else None,
                status=incident.status if incident else None,
                template_name=template_name,
                version=report.version_number,
            )

            sp_plugin = PLUGINS.get("sharepoint")
            if not sp_plugin:
                raise RuntimeError("SharePoint plugin not loaded")

            if incident is None:
                logger.warning("push_report_to_sharepoint: incident not found for report=%s, uploading to library root", report_id)
            incident_ref = incident.incident_ref if incident else ""
            sharepoint_url = await sp_plugin().push_report(
                file_bytes, filename, {**config, "_incident_ref": incident_ref}
            )

            report.sharepoint_url = sharepoint_url
            await db.commit()

            logger.info("push_report_to_sharepoint: %s → %s", report_id, sharepoint_url)

            try:
                _emit_ws(str(report.incident_id), "report:sharepoint_synced", {
                    "report_id": report_id,
                    "sharepoint_url": sharepoint_url,
                })
            except Exception as ws_err:
                logger.warning("push_report_to_sharepoint: WS emit failed: %s", ws_err)

    try:
        run_async(_run())
    except Exception as exc:
        logger.exception("push_report_to_sharepoint: failed report=%s: %s", report_id, exc)
        raise self.retry(exc=exc)


@celery_app.task
def process_expired_sync_locks():
    """
    Beat task: scan for debounce keys that are about to expire and enqueue sync tasks.
    Runs every 10 seconds via Celery Beat.

    Note: With Redis keyspace notifications (notify-keyspace-events Ex) enabled,
    expiry events trigger this via a subscriber. This beat task is a safety net
    for environments where keyspace notifications are not available.
    """
    import redis as redis_sync

    from app.core.config import settings

    r = redis_sync.from_url(settings.REDIS_URL)
    try:
        # Scan for legacy per-policy sync_pending keys
        keys = list(r.scan_iter("sync_pending:*", count=100))
        for key in keys:
            ttl = r.ttl(key)
            # Key expired (TTL = -2) or about to expire (TTL <= 2s) → fire sync
            if ttl == -2 or (0 <= ttl <= 2):
                try:
                    parts = key.decode().split(":")
                    if len(parts) == 3:
                        _, incident_id, policy_id = parts
                        sync_to_sharepoint.delay(incident_id, policy_id)
                        r.delete(key)
                        logger.info("process_expired_sync_locks: fired sync incident=%s policy=%s", incident_id, policy_id)
                except Exception as exc:
                    logger.warning("process_expired_sync_locks: failed to parse key %s: %s", key, exc)
    finally:
        r.close()


async def _generate_ioc_narrative(ioc_id: str, user_id: str | None, session_factory=None) -> None:
    from sqlalchemy import select

    from app.core.feature_flags import check_feature
    from app.models.incident import Incident
    from app.models.ioc import IOC
    from app.services import ai_generation_service, ai_prompts
    from app.services.ai_config_service import get_ai_config

    if not check_feature("ai_summaries"):
        return
    if session_factory is None:
        from app.workers.db import WorkerSessionLocal
        session_factory = WorkerSessionLocal

    async with session_factory() as db:
        row = (await db.execute(
            select(IOC, Incident.org_id).join(Incident, Incident.id == IOC.incident_id).where(IOC.id == ioc_id)
        )).first()
        if row is None or not row[0].enrichment:
            return
        ioc, org_id = row
        narrative = await ai_generation_service.generate(
            db, await get_ai_config(db, org_id), ai_prompts.ioc_prompt(ioc),
            feature="ioc_narrative", entity_type="ioc", entity_id=ioc_id, user_id=user_id,
        )
        ioc.enrichment = {**ioc.enrichment, "ai_narrative": narrative}
        await db.commit()
        _emit_ai_event(str(ioc.incident_id), "ioc:enriched", {
            "ioc_id": ioc_id, "enrichment": ioc.enrichment, "confidence": ioc.confidence,
        })


@celery_app.task(bind=True, max_retries=2)
def generate_ai_ioc_narrative(self, ioc_id: str, user_id: str | None = None):
    """Generate a plain-English enrichment narrative for an IOC (premium)."""
    from app.services.ai_service import AIError

    try:
        run_async(_generate_ioc_narrative(ioc_id, user_id))
    except Exception as exc:
        logger.warning("generate_ai_ioc_narrative failed for ioc_id=%s: %s", ioc_id, exc)
        if isinstance(exc, AIError) and not exc.temporary:
            return
        raise self.retry(exc=exc)
