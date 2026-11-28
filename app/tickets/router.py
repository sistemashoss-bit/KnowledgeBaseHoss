"""Tickets: incidencias y solicitudes a un departamento.

Se identifican por su folio (`Ticket.number`), que es lo que va en la URL:
/tickets/1024. Comentarios (hilos, stickers, reacciones) y evidencias reutilizan
las plantillas de tareas con `comment_base`/`ev_base` apuntando aquí, y la
lógica común de app/comments.py y app/attachments.py.

Las rutas viven en app/tickets/routes/ (common = constantes y helpers); se
incluyen en el mismo orden en que estaban en este archivo.
"""
from fastapi import APIRouter

from app.tickets.routes import changes, collab, detail, listing, settings

router = APIRouter(prefix="/tickets", tags=["tickets"])
for _module in (listing, settings, detail, changes, collab):
    router.include_router(_module.router)
