"""Cambios a un ticket: estado, asignación, escalar, transferir, clasificar, editar y borrar."""
import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app import audit, storage
from app.auth.deps import get_current_user
from app.database import get_db
from app.messaging import realtime
from app.models import Department, ROLE_SUPERADMIN, TASK_PRIORITIES, TICKET_ACTIVE_STATUSES, TICKET_KINDS
from app.tickets import service as svc
from app.tickets.categories import escalate, escalation_recipients
from app.tickets.routes.common import STATUS_LABELS, _actor, _get, _label, _notify, _require_user, _url

router = APIRouter()


# ── Cambios ───────────────────────────────────────────────────────────────────

@router.post("/{number:int}/status")
def update_status(
    number: int,
    request: Request,
    status: str = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if status not in svc.allowed_statuses(user, t):
        raise HTTPException(403, "No puedes mover el ticket a ese estado")
    old = t.status
    svc.record_status(t, status, user, db)
    svc.mark_responded(t, user)
    db.commit()

    _notify(
        svc.followers(t, db), user,
        f"{_actor(user)} cambió el ticket a {STATUS_LABELS[status]}", t, "ticket_status",
    )
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_status", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t), details=f"{old} -> {status}",
    )
    return RedirectResponse(_url(t), status_code=302)


@router.post("/{number:int}/assign")
def assign_ticket(
    number: int,
    request: Request,
    assigned_to: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_attend(user, t):
        raise HTTPException(403)
    target = None
    if assigned_to:
        target = next((u for u in svc.assignable_users(t, db) if str(u.id) == assigned_to), None)
        if not target:
            raise HTTPException(400, "Solo se asigna a alguien activo del departamento que lo atiende")
    elif svc.in_direct_boss_step(t):
        # Sin asignado lo vería todo el departamento de quien reporta (Comercial).
        raise HTTPException(400, "En el paso del jefe directo el ticket siempre tiene responsable")
    t.assigned_to = target.id if target else None
    db.commit()

    if target and target.id != user.id:
        realtime.notify_user(
            target.id, title=f"{_actor(user)} te asignó un ticket", body=_label(t), url=_url(t),
            kind="ticket_assigned",
        )
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_assign", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t),
        details=f"assigned_to={target.email if target else '-'}",
    )
    return RedirectResponse(_url(t), status_code=302)


@router.post("/{number:int}/escalate")
def escalate_ticket(
    number: int,
    request: Request,
    note: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Pasa un ticket con categoría al siguiente paso (quien lo atiende, con motivo)."""
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_attend(user, t):
        raise HTTPException(403)
    if not t.category_id:
        raise HTTPException(400, "Solo se escalan los tickets con categoría")
    if t.status not in TICKET_ACTIVE_STATUSES:
        raise HTTPException(400, "El ticket ya está resuelto o cerrado")
    if not note.strip():
        raise HTTPException(400, "Escribe por qué lo escalas")
    esc = escalate(t, db, actor=user, note=note)
    if not esc:
        raise HTTPException(400, "Ya no hay más pasos a los que escalarlo")
    db.commit()

    _notify(escalation_recipients(t, db), user, f"{_actor(user)} escaló un ticket", t, "ticket_escalate")
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_escalate", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t),
        details=f"step {esc.from_position} -> {esc.to_position}",
    )
    # Quien lo escaló deja de verlo si ya no le toca.
    return RedirectResponse(_url(t) if svc.can_view(user, t) else "/tickets/", status_code=302)


@router.post("/{number:int}/transfer")
def transfer_ticket(
    number: int,
    request: Request,
    department_id: str = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_attend(user, t):
        raise HTTPException(403)
    if t.category_id:
        raise HTTPException(400, "Un ticket con categoría no se transfiere: sigue los pasos de su categoría")
    try:
        dept = db.get(Department, uuid.UUID(department_id))
    except ValueError:
        dept = None
    if not dept:
        raise HTTPException(400, "Departamento inválido")
    if dept.id == t.department_id:
        return RedirectResponse(_url(t), status_code=302)
    old = t.department.name if t.department else ""
    t.department_id = dept.id
    t.assigned_to = None
    svc.apply_sla(t, db)
    db.commit()

    _notify(
        svc.department_admin_ids(dept.id, db) + [t.requester_id], user,
        f"{_actor(user)} transfirió un ticket a {dept.name}", t, "ticket_transfer",
    )
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_transfer", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t), details=f"{old} -> {dept.name}",
    )
    # Quien lo transfiere puede dejar de verlo (era de su departamento).
    return RedirectResponse(_url(t) if svc.can_view(user, t) else "/tickets/", status_code=302)


@router.post("/{number:int}/classify")
def classify_ticket(
    number: int,
    request: Request,
    priority: str = Form(...),
    kind: str = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_attend(user, t):
        raise HTTPException(403)
    if priority not in TASK_PRIORITIES or kind not in TICKET_KINDS:
        raise HTTPException(400)
    changes = []
    if priority != t.priority:
        changes.append(f"priority {t.priority} -> {priority}")
        t.priority = priority
        svc.apply_sla(t, db)
    if kind != t.kind:
        changes.append(f"kind {t.kind} -> {kind}")
        t.kind = kind
    db.commit()
    if changes:
        realtime.notify_ticket(t.id)
        audit.log_action(
            "ticket_classify", user=user, request=request,
            resource_type="ticket", resource_id=t.id, resource_name=_label(t), details="; ".join(changes),
        )
    return RedirectResponse(_url(t), status_code=302)


@router.post("/{number:int}/edit")
def edit_ticket(
    number: int,
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    t = _get(number, db, user)
    if not svc.can_edit_text(user, t):
        raise HTTPException(403)
    title = title.strip()[:255]
    if not title:
        raise HTTPException(400, "El título es obligatorio")
    t.title = title
    t.description = description.strip() or None
    db.commit()
    realtime.notify_ticket(t.id)
    audit.log_action(
        "ticket_edit", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t),
    )
    return RedirectResponse(_url(t), status_code=302)


@router.post("/{number:int}/delete")
def delete_ticket(
    number: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    if user.role != ROLE_SUPERADMIN:
        raise HTTPException(403)
    t = _get(number, db, user)
    label = _label(t)
    for ev in t.evidences:
        try:
            storage.delete_evidence(ev.file_key)
        except Exception:
            pass
    ticket_id = t.id
    db.delete(t)
    db.commit()
    realtime.notify_ticket(ticket_id)
    audit.log_action(
        "ticket_delete", user=user, request=request,
        resource_type="ticket", resource_id=ticket_id, resource_name=label,
    )
    return RedirectResponse("/tickets/", status_code=302)
