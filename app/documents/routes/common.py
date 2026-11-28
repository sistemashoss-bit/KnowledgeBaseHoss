"""Helpers que comparten las rutas de documentos (app/documents/routes/): Google Drive, vista previa, editor, avisos de comunicados y reindexado del acceso."""
import logging
import re

from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app import folders as folders_lib, pdf_render, rag
from app.announcements import reads as announcement_reads
from app.messaging import realtime
from app.models import Department, Document, DocumentAllowedUser, Folder, User

logger = logging.getLogger(__name__)


# ── Google Drive helpers ──────────────────────────────────────────────────────

_PREVIEWABLE_CONTENT_TYPES = ("application/pdf", "text/html")


def is_drive_url(url: str) -> bool:
    """Acepta enlaces de Google Drive / Docs / Sheets / Slides."""
    return bool(re.search(r"https?://(drive|docs)\.google\.com/", (url or "").strip()))


def drive_embed_url(url: str) -> str:
    """Convierte un link de Drive/Docs a su URL embebible en iframe (/preview)."""
    url = (url or "").strip()
    m = re.search(r"/file/d/([^/]+)", url)
    if m:
        return f"https://drive.google.com/file/d/{m.group(1)}/preview"
    m = re.search(r"(document|spreadsheets|presentation)/d/([^/]+)", url)
    if m:
        return f"https://docs.google.com/{m.group(1)}/d/{m.group(2)}/preview"
    m = re.search(r"/folders/([^/?]+)", url)
    if m:
        return f"https://drive.google.com/embeddedfolderview?id={m.group(1)}"
    m = re.search(r"[?&]id=([^&]+)", url)
    if m:
        return f"https://drive.google.com/file/d/{m.group(1)}/preview"
    return url


def _preview_meta(doc_id: str, content_type: str, drive_url: str | None) -> dict:
    """Metadatos de previsualización para la card: url del iframe + si aplica."""
    if drive_url:
        return {
            "previewable": True,
            "is_drive": True,
            "preview_url": drive_embed_url(drive_url),
            "external_url": drive_url,
        }
    ct = (content_type or "").lower()
    if ct in _PREVIEWABLE_CONTENT_TYPES or ct.startswith("image/"):
        # /view redirige a la URL firmada; el navegador renderiza PDF/imagen/HTML.
        return {
            "previewable": True,
            "is_drive": False,
            "preview_url": f"/documents/{doc_id}/view",
            "external_url": None,
        }
    return {"previewable": False, "is_drive": False, "preview_url": None, "external_url": None}


def _safe_return_to(value: str) -> str:
    """Solo permite volver a una ruta interna de /documents/ o /announcements/
    (evita open redirect); cualquier otra cosa cae al listado general."""
    value = (value or "").strip()
    if value.startswith(("/documents/", "/announcements/")) and not value.startswith("//"):
        return value
    return "/documents/"


def _own_folders(db: Session, owner_id) -> list[Folder]:
    """Todas las carpetas del owner, en orden de árbol (padres antes que
    hijos) para mostrarlas indentadas por profundidad en un <select> plano."""
    all_folders = db.query(Folder).filter(Folder.owner_id == owner_id).all()
    by_parent: dict[str | None, list[Folder]] = {}
    for f in all_folders:
        by_parent.setdefault(str(f.parent_id) if f.parent_id else None, []).append(f)

    ordered: list[Folder] = []

    def walk(parent_key: str | None) -> None:
        for f in sorted(by_parent.get(parent_key, []), key=lambda x: x.name):
            ordered.append(f)
            walk(str(f.id))

    walk(None)
    return ordered


# ── Editor de documentos (doceditor/, GrapesJS) ──────────────────────────────

def _editor_pdf(upload: UploadFile, title: str) -> bytes:
    html = upload.file.read().decode("utf-8", errors="replace")
    try:
        return pdf_render.html_to_pdf(html)
    except Exception:
        logger.exception("No se pudo generar el PDF del editor (%s)", title)
        raise HTTPException(400, "No se pudo generar el PDF del documento.")


def _is_pdf(content: bytes, filename: str) -> bool:
    return (filename or "").lower().endswith(".pdf") and content[:5] == b"%PDF-"


# Tope de destinatarios por evento en notificationservice (consumer.go).
_NOTIFY_BATCH = 1000


def _notify_announcement(db: Session, doc: Document, allowed_user_ids: list[str], actor: User) -> None:
    """Aviso in-app de un comunicado nuevo a sus destinatarios (los mismos de
    quienes se espera el visto, ver app/announcements/reads.py)."""
    ids = [uid for (uid,) in announcement_reads.audience_query(db, doc).filter(User.id != actor.id).with_entities(User.id)]
    title = f"Nuevo comunicado: {doc.title}"
    if doc.requires_ack:
        title = f"Comunicado (confirma que lo leíste): {doc.title}"
    for i in range(0, len(ids), _NOTIFY_BATCH):
        realtime.notify_users(
            ids[i:i + _NOTIFY_BATCH], title=title,
            body=doc.description or "", url="/announcements/", kind="announcement",
        )


def _pdf_filename(title: str) -> str:
    base = re.sub(r"[^\w\-]+", "-", title or "").strip("-")[:80]
    return f"{base or 'documento'}.pdf"


def _reindex_document_access(db: Session, doc: Document, background_tasks: BackgroundTasks) -> None:
    """Recalcula allowed_user_ids/folder_shared_user_ids desde la BD y
    actualiza el índice. Se usa tras compartir/revocar (doc o carpeta)."""
    dept = db.query(Department).filter(Department.id == doc.department_id).first()
    allowed_user_ids = [
        str(au.user_id) for au in db.query(DocumentAllowedUser).filter(
            DocumentAllowedUser.document_id == doc.id
        ).all()
    ]
    folder_shared_user_ids = (
        sorted(folders_lib.effective_shared_user_ids(db, doc.folder_id)) if doc.folder_id else []
    )
    background_tasks.add_task(
        rag.update_document_metadata,
        doc_id=str(doc.id),
        title=doc.title,
        description=doc.description,
        department_id=str(doc.department_id),
        department_name=dept.name if dept else "",
        status=doc.status,
        content_type=doc.content_type or "",
        uploaded_by=str(doc.uploaded_by),
        allowed_user_ids=allowed_user_ids,
        folder_shared_user_ids=folder_shared_user_ids,
        is_work_document=doc.is_work_document,
        kind=doc.kind,
    )
