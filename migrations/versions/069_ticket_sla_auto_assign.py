"""Allow assigning category tickets to the SLA alert user on breach.

Revision ID: 069
Revises: 068
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "069"
down_revision = "068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ticket_category_steps",
        sa.Column("assign_alert_user", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("ticket_category_steps", "assign_alert_user")
