"""Subir un documento (archivo, Google Drive o editor); `_upload_context` también lo usan comunicados y herramientas."""
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import audit, folders as folders_lib, images, rag, storage
from app.auth.deps import require_role
from app.auth.utils import generate_csrf_token
from app.database import get_db
from app.models import (
    DOC_KINDS, DOC_KIND_ANNOUNCEMENT, DOC_KIND_DOCUMENT, Department, Document, DocumentAllowedUser, Folder,
    ROLE_ADMIN, ROLE_SUPERADMIN, STATUSES, STATUS_CUSTOM, User,
)
from app.templating import templates
from app.documents.routes.common import (
    _editor_pdf, _is_pdf, _notify_announcement, _own_folders, _pdf_filename, is_drive_url,
)

router = APIRouter()


def _upload_context(user: User, db: Session) -> dict:
    """Departamentos, personas y carpetas para el form de alta (subir o editor de Herramientas)."""
    available_statuses = STATUSES

    if user.role == ROLE_SUPERADMIN:
        # Superadmin elige cualquier departamento; el picker de "personas
        # específicas" se filtra en el cliente por departamento (mismo patrón
        # que tasks/list.html con data-dept) porque aún no se sabe cuál elegirá.
        available_depts = db.query(Department).order_by(Department.name).all()
        members = (
            db.query(User)
            .filter(User.is_active == True)  # noqa: E712
            .order_by(User.name, User.email)
            .all()
        )
    else:
        # Admin: el documento solo puede quedar en su propio departamento.
        available_depts = [user.department] if user.department else []
        members = (
            db.query(User)
            .filter(User.is_active == True, User.department_id == user.department_id)  # noqa: E712
            .order_by(User.name, User.email)
            .all()
        )

    own_folders = _own_folders(db, user.id) if user.role in (ROLE_ADMIN, ROLE_SUPERADMIN) else []

    return {
        "departments": available_depts,
        "statuses": available_statuses,
        "members": members,
        "folders": own_folders,
        "current_user": user,
        "csrf_token": generate_csrf_token(str(user.id)),
    }


@router.get("/upload", response_class=HTMLResponse)
def upload_form(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_role(ROLE_SUPERADMIN, ROLE_ADMIN)),
):
    return templates.TemplateResponse(request, "documents/upload.html", _upload_context(user, db))


@router.post("/upload")
def upload_document(
    request: Request,
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    description: str = Form(default=""),
    department_id: str = Form(...),
    status: str = Form(...),
    is_work_document: bool = Form(default=False),
    folder_id: str = Form(default=""),
    allowed_user_ids: list[str] = Form(default=[]),
    drive_url: str = Form(default=""),
    kind: str = Form(default=DOC_KIND_DOCUMENT),
    requires_ack: bool = Form(default=False),
    file: UploadFile = File(default=None),
    # Documento hecho en el editor (Herramientas → Editor de documentos, ver
    # app/tools/router.py). Llega como archivo porque los campos de texto de
    # un form tienen tope de 1 MB. Solo se usa para generar el PDF.
    editor_html: UploadFile = File(default=None),
    db: Session = Depends(get_db),
    user=Depends(require_role(ROLE_SUPERADMIN, ROLE_ADMIN)),
):
    storage.check_upload_sizes(file, editor_html)
    if status not in STATUSES:
        raise HTTPException(400, f"Status must be one of: {STATUSES}")
    if kind not in DOC_KINDS:
        raise HTTPException(400, "Tipo de documento inválido.")
    is_announcement = kind == DOC_KIND_ANNOUNCEMENT
    from_editor = bool(editor_html and editor_html.filename)
    if is_announcement or from_editor:
        # Un comunicado no es un borrador ni va en carpetas; lo del editor se
        # sube solo como documento o comunicado, nunca como documento de trabajo.
        is_work_document = False
        folder_id = ""

    if user.role == ROLE_ADMIN:
        # Un admin solo puede crear documentos en su propio departamento,
        # sin importar lo que venga en el form (por si lo manipulan).
        department_id = str(user.department_id) if user.department_id else ""

    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(404, "Department not found")

    # Carpetas: solo admin/superadmin, solo docs de trabajo, solo carpetas propias.
    folder_id = folder_id.strip()
    folder: Folder | None = None
    if folder_id:
        if user.role not in (ROLE_ADMIN, ROLE_SUPERADMIN) or not is_work_document:
            raise HTTPException(400, "Las carpetas son solo para documentos de trabajo del dueño de la carpeta.")
        folder = db.query(Folder).filter(Folder.id == folder_id).first()
        if not folder or str(folder.owner_id) != str(user.id):
            raise HTTPException(404, "Carpeta no encontrada.")

    allowed_user_ids = [uid for uid in dict.fromkeys(allowed_user_ids) if uid]
    if status == STATUS_CUSTOM:
        if not allowed_user_ids:
            raise HTTPException(400, "Selecciona al menos una persona para visibilidad 'personas específicas'.")
        # Al crear, solo personas del departamento del documento; para dar
        # acceso a alguien de otro depto se usa "compartir" después de crearlo.
        valid_ids = {
            str(u.id) for u in db.query(User.id).filter(
                User.is_active == True, User.department_id == department_id,  # noqa: E712
                User.id.in_(allowed_user_ids),
            ).all()
        }
        if not all(uid in valid_ids for uid in allowed_user_ids):
            raise HTTPException(400, "Alguna de las personas seleccionadas no existe, está inactiva o no pertenece al departamento del documento.")
    else:
        allowed_user_ids = []

    # Un documento es un archivo subido, un link de Drive o un documento del
    # editor: exactamente uno de los tres.
    drive_url = drive_url.strip()
    has_file = bool(file and file.filename)
    if has_file + bool(drive_url) + from_editor != 1:
        raise HTTPException(400, "Proporciona un archivo o un link de Google Drive (uno de los dos).")
    if is_announcement and drive_url:
        raise HTTPException(400, "Un comunicado debe ser un PDF, no un link de Drive.")

    doc_id = str(uuid.uuid4())

    if drive_url:
        if not is_drive_url(drive_url):
            raise HTTPException(400, "El link no parece de Google Drive/Docs.")
        doc = Document(
            id=doc_id,
            title=title,
            description=description,
            filename=None,
            file_key=None,
            content_type="drive",
            file_size=None,
            drive_url=drive_url,
            department_id=department_id,
            status=status,
            is_work_document=is_work_document,
            uploaded_by=str(user.id),
            folder_id=folder.id if folder else None,
        )
        content_type_for_index = "drive"
        text = ""  # sin archivo: indexable solo por título/descripción
    else:
        if from_editor:
            original, upload_name, upload_ctype = _editor_pdf(editor_html, title), _pdf_filename(title), "application/pdf"
        else:
            original, upload_name, upload_ctype = file.file.read(), file.filename or "file", file.content_type
            if is_announcement and not _is_pdf(original, upload_name):
                raise HTTPException(400, "Un comunicado solo puede ser un archivo PDF.")
        text = rag.extract_text(original, upload_name)
        content, filename, ctype = images.optimize_image(original, upload_name, upload_ctype)
        file_key = f"{dept.slug}/{doc_id}/{filename}"
        storage.upload_file(file_key, content, ctype or "application/octet-stream")
        doc = Document(
            id=doc_id,
            title=title,
            description=description,
            filename=filename,
            file_key=file_key,
            content_type=ctype,
            file_size=len(content),
            kind=kind,
            department_id=department_id,
            status=status,
            is_work_document=is_work_document,
            uploaded_by=str(user.id),
            folder_id=folder.id if folder else None,
        )
        content_type_for_index = ctype or ""

    # "Requiere confirmación" (Enterado) solo aplica a comunicados.
    doc.requires_ack = bool(requires_ack and is_announcement)
    db.add(doc)
    for uid in allowed_user_ids:
        db.add(DocumentAllowedUser(document_id=doc_id, user_id=uid))
    db.commit()

    folder_shared_user_ids = sorted(folders_lib.effective_shared_user_ids(db, folder.id)) if folder else []

    background_tasks.add_task(
        rag.index_document,
        doc_id=doc_id,
        title=title,
        description=description,
        department_id=str(department_id),
        department_name=dept.name,
        status=status,
        content_type=content_type_for_index,
        uploaded_by=str(user.id),
        text=text,
        allowed_user_ids=allowed_user_ids,
        is_work_document=is_work_document,
        folder_shared_user_ids=folder_shared_user_ids,
        kind=kind,
    )

    audit.log_action(
        "upload_announcement" if is_announcement else "upload_document", user=user, request=request,
        resource_type="document", resource_id=doc_id, resource_name=title,
    )
    if is_announcement:
        _notify_announcement(db, doc, allowed_user_ids, user)
        return RedirectResponse("/announcements/", status_code=302)
    return RedirectResponse("/documents/", status_code=302)
