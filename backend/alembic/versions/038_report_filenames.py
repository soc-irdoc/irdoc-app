"""File names for downloaded reports (#201)

Revision ID: 038
Revises: 037
Create Date: 2026-12-11

report_templates.filename_pattern: empty uses "{incident_ref} - {template_name}.pdf".
reports.incident_status: the incident's status when the report was generated,
for {status}. Older reports have none and use the current status.
"""
import sqlalchemy as sa

from alembic import op

revision = "038"
down_revision = "037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("report_templates", sa.Column("filename_pattern", sa.String(200), nullable=True))
    op.add_column("reports", sa.Column("incident_status", sa.String(30), nullable=True))


def downgrade() -> None:
    op.drop_column("reports", "incident_status")
    op.drop_column("report_templates", "filename_pattern")
