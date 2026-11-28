"""Modelos de knowledge, por dominio. Todo se sigue importando de `app.models`
(p. ej. `from app.models import Ticket, ROLE_ADMIN`): este archivo junta los
módulos. Las relaciones entre dominios van por nombre de clase ("User"), así que
el orden de importación no importa mientras todos se importen aquí."""
# ruff: noqa: F401, F403
from app.models.constants import *
from app.models.base import Base
from app.models.org import *
from app.models.documents import *
from app.models.tasks import *
from app.models.tickets import *
from app.models.calendar import *
from app.models.messaging import *
from app.models.extras import *
