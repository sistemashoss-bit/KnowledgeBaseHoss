"""Estructura: zonas, sucursales, departamentos, usuarios y sus accesos."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

# ── Organizational structure ──────────────────────────────────────────────────

class Zone(Base):
    __tablename__ = "zones"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Identidad global de la región en hoss-api (mismo nombre que allá). hoss es
    # el dueño; se llena/actualiza al sincronizar. Null si la zona es solo local.
    global_region_id = Column(UUID(as_uuid=True), unique=True, nullable=True)
    name = Column(String(100), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    # passive_deletes=True en todas las colecciones de esta clase: la BD ya
    # aplica ON DELETE CASCADE/SET NULL en cada FK correspondiente (ver
    # migración 008 y siguientes); sin esto, el ORM intenta nulificar/gestionar
    # las filas hijas él mismo antes de borrar, lo que revienta con
    # IntegrityError en columnas NOT NULL (mismo bug que en Task, ver arriba).
    branches = relationship("Branch", back_populates="zone", passive_deletes=True)
    projects = relationship("Project", back_populates="zone", passive_deletes=True)
    conversations = relationship("Conversation", back_populates="zone", passive_deletes=True)


class Branch(Base):
    __tablename__ = "branches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Identidad global de la sucursal en hoss-api (mismo nombre que allá). hoss es
    # el dueño; se llena/actualiza al sincronizar. Null si la sucursal es solo local.
    global_branch_id = Column(UUID(as_uuid=True), unique=True, nullable=True)
    name = Column(String(100), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    zone = relationship("Zone", back_populates="branches")
    departments = relationship("Department", back_populates="branch", passive_deletes=True)
    users = relationship("User", back_populates="branch", passive_deletes=True)
    projects = relationship("Project", back_populates="branch", passive_deletes=True)
    conversations = relationship("Conversation", back_populates="branch", passive_deletes=True)
    user_branches = relationship("UserBranch", back_populates="branch", passive_deletes=True)


class UserBranch(Base):
    """Sucursales que cubre una persona: su UserBranch en hoss-api, sincronizado
    en cada login (SSO). Solo acota al admin de un departamento con
    `branch_scoped` (Comercial: coordinadores y supervisores); en los demás
    departamentos no se usa. Ver `User.all_branches` y permissions.manager_scope."""
    __tablename__ = "user_branches"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="CASCADE"), primary_key=True)
    assigned_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="user_branches")
    branch = relationship("Branch", back_populates="user_branches")


class UserDepartmentAccess(Base):
    """Acceso extra de una persona a otro departamento, además del suyo. Solo de
    knowledge (hoss no lo conoce); lo asigna el superadmin. `view`: ve tareas,
    proyectos, documentos restringidos, calendario y reportes del departamento.
    `manage`: además gestiona su trabajo como su admin (no a su gente). Nunca
    acotado por sucursales."""
    __tablename__ = "user_department_access"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), primary_key=True)
    level = Column(String(10), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="department_access", foreign_keys=[user_id])
    department = relationship("Department")


# ── Existing models (documents layer — unchanged) ─────────────────────────────

class Department(Base):
    __tablename__ = "departments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Identidad global del departamento en hoss-api (mismo nombre que allá). hoss es
    # el dueño; se llena al sincronizar. Null si el departamento es solo local.
    global_department_id = Column(UUID(as_uuid=True), unique=True, nullable=True)
    name = Column(String(100), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="CASCADE"), nullable=True)
    # Qué tipo de problemas atiende, para que Jev clasifique los reportes del
    # widget. Local a knowledge (hoss no lo conoce). Sin descripción, el
    # departamento no participa en la clasificación.
    triage_description = Column(Text, nullable=True)
    # Su admin queda acotado a sus sucursales (UserBranch) salvo que cubra todas
    # (User.all_branches). Solo Comercial por ahora; local a knowledge.
    branch_scoped = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    branch = relationship("Branch", back_populates="departments")
    users = relationship("User", back_populates="department", passive_deletes=True)
    documents = relationship("Document", back_populates="department", passive_deletes=True)
    projects = relationship("Project", back_populates="department", passive_deletes=True)
    tasks = relationship("Task", back_populates="department", passive_deletes=True)
    recurring_tasks = relationship("RecurringTask", back_populates="department", passive_deletes=True)
    conversations = relationship("Conversation", back_populates="department", passive_deletes=True)
    task_tags = relationship(
        "TaskTag", back_populates="department", cascade="all, delete-orphan", passive_deletes=True,
    )


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Identidad global del staff en hoss-api (SSO). Null hasta el primer login.
    corporate_id = Column(UUID(as_uuid=True), unique=True, nullable=True)
    email = Column(String(255), unique=True, nullable=False)
    name = Column(String(150), nullable=True)
    # Credenciales y MFA viven en hoss-api (full SSO): knowledge no las almacena.
    role = Column(String(20), nullable=False, default=ROLE_EMPLOYEE)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="CASCADE"), nullable=True)
    # Puesto en hoss-api (su rol allá), refrescado en cada login (SSO). Solo se
    # muestra: los permisos aquí salen de `role` (site_role que manda hoss).
    position_name = Column(String(100), nullable=True)
    # Nivel del puesto en hoss-api (Roles.level): a mayor número, más arriba. Solo
    # ordena la jerarquía para encontrar al jefe directo (app/tickets/hierarchy.py);
    # no da permisos. Null = el puesto no entra en la jerarquía.
    position_level = Column(Integer, nullable=True)
    # Solo para el bot (`asset:<archivo>` en app/assets). El avatar del staff vive en
    # Bunny y su URL sale del corporate_id (storage.get_avatar_url); lo que quede
    # aquí de cuando hoss-api lo mandaba en el identity se ignora.
    avatar_key = Column(String(500), nullable=True)
    # El puesto en hoss cubre todas las sucursales (access_all_facilities): en un
    # departamento `branch_scoped` gestiona el departamento completo.
    all_branches = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, default=True)
    # Usuario de sistema (MAX, el asistente del chat). Se crea inactivo para que
    # no aparezca en selectores (filtran is_active) ni pueda iniciar sesión; los
    # listados que no filtran por is_active lo excluyen con este campo.
    is_bot = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    department = relationship("Department", back_populates="users")
    branch = relationship("Branch", back_populates="users")
    documents = relationship("Document", back_populates="uploaded_by_user", passive_deletes=True)
    document_access = relationship("DocumentAllowedUser", back_populates="user", passive_deletes=True)
    user_branches = relationship(
        "UserBranch", back_populates="user", cascade="all, delete-orphan", passive_deletes=True,
    )
    department_access = relationship(
        "UserDepartmentAccess", back_populates="user", foreign_keys="UserDepartmentAccess.user_id",
        cascade="all, delete-orphan", passive_deletes=True,
    )

    # Work
    created_projects = relationship(
        "Project", back_populates="created_by_user", foreign_keys="Project.created_by", passive_deletes=True,
    )
    assigned_tasks = relationship(
        "Task", back_populates="assignee", foreign_keys="Task.assigned_to", passive_deletes=True,
    )
    created_tasks = relationship(
        "Task", back_populates="created_by_user", foreign_keys="Task.created_by", passive_deletes=True,
    )
    task_comments = relationship("TaskComment", back_populates="user", passive_deletes=True)
    created_recurring_tasks = relationship(
        "RecurringTask", back_populates="created_by_user", foreign_keys="RecurringTask.created_by",
        passive_deletes=True,
    )

    # Communication
    participations = relationship("ConversationParticipant", back_populates="user", passive_deletes=True)
    sent_messages = relationship("Message", back_populates="sender", passive_deletes=True, foreign_keys="Message.sender_id")
