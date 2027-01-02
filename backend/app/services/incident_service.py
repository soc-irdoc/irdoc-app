"""
Incident service: CRUD, ref generation (INC-YYYY-NNNN), stats.
"""
import re
from datetime import UTC, datetime

import bleach
from fastapi import HTTPException, status
from sqlalchemy import case, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.incident_source import INCIDENT_SOURCE_LABELS
from app.core.severity import SEVERITIES, normalize_severity
from app.core.status import STATUSES
from app.models.attachment import Attachment
from app.models.incident import Incident, IncidentExternalRef
from app.models.ioc import IOC
from app.models.task import Task
from app.models.template import IncidentTemplate
from app.models.timeline import TimelineEntry
from app.models.user import User
from app.schemas.incident import (
    RICH_TEXT_FIELDS,
    IncidentCreate,
    IncidentStats,
    IncidentUpdate,
    text_version,
)

# What the Tiptap editor (StarterKit, Underline, TextStyle, Image, TaskList)
# writes, so that saved text comes back exactly as it was typed (#223).
_RICH_TEXT_TAGS = [
    "p", "br", "strong", "em", "u", "s", "b", "i", "code", "pre", "hr", "a", "div",
    "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "label", "input",
    "img", "span",
]
_RICH_TEXT_ATTRS: dict[str, list[str]] = {
    "ul": ["data-type"],
    "ol": ["start"],
    # data-type="taskItem" must survive alongside data-checked so Tiptap can
    # reconstruct task-list nodes when the HTML is reloaded.
    "li": ["data-type", "data-checked"],
    # Tiptap TaskItem renders checkboxes as <input type="checkbox"> - preserve
    # the type attribute so stored HTML is portable for future report rendering.
    "input": ["type", "checked"],
    "img": ["src", "alt"],
    # FontSize extension stores size as data-font-size="Npx"; CSS handles rendering.
    "span": ["data-font-size"],
    "a": ["href", "target", "rel"],
    "code": ["class"],
}
_RICH_TEXT_FIELDS = set(RICH_TEXT_FIELDS)

_MUTABLE_FIELDS = {
    "title", "status", "disposition", "source", "severity", "assigned_to",
    "executive_summary", "notes", "lessons_learned", "actions_todo",
    "affected_users", "attack_vector", "timeline_start", "timeline_end",
}

# Only image MIME types are safe as data: URIs in img src.
# data:text/html and data:application/javascript must be rejected.
_IMG_DATA_URI_RE = re.compile(
    r"^data:image/(png|jpe?g|gif|webp|svg\+xml);base64,", re.IGNORECASE
)


_LINK_RE = re.compile(r"^(https?:|mailto:)", re.IGNORECASE)
_LINK_REL = {"noopener", "noreferrer", "nofollow"}
_CODE_CLASS_RE = re.compile(r"^language-[\w+#-]{1,40}$")


def _allow_attr(tag: str, name: str, value: str) -> bool:
    if name not in _RICH_TEXT_ATTRS.get(tag, []):
        return False
    if tag == "img" and name == "src" and value.startswith("data:"):
        return bool(_IMG_DATA_URI_RE.match(value))
    if tag == "a":
        if name == "href":
            return bool(_LINK_RE.match(value.strip()))
        if name == "target":
            return value == "_blank"
        if name == "rel":
            return bool(value.split()) and set(value.split()) <= _LINK_REL
    if tag == "code":
        return bool(_CODE_CLASS_RE.match(value))
    if tag == "input" and name == "type":
        return value == "checkbox"
    if tag == "ol":
        return value.isdigit()
    return True


def _sanitize_html(value: str) -> str:
    return bleach.clean(value, tags=_RICH_TEXT_TAGS, attributes=_allow_attr,
                        protocols=["http", "https", "mailto", "data"], strip=True)


def format_ref(year: int, n: int) -> str:
    """The canonical incident reference: INC-YYYY-NNNN (at least 4 digits)."""
    return f"INC-{year}-{n:04d}"


async def ref_exists(db: AsyncSession, ref: str) -> Incident | None:
    """The incident holding `ref`, in any org (incident_ref is globally unique)."""
    result = await db.execute(select(Incident).where(Incident.incident_ref == ref))
    return result.scalar_one_or_none()


async def generate_ref(db: AsyncSession, org_id: str) -> str:
    """
    Generates INC-YYYY-NNNN. Thread-safe via DB sequence.
    Uses a PostgreSQL sequence per org per year.
    Falls back to a count-based approach for SQLite (test environments).

    Numbers already taken (e.g. set by a webhook caller's incident_number,
    #156) are skipped, so the counter never collides with them.
    """
    from sqlalchemy.exc import OperationalError

    year = datetime.now(UTC).year
    safe_org = re.sub(r'[^a-zA-Z0-9_]', '_', str(org_id))
    seq_name = f"incident_seq_{safe_org}_{year}"

    try:
        # Create sequence if it doesn't exist (PostgreSQL)
        await db.execute(
            text(f"CREATE SEQUENCE IF NOT EXISTS {seq_name} START 1")
        )

        async def next_n() -> int:
            return (await db.execute(text(f"SELECT nextval('{seq_name}')"))).scalar()
    except OperationalError:
        # SQLite fallback (test environments): use row count for uniqueness.
        # Do NOT rollback - the failed DDL statement does not taint the session.
        prefix = f"INC-{year}-"
        count_result = await db.execute(
            select(func.count()).select_from(Incident).where(
                Incident.incident_ref.like(f"{prefix}%")
            )
        )
        counter = [count_result.scalar() or 0]

        async def next_n() -> int:
            counter[0] += 1
            return counter[0]

    ref = format_ref(year, await next_n())
    while await ref_exists(db, ref):
        ref = format_ref(year, await next_n())
    return ref


async def create_incident(
    db: AsyncSession,
    org_id: str,
    data: IncidentCreate,
    created_by: str | None = None,
    created_via: str = "ui",
    created_by_key_id: str | None = None,
    incident_ref: str | None = None,
) -> Incident:
    """`incident_ref` overrides the generated reference; the caller checks it is free."""
    ref = incident_ref or await generate_ref(db, org_id)
    incident = Incident(
        org_id=org_id,
        incident_ref=ref,
        title=data.title,
        severity=data.severity,
        source=data.source,
        template_id=data.template_id,
        assigned_to=data.assigned_to,
        created_by=created_by,
    )
    db.add(incident)
    await db.flush()

    # Instantiate tasks from template
    if data.template_id:
        await _instantiate_template_tasks(db, incident.id, data.template_id)

    return incident


async def _instantiate_template_tasks(
    db: AsyncSession, incident_id: str, template_id: str
) -> None:
    result = await db.execute(
        select(IncidentTemplate).where(IncidentTemplate.id == template_id)
    )
    template = result.scalar_one_or_none()
    if not template:
        return

    for i, task_def in enumerate(template.tasks_json or []):
        task = Task(
            incident_id=incident_id,
            template_id=template_id,
            title=task_def.get("title", "Untitled task"),
            description=task_def.get("description"),
            phase=task_def.get("phase"),
            priority=task_def.get("priority", "medium"),
            sort_order=i,
        )
        db.add(task)
    await db.flush()


async def get_incident(db: AsyncSession, incident_id: str, org_id: str) -> Incident:
    result = await db.execute(
        select(Incident)
        .options(selectinload(Incident.external_refs), selectinload(Incident.assigned_user))
        .where(Incident.id == incident_id, Incident.org_id == org_id)
    )
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found")
    return incident


async def list_incidents(
    db: AsyncSession,
    org_id: str,
    status_filter: str | None = None,
    severity_filter: str | None = None,
    search: str | None = None,
    source_filter: str | None = None,
    page: int = 1,
    per_page: int = 50,
    sort: str = "created",
    order: str = "desc",
    external_ref: str | None = None,
) -> tuple[list[Incident], int]:
    query = (
        select(Incident)
        .options(selectinload(Incident.external_refs), selectinload(Incident.assigned_user))
        .where(Incident.org_id == org_id)
    )
    if external_ref:
        # Exact match on a linked ticket number (API-key lookup, #226)
        query = query.where(Incident.external_refs.any(IncidentExternalRef.external_ref == external_ref))
    if status_filter:
        query = query.where(Incident.status == status_filter)
    if severity_filter:
        query = query.where(Incident.severity == normalize_severity(severity_filter))
    if source_filter == "none":
        # "Not recorded": the backfill worklist for incidents older than #147.
        query = query.where(Incident.source.is_(None))
    elif source_filter:
        query = query.where(Incident.source == source_filter)
    if search:
        term = search.strip().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        pattern = f"%{term}%"
        query = query.where(or_(
            Incident.title.ilike(pattern, escape="\\"),
            Incident.incident_ref.ilike(pattern, escape="\\"),
        ))

    count_q = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_q)).scalar() or 0

    query = _apply_sort(query, sort, order)
    query = query.offset((page - 1) * per_page).limit(per_page)
    result = await db.execute(query)
    return list(result.scalars().all()), total


_SOURCES_BY_LABEL = tuple(sorted(INCIDENT_SOURCE_LABELS, key=lambda v: INCIDENT_SOURCE_LABELS[v].lower()))


def _rank(column, ordered_values: tuple[str, ...]):
    """Position of the value in ordered_values (unknown values last)."""
    return case(
        {value: i for i, value in enumerate(ordered_values)},
        value=column,
        else_=len(ordered_values),
    )


def _apply_sort(query, sort: str, order: str):
    """Sort the incidents list over the whole result, before paging (#128).

    Severity sorts by level and status by workflow order, not alphabetically.
    Ascending severity means most severe first, like ascending status means
    the start of the workflow first. Unassigned incidents sort last by owner
    in both directions. created_at and id break ties so pages are stable.
    """
    descending = order == "desc"
    if sort == "severity":
        # SEVERITIES runs critical -> low; "desc" (most severe first) is rank asc.
        key = _rank(Incident.severity, SEVERITIES)
        keys = [key.asc() if descending else key.desc()]
    elif sort == "status":
        key = _rank(Incident.status, STATUSES)
        keys = [key.desc() if descending else key.asc()]
    elif sort == "ref":
        keys = [Incident.incident_ref.desc() if descending else Incident.incident_ref.asc()]
    elif sort == "title":
        key = func.lower(Incident.title)
        keys = [key.desc() if descending else key.asc()]
    elif sort == "owner":
        query = query.outerjoin(User, Incident.assigned_to == User.id)
        name = func.lower(User.full_name)
        keys = [
            case((Incident.assigned_to.is_(None), 1), else_=0),
            name.desc() if descending else name.asc(),
        ]
    elif sort == "source":
        # By the label users see (#171); "Not recorded" last either way.
        key = _rank(Incident.source, _SOURCES_BY_LABEL)
        keys = [
            case((Incident.source.is_(None), 1), else_=0),
            key.desc() if descending else key.asc(),
        ]
    else:  # created
        keys = [Incident.created_at.desc() if descending else Incident.created_at.asc()]
    return query.order_by(*keys, Incident.created_at.desc(), Incident.id)


async def _check_text_versions(db: AsyncSession, incident: Incident, data: IncidentUpdate) -> None:
    """Refuses a text that was edited from an older version than the stored one:
    someone else saved meanwhile, and the user decides which version stays."""
    fields = [f for f in (data.base_versions or {}) if getattr(data, f) is not None]
    if not fields:
        return
    # Locked until the save commits, so two saves can't both pass the check
    stored = (await db.execute(
        select(*(getattr(Incident, f) for f in fields)).where(Incident.id == incident.id).with_for_update()
    )).one()
    for field, current in zip(fields, stored, strict=True):
        if text_version(current) != data.base_versions[field]:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": "text_conflict",
                "field": field,
                "message": "Someone else changed this text after you opened it.",
                "current": current or "",
                "version": text_version(current),
            })


async def update_incident(
    db: AsyncSession, incident: Incident, data: IncidentUpdate
) -> Incident:
    # Closing records how the investigation ended (#124) and what started it
    # (#147, for incidents created before Source existed). Checked before any
    # change is applied; reopening keeps both.
    if data.status == "closed":
        missing = []
        if not (data.disposition or incident.disposition):
            missing.append("disposition")
        if not (data.source or incident.source):
            missing.append("source")
        if missing:
            raise HTTPException(
                status_code=422,
                detail="_and_".join(missing) + "_required",
            )

    await _check_text_versions(db, incident, data)

    update_data = data.model_dump(exclude_none=True, exclude={"base_versions"})
    for key, value in update_data.items():
        if key == "metadata":
            incident.metadata_ = value
        elif key in _RICH_TEXT_FIELDS and isinstance(value, str):
            setattr(incident, key, _sanitize_html(value))
        elif key in _MUTABLE_FIELDS:
            setattr(incident, key, value)
        # else: silently skip unknown/immutable fields

    # Set timestamps for status transitions
    now = datetime.now(UTC)
    if data.status == "contained" and not incident.contained_at:
        incident.contained_at = now
    if data.status == "closed" and not incident.closed_at:
        incident.closed_at = now

    await db.flush()
    await db.refresh(incident)
    return incident


async def delete_incident(db: AsyncSession, incident: Incident) -> None:
    await db.delete(incident)
    await db.flush()


async def get_stats(db: AsyncSession, incident_id: str) -> IncidentStats:
    timeline_count = (
        await db.execute(
            select(func.count()).select_from(TimelineEntry).where(TimelineEntry.incident_id == incident_id)
        )
    ).scalar() or 0

    ioc_count = (
        await db.execute(
            select(func.count()).select_from(IOC).where(IOC.incident_id == incident_id)
        )
    ).scalar() or 0

    task_result = await db.execute(
        select(Task.status).where(Task.incident_id == incident_id)
    )
    statuses = [r[0] for r in task_result.all()]
    task_total = len(statuses)
    task_done = sum(1 for s in statuses if s == "done")

    attachment_count = (
        await db.execute(
            select(func.count()).select_from(Attachment).where(Attachment.incident_id == incident_id)
        )
    ).scalar() or 0

    # Duration
    incident_result = await db.execute(
        select(Incident.opened_at, Incident.closed_at).where(Incident.id == incident_id)
    )
    row = incident_result.one_or_none()
    duration_hours = None
    if row and row.opened_at:
        end = row.closed_at or datetime.now(UTC)
        if row.opened_at.tzinfo is None:
            opened_at = row.opened_at.replace(tzinfo=UTC)
        else:
            opened_at = row.opened_at
        if end.tzinfo is None:
            end = end.replace(tzinfo=UTC)
        duration_hours = (end - opened_at).total_seconds() / 3600

    return IncidentStats(
        timeline_count=timeline_count,
        ioc_count=ioc_count,
        task_total=task_total,
        task_done=task_done,
        attachment_count=attachment_count,
        duration_hours=duration_hours,
    )


async def add_external_ref(
    db: AsyncSession,
    incident_id: str,
    external_source: str,
    external_ref: str,
    external_url: str | None = None,
) -> IncidentExternalRef:
    ref = IncidentExternalRef(
        incident_id=incident_id,
        external_source=external_source,
        external_ref=external_ref,
        external_url=external_url,
    )
    db.add(ref)
    await db.flush()
    return ref


async def bulk_set_source(
    db: AsyncSession, org_id: str, ids: list, source: str, overwrite: bool
) -> tuple[list[tuple[Incident, str | None]], int, int]:
    """Set Source on the org's incidents among `ids` (#153).

    Returns (changed, skipped, not_found), where changed holds each updated
    incident with its previous source, for the audit log.
    """
    wanted = {str(i) for i in ids}
    result = await db.execute(
        select(Incident).where(Incident.org_id == org_id, Incident.id.in_(list(wanted)))
    )
    incidents = list(result.scalars().all())
    changed: list[tuple[Incident, str | None]] = []
    skipped = 0
    for incident in incidents:
        if incident.source == source or (incident.source is not None and not overwrite):
            skipped += 1
            continue
        changed.append((incident, incident.source))
        incident.source = source
    await db.flush()
    for incident, _ in changed:
        await db.refresh(incident)  # updated_at is set by the database
    return changed, skipped, len(wanted) - len(incidents)
