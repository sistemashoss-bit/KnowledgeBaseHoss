"""Tickets: incidencias y solicitudes, SLA, categorías y pasos."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

# ── Tickets (incidencias y solicitudes) ───────────────────────────────────────

class Ticket(Base):
    """Incidencia o solicitud que alguien levanta a un departamento. A diferencia
    de una `Task` no tiene recurrencia, fecha límite, proyecto ni calendario: se
    mide con SLA (primera respuesta y resolución, en horas laborales). `number`
    es el folio secuencial para referirse a él (#1024) y va en la URL."""
    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_department_status", "department_id", "status"),
        Index("ix_tickets_requester", "requester_id"),
        Index("ix_tickets_assigned_to", "assigned_to"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    number = Column(
        Integer, Sequence("ticket_number_seq"), server_default=text("nextval('ticket_number_seq')"),
        unique=True, nullable=False,
    )
    kind = Column(String(20), nullable=False, default=TICKET_INCIDENT)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default=TICKET_OPEN)
    priority = Column(String(10), nullable=False, default=PRIORITY_MEDIUM)

    # Departamento que lo atiende; SET NULL no aplica: sin departamento nadie lo vería.
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requester_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    # Como en Task: app de origen del widget de reportes y lo técnico que capturó.
    source_app = Column(String(50), nullable=True)
    context = Column(JSONB, nullable=True)

    # Metas de SLA en minutos laborales, copiadas de la política al crearlo (y al
    # cambiar prioridad o departamento) para que editar la política no cambie
    # retroactivamente los tickets ya levantados. NULL = sin meta.
    sla_response_minutes = Column(Integer, nullable=True)
    sla_resolution_minutes = Column(Integer, nullable=True)

    # Categoría (solo los reportes de un departamento que usa categorías, hoy Comercial)
    # y el paso de su cadena en el que va. Con categoría, solo el asignado lo ve y lo
    # atiende (además del solicitante); sin asignado, el departamento del paso.
    # step_started_at: inicio del paso (su SLA se cuenta desde ahí).
    category_id = Column(UUID(as_uuid=True), ForeignKey("ticket_categories.id", ondelete="SET NULL"), nullable=True)
    step_position = Column(Integer, nullable=True)
    step_started_at = Column(DateTime, nullable=True)
    # Primera respuesta dentro del paso actual (el SLA de respuesta es por paso);
    # first_response_at sigue siendo la del ticket completo.
    step_responded_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Primer comentario o cambio de estado de alguien que lo atiende (no el solicitante).
    first_response_at = Column(DateTime, nullable=True)
    # Última vez que pasó a "Resuelto" (se limpia si se reabre) y cuándo se cerró.
    resolved_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)

    department = relationship("Department")
    assignee = relationship("User", foreign_keys=[assigned_to])
    requester = relationship("User", foreign_keys=[requester_id])
    category = relationship("TicketCategory")
    sla_alerts = relationship(
        "TicketSlaAlert", back_populates="ticket", order_by="TicketSlaAlert.created_at", passive_deletes=True,
    )
    comments = relationship(
        "TicketComment", back_populates="ticket", order_by="TicketComment.created_at", passive_deletes=True,
    )
    evidences = relationship(
        "TicketEvidence", back_populates="ticket", order_by="TicketEvidence.created_at", passive_deletes=True,
    )
    status_history = relationship(
        "TicketStatusHistory", back_populates="ticket", order_by="TicketStatusHistory.changed_at",
        passive_deletes=True,
    )


class TicketStatusHistory(Base):
    """Cada cambio de estado (el inicial con `from_status` NULL). El SLA de
    resolución se calcula con estos tramos, sin contar los de "En espera".
    Escalar un ticket con categoría también deja un registro aquí (vuelve a
    "Abierto"), con `from_position`/`to_position`, a quién pasó y el motivo."""
    __tablename__ = "ticket_status_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    from_status = Column(String(20), nullable=True)
    to_status = Column(String(20), nullable=False)
    changed_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    from_position = Column(Integer, nullable=True)
    to_position = Column(Integer, nullable=True)
    to_department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    to_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    note = Column(Text, nullable=True)

    ticket = relationship("Ticket", back_populates="status_history")
    changed_by_user = relationship("User", foreign_keys=[changed_by])
    to_department = relationship("Department", foreign_keys=[to_department_id])
    to_user = relationship("User", foreign_keys=[to_user_id])


class TicketComment(Base):
    """Igual que TaskComment: hilos de un nivel, stickers (la URL del APNG) y reacciones."""
    __tablename__ = "ticket_comments"
    __table_args__ = (
        Index("ix_ticket_comments_ticket_created", "ticket_id", "created_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    parent_id = Column(UUID(as_uuid=True), ForeignKey("ticket_comments.id", ondelete="SET NULL"), nullable=True)
    content = Column(Text, nullable=False)
    edited = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    ticket = relationship("Ticket", back_populates="comments")
    user = relationship("User")


class TicketCommentReaction(Base):
    __tablename__ = "ticket_comment_reactions"

    comment_id = Column(UUID(as_uuid=True), ForeignKey("ticket_comments.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    emoji = Column(String(16), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class TicketEvidence(Base):
    """Archivo adjunto al ticket; vive en el bucket de evidencias (prefijo tickets/)."""
    __tablename__ = "ticket_evidences"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(255), nullable=False)
    file_key = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    ticket = relationship("Ticket", back_populates="evidences")
    uploader = relationship("User", foreign_keys=[uploaded_by])


class TicketSlaPolicy(Base):
    """Metas de SLA de un departamento para una prioridad, en minutos laborales.
    Sin fila, aplica el default global (settings.ticket_sla_hours)."""
    __tablename__ = "ticket_sla_policies"

    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), primary_key=True)
    priority = Column(String(10), primary_key=True)
    response_minutes = Column(Integer, nullable=True)
    resolution_minutes = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class TicketCategory(Base):
    """Categoría que elige quien reporta desde el widget, en lugar del departamento.
    Pertenece al departamento de QUIEN REPORTA (hoy solo Comercial): si su
    departamento tiene categorías activas, el widget solo ofrece esas. Cada una
    tiene una cadena de pasos (TicketCategoryStep)."""
    __tablename__ = "ticket_categories"
    __table_args__ = (UniqueConstraint("department_id", "name", name="uq_ticket_categories_department_name"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)
    # Para que Jev elija la categoría cuando quien reporta no sabe cuál es.
    description = Column(Text, nullable=True)
    default_kind = Column(String(20), nullable=False, default=TICKET_INCIDENT)
    sort_order = Column(Integer, nullable=False, default=0)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    department = relationship("Department")
    steps = relationship(
        "TicketCategoryStep", back_populates="category", order_by="TicketCategoryStep.position",
        cascade="all, delete-orphan", passive_deletes=True,
    )


class TicketCategoryStep(Base):
    """Paso de la cadena de una categoría, en orden (1, 2, 3…). Cada uno con su SLA
    en minutos laborales; si se vence (respuesta o resolución) se avisa a
    `alert_target`: el jefe directo del responsable, los admins de un departamento
    o una persona.
    Pasar al siguiente paso es siempre a mano (Escalar)."""
    __tablename__ = "ticket_category_steps"
    __table_args__ = (
        UniqueConstraint("category_id", "position", name="uq_ticket_category_steps_position"),
        CheckConstraint(
            "alert_target IS NULL OR alert_target = 'boss' OR alert_target = 'department' OR alert_target = 'user'",
            name="ck_ticket_category_steps_alert",
        ),
        CheckConstraint(
            "alert_action = 'notify' OR alert_action = 'assign'",
            name="ck_ticket_category_steps_alert_action",
        ),
        CheckConstraint(
            "(target = 'direct_boss' AND department_id IS NULL AND user_id IS NULL)"
            " OR (target = 'boss_of_boss' AND department_id IS NULL AND user_id IS NULL)"
            " OR (target = 'department' AND department_id IS NOT NULL AND user_id IS NULL)"
            " OR (target = 'user' AND user_id IS NOT NULL AND department_id IS NULL)",
            name="ck_ticket_category_steps_target",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    category_id = Column(UUID(as_uuid=True), ForeignKey("ticket_categories.id", ondelete="CASCADE"), nullable=False)
    position = Column(Integer, nullable=False)
    target = Column(String(20), nullable=False)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    sla_response_minutes = Column(Integer, nullable=True)
    sla_resolution_minutes = Column(Integer, nullable=True)
    alert_target = Column(String(20), nullable=True)
    alert_department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    alert_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    alert_action = Column(String(10), nullable=False, default="notify", server_default=text("'notify'"))

    category = relationship("TicketCategory", back_populates="steps")
    department = relationship("Department", foreign_keys=[department_id])
    user = relationship("User", foreign_keys=[user_id])
    alert_department = relationship("Department", foreign_keys=[alert_department_id])
    alert_user = relationship("User", foreign_keys=[alert_user_id])


class TicketSlaAlert(Base):
    """Aviso de SLA vencido en un paso (una vez por paso, métrica y persona). Quien
    lo recibió puede ver el ticket."""
    __tablename__ = "ticket_sla_alerts"
    __table_args__ = (
        UniqueConstraint("ticket_id", "step_position", "metric", "user_id", name="uq_ticket_sla_alerts"),
        CheckConstraint("metric = 'response' OR metric = 'resolution'", name="ck_ticket_sla_alerts_metric"),
        Index("ix_ticket_sla_alerts_user", "user_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    step_position = Column(Integer, nullable=False)
    metric = Column(String(20), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    ticket = relationship("Ticket", back_populates="sla_alerts")
    user = relationship("User")
