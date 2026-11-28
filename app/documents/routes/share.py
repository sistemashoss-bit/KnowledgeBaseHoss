"""Compartir un documento con personas (revocable, independiente del departamento o estado)."""
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import audit
from app.auth.deps import require_auth
from app.auth.utils import generate_csrf_token
from app.database import get_db
from app.models import Document, DocumentAllowedUser, User
from app.permissions import can_manage_document
from app.templating import templates
from app.documents.routes.common import _reindex_document_access

router = APIRouter()


# ── Compartir (revocable, independiente del departamento/status del doc) ─────

@router.get("/{doc_id}/share", response_class=HTMLResponse)
def share_form(
    doc_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(404)
    if not can_manage_document(user, doc):
        raise HTTPException(403)

    shared_users = (
        db.query(User)
        .join(DocumentAllowedUser, DocumentAllowedUser.user_id == User.id)
        .filter(DocumentAllowedUser.document_id == doc_id)
        .order_by(User.name, User.email)
        .all()
    )
    shared_ids = {str(u.id) for u in shared_users}

    candidates_query = db.query(User).filter(User.is_active == True)  # noqa: E712
    if shared_ids:
        candidates_query = candidates_query.filter(~User.id.in_(shared_ids))
    candidates = candidates_query.order_by(User.name, User.email).all()

    csrf = generate_csrf_token(str(user.id))
    return templates.TemplateResponse(
        request, "documents/share.html",
        {
            "doc": doc,
            "shared_users": shared_users,
            "candidates": candidates,
            "current_user": user,
            "csrf_token": csrf,
        },
    )


@router.post("/{doc_id}/share")
def share_document(
    doc_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    target_user_id: str = Form(...),
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(404)
    if not can_manage_document(user, doc):
        raise HTTPException(403)

    target = db.query(User).filter(User.id == target_user_id, User.is_active == True).first()  # noqa: E712
    if not target:
        raise HTTPException(400, "Persona no encontrada o inactiva.")

    already_shared = db.query(DocumentAllowedUser).filter(
        DocumentAllowedUser.document_id == doc_id,
        DocumentAllowedUser.user_id == target_user_id,
    ).first()
    if not already_shared:
        db.add(DocumentAllowedUser(document_id=doc_id, user_id=target_user_id))
        db.commit()
        _reindex_document_access(db, doc, background_tasks)
        audit.log_action(
            "share_document", user=user, request=request,
            resource_type="document", resource_id=doc_id, resource_name=doc.title,
            details=f"shared_with={target.email}",
        )
    return RedirectResponse(f"/documents/{doc_id}/share", status_code=302)


@router.post("/{doc_id}/share/{target_user_id}/revoke")
def revoke_document_share(
    doc_id: str,
    target_user_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(404)
    if not can_manage_document(user, doc):
        raise HTTPException(403)

    grant = db.query(DocumentAllowedUser).filter(
        DocumentAllowedUser.document_id == doc_id,
        DocumentAllowedUser.user_id == target_user_id,
    ).first()
    if grant:
        target_email = grant.user.email if grant.user else target_user_id
        db.delete(grant)
        db.commit()
        _reindex_document_access(db, doc, background_tasks)
        audit.log_action(
            "revoke_document_share", user=user, request=request,
            resource_type="document", resource_id=doc_id, resource_name=doc.title,
            details=f"revoked_from={target_email}",
        )
    return RedirectResponse(f"/documents/{doc_id}/share", status_code=302)
