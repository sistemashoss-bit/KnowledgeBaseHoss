"""Pone al día el esquema de categorías de tickets.

065 y 066 cambiaron de contenido después de haberse desplegado (avisos de SLA por
paso, ticket_sla_alerts y escalamientos dentro de ticket_status_history), y alembic
no vuelve a correr una revisión ya aplicada. Esta revisa la base y crea solo lo
que falte, así que sirve igual en un ambiente que quedó en cualquier versión
intermedia que en uno nuevo (donde no hace nada).

ticket_escalations (de la primera versión de 066) se borra solo si está vacía.

Revision ID: 067
Revises: 066
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "067"
down_revision = "066"
branch_labels = None
depends_on = None


def _columns(insp, table: str) -> set:
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "step_responded_at" not in _columns(insp, "tickets"):
        op.add_column("tickets", sa.Column("step_responded_at", sa.DateTime(), nullable=True))

    steps = _columns(insp, "ticket_category_steps")
    if "alert_target" not in steps:
        op.add_column("ticket_category_steps", sa.Column("alert_target", sa.String(20), nullable=True))
    if "alert_department_id" not in steps:
        op.add_column("ticket_category_steps", sa.Column(
            "alert_department_id", UUID(as_uuid=True),
            sa.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True,
        ))
    checks = {c["name"] for c in insp.get_check_constraints("ticket_category_steps")}
    if "ck_ticket_category_steps_alert" not in checks:
        op.create_check_constraint(
            "ck_ticket_category_steps_alert", "ticket_category_steps",
            "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'department'",
        )

    history = _columns(insp, "ticket_status_history")
    if "from_position" not in history:
        op.add_column("ticket_status_history", sa.Column("from_position", sa.Integer(), nullable=True))
    if "to_position" not in history:
        op.add_column("ticket_status_history", sa.Column("to_position", sa.Integer(), nullable=True))
    if "to_department_id" not in history:
        op.add_column("ticket_status_history", sa.Column(
            "to_department_id", UUID(as_uuid=True),
            sa.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True,
        ))
    if "to_user_id" not in history:
        op.add_column("ticket_status_history", sa.Column(
            "to_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
        ))
    if "note" not in history:
        op.add_column("ticket_status_history", sa.Column("note", sa.Text(), nullable=True))

    if "ticket_sla_alerts" not in tables:
        op.create_table(
            "ticket_sla_alerts",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("ticket_id", UUID(as_uuid=True), sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False),
            sa.Column("step_position", sa.Integer(), nullable=False),
            sa.Column("metric", sa.String(20), nullable=False),
            sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("ticket_id", "step_position", "metric", "user_id", name="uq_ticket_sla_alerts"),
            sa.CheckConstraint("metric = 'response' OR metric = 'resolution'", name="ck_ticket_sla_alerts_metric"),
        )
        op.create_index("ix_ticket_sla_alerts_user", "ticket_sla_alerts", ["user_id"])

    if "ticket_escalations" in tables:
        empty = bind.execute(sa.text("SELECT NOT EXISTS (SELECT 1 FROM ticket_escalations)")).scalar()
        if empty:
            op.drop_table("ticket_escalations")


def downgrade() -> None:
    # Lo que agrega ya lo define 065/066 en un ambiente nuevo: no hay nada propio que quitar.
    pass
