"""Evidencias y comentarios (con reacciones) de un ticket; la lógica común vive en app/attachments.py y app/comments.py."""
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import attachments, audit, comments, reactions, storage
from app.auth.deps import get_current_user
from app.auth.utils import generate_csrf_token
from app.database import get_db
from app.messaging import realtime
from app.models import Ticket, TicketComment, TicketCommentReaction, TicketEvidence, User
from app.templating import templates
from app.tickets import service as svc
from app.tickets.routes.common import _actor, _get, _label, _notify, _require_user, _save_files, _url

router = APIRouter()


# ── Evidencias ────────────────────────────────────────────────────────────────

@router.post("/{number:int}/evidences")
def upload_evidences(
    number: int,
    request: Request,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_comment(user, t):
        raise HTTPException(403)
    storage.check_upload_sizes(*files)
    names = _save_files(t, user, files, db)
    if names:
        svc.mark_responded(t, user)
    db.commit()
    if names:
        _notify(svc.followers(t, db), user, f"{_actor(user)} subió evidencia", t, "ticket_evidence")
        realtime.notify_ticket(t.id)
        audit.log_action(
            "ticket_evidence_upload", user=user, request=request,
            resource_type="ticket", resource_id=t.id, resource_name=_label(t),
            details=f"files={len(names)} names={','.join(names[:5])}",
        )
    return RedirectResponse(_url(t), status_code=302)


def _evidence(t: Ticket, evidence_id: str, db: Session) -> TicketEvidence:
    return attachments.get_or_404(db, TicketEvidence, TicketEvidence.ticket_id, t.id, evidence_id)


@router.post("/{number:int}/evidences/{evidence_id}/delete")
def delete_evidence(
    number: int,
    evidence_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    ev = _evidence(t, evidence_id, db)
    if str(ev.uploaded_by) != str(user.id) and not svc.can_manage(user, t):
        raise HTTPException(403)
    filename = attachments.remove(ev, db)
    db.commit()
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_evidence_delete", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=filename,
    )
    return RedirectResponse(_url(t), status_code=302)


@router.get("/{number:int}/evidences/{evidence_id}/download")
def download_evidence(
    number: int,
    evidence_id: str,
    inline: bool = False,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    return attachments.download(_evidence(t, evidence_id, db), inline)


# ── Comentarios ───────────────────────────────────────────────────────────────

def _comment(t: Ticket, comment_id: str, db: Session) -> TicketComment:
    return comments.get_or_404(db, TicketComment, TicketComment.ticket_id, t.id, comment_id)


def _comment_ctx(t: Ticket, user: User, **extra) -> dict:
    return {
        "comment_base": _url(t),
        "current_user": user,
        "can_edit": svc.can_manage(user, t),
        "can_comment": svc.can_comment(user, t),
        "csrf_token": generate_csrf_token(str(user.id)),
        **extra,
    }


@router.post("/{number:int}/comments", response_class=HTMLResponse)
def add_comment(
    number: int,
    request: Request,
    content: str = Form(default=""),
    sticker: str = Form(default=""),
    parent_id: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_comment(user, t):
        raise HTTPException(403)
    parent = comments.thread_root(db, TicketComment, _comment(t, parent_id, db) if parent_id else None)
    content = comments.clean(content, sticker)
    comment = comments.create(db, TicketComment, user, content, parent, ticket_id=t.id)
    svc.mark_responded(t, user)
    t.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(comment)
    comment.user = user

    comments.notify(
        user, svc.followers(t, db), parent=parent, title=f"{_actor(user)} comentó en un ticket",
        body=_label(t), url=f"{_url(t)}#comment-{comment.id}", kind="ticket_comment",
    )
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_comment", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t),
        details=("respuesta: " if parent else "") + ("sticker" if sticker else content[:80]),
    )
    return templates.TemplateResponse(
        request,
        "tasks/_comment.html" if parent else "tasks/_comment_thread.html",
        _comment_ctx(t, user, comment=comment, replies=[]),
    )


@router.post("/{number:int}/comments/{comment_id}/edit", response_class=HTMLResponse)
def edit_comment(
    number: int,
    comment_id: str,
    request: Request,
    content: str = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    comment = _comment(t, comment_id, db)
    comments.edit(comment, user, content)
    db.commit()
    db.refresh(comment)
    realtime.notify_ticket(t.id)
    return templates.TemplateResponse(request, "tasks/_comment.html", _comment_ctx(
        t, user, comment=comment,
        comment_reactions=reactions.summarize(db, TicketCommentReaction, [comment.id], user.id),
    ))


@router.post("/{number:int}/comments/{comment_id}/delete", response_class=HTMLResponse)
def delete_comment(
    number: int,
    comment_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    comment = _comment(t, comment_id, db)
    if str(comment.user_id) != str(user.id) and not svc.can_manage(user, t):
        raise HTTPException(403)
    db.delete(comment)
    db.commit()
    realtime.notify_ticket(t.id)
    return HTMLResponse("")


def _render_reactions(request: Request, t: Ticket, comment: TicketComment, user: User, db: Session):
    return comments.reactions_block(
        request, db, TicketCommentReaction, comment, user,
        url=f"{_url(t)}/comments/{comment.id}/reactions", readonly=not svc.can_comment(user, t),
    )


@router.get("/{number:int}/comments/{comment_id}/reactions", response_class=HTMLResponse)
def comment_reactions(
    number: int,
    comment_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    return _render_reactions(request, t, _comment(t, comment_id, db), user, db)


@router.post("/{number:int}/comments/{comment_id}/reactions", response_class=HTMLResponse)
def toggle_comment_reaction(
    number: int,
    comment_id: str,
    request: Request,
    emoji: str = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_comment(user, t):
        raise HTTPException(403)
    comment = _comment(t, comment_id, db)
    reactions.toggle(db, TicketCommentReaction, comment.id, user.id, emoji)
    realtime.notify_reaction(realtime.ticket_channel(t.id), comment.id)
    return _render_reactions(request, t, comment, user, db)
