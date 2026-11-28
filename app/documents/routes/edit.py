"""Editar un documento y moverlo de carpeta."""
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import audit, folders as folders_lib, images, rag, storage
from app.auth.deps import require_auth
from app.auth.utils import generate_csrf_token
from app.database import get_db
from app.models import (
    DOC_KIND_ANNOUNCEMENT, Department, Document, DocumentAllowedUser, Folder, ROLE_ADMIN, ROLE_SUPERADMIN,
    STATUSES, STATUS_CUSTOM, User,
)
from app.permissions import can_manage_document
from app.templating import templates
from app.documents.routes.common import (
    _is_pdf, _own_folders, _reindex_document_access, _safe_return_to, is_drive_url,
)

router = APIRouter()


@router.get("/{doc_id}/edit", response_class=HTMLResponse)
def edit_form(
    doc_id: str,
    request: Request,
    return_to: str = "",
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(404)
    if not can_manage_document(user, doc):
        raise HTTPException(403)

    # El departamento del documento no se puede cambiar al editar, así que el
    # picker de "personas específicas" solo ofrece gente de ese mismo depto.
    # Para dar acceso a alguien de otro departamento se usa "Compartir".
    members = (
        db.query(User)
        .filter(User.is_active == True, User.department_id == doc.department_id)  # noqa: E712
        .order_by(User.name, User.email)
        .all()
    )
    selected_user_ids = {str(au.user_id) for au in doc.allowed_users}

    # Carpetas: solo quien subió el documento (admin o superadmin), y solo si es de trabajo.
    can_assign_folder = (
        user.role in (ROLE_ADMIN, ROLE_SUPERADMIN) and doc.is_work_document and str(doc.uploaded_by) == str(user.id)
    )
    own_folders = _own_folders(db, user.id) if can_assign_folder else []

    csrf = generate_csrf_token(str(user.id))

    return templates.TemplateResponse(
        request, "documents/edit.html",
        {
            "doc": doc,
            "statuses": STATUSES,
            "members": members,
            "selected_user_ids": selected_user_ids,
            "can_assign_folder": can_assign_folder,
            "folders": own_folders,
            "return_to": _safe_return_to(return_to),
            "current_user": user,
            "csrf_token": csrf,
        },
    )


@router.post("/{doc_id}/edit")
def edit_document(
    doc_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    description: str = Form(default=""),
    status: str = Form(...),
    is_work_document: bool = Form(default=False),
    folder_id: str = Form(default=""),
    allowed_user_ids: list[str] = Form(default=[]),
    drive_url: str = Form(default=""),
    return_to: str = Form(default=""),
    requires_ack: bool = Form(default=False),
    file: UploadFile = File(default=None),
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    storage.check_upload_sizes(file)

    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(404)
    if not can_manage_document(user, doc):
        raise HTTPException(403)
    if status not in STATUSES:
        raise HTTPException(400)
    if doc.kind == DOC_KIND_ANNOUNCEMENT:
        is_work_document = False
        folder_id = ""
        # Activarla después no vuelve a avisar; quien ya confirmó sigue contando.
        doc.requires_ack = requires_ack

    # Solo quien subió el documento gestiona su carpeta; cualquier otro editor
    # (admin del depto gestionando algo ajeno) deja doc.folder_id tal cual
    # estaba, aunque el form no traiga ese campo.
    if user.role in (ROLE_ADMIN, ROLE_SUPERADMIN) and str(doc.uploaded_by) == str(user.id):
        folder_id = folder_id.strip()
        folder: Folder | None = None
        if folder_id and is_work_document:
            folder = db.query(Folder).filter(Folder.id == folder_id).first()
            if not folder or str(folder.owner_id) != str(user.id):
                raise HTTPException(404, "Carpeta no encontrada.")
        doc.folder_id = folder.id if folder else None

    allowed_user_ids = [uid for uid in dict.fromkeys(allowed_user_ids) if uid]
    if status == STATUS_CUSTOM:
        if not allowed_user_ids:
            raise HTTPException(400, "Selecciona al menos una persona para visibilidad 'personas específicas'.")
        # El depto del documento no se puede cambiar al editar: solo gente de ese mismo depto.
        valid_ids = {
            str(u.id) for u in db.query(User.id).filter(
                User.is_active == True, User.department_id == doc.department_id,  # noqa: E712
                User.id.in_(allowed_user_ids),
            ).all()
        }
        if not all(uid in valid_ids for uid in allowed_user_ids):
            raise HTTPException(400, "Alguna de las personas seleccionadas no existe, está inactiva o no pertenece al departamento del documento.")
    else:
        allowed_user_ids = []

    # Este picker solo gestiona accesos dentro del depto del documento; lo
    # compartido con gente de otros deptos (vía "Compartir") no se toca aquí.
    dept_user_ids = {
        str(u.id) for u in db.query(User.id).filter(User.department_id == doc.department_id).all()
    }
    db.query(DocumentAllowedUser).filter(
        DocumentAllowedUser.document_id == doc_id,
        DocumentAllowedUser.user_id.in_(dept_user_ids),
    ).delete(synchronize_session=False)
    for uid in allowed_user_ids:
        db.add(DocumentAllowedUser(document_id=doc_id, user_id=uid))

    doc.title = title
    doc.description = description
    doc.status = status
    doc.is_work_document = is_work_document

    dept = db.query(Department).filter(Department.id == doc.department_id).first()
    new_text: str | None = None
    drive_url = drive_url.strip()

    if doc.drive_url is not None:
        # Documento de Drive: solo se puede actualizar el link (no hay archivo).
        if drive_url:
            if not is_drive_url(drive_url):
                raise HTTPException(400, "El link no parece de Google Drive/Docs.")
            doc.drive_url = drive_url
    elif file and file.filename:
        original = file.file.read()
        if original and doc.kind == DOC_KIND_ANNOUNCEMENT and not _is_pdf(original, file.filename):
            raise HTTPException(400, "Un comunicado solo puede ser un archivo PDF.")
        if original:
            new_text = rag.extract_text(original, file.filename)
            content, filename, ctype = images.optimize_image(original, file.filename, file.content_type)
            new_file_key = f"{dept.slug if dept else 'misc'}/{doc_id}/{filename}"
            if doc.file_key:
                storage.delete_file(doc.file_key)
            storage.upload_file(new_file_key, content, ctype or "application/octet-stream")
            doc.file_key = new_file_key
            doc.filename = filename
            doc.content_type = ctype
            doc.file_size = len(content)

    db.commit()

    # Recalcula el set completo (picker del depto + lo compartido con otros
    # deptos vía "Compartir") para que el índice refleje el acceso real.
    full_allowed_user_ids = [
        str(au.user_id) for au in db.query(DocumentAllowedUser).filter(
            DocumentAllowedUser.document_id == doc_id
        ).all()
    ]
    folder_shared_user_ids = (
        sorted(folders_lib.effective_shared_user_ids(db, doc.folder_id)) if doc.folder_id else []
    )

    if new_text is not None:
        # New file uploaded — delete old chunks and reindex with new content
        rag.delete_document_from_index(doc_id)
        background_tasks.add_task(
            rag.index_document,
            doc_id=doc_id,
            title=doc.title,
            description=doc.description,
            department_id=str(doc.department_id),
            department_name=dept.name if dept else "",
            status=doc.status,
            content_type=doc.content_type or "",
            uploaded_by=str(doc.uploaded_by),
            text=new_text,
            allowed_user_ids=full_allowed_user_ids,
            is_work_document=doc.is_work_document,
            folder_shared_user_ids=folder_shared_user_ids,
            kind=doc.kind,
        )
    else:
        # Metadata only — update title/status/dept in existing chunks
        background_tasks.add_task(
            rag.update_document_metadata,
            doc_id=doc_id,
            title=doc.title,
            description=doc.description,
            department_id=str(doc.department_id),
            department_name=dept.name if dept else "",
            status=doc.status,
            content_type=doc.content_type or "",
            uploaded_by=str(doc.uploaded_by),
            allowed_user_ids=full_allowed_user_ids,
            is_work_document=doc.is_work_document,
            folder_shared_user_ids=folder_shared_user_ids,
            kind=doc.kind,
        )

    audit.log_action(
        "edit_document", user=user, request=request,
        resource_type="document", resource_id=doc_id, resource_name=title,
    )
    return RedirectResponse(_safe_return_to(return_to), status_code=302)


@router.post("/{doc_id}/move-to-folder")
def move_document_to_folder(
    doc_id: str,
    background_tasks: BackgroundTasks,
    folder_id: str = Form(default=""),
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    """Mueve un documento de trabajo propio a una carpeta (folder_id vacío =
    lo saca de la carpeta). Usado por el drag & drop en la pestaña "trabajo"
    de /documents/mine; misma regla que el selector de carpeta al editar:
    solo el admin dueño del documento, y solo si es de trabajo."""

    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(404, "Documento no encontrado.")
    if user.role not in (ROLE_ADMIN, ROLE_SUPERADMIN) or not doc.is_work_document or str(doc.uploaded_by) != str(user.id):
        raise HTTPException(403, "Solo puedes organizar en carpetas tus propios documentos de trabajo.")

    folder_id = folder_id.strip()
    folder: Folder | None = None
    if folder_id:
        folder = db.query(Folder).filter(Folder.id == folder_id).first()
        if not folder or str(folder.owner_id) != str(user.id):
            raise HTTPException(404, "Carpeta no encontrada.")

    doc.folder_id = folder.id if folder else None
    db.commit()
    _reindex_document_access(db, doc, background_tasks)

    audit.log_action(
        "move_document_to_folder", user=user,
        resource_type="document", resource_id=doc_id, resource_name=doc.title,
        details=f"folder={folder.name if folder else '(ninguna)'}",
    )
    return JSONResponse({"ok": True, "folder_id": str(folder.id) if folder else None})
