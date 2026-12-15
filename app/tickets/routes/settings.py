"""Configuración: SLA por departamento y categorías con sus pasos (superadmin)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app import audit
from app.auth.deps import get_current_user
from app.auth.utils import generate_csrf_token
from app.config import settings
from app.database import get_db
from app.models import (
    ALERT_BOSS, ALERT_DEPARTMENT, ALERT_TARGETS, ALERT_USER, Department, ROLE_SUPERADMIN, STEP_BOSS_OF_BOSS,
    STEP_DEPARTMENT, STEP_DIRECT_BOSS, STEP_TARGETS, STEP_USER,
    TASK_PRIORITIES, TICKET_KINDS, TicketCategory, TicketCategoryStep, TicketSlaPolicy, User,
)
from app.permissions import managed_department_ids
from app.tasks.business_hours import business_hours_label
from app.templating import templates
from app.tickets.categories import ALERT_LABELS, TARGET_LABELS, alert_label, step_label
from app.tickets.routes.common import KIND_LABELS, PRIORITY_LABELS, _require_user

router = APIRouter()


# ── SLA por departamento ─────────────────────────────────────────────────────

def _sla_departments(user: User, db: Session) -> list[Department]:
    q = db.query(Department).order_by(Department.name)
    if user.role != ROLE_SUPERADMIN:
        ids = managed_department_ids(user)
        if not ids:
            return []
        q = q.filter(Department.id.in_(ids))
    return q.all()


def _hours(minutes: int | None) -> str:
    if minutes is None:
        return ""
    h = minutes / 60
    return str(int(h)) if h == int(h) else f"{h:g}"


@router.get("/sla", response_class=HTMLResponse)
def sla_settings(
    request: Request,
    department_id: str = "",
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not current_user:
        return RedirectResponse("/auth/login", status_code=302)
    departments = _sla_departments(current_user, db)
    if not departments:
        raise HTTPException(403)
    dept = next((d for d in departments if str(d.id) == department_id), departments[0])
    rows = {p.priority: p for p in db.query(TicketSlaPolicy).filter(TicketSlaPolicy.department_id == dept.id)}
    defaults = settings.ticket_sla_hours
    policy = []
    for p in TASK_PRIORITIES[::-1]:
        row = rows.get(p)
        policy.append({
            "priority": p,
            "custom": row is not None,
            "response": _hours(row.response_minutes) if row else "",
            "resolution": _hours(row.resolution_minutes) if row else "",
            "default_response": f"{defaults[p][0]:g}" if p in defaults else "",
            "default_resolution": f"{defaults[p][1]:g}" if p in defaults else "",
        })
    return templates.TemplateResponse(request, "tickets/sla.html", {
        "current_user": current_user,
        "departments": departments, "dept": dept, "policy": policy,
        "priority_labels": PRIORITY_LABELS,
        "hours_label": business_hours_label(),
        "saved": request.query_params.get("saved") == "1",
        "csrf_token": generate_csrf_token(str(current_user.id)),
    })


def _parse_hours(raw: str, *, allow_zero: bool = False) -> int | None:
    raw = (raw or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        raise HTTPException(400, "Escribe las horas como número (p. ej. 4 o 0.5)")
    if value < 0 or (value == 0 and not allow_zero) or value > 2000:
        raise HTTPException(400, "Las horas deben ser mayores que 0 y hasta 2000")
    return round(value * 60)


@router.post("/sla")
async def save_sla(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_user(current_user)
    form = await request.form()
    department_id = str(form.get("department_id") or "")
    dept = next((d for d in _sla_departments(user, db) if str(d.id) == department_id), None)
    if not dept:
        raise HTTPException(403)
    for p in TASK_PRIORITIES:
        response = _parse_hours(str(form.get(f"response_{p}") or ""))
        resolution = _parse_hours(str(form.get(f"resolution_{p}") or ""))
        row = db.get(TicketSlaPolicy, (dept.id, p))
        if response is None and resolution is None:
            # Vacío = vuelve al default global.
            if row:
                db.delete(row)
            continue
        if response and resolution and response > resolution:
            raise HTTPException(400, "La primera respuesta no puede tardar más que la resolución")
        if not row:
            row = TicketSlaPolicy(department_id=dept.id, priority=p)
            db.add(row)
        row.response_minutes, row.resolution_minutes = response, resolution
    db.commit()
    audit.log_action(
        "ticket_sla_update", user=user, request=request,
        resource_type="department", resource_id=dept.id, resource_name=dept.name,
    )
    return RedirectResponse(f"/tickets/sla?department_id={dept.id}&saved=1", status_code=302)


# ── Categorías (Comercial, PLAN_CATEGORIAS_TICKETS.md) ───────────────────────

CATEGORY_BLANK_STEPS = 3


def _require_superadmin(user):
    if not user or user.role != ROLE_SUPERADMIN:
        raise HTTPException(403)
    return user


def _category_departments(db: Session) -> list[Department]:
    """Los acotados por sucursal (Comercial) primero: son los que hoy usan categorías."""
    return sorted(db.query(Department).all(), key=lambda d: (not d.branch_scoped, d.name.lower()))


@router.get("/categorias", response_class=HTMLResponse)
def categories_page(
    request: Request,
    department_id: str = "",
    edit: str = "",
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not current_user:
        return RedirectResponse("/auth/login", status_code=302)
    user = _require_superadmin(current_user)
    departments = _category_departments(db)
    if not departments:
        raise HTTPException(400, "No hay departamentos")
    dept = next((d for d in departments if str(d.id) == department_id), departments[0])
    categories = (
        db.query(TicketCategory)
        .options(selectinload(TicketCategory.steps).joinedload(TicketCategoryStep.department),
                 selectinload(TicketCategory.steps).joinedload(TicketCategoryStep.user),
                 selectinload(TicketCategory.steps).joinedload(TicketCategoryStep.alert_department),
                 selectinload(TicketCategory.steps).joinedload(TicketCategoryStep.alert_user))
        .filter(TicketCategory.department_id == dept.id)
        .order_by(TicketCategory.sort_order, TicketCategory.name).all()
    )
    editing = None
    if edit == "new":
        editing = TicketCategory(department_id=dept.id, default_kind=TICKET_KINDS[0], sort_order=len(categories), active=True)
    elif edit:
        editing = next((c for c in categories if str(c.id) == edit), None)
    step_rows = []
    if editing is not None:
        for st in (editing.steps or []):
            step_rows.append({
                "target": st.target, "department_id": str(st.department_id or ""), "user_id": str(st.user_id or ""),
                "response": _hours(st.sla_response_minutes), "resolution": _hours(st.sla_resolution_minutes),
                "alert": st.alert_target or "", "alert_department_id": str(st.alert_department_id or ""),
                "alert_user_id": str(st.alert_user_id or ""), "alert_action": st.alert_action or "notify",
            })
        step_rows += [{
            "target": "", "department_id": "", "user_id": "", "response": "", "resolution": "",
            "alert": "", "alert_department_id": "", "alert_user_id": "", "alert_action": "notify",
        }] * CATEGORY_BLANK_STEPS
    people = (
        db.query(User).filter(User.is_active == True, User.is_bot == False)  # noqa: E712
        .order_by(User.name, User.email).all() if editing is not None else []
    )
    return templates.TemplateResponse(request, "tickets/categories.html", {
        "current_user": user,
        "departments": departments, "dept": dept, "categories": categories,
        "editing": editing, "step_rows": step_rows, "people": people,
        "all_departments": sorted(departments, key=lambda d: d.name.lower()),
        "target_labels": TARGET_LABELS, "step_label": step_label,
        "alert_labels": ALERT_LABELS, "alert_label": alert_label,
        "kind_labels": KIND_LABELS, "kinds": TICKET_KINDS,
        "hours_label": business_hours_label(),
        "saved": request.query_params.get("saved") == "1",
        "deleted": request.query_params.get("deleted") == "1",
        "csrf_token": generate_csrf_token(str(user.id)),
    })


@router.post("/categorias")
async def save_category(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_superadmin(current_user)
    form = await request.form()
    get = lambda k: str(form.get(k) or "").strip()  # noqa: E731
    try:
        dept = db.get(Department, uuid.UUID(get("department_id")))
    except ValueError:
        dept = None
    if not dept:
        raise HTTPException(400, "Departamento inválido")

    category_id = get("category_id")
    if category_id:
        category = db.get(TicketCategory, uuid.UUID(category_id))
        if not category or category.department_id != dept.id:
            raise HTTPException(404, "La categoría no existe")
    else:
        category = TicketCategory(id=uuid.uuid4(), department_id=dept.id)
        db.add(category)

    name = get("name")[:100]
    if not name:
        raise HTTPException(400, "Escribe el nombre de la categoría")
    clash = db.query(TicketCategory.id).filter(
        TicketCategory.department_id == dept.id, func.lower(TicketCategory.name) == name.lower(),
        TicketCategory.id != category.id,
    ).first()
    if clash:
        raise HTTPException(400, "Ya hay una categoría con ese nombre en el departamento")
    kind = get("default_kind")
    if kind not in TICKET_KINDS:
        raise HTTPException(400, "Tipo inválido")
    try:
        sort_order = int(get("sort_order") or 0)
    except ValueError:
        raise HTTPException(400, "El orden debe ser un número")

    steps = []
    for i in range(int(get("step_count") or 0)):
        target = get(f"target_{i}")
        if not target:
            continue
        if target not in STEP_TARGETS:
            raise HTTPException(400, "Tipo de paso inválido")
        step = {"target": target, "department_id": None, "user_id": None}
        n = len(steps) + 1
        if target == STEP_DEPARTMENT:
            try:
                step["department_id"] = uuid.UUID(get(f"department_{i}"))
            except ValueError:
                raise HTTPException(400, f"Elige el departamento del paso {n}")
            if not db.get(Department, step["department_id"]):
                raise HTTPException(400, f"Departamento inválido en el paso {n}")
        elif target == STEP_USER:
            try:
                person = db.get(User, uuid.UUID(get(f"user_{i}")))
            except ValueError:
                person = None
            if not person or not person.is_active:
                raise HTTPException(400, f"Elige una persona activa en el paso {n}")
            step["user_id"] = person.id
        step["response"] = _parse_hours(get(f"response_{i}"), allow_zero=True)
        step["resolution"] = _parse_hours(get(f"resolution_{i}"), allow_zero=True)
        if step["response"] and step["resolution"] and step["response"] > step["resolution"]:
            raise HTTPException(400, f"En el paso {n} la primera respuesta no puede tardar más que la resolución")
        alert = get(f"alert_{i}")
        if alert and alert not in ALERT_TARGETS:
            raise HTTPException(400, f"Aviso inválido en el paso {n}")
        if alert and step["response"] is None and step["resolution"] is None:
            raise HTTPException(400, f"El paso {n} avisa si se vence el SLA, pero no tiene SLA")
        alert_action = get(f"alert_action_{i}") or "notify"
        if alert_action not in {"notify", "assign"}:
            raise HTTPException(400, f"Acción de SLA inválida en el paso {n}")
        has_zero = step["response"] == 0 or step["resolution"] == 0
        if has_zero and not (
            step["response"] == 0 and step["resolution"] == 0
            and target in {STEP_DIRECT_BOSS, STEP_BOSS_OF_BOSS}
            and alert == ALERT_BOSS and alert_action == "assign"
        ):
            raise HTTPException(
                400,
                f"En el paso {n}, usa 0 en respuesta y resolución solo para asignar directamente "
                "al jefe del responsable",
            )
        step["alert"], step["alert_department_id"], step["alert_user_id"] = alert or None, None, None
        step["alert_action"] = alert_action if alert else "notify"
        if alert == ALERT_DEPARTMENT:
            try:
                step["alert_department_id"] = uuid.UUID(get(f"alert_department_{i}"))
            except ValueError:
                raise HTTPException(400, f"Elige el departamento al que se avisa en el paso {n}")
            if not db.get(Department, step["alert_department_id"]):
                raise HTTPException(400, f"Departamento de aviso inválido en el paso {n}")
        elif alert == ALERT_USER:
            try:
                person = db.get(User, uuid.UUID(get(f"alert_user_{i}")))
            except ValueError:
                person = None
            if not person or not person.is_active:
                raise HTTPException(400, f"Elige a la persona activa a la que se avisa en el paso {n}")
            step["alert_user_id"] = person.id
        if step["alert_action"] == "assign" and alert == ALERT_USER:
            alert_user = db.get(User, step["alert_user_id"])
            if target == STEP_DEPARTMENT:
                handler_department_id = step["department_id"]
            elif target == STEP_USER:
                handler_department_id = db.get(User, step["user_id"]).department_id
            else:
                handler_department_id = dept.id
            if not handler_department_id or alert_user.department_id != handler_department_id:
                raise HTTPException(400, f"La persona a la que se asigna debe pertenecer al departamento que atiende el paso {n}")
        steps.append(step)
    if not steps:
        raise HTTPException(400, "La categoría necesita al menos un paso")

    category.name = name
    category.description = get("description")[:2000] or None
    category.default_kind = kind
    category.sort_order = sort_order
    category.active = form.get("active") == "on"
    # Los pasos se reemplazan; los tickets en curso conservan su número de paso.
    db.query(TicketCategoryStep).filter(TicketCategoryStep.category_id == category.id).delete()
    db.flush()
    for n, st in enumerate(steps, start=1):
        db.add(TicketCategoryStep(
            id=uuid.uuid4(), category_id=category.id, position=n, target=st["target"],
            department_id=st["department_id"], user_id=st["user_id"],
            sla_response_minutes=st["response"], sla_resolution_minutes=st["resolution"],
            alert_target=st["alert"], alert_department_id=st["alert_department_id"],
            alert_user_id=st["alert_user_id"], alert_action=st["alert_action"],
        ))
    db.commit()
    audit.log_action(
        "ticket_category_save", user=user, request=request,
        resource_type="ticket_category", resource_id=category.id, resource_name=f"{dept.name} · {name}",
        details=f"steps={len(steps)} active={category.active}",
    )
    return RedirectResponse(f"/tickets/categorias?department_id={dept.id}&saved=1", status_code=302)


@router.post("/categorias/{category_id}/delete")
async def delete_category(
    category_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user = _require_superadmin(current_user)
    try:
        category_uuid = uuid.UUID(category_id)
    except ValueError:
        raise HTTPException(404, "La categoría no existe")
    category = db.get(TicketCategory, category_uuid)
    if not category:
        raise HTTPException(404, "La categoría no existe")

    department_id = category.department_id
    category_name = category.name
    db.delete(category)
    db.commit()
    audit.log_action(
        "ticket_category_delete", user=user, request=request,
        resource_type="ticket_category", resource_id=category_uuid, resource_name=category_name,
    )
    return RedirectResponse(f"/tickets/categorias?department_id={department_id}&deleted=1", status_code=302)
