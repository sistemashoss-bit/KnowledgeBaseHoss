"""Move supervisor's manager from SLA destination to workflow step type.

Revision ID: 073
Revises: 072
Create Date: 2026-12-11
"""
from alembic import op

revision = "073"
down_revision = "072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE ticket_category_steps SET alert_target = NULL, alert_action = 'notify' "
        "WHERE alert_target = 'boss_of_boss'"
    )
    op.drop_constraint("ck_ticket_category_steps_alert", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_alert",
        "ticket_category_steps",
        "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'department' OR alert_target = 'user'",
    )
    op.drop_constraint("ck_ticket_category_steps_target", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_target",
        "ticket_category_steps",
        "(target = 'direct_boss' AND department_id IS NULL AND user_id IS NULL)"
        " OR (target = 'boss_of_boss' AND department_id IS NULL AND user_id IS NULL)"
        " OR (target = 'department' AND department_id IS NOT NULL AND user_id IS NULL)"
        " OR (target = 'user' AND user_id IS NOT NULL AND department_id IS NULL)",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE ticket_category_steps SET target = 'direct_boss' "
        "WHERE target = 'boss_of_boss'"
    )
    op.drop_constraint("ck_ticket_category_steps_target", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_target",
        "ticket_category_steps",
        "(target = 'direct_boss' AND department_id IS NULL AND user_id IS NULL)"
        " OR (target = 'department' AND department_id IS NOT NULL AND user_id IS NULL)"
        " OR (target = 'user' AND user_id IS NOT NULL AND department_id IS NULL)",
    )
    op.drop_constraint("ck_ticket_category_steps_alert", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_alert",
        "ticket_category_steps",
        "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'boss_of_boss' "
        "OR alert_target = 'department' OR alert_target = 'user'",
    )
