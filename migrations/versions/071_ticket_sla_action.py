"""Choose whether a breached category SLA notifies or assigns its target.

Revision ID: 071
Revises: 070
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "071"
down_revision = "070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ticket_category_steps",
        sa.Column("alert_action", sa.String(length=10), nullable=False, server_default="notify"),
    )
    op.create_check_constraint(
        "ck_ticket_category_steps_alert_action",
        "ticket_category_steps",
        "alert_action = 'notify' OR alert_action = 'assign'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_ticket_category_steps_alert_action", "ticket_category_steps", type_="check")
    op.drop_column("ticket_category_steps", "alert_action")
