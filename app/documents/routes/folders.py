"""Carpetas de trabajo (hasta FOLDER_MAX_DEPTH niveles) y su compartido."""
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import audit, folders as folders_lib
from app.auth.deps import require_auth, require_role
from app.auth.utils import generate_csrf_token
from app.database import get_db
from app.models import (
    Document, DocumentAllowedUser, FOLDER_MAX_DEPTH, Folder, FolderAllowedUser, ROLE_ADMIN, ROLE_SUPERADMIN,
    User,
)
from app.permissions import (
    can_access_document, can_access_folder, can_enter_folder, can_manage_document, can_manage_folder,
)
from app.templating import templates
from app.documents.routes.common import _own_folders, _preview_meta, _reindex_document_access

router = APIRouter()


# ── Carpetas (solo docs de trabajo, hasta FOLDER_MAX_DEPTH niveles) ──────────

@router.get("/folders", response_class=HTMLResponse)
def folders_root(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    own_folders = (
        [f for f in _own_folders(db, user.id) if f.parent_id is None]
        if user.role in (ROLE_ADMIN, ROLE_SUPERADMIN) else []
    )
    # Carpetas raíz ajenas que el usuario puede navegar: compartidas completas,
    # o que contienen (en cualquier profundidad) algo compartido selectivamente
    # con él — se muestra la carpeta contenedora, no solo el ítem suelto, para
    # que la experiencia sea como Drive (entra y ve únicamente lo compartido).
    top_level_folders = db.query(Folder).filter(Folder.parent_id.is_(None)).all()
    shared_folders = sorted(
        (
            f for f in top_level_folders
            if str(f.owner_id) != str(user.id) and can_enter_folder(user, f)
        ),
        key=lambda f: f.name,
    )

    return templates.TemplateResponse(
        request, "documents/folder.html",
        {
            "folder": None,
            "breadcrumb": [],
            "subfolders": own_folders,
            "shared_folders": shared_folders,
            "folder_docs": [],
            "can_manage": False,
            "can_create_here": user.role in (ROLE_ADMIN, ROLE_SUPERADMIN),
            "current_user": user,
            "csrf_token": generate_csrf_token(str(user.id)),
        },
    )


@router.post("/folders")
def create_folder(
    request: Request,
    name: str = Form(...),
    parent_id: str = Form(default=""),
    db: Session = Depends(get_db),
    user=Depends(require_role(ROLE_SUPERADMIN, ROLE_ADMIN)),
):

    name = name.strip()
    if not name:
        raise HTTPException(400, "El nombre es obligatorio.")

    parent_id = parent_id.strip()
    parent: Folder | None = None
    depth = 1
    if parent_id:
        parent = db.query(Folder).filter(Folder.id == parent_id).first()
        if not parent or str(parent.owner_id) != str(user.id):
            raise HTTPException(404, "Carpeta padre no encontrada.")
        depth = parent.depth + 1
        if depth > FOLDER_MAX_DEPTH:
            raise HTTPException(400, f"Máximo {FOLDER_MAX_DEPTH} niveles de carpetas.")

    folder = Folder(name=name, owner_id=user.id, parent_id=parent.id if parent else None, depth=depth)
    db.add(folder)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(400, "Ya existe una carpeta con ese nombre en este nivel.")

    audit.log_action(
        "create_folder", user=user, request=request,
        resource_type="folder", resource_id=str(folder.id), resource_name=name,
    )
    return RedirectResponse(f"/documents/folders/{folder.id}", status_code=302)


@router.post("/folders/{folder_id}/rename")
def rename_folder(
    folder_id: str,
    request: Request,
    name: str = Form(...),
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):

    folder = db.query(Folder).filter(Folder.id == folder_id).first()
    if not folder:
        raise HTTPException(404)
    if not can_manage_folder(user, folder):
        raise HTTPException(403)

    name = name.strip()
    if not name:
        raise HTTPException(400, "El nombre es obligatorio.")

    old_name = folder.name
    folder.name = name
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(400, "Ya existe una carpeta con ese nombre en este nivel.")

    if name != old_name:
        audit.log_action(
            "rename_folder", user=user, request=request,
            resource_type="folder", resource_id=folder_id, resource_name=name,
            details=f"old_name={old_name}",
        )
    return RedirectResponse(f"/documents/folders/{folder.id}", status_code=302)


@router.get("/folders/{folder_id}", response_class=HTMLResponse)
def folder_detail(
    folder_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    folder = db.query(Folder).filter(Folder.id == folder_id).first()
    if not folder:
        raise HTTPException(404)
    if not can_enter_folder(user, folder):
        raise HTTPException(403)

    # Acceso completo (dueño/superadmin/carpeta compartida entera): se ve todo.
    # Si no, solo entró porque algo suelto de su subárbol le fue compartido, así
    # que se filtra a lo que realmente puede ver (estilo Drive: ve la carpeta,
    # pero no todo su contenido).
    full_access = can_access_folder(user, folder)

    breadcrumb = [
        {"id": str(f.id), "name": f.name, "accessible": can_enter_folder(user, f)}
        for f in reversed(folders_lib.ancestor_chain(db, folder.id))
    ]
    subfolders = sorted(
        db.query(Folder).filter(Folder.parent_id == folder.id).all(), key=lambda f: f.name
    )
    if not full_access:
        subfolders = [f for f in subfolders if can_enter_folder(user, f)]
    folder_docs = (
        db.query(Document).filter(Document.folder_id == folder.id).order_by(Document.title).all()
    )
    if not full_access:
        folder_docs = [d for d in folder_docs if can_access_document(user, d)]
    docs = []
    for d in folder_docs:
        docs.append({
            "id": str(d.id),
            "title": d.title,
            "status": d.status,
            "content_type": d.content_type,
            "is_drive": bool(d.drive_url),
            "can_manage": can_manage_document(user, d),
            **_preview_meta(str(d.id), d.content_type or "", d.drive_url),
        })

    return templates.TemplateResponse(
        request, "documents/folder.html",
        {
            "folder": folder,
            "breadcrumb": breadcrumb,
            "subfolders": subfolders,
            "shared_folders": [],
            "folder_docs": docs,
            "partial_view": not full_access,
            "can_manage": can_manage_folder(user, folder),
            # Crear subcarpetas es solo del dueño (admin o superadmin, cada
            # quien en su propio árbol): can_manage_folder por sí sola le da a
            # superadmin permiso de gestión (compartir/eliminar) sobre
            # cualquier carpeta ajena, pero eso no debe incluir crear ahí.
            "can_create_here": (
                user.role in (ROLE_ADMIN, ROLE_SUPERADMIN)
                and str(folder.owner_id) == str(user.id)
                and folder.depth < FOLDER_MAX_DEPTH
            ),
            "current_user": user,
            "csrf_token": generate_csrf_token(str(user.id)),
        },
    )


@router.post("/folders/{folder_id}/delete")
def delete_folder(
    folder_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    folder = db.query(Folder).filter(Folder.id == folder_id).first()
    if not folder:
        raise HTTPException(404)
    if not can_manage_folder(user, folder):
        raise HTTPException(403)

    parent_id = folder.parent_id
    name = folder.name
    # Documentos afectados (carpeta + subárbol): tras borrar quedan sin
    # carpeta (ON DELETE SET NULL) y hay que reindexarlos para que el índice
    # deje de reflejar el folder_shared_user_ids que ya no aplica.
    affected_folder_ids = folders_lib.descendant_folder_ids(db, folder.id)
    affected_doc_ids = [
        row[0] for row in db.query(Document.id).filter(Document.folder_id.in_(affected_folder_ids)).all()
    ]

    # Las subcarpetas se borran en cascada (ON DELETE CASCADE).
    db.delete(folder)
    db.commit()

    for doc_id_ in affected_doc_ids:
        doc = db.query(Document).filter(Document.id == doc_id_).first()
        if doc:
            _reindex_document_access(db, doc, background_tasks)

    audit.log_action(
        "delete_folder", user=user, request=request,
        resource_type="folder", resource_id=folder_id, resource_name=name,
    )
    dest = f"/documents/folders/{parent_id}" if parent_id else "/documents/folders"
    return RedirectResponse(dest, status_code=302)


@router.get("/folders/{folder_id}/share", response_class=HTMLResponse)
def folder_share_form(
    folder_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    folder = db.query(Folder).filter(Folder.id == folder_id).first()
    if not folder:
        raise HTTPException(404)
    if not can_manage_folder(user, folder):
        raise HTTPException(403)

    shared_users = (
        db.query(User)
        .join(FolderAllowedUser, FolderAllowedUser.user_id == User.id)
        .filter(FolderAllowedUser.folder_id == folder_id)
        .order_by(User.name, User.email)
        .all()
    )
    shared_ids = {str(u.id) for u in shared_users}

    # Contenido directo (sin bajar a sub-subcarpetas): lo que se puede
    # seleccionar a mano en vez de compartir la carpeta completa.
    direct_documents = (
        db.query(Document).filter(Document.folder_id == folder_id).order_by(Document.title).all()
    )
    direct_subfolders = (
        db.query(Folder).filter(Folder.parent_id == folder_id).order_by(Folder.name).all()
    )

    # Personas con acceso parcial: ya tienen algún documento o subcarpeta de
    # este nivel compartido individualmente, pero no la carpeta completa.
    partial_counts: dict[str, int] = {}
    doc_ids = [d.id for d in direct_documents]
    if doc_ids:
        for dau in db.query(DocumentAllowedUser).filter(DocumentAllowedUser.document_id.in_(doc_ids)).all():
            partial_counts[str(dau.user_id)] = partial_counts.get(str(dau.user_id), 0) + 1
    subfolder_ids_ = [f.id for f in direct_subfolders]
    if subfolder_ids_:
        for fau in db.query(FolderAllowedUser).filter(FolderAllowedUser.folder_id.in_(subfolder_ids_)).all():
            partial_counts[str(fau.user_id)] = partial_counts.get(str(fau.user_id), 0) + 1
    for uid in shared_ids:
        partial_counts.pop(uid, None)  # ya tiene acceso completo, no lo listamos aparte

    partial_users = (
        db.query(User).filter(User.id.in_(list(partial_counts.keys())))
        .order_by(User.name, User.email).all()
        if partial_counts else []
    )

    excluded_ids = shared_ids | set(partial_counts.keys())
    candidates_query = db.query(User).filter(User.is_active == True)  # noqa: E712
    if excluded_ids:
        candidates_query = candidates_query.filter(~User.id.in_(excluded_ids))
    candidates = candidates_query.order_by(User.name, User.email).all()

    return templates.TemplateResponse(
        request, "documents/folder_share.html",
        {
            "folder": folder,
            "shared_users": shared_users,
            "partial_users": partial_users,
            "partial_counts": partial_counts,
            "direct_documents": direct_documents,
            "direct_subfolders": direct_subfolders,
            "candidates": candidates,
            "current_user": user,
            "csrf_token": generate_csrf_token(str(user.id)),
        },
    )


@router.post("/folders/{folder_id}/share")
def share_folder(
    folder_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    target_user_id: str = Form(...),
    share_mode: str = Form("all"),
    document_ids: list[str] = Form([]),
    subfolder_ids: list[str] = Form([]),
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    folder = db.query(Folder).filter(Folder.id == folder_id).first()
    if not folder:
        raise HTTPException(404)
    if not can_manage_folder(user, folder):
        raise HTTPException(403)

    target = db.query(User).filter(User.id == target_user_id, User.is_active == True).first()  # noqa: E712
    if not target:
        raise HTTPException(400, "Persona no encontrada o inactiva.")

    if share_mode == "selected":
        # Solo contenido directo de esta carpeta (no se desglosan sub-subcarpetas
        # desde aquí): documentos → DocumentAllowedUser puntual; subcarpetas →
        # FolderAllowedUser en la propia subcarpeta (comparte su subárbol completo).
        valid_doc_ids = {
            str(row[0]) for row in db.query(Document.id).filter(Document.folder_id == folder_id).all()
        }
        valid_subfolder_ids = {
            str(row[0]) for row in db.query(Folder.id).filter(Folder.parent_id == folder_id).all()
        }

        granted_docs = 0
        for doc_id in document_ids:
            if doc_id not in valid_doc_ids:
                continue
            exists = db.query(DocumentAllowedUser).filter(
                DocumentAllowedUser.document_id == doc_id,
                DocumentAllowedUser.user_id == target_user_id,
            ).first()
            if not exists:
                db.add(DocumentAllowedUser(document_id=doc_id, user_id=target_user_id))
                granted_docs += 1
        db.commit()
        for doc_id in document_ids:
            if doc_id in valid_doc_ids:
                doc = db.query(Document).filter(Document.id == doc_id).first()
                if doc:
                    _reindex_document_access(db, doc, background_tasks)

        granted_subfolders = 0
        for subfolder_id in subfolder_ids:
            if subfolder_id not in valid_subfolder_ids:
                continue
            exists = db.query(FolderAllowedUser).filter(
                FolderAllowedUser.folder_id == subfolder_id,
                FolderAllowedUser.user_id == target_user_id,
            ).first()
            if not exists:
                db.add(FolderAllowedUser(folder_id=subfolder_id, user_id=target_user_id))
                granted_subfolders += 1
        db.commit()
        for subfolder_id in subfolder_ids:
            if subfolder_id in valid_subfolder_ids:
                folders_lib.reindex_folder_subtree(db, subfolder_id, background_tasks)

        if granted_docs or granted_subfolders:
            audit.log_action(
                "share_folder_selected", user=user, request=request,
                resource_type="folder", resource_id=folder_id, resource_name=folder.name,
                details=f"shared_with={target.email}; documents={granted_docs}; subfolders={granted_subfolders}",
            )
    else:
        already_shared = db.query(FolderAllowedUser).filter(
            FolderAllowedUser.folder_id == folder_id,
            FolderAllowedUser.user_id == target_user_id,
        ).first()
        if not already_shared:
            db.add(FolderAllowedUser(folder_id=folder_id, user_id=target_user_id))
            db.commit()
            folders_lib.reindex_folder_subtree(db, folder.id, background_tasks)
            audit.log_action(
                "share_folder", user=user, request=request,
                resource_type="folder", resource_id=folder_id, resource_name=folder.name,
                details=f"shared_with={target.email}",
            )
    return RedirectResponse(f"/documents/folders/{folder_id}/share", status_code=302)


@router.post("/folders/{folder_id}/share/{target_user_id}/revoke")
def revoke_folder_share(
    folder_id: str,
    target_user_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    folder = db.query(Folder).filter(Folder.id == folder_id).first()
    if not folder:
        raise HTTPException(404)
    if not can_manage_folder(user, folder):
        raise HTTPException(403)

    target = db.query(User).filter(User.id == target_user_id).first()
    target_email = target.email if target else target_user_id
    revoked_any = False

    grant = db.query(FolderAllowedUser).filter(
        FolderAllowedUser.folder_id == folder_id,
        FolderAllowedUser.user_id == target_user_id,
    ).first()
    if grant:
        db.delete(grant)
        db.commit()
        folders_lib.reindex_folder_subtree(db, folder.id, background_tasks)
        revoked_any = True

    # Limpia también cualquier acceso parcial (documentos/subcarpetas
    # directos de este nivel) que se le haya dado a esta persona: "Revocar"
    # quita todo lo que tenga en esta carpeta, sea completo o seleccionado.
    direct_docs = db.query(Document).filter(Document.folder_id == folder_id).all()
    for doc in direct_docs:
        dau = db.query(DocumentAllowedUser).filter(
            DocumentAllowedUser.document_id == doc.id,
            DocumentAllowedUser.user_id == target_user_id,
        ).first()
        if dau:
            db.delete(dau)
            db.commit()
            _reindex_document_access(db, doc, background_tasks)
            revoked_any = True

    direct_subfolders = db.query(Folder).filter(Folder.parent_id == folder_id).all()
    for subfolder in direct_subfolders:
        fau = db.query(FolderAllowedUser).filter(
            FolderAllowedUser.folder_id == subfolder.id,
            FolderAllowedUser.user_id == target_user_id,
        ).first()
        if fau:
            db.delete(fau)
            db.commit()
            folders_lib.reindex_folder_subtree(db, subfolder.id, background_tasks)
            revoked_any = True

    if revoked_any:
        audit.log_action(
            "revoke_folder_share", user=user, request=request,
            resource_type="folder", resource_id=folder_id, resource_name=folder.name,
            details=f"revoked_from={target_email}",
        )
    return RedirectResponse(f"/documents/folders/{folder_id}/share", status_code=302)
