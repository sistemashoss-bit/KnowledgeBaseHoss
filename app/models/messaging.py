"""Mensajería interna y encuestas."""
# ruff: noqa: F401, F403, F405
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Date, ForeignKey, Index, Integer, LargeBinary, Sequence, String, Text, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.models.constants import *

# ── Internal communication ────────────────────────────────────────────────────

class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type = Column(String(10), nullable=False, default=CONV_DIRECT)
    name = Column(String(150), nullable=True)
    # Foto de grupo (bucket de chats, sube/gestiona knowledge). Null = sin foto (icono genérico).
    avatar_key = Column(String(500), nullable=True)

    # Scope for group conversations
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=True)
    branch_id = Column(UUID(as_uuid=True), ForeignKey("branches.id", ondelete="CASCADE"), nullable=True)
    department_id = Column(UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=True)

    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    zone = relationship("Zone", back_populates="conversations")
    branch = relationship("Branch", back_populates="conversations")
    department = relationship("Department", back_populates="conversations")
    created_by_user = relationship("User", foreign_keys=[created_by])
    participants = relationship(
        "ConversationParticipant", back_populates="conversation", passive_deletes=True,
    )
    messages = relationship(
        "Message", back_populates="conversation", order_by="Message.created_at", passive_deletes=True,
    )


class ConversationParticipant(Base):
    __tablename__ = "conversation_participants"

    conversation_id = Column(UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    last_read_at = Column(DateTime, nullable=True)
    joined_at = Column(DateTime, default=datetime.utcnow)

    conversation = relationship("Conversation", back_populates="participants")
    user = relationship("User", back_populates="participations")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        Index("ix_messages_reply_to_id", "reply_to_id", postgresql_where=text("reply_to_id IS NOT NULL")),
        Index("ix_messages_conversation_pinned", "conversation_id", postgresql_where=text("pinned_at IS NOT NULL")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id = Column(UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    sender_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    edited_at = Column(DateTime, nullable=True)
    # Eliminado por su autor: queda como "Mensaje eliminado" (contenido vacío,
    # sin adjuntos ni reacciones) hasta que lo purgue la retención.
    deleted_at = Column(DateTime, nullable=True)
    # Respuesta a otro mensaje del mismo chat (NULL si el original ya se purgó).
    reply_to_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    # Fijado para todo el chat (máx. 3); la purga de retención no lo borra.
    pinned_at = Column(DateTime, nullable=True)
    pinned_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    forwarded = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    # Encuesta del mensaje (app/polls). El vínculo vive aquí y no en `polls`
    # para que otras secciones enganchen encuestas con su propia columna.
    poll_id = Column(UUID(as_uuid=True), ForeignKey("polls.id", ondelete="SET NULL"), nullable=True, unique=True)

    conversation = relationship("Conversation", back_populates="messages")
    sender = relationship("User", back_populates="sent_messages", foreign_keys=[sender_id])
    reply_to = relationship("Message", remote_side=[id], foreign_keys=[reply_to_id])
    poll = relationship("Poll", foreign_keys=[poll_id])
    attachments = relationship(
        "MessageAttachment", back_populates="message", order_by="MessageAttachment.created_at",
        passive_deletes=True,
    )


class MessageReaction(Base):
    __tablename__ = "message_reactions"

    message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    emoji = Column(String(16), nullable=False)  # una por persona: la PK es (objetivo, user_id)
    created_at = Column(DateTime, default=datetime.utcnow)


class MessageAttachment(Base):
    __tablename__ = "message_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(255), nullable=False)
    file_key = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Audios: transcripción (Whisper). transcribed_at marca que ya se hizo
    # (el texto puede quedar vacío si no se detectó voz).
    transcript = Column(Text, nullable=True)
    transcribed_at = Column(DateTime, nullable=True)
    transcribed_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    message = relationship("Message", back_populates="attachments")
    uploader = relationship("User", foreign_keys=[uploaded_by])

    @property
    def is_audio(self) -> bool:
        return (self.content_type or "").startswith("audio/")


# ── Encuestas (app/polls) ────────────────────────────────────────────────────
# Módulo independiente: no sabe en qué sección vive cada encuesta. Quien la
# usa (hoy el chat: Message.poll_id) guarda el vínculo y decide quién vota.

class Poll(Base):
    __tablename__ = "polls"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    question = Column(String(300), nullable=False)
    multiple = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Sin uso en el chat (como WhatsApp, no se cierra); para secciones que lo necesiten.
    closed_at = Column(DateTime, nullable=True)

    options = relationship(
        "PollOption", back_populates="poll", order_by="PollOption.position",
        cascade="all, delete-orphan", passive_deletes=True,
    )


class PollOption(Base):
    __tablename__ = "poll_options"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    poll_id = Column(UUID(as_uuid=True), ForeignKey("polls.id", ondelete="CASCADE"), nullable=False, index=True)
    text = Column(String(150), nullable=False)
    position = Column(Integer, nullable=False)

    poll = relationship("Poll", back_populates="options")


class PollVote(Base):
    __tablename__ = "poll_votes"
    __table_args__ = (Index("ix_poll_votes_poll_user", "poll_id", "user_id"),)

    option_id = Column(UUID(as_uuid=True), ForeignKey("poll_options.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    poll_id = Column(UUID(as_uuid=True), ForeignKey("polls.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
