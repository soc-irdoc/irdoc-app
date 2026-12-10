"""add ldap_configs (#166)

Revision ID: 035
Revises: 034
Create Date: 2026-12-10

LDAP / LDAPS sign-in. Users who sign in with it have auth_provider "ldap" and
their directory ID in users.external_id (added in 034).
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "035"
down_revision = "034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ldap_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True,
        ),
        sa.Column("is_enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("preset", sa.String(20), nullable=False),
        sa.Column("servers", postgresql.JSONB(), nullable=False),
        sa.Column("security", sa.String(20), nullable=False),
        sa.Column("ca_certificate", sa.Text(), nullable=True),
        sa.Column("bind_dn", sa.Text(), nullable=False),
        sa.Column("bind_password", sa.Text(), nullable=False),
        sa.Column("base_dn", sa.Text(), nullable=False),
        sa.Column("group_base_dn", sa.Text(), nullable=True),
        sa.Column("user_filter", sa.Text(), nullable=False),
        sa.Column("email_attribute", sa.Text(), nullable=False),
        sa.Column("name_attribute", sa.Text(), nullable=False),
        sa.Column("id_attribute", sa.Text(), nullable=False),
        sa.Column("role_mappings", postgresql.JSONB(), nullable=False),
        sa.Column("default_role", sa.String(30), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ldap_configs")
