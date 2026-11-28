"""Propuestas del asistente MAX, pizarras y capacitación."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

# ── Asistente MAX: propuestas de acción ──────────────────────────────────────

PROPOSAL_TASK = "task"
PROPOSAL_FOLLOW_UP = "follow_up"
PROPOSAL_TICKET = "ticket"
PROPOSAL_KINDS = [PROPOSAL_TASK, PROPOSAL_FOLLOW_UP, PROPOSAL_TICKET]

PROPOSAL_PENDING = "pending"
PROPOSAL_CONFIRMED = "confirmed"
PROPOSAL_DISCARDED = "discarded"
PROPOSAL_FAILED = "failed"


class AssistantProposal(Base):
    """Acción que MAX propone (crear tarea, seguimiento o ticket). No se ejecuta hasta
    que quien lo invocó la confirma desde la tarjeta; entonces se crea con los
    permisos de esa persona. En el chat va con su mensaje y se borra con él
    (retención del chat). Desde el widget no hay mensaje ni conversación
    (`conversation_id` NULL): es privada de quien preguntó."""
    __tablename__ = "assistant_proposals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True)
    # Mensaje que invocó a MAX (origen que se guarda en Task.context al confirmar).
    source_message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    invoker_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(20), nullable=False)
    payload = Column(JSONB, nullable=False)
    status = Column(String(20), nullable=False, default=PROPOSAL_PENDING)
    error = Column(String(300), nullable=True)
    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime, nullable=True)

    invoker = relationship("User", foreign_keys=[invoker_id])
    task = relationship("Task", foreign_keys=[task_id])


# ── Pizarras (Excalidraw + Yjs) ───────────────────────────────────────────────

class Whiteboard(Base):
    """Pizarra colaborativa. El contenido es el estado del documento Yjs
    (`ydoc`, una actualización completa) que mantiene app/whiteboards/sync.py.
    Acceso: dueño (todo), compartidas (WhiteboardShare: ver o editar) y, si
    tiene `department_id`, todas las personas de ese departamento (editar)."""
    __tablename__ = "whiteboards"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    ydoc = Column(LargeBinary, nullable=True)
    last_edited_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    owner = relationship("User", foreign_keys=[owner_id])
    department = relationship("Department")
    last_editor = relationship("User", foreign_keys=[last_edited_by])
    shares = relationship(
        "WhiteboardShare", back_populates="board", cascade="all, delete-orphan", passive_deletes=True,
        order_by="WhiteboardShare.created_at",
    )
    files = relationship("WhiteboardFile", cascade="all, delete-orphan", passive_deletes=True)


class WhiteboardShare(Base):
    __tablename__ = "whiteboard_shares"

    board_id = Column(UUID(as_uuid=True), ForeignKey("whiteboards.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    can_edit = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    board = relationship("Whiteboard", back_populates="shares")
    user = relationship("User", foreign_keys=[user_id])


class WhiteboardFile(Base):
    """Imagen de una pizarra, guardada en el bucket de pizarras. El documento
    Yjs solo guarda {id, mimeType, created}; `file_id` es el id que Excalidraw
    le da al archivo (hash del contenido), así que pegar la misma imagen dos
    veces no la sube de nuevo."""
    __tablename__ = "whiteboard_files"

    board_id = Column(UUID(as_uuid=True), ForeignKey("whiteboards.id", ondelete="CASCADE"), primary_key=True)
    file_id = Column(String(100), primary_key=True)
    storage_key = Column(String(255), nullable=False)
    content_type = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


# ── Capacitación (videos en Mux) ─────────────────────────────────────────────
TRAINING_UPLOADING = "uploading"    # creada, esperando que el navegador suba a Mux
TRAINING_PROCESSING = "processing"  # Mux ya tiene el archivo y lo está codificando
TRAINING_READY = "ready"
TRAINING_ERRORED = "errored"
# Visibilidad de Capacitación (requiere sesión; no hay "público"): toda la
# empresa, un departamento (sus miembros + accesos extra) o personas específicas.
TRAINING_STATUS_DEPARTMENT = "department"
TRAINING_STATUSES = [STATUS_EMPLOYEE, TRAINING_STATUS_DEPARTMENT, STATUS_CUSTOM]


class Training(Base):
    """Video de capacitación. Visibilidad TRAINING_STATUSES (empleados /
    departamento / personas específicas + TrainingAllowedUser); department_id
    es el departamento al que pertenece (lo gestiona su admin) y, con
    visibilidad "department", quien lo ve. Ver permissions.can_access_training. El video vive en Mux: el navegador lo
    sube directo (direct upload) y aquí quedan los ids para reproducirlo."""
    __tablename__ = "trainings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True, index=True)
    status = Column(String(20), nullable=False, default=STATUS_EMPLOYEE)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    mux_upload_id = Column(String(100), nullable=True, unique=True)
    mux_asset_id = Column(String(100), nullable=True, unique=True)
    mux_playback_id = Column(String(100), nullable=True)
    playback_policy = Column(String(10), nullable=False, default="signed")
    video_status = Column(String(20), nullable=False, default=TRAINING_UPLOADING)
    duration = Column(Integer, nullable=True)  # segundos
    # Subtítulos generados por Mux (Whisper) y su texto plano; capítulos de
    # Mux Robots (generate-chapters) a partir de esos subtítulos. Estados:
    # null (sin pedir) / requested|pending / ready / errored. Ver mux.sync_extras.
    captions_status = Column(String(20), nullable=True)
    captions_track_id = Column(String(100), nullable=True)
    transcript = Column(Text, nullable=True)
    chapters_status = Column(String(20), nullable=True)
    chapters_job_id = Column(String(100), nullable=True, index=True)
    chapters = Column(JSONB, nullable=True)  # [{"start_time": 0, "title": "..."}]
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    department = relationship("Department")
    uploaded_by_user = relationship("User", foreign_keys=[uploaded_by])
    allowed_users = relationship(
        "TrainingAllowedUser", back_populates="training", cascade="all, delete-orphan", passive_deletes=True,
    )


class TrainingAllowedUser(Base):
    """Personas con acceso cuando Training.status = 'custom' (como DocumentAllowedUser)."""
    __tablename__ = "training_allowed_users"

    training_id = Column(UUID(as_uuid=True), ForeignKey("trainings.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    added_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    training = relationship("Training", back_populates="allowed_users")
    user = relationship("User")
