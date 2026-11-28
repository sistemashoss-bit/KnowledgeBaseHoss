"""Constantes y helpers que comparten las rutas de tickets (app/tickets/routes/)."""
import uuid

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app import attachments
from app.messaging import realtime
from app.models import (
    TICKET_ACTIVE_STATUSES, TICKET_CLOSED, TICKET_RESOLVED, TICKET_STATUSES, Ticket, TicketEvidence, User,
)
from app.tickets import service as svc

PAGE_SIZE = 25
STATUS_LABELS = {
    "open": "Abierto", "in_progress": "En atención", "waiting": "En espera",
    "resolved": "Resuelto", "closed": "Cerrado",
}
KIND_LABELS = {"incident": "Incidencia", "request": "Solicitud"}
PRIORITY_LABELS = {"urgent": "Urgente", "high": "Alta", "medium": "Media", "low": "Baja"}
STATUS_GROUPS = {
    "active": TICKET_ACTIVE_STATUSES,
    "resolved": [TICKET_RESOLVED],
    "closed": [TICKET_CLOSED],
    "all": TICKET_STATUSES,
}


def _url(t: Ticket) -> str:
    return f"/tickets/{t.number}"


def _label(t: Ticket) -> str:
    return f"#{t.number} {t.title}"


def _get(number: int, db: Session, user: User) -> Ticket:
    t = db.query(Ticket).filter(Ticket.number == number).first()
    if not t:
        raise HTTPException(404, "El ticket no existe")
    if not svc.can_view(user, t):
        raise HTTPException(403)
    return t


def _require_user(user):
    if not user:
        raise HTTPException(401)
    return user


def _notify(user_ids, actor: User, title: str, t: Ticket, kind: str, url: str | None = None) -> None:
    ids = [uid for uid in set(user_ids) if uid and str(uid) != str(actor.id)]
    if ids:
        realtime.notify_users(ids, title=title, body=_label(t), url=url or _url(t), kind=kind)


def _actor(user: User) -> str:
    return user.name or user.email


def _save_files(t: Ticket, user: User, files: list[UploadFile], db: Session) -> list[str]:
    stored = attachments.store_uploads(f"tickets/{t.id}", files)
    for f in stored:
        db.add(TicketEvidence(id=uuid.uuid4(), ticket_id=t.id, uploaded_by=user.id, **f))
    return [f["filename"] for f in stored]
