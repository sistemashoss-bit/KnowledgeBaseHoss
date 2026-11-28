"""Proyectos y tareas (comentarios, evidencias, seguimientos, recurrentes)."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

# ── Projects & Tasks ──────────────────────────────────────────────────────────

# Una tarea puede estar en varios proyectos (y un proyecto tiene muchas tareas).
# Borrar la tarea o el proyecto solo quita el vínculo.
task_projects = Table(
    "task_projects",
    Base.metadata,
    Column("task_id", UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("project_id", UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True, index=True),
)

# Dependencias entre tareas (Gantt): task_id espera a que depends_on_id termine.
task_dependencies = Table(
    "task_dependencies",
    Base.metadata,
    Column("task_id", UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("depends_on_id", UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True, index=True),
    CheckConstraint("task_id <> depends_on_id", name="ck_task_dependencies_not_self"),
)


class Project(Base):
    __tablename__ = "projects"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default=PROJECT_DRAFT)

    # Scope — any combination is valid
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="CASCADE"), nullable=True)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=True)

    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    # Activa la pestaña Gantt y, en sus tareas, el inicio y las dependencias.
    gantt_enabled = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    department = relationship("Department", back_populates="projects")
    branch = relationship("Branch", back_populates="projects")
    zone = relationship("Zone", back_populates="projects")
    created_by_user = relationship("User", back_populates="created_projects", foreign_keys=[created_by])
    tasks = relationship("Task", secondary=task_projects, back_populates="projects", passive_deletes=True)


class Task(Base):
    __tablename__ = "tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default=TASK_PENDING)
    priority = Column(String(10), nullable=False, default=PRIORITY_MEDIUM)
    # True si nació de una plantilla recurrente; False si se asignó manualmente.
    is_recurring = Column(Boolean, nullable=False, default=False)
    # App desde la que se levantó con el widget de reportes (p. ej. "hoss-front");
    # NULL si se creó en knowledge. `context` guarda lo técnico que capturó el
    # widget (url, navegador, errores de consola) y la clasificación de Jev.
    source_app = Column(String(50), nullable=True)
    context = Column(JSONB, nullable=True)

    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # Documento a revisar/corregir (subido o link de Drive); opcional. SET NULL si
    # el documento se elimina para no borrar la tarea.
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)

    # Inicio planeado (solo se usa en proyectos con Gantt); si falta, el Gantt
    # usa created_at.
    start_date = Column(Date, nullable=True)
    due_date = Column(Date, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Cuándo pasó a "Listo"; NULL mientras no esté en ese estado. El job diario
    # de archivado cuenta los días desde aquí.
    completed_at = Column(DateTime, nullable=True)
    # Set cuando la tarea se saca del tablero (manual o por el job diario de
    # archivado); NULL = visible en el Kanban.
    archived_at = Column(DateTime, nullable=True)
    # Último día (hora local) en que se avisó al asignado que la tarea vence
    # hoy/mañana; evita repetir el aviso si el scheduler corre varias veces.
    due_reminded_on = Column(Date, nullable=True)

    projects = relationship(
        "Project", secondary=task_projects, back_populates="tasks", order_by="Project.name", passive_deletes=True,
    )
    # Tareas que deben terminar antes que esta / tareas que esperan a esta.
    depends_on = relationship(
        "Task", secondary=task_dependencies,
        primaryjoin=lambda: Task.id == task_dependencies.c.task_id,
        secondaryjoin=lambda: Task.id == task_dependencies.c.depends_on_id,
        back_populates="blocks", passive_deletes=True,
    )
    blocks = relationship(
        "Task", secondary=task_dependencies,
        primaryjoin=lambda: Task.id == task_dependencies.c.depends_on_id,
        secondaryjoin=lambda: Task.id == task_dependencies.c.task_id,
        back_populates="depends_on", passive_deletes=True,
    )
    department = relationship("Department", back_populates="tasks")
    document = relationship("Document", foreign_keys=[document_id])
    assignee = relationship("User", back_populates="assigned_tasks", foreign_keys=[assigned_to])
    created_by_user = relationship("User", back_populates="created_tasks", foreign_keys=[created_by])
    # passive_deletes=True: al borrar la tarea, deja que la base de datos aplique
    # el ON DELETE CASCADE ya definido en estas FKs, en vez de que el ORM intente
    # poner task_id = NULL en cada fila hija primero (revienta porque la columna
    # es NOT NULL — IntegrityError al eliminar cualquier tarea con historial).
    comments = relationship(
        "TaskComment", back_populates="task", order_by="TaskComment.created_at", passive_deletes=True,
    )
    evidences = relationship(
        "TaskEvidence", back_populates="task", order_by="TaskEvidence.created_at", passive_deletes=True,
    )
    shares = relationship(
        "TaskShare", back_populates="task", order_by="TaskShare.created_at", passive_deletes=True,
    )
    status_history = relationship(
        "TaskStatusHistory", back_populates="task", order_by="TaskStatusHistory.changed_at",
        passive_deletes=True,
    )
    tags = relationship(
        "TaskTagAssignment", back_populates="task", cascade="all, delete-orphan", passive_deletes=True,
    )
    follow_ups = relationship(
        "TaskFollowUp", back_populates="task", order_by="TaskFollowUp.start_at", passive_deletes=True,
    )


class TaskStatusHistory(Base):
    """Registro de cada cambio de estado de una `Task`; permite calcular cuánto
    tiempo pasó en cada columna del Kanban (incluye el estado inicial al crearse,
    con `from_status` NULL)."""
    __tablename__ = "task_status_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    from_status = Column(String(20), nullable=True)
    to_status = Column(String(20), nullable=False)
    changed_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    task = relationship("Task", back_populates="status_history")
    changed_by_user = relationship("User", foreign_keys=[changed_by])


class TaskTag(Base):
    """Etiqueta definida por un admin/superadmin, siempre dentro de un
    departamento (dos departamentos pueden tener etiquetas con el mismo nombre,
    son independientes). Solo asignable a tareas de ese mismo departamento."""
    __tablename__ = "task_tags"
    __table_args__ = (
        UniqueConstraint("department_id", "name", name="uq_task_tags_department_name"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(50), nullable=False)
    color = Column(String(20), nullable=False, default="gray")
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    department = relationship("Department", back_populates="task_tags")
    created_by_user = relationship("User", foreign_keys=[created_by])
    tasks = relationship(
        "TaskTagAssignment", back_populates="tag", cascade="all, delete-orphan", passive_deletes=True,
    )


class TaskTagAssignment(Base):
    """Many-to-many: etiquetas asignadas a una tarea."""
    __tablename__ = "task_tag_assignments"

    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    tag_id = Column(UUID(as_uuid=True), ForeignKey("task_tags.id", ondelete="CASCADE"), primary_key=True)
    added_at = Column(DateTime, default=datetime.utcnow)

    task = relationship("Task", back_populates="tags")
    tag = relationship("TaskTag", back_populates="tasks")


class RecurringTask(Base):
    """Plantilla que un encargado predefine; el scheduler diario la materializa
    como una `Task` real en la fecha que corresponde a su frecuencia."""
    __tablename__ = "recurring_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    priority = Column(String(10), nullable=False, default=PRIORITY_MEDIUM)

    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)
    # Asignado fijo; null → la Task generada queda sin asignar (tarea del área).
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    project_id = Column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    # Documento a revisar/corregir; se copia a cada Task generada. SET NULL si se borra.
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    frequency = Column(String(10), nullable=False, default=FREQ_DAILY)
    day_of_week = Column(Integer, nullable=True)   # 0=Lun..6=Dom, sólo weekly
    day_of_month = Column(Integer, nullable=True)  # 1..31, sólo monthly
    # CSV de días 0=Lun..6=Dom (p.ej. "0,2,4"), sólo custom (días específicos).
    days_of_week = Column(String(20), nullable=True)

    is_active = Column(Boolean, default=True, nullable=False)
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    last_generated_on = Column(Date, nullable=True)  # guard anti-duplicado por día

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    department = relationship("Department", back_populates="recurring_tasks")
    assignee = relationship("User", foreign_keys=[assigned_to])
    project = relationship("Project", foreign_keys=[project_id])
    document = relationship("Document", foreign_keys=[document_id])
    created_by_user = relationship("User", back_populates="created_recurring_tasks", foreign_keys=[created_by])
    shares = relationship(
        "RecurringTaskShare", back_populates="recurring_task", cascade="all, delete-orphan",
        passive_deletes=True, order_by="RecurringTaskShare.created_at",
    )


class RecurringTaskShare(Base):
    """Persona con quien se comparte cada tarea que genera la plantilla (como
    TaskShare en una tarea suelta)."""
    __tablename__ = "recurring_task_shares"

    recurring_task_id = Column(
        UUID(as_uuid=True), ForeignKey("recurring_tasks.id", ondelete="CASCADE"), primary_key=True,
    )
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    recurring_task = relationship("RecurringTask", back_populates="shares")
    user = relationship("User", foreign_keys=[user_id])


class TaskComment(Base):
    __tablename__ = "task_comments"
    __table_args__ = (
        Index("ix_task_comments_task_created", "task_id", "created_at"),
        Index("ix_task_comments_parent_id", "parent_id", postgresql_where=text("parent_id IS NOT NULL")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # Respuesta en hilo: apunta al comentario raíz (un solo nivel). NULL = raíz.
    parent_id = Column(UUID(as_uuid=True), ForeignKey("task_comments.id", ondelete="SET NULL"), nullable=True)
    content = Column(Text, nullable=False)
    # True si el autor editó el comentario tras crearlo (para mostrar "editado").
    edited = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    task = relationship("Task", back_populates="comments")
    user = relationship("User", back_populates="task_comments")


class TaskCommentReaction(Base):
    __tablename__ = "task_comment_reactions"

    comment_id = Column(UUID(as_uuid=True), ForeignKey("task_comments.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    emoji = Column(String(16), nullable=False)  # una por persona: la PK es (objetivo, user_id)
    created_at = Column(DateTime, default=datetime.utcnow)


class TaskShare(Base):
    """Persona con quien se compartió una tarea para darle seguimiento: la ve,
    recibe sus avisos y comenta, pero no la edita, no cambia su estado ni sube
    evidencias (salvo que ya tuviera esos permisos por otro lado)."""
    __tablename__ = "task_shares"

    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    shared_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    task = relationship("Task", back_populates="shares")
    user = relationship("User", foreign_keys=[user_id])


class TaskFollowUp(Base):
    """Bloque de seguimiento de una tarea: un día con hora de inicio y fin (antes
    de su fecha límite) en que el responsable debe darle seguimiento. Aparece en
    su calendario y avisa como una cita. El responsable es el asignado o, si la
    tarea es del área sin persona, su creador. Fechas en UTC."""
    __tablename__ = "task_follow_ups"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    start_at = Column(DateTime, nullable=False)
    end_at = Column(DateTime, nullable=False)
    note = Column(String(500), nullable=True)
    # Seguimientos creados juntos con "Repetir" (mismos criterios que
    # RecurringTask). Cada fecha es una fila propia; null = suelto.
    series_id = Column(UUID(as_uuid=True), nullable=True, index=True)

    # Igual que CalendarEvent: null = sin recordatorio (CALENDAR_REMINDER_OPTIONS);
    # `reminded_at` se llena al enviarlo y se limpia si cambia la hora.
    reminder_minutes = Column(Integer, nullable=True)
    remind_at = Column(DateTime, nullable=True)
    reminded_at = Column(DateTime, nullable=True)

    # Marcado como hecho (deja un comentario en la tarea); deja de avisar.
    done_at = Column(DateTime, nullable=True)
    done_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    task = relationship("Task", back_populates="follow_ups")
    done_by_user = relationship("User", foreign_keys=[done_by])


class TaskEvidence(Base):
    __tablename__ = "task_evidences"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(255), nullable=False)
    file_key = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    task = relationship("Task", back_populates="evidences")
    uploader = relationship("User", foreign_keys=[uploaded_by])
