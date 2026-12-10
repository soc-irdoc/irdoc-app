"""AI provider choice and customizable prompts (#207, #212)

Revision ID: 036
Revises: 035
Create Date: 2026-12-10

Existing rows keep using Ollama, the only provider that could be set up so far.
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "036"
down_revision = "035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_configs", sa.Column("provider", sa.String(20), server_default="ollama", nullable=False))
    op.add_column("ai_configs", sa.Column("api_key_encrypted", sa.Text(), nullable=True))
    op.add_column("ai_configs", sa.Column("endpoint_url", sa.Text(), nullable=True))
    op.add_column(
        "ai_configs",
        sa.Column("custom_prompts", postgresql.JSONB(), server_default=sa.text("'{}'"), nullable=False),
    )


def downgrade() -> None:
    # The older version treats every enabled row as Ollama and would look for
    # a cloud model there
    op.execute("UPDATE ai_configs SET is_enabled = false, model_name = 'llama3.2' WHERE provider <> 'ollama'")
    op.drop_column("ai_configs", "custom_prompts")
    op.drop_column("ai_configs", "endpoint_url")
    op.drop_column("ai_configs", "api_key_encrypted")
    op.drop_column("ai_configs", "provider")
