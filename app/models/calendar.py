"""Calendario: eventos, adjuntos, comentarios y suscripciones."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

# ── Calendar ──────────────────────────────────────────────────────────────────

class CalendarEvent(Base):
    """Cita o actividad del calendario personal de `owner_id`. Solo su dueño la
    edita; quien tenga su calendario agregado (admin de su área, superadmin) la
    ve completa en solo lectura. Fechas en UTC como el resto de la app."""
    __tablename__ = "calendar_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    location = Column(String(255), nullable=True)
    color = Column(String(20), nullable=False, default="blue")  # TASK_TAG_COLORS
    all_day = Column(Boolean, nullable=False, default=False)
    start_at = Column(DateTime, nullable=False)
    # Exclusivo (en todo el día, la medianoche del día siguiente al último).
    end_at = Column(DateTime, nullable=False)

    # Null = sin recordatorio. `remind_at` se calcula al guardar (ver
    # CALENDAR_REMINDER_OPTIONS) y `reminded_at` se llena al enviarlo; ambos se
    # recalculan/limpian si cambia la fecha o el recordatorio.
    reminder_minutes = Column(Integer, nullable=True)
    remind_at = Column(DateTime, nullable=True)
    reminded_at = Column(DateTime, nullable=True)

    # Repetición con los mismos criterios que RecurringTask. Null = no se repite.
    # Las ocurrencias no se guardan: se calculan al consultar a partir de
    # start_at/end_at (hora y duración) y caen en los días que coinciden, desde
    # el día de inicio hasta `repeat_until` (incluido; null = sin fin). En un
    # evento repetido `remind_at` apunta a la próxima ocurrencia.
    frequency = Column(String(10), nullable=True)
    day_of_week = Column(Integer, nullable=True)   # 0=Lun..6=Dom, sólo weekly
    day_of_month = Column(Integer, nullable=True)  # 1..31, sólo monthly
    days_of_week = Column(String(20), nullable=True)  # CSV 0=Lun..6=Dom, sólo custom
    repeat_until = Column(Date, nullable=True)

    # Reunión con videollamada (sala LiveKit "meet-<id>"): los invitados son los
    # compartidos (CalendarEventShare), que confirman asistencia.
    is_meeting = Column(Boolean, nullable=False, default=False, server_default="false")

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    owner = relationship("User", foreign_keys=[owner_id])
    comments = relationship(
        "CalendarEventComment", back_populates="event", cascade="all, delete-orphan", passive_deletes=True,
        order_by="CalendarEventComment.created_at",
    )
    shares = relationship(
        "CalendarEventShare", back_populates="event", cascade="all, delete-orphan", passive_deletes=True,
        order_by="CalendarEventShare.created_at",
    )
    attachments = relationship(
        "CalendarEventAttachment", back_populates="event", cascade="all, delete-orphan", passive_deletes=True,
        order_by="CalendarEventAttachment.created_at",
    )


class CalendarEventAttachment(Base):
    """Archivo o evidencia adjunta a un evento (en el bucket de evidencias). La
    suben y la ven quienes pueden comentar el evento; en una serie aplica a
    todas sus fechas."""
    __tablename__ = "calendar_event_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id = Column(
        UUID(as_uuid=True), ForeignKey("calendar_events.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(255), nullable=False)
    file_key = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    event = relationship("CalendarEvent", back_populates="attachments")
    uploader = relationship("User", foreign_keys=[uploaded_by])


class CalendarEventShare(Base):
    """Persona con quien el dueño compartió un evento: le aparece en su
    calendario (solo lectura), lo comenta y recibe sus avisos y recordatorios."""
    __tablename__ = "calendar_event_shares"

    event_id = Column(UUID(as_uuid=True), ForeignKey("calendar_events.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    # Solo en reuniones: MEETING_RESPONSES o NULL (sin responder). Se limpia si
    # la reunión cambia de horario, para que confirmen de nuevo.
    response = Column(String(10), nullable=True)
    responded_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    event = relationship("CalendarEvent", back_populates="shares")
    user = relationship("User", foreign_keys=[user_id])


class CalendarEventComment(Base):
    """Comentario en un evento: lo dejan el dueño y quien tiene su calendario a
    la vista. En un evento repetido aplica a toda la serie."""
    __tablename__ = "calendar_event_comments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id = Column(
        UUID(as_uuid=True), ForeignKey("calendar_events.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    content = Column(Text, nullable=False)
    # True si el autor lo editó tras crearlo (para mostrar "editado").
    edited = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    event = relationship("CalendarEvent", back_populates="comments")
    user = relationship("User", foreign_keys=[user_id])


class CalendarCommentReaction(Base):
    __tablename__ = "calendar_comment_reactions"

    comment_id = Column(
        UUID(as_uuid=True), ForeignKey("calendar_event_comments.id", ondelete="CASCADE"), primary_key=True,
    )
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    emoji = Column(String(16), nullable=False)  # una por persona: la PK es (objetivo, user_id)
    created_at = Column(DateTime, default=datetime.utcnow)


class CalendarSubscription(Base):
    """Calendario ajeno que `viewer_id` agregó a su vista: una persona o un
    departamento completo (exactamente uno). El permiso se revalida en cada
    consulta (permissions.calendar_members_query), así que una suscripción que
    quedó fuera de alcance simplemente deja de mostrar datos."""
    __tablename__ = "calendar_subscriptions"
    __table_args__ = (
        UniqueConstraint("viewer_id", "target_user_id", name="uq_calendar_subscriptions_viewer_user"),
        UniqueConstraint("viewer_id", "target_department_id", name="uq_calendar_subscriptions_viewer_department"),
        CheckConstraint(
            "(target_user_id IS NULL) <> (target_department_id IS NULL)",
            name="ck_calendar_subscriptions_one_target",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    viewer_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    target_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    target_department_id = Column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True,
    )
    is_visible = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    viewer = relationship("User", foreign_keys=[viewer_id])
    target_user = relationship("User", foreign_keys=[target_user_id])
    target_department = relationship("Department", foreign_keys=[target_department_id])
