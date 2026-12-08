"""Remove the SLA auto-assignment setting from ticket category steps.

Revision ID: 070
Revises: 069
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "070"
down_revision = "069"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("ticket_category_steps", "assign_alert_user")


def downgrade() -> None:
    op.add_column(
        "ticket_category_steps",
        sa.Column("assign_alert_user", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
