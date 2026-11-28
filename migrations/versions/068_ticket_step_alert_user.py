"""Avisar a una persona específica si se vence el SLA de un paso de categoría:
ticket_category_steps.alert_user_id y alert_target = 'user'.

Revision ID: 068
Revises: 067
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "068"
down_revision = "067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ticket_category_steps", sa.Column(
        "alert_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    ))
    op.drop_constraint("ck_ticket_category_steps_alert", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_alert", "ticket_category_steps",
        "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'department' OR alert_target = 'user'",
    )


def downgrade() -> None:
    op.execute("UPDATE ticket_category_steps SET alert_target = NULL WHERE alert_target = 'user'")
    op.drop_constraint("ck_ticket_category_steps_alert", "ticket_category_steps", type_="check")
    op.create_check_constraint(
        "ck_ticket_category_steps_alert", "ticket_category_steps",
        "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'department'",
    )
    op.drop_column("ticket_category_steps", "alert_user_id")
