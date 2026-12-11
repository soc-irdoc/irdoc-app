import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class IncidentTemplate(Base):
    __tablename__ = "incident_templates"
    __table_args__ = (
        # One row per system template - see migration 023 (#93).
        Index(
            "uq_incident_templates_system_slug", "slug", unique=True,
            postgresql_where=text("is_system AND org_id IS NULL"),
            sqlite_where=text("is_system AND org_id IS NULL"),
        ),
        # One slug per org - see migration 031 (#168). Collisions with system
        # slugs are checked in template_service._ensure_slug_available.
        Index(
            "uq_incident_templates_org_slug", "org_id", "slug", unique=True,
            postgresql_where=text("org_id IS NOT NULL"),
            sqlite_where=text("org_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )  # null = system template
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    tasks_json: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReportTemplate(Base):
    __tablename__ = "report_templates"
    __table_args__ = (
        # One row per system template - see migration 023 (#93).
        Index(
            "uq_report_templates_system_name", "name", unique=True,
            postgresql_where=text("is_system AND org_id IS NULL"),
            sqlite_where=text("is_system AND org_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )  # null = system template
    name: Mapped[str] = mapped_column(Text, nullable=False)
    destination: Mapped[str] = mapped_column(String(30), default="custom")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    schema_json: Mapped[list] = mapped_column(JSONB, default=list)
    logo_data_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_colour: Mapped[str | None] = mapped_column(String(7), nullable=True)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ai_auto_generate: Mapped[bool] = mapped_column(Boolean, default=False)
    # Name of downloaded files; empty uses the default (#201)
    filename_pattern: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
