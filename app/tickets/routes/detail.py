"""Detalle de un ticket y su stream de cambios en vivo."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session, joinedload, selectinload
from jwt import PyJWTError as JWTError

from app import comments, reactions
from app.auth.deps import get_current_user
from app.auth.utils import decode_token, generate_csrf_token
from app.database import SessionLocal, get_db
from app.messaging import realtime
from app.models import (
    Department, ROLE_SUPERADMIN, TASK_PRIORITIES, TICKET_ACTIVE_STATUSES, TICKET_KINDS, Ticket,
    TicketComment, TicketCommentReaction, TicketEvidence, TicketSlaAlert, TicketStatusHistory, User,
)
from app.tasks.business_hours import business_hours_label
from app.templating import templates
from app.tickets import service as svc
from app.tickets.categories import has_next_step, step_label
from app.tickets.routes.common import KIND_LABELS, PRIORITY_LABELS, STATUS_LABELS

router = APIRouter()


# ── Detalle ───────────────────────────────────────────────────────────────────

@router.get("/{number:int}", response_class=HTMLResponse)
def ticket_detail(
    number: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not current_user:
        return RedirectResponse("/auth/login", status_code=302)
    user = current_user
    t = (
        db.query(Ticket)
        .options(
            joinedload(Ticket.requester).joinedload(User.department),
            joinedload(Ticket.assignee), joinedload(Ticket.department),
            selectinload(Ticket.comments).joinedload(TicketComment.user),
            selectinload(Ticket.evidences).joinedload(TicketEvidence.uploader),
            selectinload(Ticket.status_history).joinedload(TicketStatusHistory.changed_by_user),
            selectinload(Ticket.status_history).joinedload(TicketStatusHistory.to_department),
            selectinload(Ticket.status_history).joinedload(TicketStatusHistory.to_user),
            selectinload(Ticket.sla_alerts).joinedload(TicketSlaAlert.user),
        )
        .filter(Ticket.number == number).first()
    )
    if not t:
        return RedirectResponse("/tickets/", status_code=302)
    if not svc.can_view(user, t):
        raise HTTPException(403)

    can_attend = svc.can_attend(user, t)
    can_comment = svc.can_comment(user, t)
    step_info = None
    if t.category:
        steps = t.category.steps
        current = next((s for s in steps if s.position == t.step_position), None)
        step_info = {
            "category": t.category.name,
            "position": steps.index(current) + 1 if current else None,
            "total": len(steps),
            "label": step_label(current) if current else None,
        }
    return templates.TemplateResponse(request, "tickets/detail.html", {
        "current_user": user,
        "ticket": t,
        "step_info": step_info,
        "in_direct_boss_step": svc.in_direct_boss_step(t),
        "can_escalate": can_attend and t.status in TICKET_ACTIVE_STATUSES and has_next_step(t),
        "sla": svc.sla_status(t),
        "hours_label": business_hours_label(),
        "is_requester": svc.is_requester(user, t),
        "can_attend": can_attend,
        "can_manage": svc.can_manage(user, t),
        "can_comment": can_comment,
        "can_edit_text": svc.can_edit_text(user, t),
        "can_delete": user.role == ROLE_SUPERADMIN,
        "allowed_statuses": svc.allowed_statuses(user, t),
        "assignable_users": svc.assignable_users(t, db) if can_attend else [],
        "departments": db.query(Department).order_by(Department.name).all() if can_attend else [],
        "comment_threads": comments.threads(t.comments),
        "comment_reactions": reactions.summarize(
            db, TicketCommentReaction, [c.id for c in t.comments], user.id,
        ),
        "status_labels": STATUS_LABELS, "kind_labels": KIND_LABELS, "priority_labels": PRIORITY_LABELS,
        "priorities": TASK_PRIORITIES, "kinds": TICKET_KINDS,
        "csrf_token": generate_csrf_token(str(user.id)),
    })


@router.get("/{number:int}/stream")
async def ticket_stream(number: int, request: Request):
    """SSE del detalle; sesión corta para validar y no retener conexión a la BD."""
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(401)
    try:
        user_id = decode_token(token).get("sub")
    except JWTError:
        raise HTTPException(401)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first() if user_id else None
        t = db.query(Ticket).filter(Ticket.number == number).first()
        if not user or not t or not svc.can_view(user, t):
            raise HTTPException(403)
        ticket_id = str(t.id)
    finally:
        db.close()
    return StreamingResponse(
        realtime.ticket_event_stream(ticket_id, request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
