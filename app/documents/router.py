"""Documentos: biblioteca, subir, editar, compartir, ver/descargar y carpetas de
trabajo. Las rutas viven en app/documents/routes/ (common = helpers de Drive,
vista previa, editor, avisos y reindexado); se incluyen en el mismo orden en que
estaban en este archivo, porque /{doc_id}/… y /folders/… comparten forma."""
from fastapi import APIRouter

from app.documents.routes import edit, files, folders, library, share, upload

router = APIRouter(prefix="/documents", tags=["documents"])
for _module in (library, upload, edit, share, files, folders):
    router.include_router(_module.router)
