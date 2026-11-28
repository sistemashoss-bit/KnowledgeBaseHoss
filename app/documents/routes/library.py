"""Biblioteca de documentos y "Mis documentos" (creados, compartidos, de trabajo)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session, joinedload

from app import audit, rag
from app.auth.deps import get_current_user, require_auth
from app.auth.utils import generate_csrf_token
from app.database import get_db
from app.models import (
    Branch, DOC_KIND_DOCUMENT, Department, Document, ROLE_ADMIN, ROLE_SUPERADMIN, User, Zone,
)
from app.permissions import build_access_filter, build_shared_with_me_filter, can_manage_doc_dict
from app.templating import templates
from app.documents.routes.common import _own_folders, _preview_meta

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def list_documents(
    request: Request,
    q: str = "",
    department_id: str = "",
    view: str = "",
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    access_filter = build_access_filter(user)
    raw_docs = rag.search_documents(q, access_filter, department_id or None, kind=DOC_KIND_DOCUMENT)

    # OpenSearch no guarda drive_url; se enriquece desde la BD por id.
    ids = [d["id"] for d in raw_docs if d.get("id")]
    drive_map: dict[str, str | None] = {}
    if ids:
        # Solo documentos según la BD: si el índice quedara desfasado, un
        # comunicado no se cuela aquí (Comunicados hace el mismo cruce).
        for row in db.query(Document.id, Document.drive_url).filter(
            Document.id.in_(ids), Document.kind == DOC_KIND_DOCUMENT,
        ).all():
            drive_map[str(row.id)] = row.drive_url
    raw_docs = [d for d in raw_docs if str(d.get("id")) in drive_map]

    docs = []
    for d in raw_docs:
        drive_url = drive_map.get(str(d.get("id")))
        docs.append({
            **d,
            "can_manage": can_manage_doc_dict(user, d),
            **_preview_meta(d.get("id"), d.get("content_type", ""), drive_url),
        })

    departments = db.query(Department).order_by(Department.name).all()
    # Vista de carpetas por departamento: solo los que tienen documentos que
    # esta persona puede ver (con la búsqueda actual). Si OpenSearch falla, todos.
    dept_counts = rag.document_department_counts(q, access_filter)
    folder_departments = [
        {"dept": d, "count": dept_counts.get(str(d.id), 0) if dept_counts is not None else None}
        for d in departments
        if dept_counts is None or dept_counts.get(str(d.id))
    ]
    selected_dept_name = ""
    if department_id:
        selected_dept_obj = db.query(Department).filter(Department.id == department_id).first()
        selected_dept_name = selected_dept_obj.name if selected_dept_obj else ""
    csrf = generate_csrf_token(str(user.id)) if user else ""

    if q:
        audit.log_search(q, user=user, result_count=len(docs), search_type="document")

    return templates.TemplateResponse(
        request, "documents/list.html",
        {
            "documents": docs,
            "departments": departments,
            "folder_departments": folder_departments,
            "current_user": user,
            "query": q,
            "selected_dept": department_id,
            "selected_dept_name": selected_dept_name,
            "view_mode": view,
            "csrf_token": csrf,
        },
    )


@router.get("/mine", response_class=HTMLResponse)
def list_my_documents(
    request: Request,
    q: str = "",
    department_id: str = "",
    zone_id: str = "",
    employee_id: str = "",
    tab: str = "shared",
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    """Mis documentos, en dos pestañas: "compartidos" son solo los que me
    compartieron directamente (status='custom' + estoy en allowed_user_ids),
    no todo lo que puedo ver por visibilidad general (público/empleados/etc.,
    eso ya está en /documents/). "Trabajo" sigue usando la visibilidad normal
    (build_access_filter) filtrada por `is_work_document`; en vez del filtro
    de departamento (redundante: el admin solo tiene el suyo), el admin puede
    filtrar por empleado de su depto (o, si su depto pertenece a una zona,
    primero por zona y luego por empleado dentro de esa zona)."""
    if tab not in ("shared", "work"):
        tab = "shared"

    departments = db.query(Department).order_by(Department.name).all()

    zones: list[Zone] = []
    employees: list[User] = []
    selected_zone_value = ""
    show_employee_filter = tab == "work" and user.role in (ROLE_ADMIN, ROLE_SUPERADMIN)

    if show_employee_filter and user.role == ROLE_SUPERADMIN:
        employees = (
            db.query(User)
            .options(joinedload(User.department))
            .filter(User.is_active == True)  # noqa: E712
            .order_by(User.name, User.email)
            .all()
        )
    elif show_employee_filter:
        dept_zone = (
            user.department.branch.zone
            if user.department and user.department.branch and user.department.branch.zone_id
            else None
        )
        if dept_zone:
            zones = db.query(Zone).order_by(Zone.name).all()
            if not zone_id:
                effective_zone_id: str | None = str(dept_zone.id)
                selected_zone_value = effective_zone_id
            elif zone_id == "all":
                effective_zone_id = None
                selected_zone_value = "all"
            else:
                effective_zone_id = zone_id
                selected_zone_value = zone_id

            employees_query = db.query(User).filter(User.is_active == True)  # noqa: E712
            if effective_zone_id:
                employees_query = employees_query.join(Department, User.department_id == Department.id).join(
                    Branch, Department.branch_id == Branch.id
                ).filter(Branch.zone_id == effective_zone_id)
            employees = employees_query.order_by(User.name, User.email).all()
        else:
            employees = (
                db.query(User)
                .filter(User.is_active == True, User.department_id == user.department_id)  # noqa: E712
                .order_by(User.name, User.email)
                .all()
            )

    if tab == "work":
        access_filter = build_access_filter(user)
        search_department_id = None
        search_uploaded_by = employee_id or None
    else:
        access_filter = build_shared_with_me_filter(user)
        search_department_id = department_id or None
        search_uploaded_by = None

    raw_docs = rag.search_documents(
        q, access_filter, search_department_id, size=200,
        work_only=(tab == "work"), uploaded_by=search_uploaded_by, kind=DOC_KIND_DOCUMENT,
    )

    ids = [d["id"] for d in raw_docs if d.get("id")]
    drive_map: dict[str, str | None] = {}
    if ids:
        # Solo documentos según la BD: si el índice quedara desfasado, un
        # comunicado no se cuela aquí (Comunicados hace el mismo cruce).
        for row in db.query(Document.id, Document.drive_url).filter(
            Document.id.in_(ids), Document.kind == DOC_KIND_DOCUMENT,
        ).all():
            drive_map[str(row.id)] = row.drive_url
    raw_docs = [d for d in raw_docs if str(d.get("id")) in drive_map]

    can_drag_to_folder = tab == "work" and user.role in (ROLE_ADMIN, ROLE_SUPERADMIN)

    docs = []
    for d in raw_docs:
        drive_url = drive_map.get(str(d.get("id")))
        docs.append({
            **d,
            "can_manage": can_manage_doc_dict(user, d),
            "can_assign_folder": can_drag_to_folder and d.get("uploaded_by") == str(user.id),
            **_preview_meta(d.get("id"), d.get("content_type", ""), drive_url),
        })

    own_folders = _own_folders(db, user.id) if can_drag_to_folder else []

    csrf = generate_csrf_token(str(user.id))

    if q:
        audit.log_search(q, user=user, result_count=len(docs), search_type="document")

    return templates.TemplateResponse(
        request, "documents/list.html",
        {
            "documents": docs,
            "departments": departments,
            "current_user": user,
            "query": q,
            "selected_dept": department_id,
            "csrf_token": csrf,
            "list_action": "/documents/mine",
            "page_title": "Mis documentos",
            "empty_message": "No hay documentos de trabajo" if tab == "work" else "No tienes documentos compartidos",
            "mine_tab": tab,
            "show_employee_filter": show_employee_filter,
            "zones": zones,
            "employees": employees,
            "selected_zone": selected_zone_value,
            "selected_employee": employee_id,
            "folders": own_folders,
        },
    )
