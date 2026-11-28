"""Documentos, carpetas, comunicados y bitácoras (auditoría, búsquedas)."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

DOC_KIND_DOCUMENT = "document"
DOC_KIND_ANNOUNCEMENT = "announcement"
DOC_KINDS = (DOC_KIND_DOCUMENT, DOC_KIND_ANNOUNCEMENT)


class Document(Base):
    __tablename__ = "documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    # filename/file_key son null cuando el documento es un link de Google Drive
    # (no hay archivo en Wasabi). Un documento es archivo subido O link de Drive.
    filename = Column(String(255), nullable=True)
    file_key = Column(String(500), nullable=True)
    content_type = Column(String(100), nullable=True)
    file_size = Column(BigInteger, nullable=True)
    # Link externo de Google Drive; excluyente con file_key. Null para archivos subidos.
    drive_url = Column(String(1000), nullable=True)
    # Rich-text source when the document was authored in-app (TipTap). Null for uploads.
    # Columna heredada: la autoría TipTap se retiró; se conserva por los docs ya creados.
    content_html = Column(Text, nullable=True)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)
    status = Column(String(20), nullable=False, default=STATUS_EMPLOYEE)
    # Distingue un archivo de referencia común de un documento en el que la
    # persona está trabajando (p.ej. un borrador propio). No es un nivel de
    # visibilidad: hereda el mismo control de acceso selectivo de `status`.
    is_work_document = Column(Boolean, nullable=False, default=False)
    # Tipo: documento normal o comunicado (sección Comunicados). Mismos
    # permisos; un comunicado solo puede ser PDF y no va en Documentos.
    kind = Column(String(20), nullable=False, default=DOC_KIND_DOCUMENT, server_default=DOC_KIND_DOCUMENT)
    # Solo comunicados: cada destinatario debe confirmar "Enterado" (constancia,
    # ver AnnouncementRead). Sin esto solo se registra que lo abrió.
    requires_ack = Column(Boolean, nullable=False, default=False, server_default="false")
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    # Carpeta (solo docs de trabajo, ver Folder). Null = sin carpeta.
    folder_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    department = relationship("Department", back_populates="documents")
    uploaded_by_user = relationship("User", back_populates="documents")
    folder = relationship("Folder", back_populates="documents")
    allowed_users = relationship(
        "DocumentAllowedUser", back_populates="document", cascade="all, delete-orphan", passive_deletes=True,
    )


FOLDER_MAX_DEPTH = 4


class Folder(Base):
    """Carpeta solo para docs de trabajo, creada por un admin para organizar
    y compartir en bloque su propio trabajo (hasta FOLDER_MAX_DEPTH niveles).
    No es un nivel de visibilidad por sí misma: compartir una carpeta da acceso
    a todo lo que contiene (y su subárbol) vía FolderAllowedUser, igual que
    DocumentAllowedUser pero a nivel carpeta."""
    __tablename__ = "folders"
    __table_args__ = (
        UniqueConstraint("owner_id", "parent_id", "name", name="uq_folders_owner_parent_name"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(150), nullable=False)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    parent_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="CASCADE"), nullable=True)
    depth = Column(Integer, nullable=False, default=1)  # 1..FOLDER_MAX_DEPTH
    created_at = Column(DateTime, default=datetime.utcnow)

    owner = relationship("User", foreign_keys=[owner_id])
    parent = relationship("Folder", remote_side=[id], back_populates="children")
    children = relationship("Folder", back_populates="parent", cascade="all, delete-orphan", passive_deletes=True)
    documents = relationship("Document", back_populates="folder", passive_deletes=True)
    allowed_users = relationship(
        "FolderAllowedUser", back_populates="folder", cascade="all, delete-orphan", passive_deletes=True,
    )


class FolderAllowedUser(Base):
    """Personas con quienes se compartió la carpeta completa (revocable),
    independiente de la visibilidad individual de cada documento."""
    __tablename__ = "folder_allowed_users"

    folder_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    added_at = Column(DateTime, default=datetime.utcnow)

    folder = relationship("Folder", back_populates="allowed_users")
    user = relationship("User")


class AnnouncementRead(Base):
    """Quién vio un comunicado (primera vez que lo abrió) y, si el comunicado
    lo pide (Document.requires_ack), cuándo confirmó "Enterado". Una fila por
    persona; ver app/announcements/reads.py."""
    __tablename__ = "announcement_reads"

    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    seen_at = Column(DateTime, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)


class DocumentAllowedUser(Base):
    """Many-to-many: personas específicas con acceso cuando `status` = 'custom'.
    Se ignora para cualquier otro status (queda huérfana si se cambia de status,
    la limpia el router al guardar)."""
    __tablename__ = "document_allowed_users"

    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    added_at = Column(DateTime, default=datetime.utcnow)

    document = relationship("Document", back_populates="allowed_users")
    user = relationship("User", back_populates="document_access")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    user_email = Column(String(255), nullable=True)
    action = Column(String(100), nullable=False, index=True)
    resource_type = Column(String(50), nullable=True)
    resource_id = Column(String(255), nullable=True)
    resource_name = Column(String(500), nullable=True)
    details = Column(Text, nullable=True)
    ip_address = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class SearchLog(Base):
    __tablename__ = "search_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    user_email = Column(String(255), nullable=True)
    query = Column(Text, nullable=False)
    result_count = Column(Integer, nullable=True)
    search_type = Column(String(20), nullable=False, default="document")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
