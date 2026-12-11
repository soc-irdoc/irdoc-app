from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.services.report_filename import check_pattern

# The slug is how API callers (the inbound webhook) pick a template, so it is
# lowercase words joined by single hyphens (#168).
TemplateSlug = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
]


class IncidentTemplateCreate(BaseModel):
    # Unknown fields are a 422, not silently dropped (#169)
    model_config = {"extra": "forbid"}

    name: str
    slug: TemplateSlug
    description: str | None = None
    tasks_json: list = []


class IncidentTemplateUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str | None = None
    slug: TemplateSlug | None = None
    description: str | None = None
    tasks_json: list | None = None
    is_hidden: bool | None = None


class IncidentTemplateOut(BaseModel):
    id: UUID
    org_id: UUID | None
    name: str
    slug: str
    description: str | None
    is_system: bool
    is_hidden: bool
    tasks_json: list
    created_at: datetime

    model_config = {"from_attributes": True}


class ReportTemplateCreate(BaseModel):
    name: str
    destination: str = "custom"
    description: str | None = None
    schema_json: list = []


class ReportTemplateUpdate(BaseModel):
    name: str | None = None
    destination: str | None = None
    description: str | None = None
    schema_json: list | None = None
    primary_colour: str | None = None
    company_name: str | None = None
    ai_auto_generate: bool | None = None
    is_hidden: bool | None = None
    # "" goes back to the default name
    filename_pattern: str | None = None

    @field_validator("filename_pattern")
    @classmethod
    def _filename_pattern(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if problem := check_pattern(v):
            raise ValueError(problem)
        return v


class ReportTemplateOut(BaseModel):
    id: UUID
    org_id: UUID | None
    name: str
    destination: str
    description: str | None
    is_system: bool
    is_default: bool
    ai_auto_generate: bool
    is_hidden: bool
    schema_json: list
    logo_data_uri: str | None
    primary_colour: str | None
    company_name: str | None
    filename_pattern: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
