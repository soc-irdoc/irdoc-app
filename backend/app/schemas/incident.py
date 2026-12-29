import hashlib
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, computed_field

from app.core.disposition import Disposition
from app.core.incident_source import IncidentSource
from app.core.severity import Severity
from app.core.status import IncidentStatus

# Columns the incidents list can sort by (#128)
IncidentSort = Literal["severity", "ref", "title", "owner", "status", "source", "created"]
SortOrder = Literal["asc", "desc"]


class UserBrief(BaseModel):
    id: UUID
    full_name: str
    email: str
    avatar_initials: str | None

    model_config = {"from_attributes": True}


def _http_url(value: str | None) -> str | None:
    """External ticket links are rendered as <a href>: http(s) only, never
    javascript:/data: (the webhook takes them from any API-key holder)."""
    if value is None:
        return None
    value = value.strip()
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError("external_url must be an http(s) URL")
    return value


ExternalUrl = Annotated[str | None, AfterValidator(_http_url)]


class ExternalRefOut(BaseModel):
    id: UUID
    external_source: str
    external_ref: str
    external_url: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ExternalRefCreate(BaseModel):
    external_source: str
    external_ref: str
    external_url: ExternalUrl = None


# Surrounding whitespace is stripped; a blank title is rejected (#125).
IncidentTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class IncidentCreate(BaseModel):
    title: IncidentTitle
    severity: Severity = "high"
    source: IncidentSource
    template_id: str | None = None
    assigned_to: str | None = None


# The Summary tab's text fields (#223)
RichTextField = Literal["executive_summary", "notes", "lessons_learned", "actions_todo"]
RICH_TEXT_FIELDS: tuple[str, ...] = RichTextField.__args__


def text_version(value: str | None) -> str:
    """Changes whenever the stored text changes. A save sends the version it
    was based on, so it can't overwrite what someone else saved meanwhile."""
    return hashlib.sha256((value or "").encode()).hexdigest()[:16]


class IncidentUpdate(BaseModel):
    title: IncidentTitle | None = None
    severity: Severity | None = None
    status: IncidentStatus | None = None
    disposition: Disposition | None = None
    source: IncidentSource | None = None
    executive_summary: str | None = None
    notes: str | None = None
    lessons_learned: str | None = None
    actions_todo: str | None = None
    attack_vector: list[str] | None = None
    affected_users: int | None = None
    assigned_to: str | None = None
    metadata: dict | None = None
    # Versions (text_versions) of the text fields this save is based on
    base_versions: dict[RichTextField, Annotated[str, StringConstraints(max_length=64)]] | None = None


class IncidentOut(BaseModel):
    id: UUID
    org_id: UUID
    incident_ref: str
    title: str
    severity: str
    status: str
    disposition: str | None = None
    source: str | None = None
    template_id: UUID | None
    assigned_to: UUID | None
    assigned_user: UserBrief | None = None
    created_by: UUID | None
    opened_at: datetime
    contained_at: datetime | None
    closed_at: datetime | None
    executive_summary: str | None
    notes: str | None
    lessons_learned: str | None
    actions_todo: str | None
    ai_summary: str | None = None
    ai_recommendations: str | None = None
    attack_vector: list[str]
    affected_users: int
    metadata: dict
    created_at: datetime
    updated_at: datetime
    external_refs: list[ExternalRefOut] = []

    model_config = {"from_attributes": True}

    @computed_field
    @property
    def text_versions(self) -> dict[str, str]:
        return {field: text_version(getattr(self, field)) for field in RICH_TEXT_FIELDS}

    @classmethod
    def model_validate(cls, obj, *args, **kwargs):
        # Map metadata_ ORM column to metadata field
        if hasattr(obj, "metadata_"):
            obj.__dict__["metadata"] = obj.metadata_
        return super().model_validate(obj, *args, **kwargs)


class IncidentStats(BaseModel):
    timeline_count: int
    ioc_count: int
    task_total: int
    task_done: int
    attachment_count: int
    duration_hours: float | None


class IncidentBulkSource(BaseModel):
    """Set Source on many incidents at once (#153)."""
    ids: list[UUID] = Field(min_length=1, max_length=500)
    source: IncidentSource
    # By default only incidents with no source are changed.
    overwrite: bool = False


class IncidentBulkResult(BaseModel):
    updated: int
    skipped: int       # already had a source and overwrite was false
    not_found: int     # not in the caller's org, or no such incident
