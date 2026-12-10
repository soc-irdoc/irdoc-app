"""AI assistants through MCP (#209)

Revision ID: 037
Revises: 036
Create Date: 2026-12-10

Whether MCP is on, and for which assistants, is in organizations.settings.
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "037"
down_revision = "036"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)
_JSONB = postgresql.JSONB


def _time(name: str, nullable: bool = False, default: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable, server_default=sa.func.now() if default else None,
    )


def upgrade() -> None:
    op.create_table(
        "mcp_clients",
        sa.Column("client_id", sa.String(64), primary_key=True),
        sa.Column("org_id", _UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("vendor", sa.String(20), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("redirect_uris", _JSONB(), nullable=False),
        sa.Column("secret_encrypted", sa.Text(), nullable=True),
        sa.Column("created_by", _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_manual", sa.Boolean(), server_default="false", nullable=False),
        _time("created_at", default=True),
    )
    op.create_table(
        "mcp_connections",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "client_id", sa.String(64), sa.ForeignKey("mcp_clients.client_id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scopes", _JSONB(), nullable=False),
        sa.Column("token_version", sa.Integer(), nullable=False),
        _time("created_at", default=True),
        _time("expires_at"),
        _time("last_used_at", nullable=True),
    )
    op.create_index("ix_mcp_connections_client_id", "mcp_connections", ["client_id"])
    op.create_index("ix_mcp_connections_user_id", "mcp_connections", ["user_id"])
    op.create_table(
        "mcp_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("connection_id", _UUID, sa.ForeignKey("mcp_connections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("scopes", _JSONB(), nullable=False),
        _time("expires_at"),
        _time("used_at", nullable=True),
        sa.Column("data", _JSONB(), nullable=True),
    )
    op.create_index("ix_mcp_tokens_connection_id", "mcp_tokens", ["connection_id"])


def downgrade() -> None:
    op.drop_table("mcp_tokens")
    op.drop_table("mcp_connections")
    op.drop_table("mcp_clients")
