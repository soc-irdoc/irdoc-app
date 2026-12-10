import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class LDAPConfig(Base):
    """LDAP sign-in of an org (#166). See ldap_directory.DirectorySettings."""

    __tablename__ = "ldap_configs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), unique=True, nullable=False,
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    preset: Mapped[str] = mapped_column(String(20), nullable=False)  # ad | openldap
    servers: Mapped[list[str]] = mapped_column(JSONB, nullable=False)  # tried in order
    security: Mapped[str] = mapped_column(String(20), nullable=False)  # ldaps | starttls | none
    ca_certificate: Mapped[str | None] = mapped_column(Text, nullable=True)  # PEM; empty = public CAs
    bind_dn: Mapped[str] = mapped_column(Text, nullable=False)
    bind_password: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet-encrypted
    base_dn: Mapped[str] = mapped_column(Text, nullable=False)
    group_base_dn: Mapped[str | None] = mapped_column(Text, nullable=True)  # empty = base_dn
    user_filter: Mapped[str] = mapped_column(Text, nullable=False)
    email_attribute: Mapped[str] = mapped_column(Text, nullable=False)
    name_attribute: Mapped[str] = mapped_column(Text, nullable=False)
    id_attribute: Mapped[str] = mapped_column(Text, nullable=False)
    role_mappings: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)  # group DN -> role
    # For directory users in no mapped group. Empty = they can't sign in.
    default_role: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
