"""add users.external_id (#204)

Revision ID: 034
Revises: 033
Create Date: 2026-12-10

The identity provider's own ID for a user. SSO accounts were matched by email
only; the ID says whether a sign-in comes from the identity that was linked.
Empty for existing users: it is filled in at their next SSO sign-in.
"""
import sqlalchemy as sa

from alembic import op

revision = "034"
down_revision = "033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("external_id", sa.Text(), nullable=True))
    op.create_unique_constraint("uq_users_external_id", "users", ["external_id"])


def downgrade() -> None:
    op.drop_constraint("uq_users_external_id", "users", type_="unique")
    op.drop_column("users", "external_id")
