"""Allow the SLA destination to target the supervisor's manager.

Revision ID: 072
Revises: 071
Create Date: 2026-12-10
"""
from alembic import op

revision = "072"
down_revision = "071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_ticket_category_steps_alert", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_alert",
        "ticket_category_steps",
        "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'boss_of_boss' "
        "OR alert_target = 'department' OR alert_target = 'user'",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE ticket_category_steps SET alert_target = 'boss' "
        "WHERE alert_target = 'boss_of_boss'"
    )
    op.drop_constraint("ck_ticket_category_steps_alert", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_alert",
        "ticket_category_steps",
        "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'department' OR alert_target = 'user'",
    )
