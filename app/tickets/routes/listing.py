"""Lista de tickets, alta manual y creación."""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload, selectinload

from app import audit, storage
from app.auth.deps import get_current_user
from app.auth.utils import generate_csrf_token
from app.config import settings
from app.database import get_db
from app.models import (
    Department, PRIORITY_MEDIUM, ROLE_AUDITOR, ROLE_SUPERADMIN, TASK_PRIORITIES, TICKET_ACTIVE_STATUSES,
    TICKET_KINDS, Ticket, User,
)
from app.permissions import managed_department_ids, overseen_department_ids
from app.templating import templates
from app.tickets import service as svc
from app.tickets.routes.common import (
    KIND_LABELS, PAGE_SIZE, PRIORITY_LABELS, STATUS_GROUPS, STATUS_LABELS, _actor, _label, _notify,
    _require_user, _save_files, _url,
)

router = APIRouter()


# ── Lista ─────────────────────────────────────────────────────────────────────

def _default_view(user: User, db: Session) -> str:
    """Quien atiende tickets (su departamento ya recibió alguno) cae en la cola
    del departamento; el resto, en sus solicitudes."""
    if user.role in (ROLE_SUPERADMIN, ROLE_AUDITOR):
        return "all"
    depts = svc.attended_department_ids(user) | overseen_department_ids(user)
    if depts and db.query(Ticket.id).filter(Ticket.department_id.in_(depts)).first():
        return "dept"
    return "mine"


@router.get("/", response_class=HTMLResponse)
def list_tickets(
    request: Request,
    view: str = "",
    status: str = "active",
    kind: str = "",
    priority: str = "",
    department_id: str = "",
    q: str = "",
    page: int = 1,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not current_user:
        return RedirectResponse("/auth/login", status_code=302)
    user = current_user
    sees_all = user.role in (ROLE_SUPERADMIN, ROLE_AUDITOR)
    dept_ids = svc.attended_department_ids(user) | overseen_department_ids(user)

    views = {"mine": Ticket.requester_id == user.id, "assigned": Ticket.assigned_to == user.id}
    if dept_ids:
        views["dept"] = Ticket.department_id.in_(dept_ids)
    if sees_all:
        views["all"] = None
    view = view if view in views else _default_view(user, db)
    if view not in views:
        view = "mine"

    base = db.query(Ticket)
    visible = svc.visible_condition(user)
    if visible is not None:
        base = base.filter(visible)

    # Activos por pestaña, para los contadores.
    counts = {}
    for name, cond in views.items():
        cq = base.filter(Ticket.status.in_(TICKET_ACTIVE_STATUSES))
        counts[name] = (cq.filter(cond) if cond is not None else cq).count()

    query = base.filter(views[view]) if views[view] is not None else base
    status = status if status in STATUS_GROUPS else "active"
    query = query.filter(Ticket.status.in_(STATUS_GROUPS[status]))
    if kind in TICKET_KINDS:
        query = query.filter(Ticket.kind == kind)
    if priority in TASK_PRIORITIES:
        query = query.filter(Ticket.priority == priority)

    filter_departments = []
    if view in ("dept", "all"):
        filter_departments = (
            db.query(Department).order_by(Department.name).all() if view == "all"
            else db.query(Department).filter(Department.id.in_(dept_ids)).order_by(Department.name).all()
        )
        if department_id and department_id in {str(d.id) for d in filter_departments}:
            query = query.filter(Ticket.department_id == uuid.UUID(department_id))
        else:
            department_id = ""
    else:
        department_id = ""

    q = q.strip()
    if q:
        number = q.lstrip("#").strip()
        query = query.filter(
            Ticket.number == int(number) if number.isdigit() and len(number) < 10
            else Ticket.title.ilike(f"%{q}%")
        )

    total = query.count()
    page = max(1, page)
    tickets = (
        query.options(
            joinedload(Ticket.requester), joinedload(Ticket.assignee), joinedload(Ticket.department),
            selectinload(Ticket.status_history),
        )
        .order_by(Ticket.created_at.desc())
        .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE).all()
    )
    now = datetime.utcnow()

    return templates.TemplateResponse(request, "tickets/list.html", {
        "current_user": user,
        "tickets": tickets,
        "sla": {t.id: svc.sla_status(t, now) for t in tickets},
        "view": view, "views": list(views), "counts": counts,
        "status": status, "kind": kind, "priority": priority, "department_id": department_id, "q": q,
        "filter_departments": filter_departments,
        "page": page, "total": total, "page_size": PAGE_SIZE,
        "status_labels": STATUS_LABELS, "kind_labels": KIND_LABELS, "priority_labels": PRIORITY_LABELS,
        "priorities": TASK_PRIORITIES,
        "can_edit_sla": user.role == ROLE_SUPERADMIN or bool(managed_department_ids(user)),
    })


# ── Nuevo ─────────────────────────────────────────────────────────────────────

@router.get("/new", response_class=HTMLResponse)
def new_ticket(
    request: Request,
    kind: str = "incident",
    department_id: str = "",
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not current_user:
        return RedirectResponse("/auth/login", status_code=302)
    return templates.TemplateResponse(request, "tickets/new.html", {
        "current_user": current_user,
        "departments": db.query(Department).order_by(Department.name).all(),
        "kind": kind if kind in TICKET_KINDS else "incident",
        "department_id": department_id,
        "priorities": TASK_PRIORITIES, "priority_labels": PRIORITY_LABELS,
        "sla_hours": settings.ticket_sla_hours,
        "csrf_token": generate_csrf_token(str(current_user.id)),
    })


@router.post("/")
def create_ticket(
    request: Request,
    kind: str = Form("incident"),
    title: str = Form(...),
    description: str = Form(""),
    department_id: str = Form(""),
    priority: str = Form(PRIORITY_MEDIUM),
    evidences: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    storage.check_upload_sizes(*evidences)
    t = svc.create_ticket(
        db, user, kind=kind, title=title, description=description,
        department_id=department_id, priority=priority,
    )
    names = _save_files(t, user, evidences, db)
    db.commit()

    _notify(
        svc.department_admin_ids(t.department_id, db), user,
        f"Nuevo ticket de {_actor(user)}", t, "ticket_created",
    )
    audit.log_action(
        "ticket_create", user=user, request=request,
        resource_type="ticket", resource_id=t.id, resource_name=_label(t),
        details=f"kind={t.kind} priority={t.priority} evidences={len(names)}",
    )
    return RedirectResponse(_url(t), status_code=302)
