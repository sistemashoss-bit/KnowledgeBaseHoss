"""Avisos de SLA vencido en tickets con categoría (PLAN_CATEGORIAS_TICKETS.md).

`run_sla_alerts` corre cada minuto en el ciclo de app/scheduler.py. En los
tickets con categoría abiertos o en atención ("En espera" pausa el SLA), si se
venció el SLA de primera respuesta o el de resolución del paso actual, ejecuta la
acción configurada (`alert_action`) para el destino designado (`alert_target`):

- "boss": el jefe directo del responsable (todos los empatados en nivel); si el
  paso no tiene responsable o no tiene jefe, los admins del departamento del paso.
- "department": los admins del departamento elegido.
- "user": la persona elegida (si sigue activa).

Al asignar a una persona, se convierte en responsable; al asignar a un
departamento, el ticket se mueve allí y queda sin responsable individual. El
ticket no cambia de paso: escalar es siempre a mano. Cada aviso queda en
ticket_sla_alerts (una vez por ticket, paso, métrica y persona, con
ON CONFLICT DO NOTHING, así que varias instancias no avisan dos veces) y le da a
esa persona permiso de ver el ticket.
"""
import logging
import uuid
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app import audit
from app.database import SessionLocal
from app.messaging import realtime
from app.models import (
    ALERT_BOSS, ALERT_BOSS_OF_BOSS, ALERT_DEPARTMENT, ALERT_USER, SLA_METRICS, TICKET_ACTIVE_STATUSES, TICKET_IN_PROGRESS, TICKET_OPEN,
    Ticket, TicketCategory, TicketCategoryStep, TicketSlaAlert, User,
)
from app.tickets.hierarchy import direct_bosses, pick_direct_boss
from app.tickets.service import department_admin_ids, sla_status

logger = logging.getLogger(__name__)

POLL_SECONDS = 60
METRIC_LABELS = {"response": "primera respuesta", "resolution": "resolución"}


def current_step(t: Ticket) -> TicketCategoryStep | None:
    if not t.category or t.step_position is None:
        return None
    return next((s for s in t.category.steps if s.position == t.step_position), None)


def alert_recipients(t: Ticket, step: TicketCategoryStep, db: Session) -> list:
    """Destinatarios de una notificación, no de una asignación."""
    ids = []
    if step.alert_target == ALERT_BOSS:
        assignee = db.get(User, t.assigned_to) if t.assigned_to else None
        if assignee:
            ids = [b.id for b in direct_bosses(assignee, db)]
        if not ids:
            ids = department_admin_ids(t.department_id, db)
    elif step.alert_target == ALERT_BOSS_OF_BOSS:
        assignee = db.get(User, t.assigned_to) if t.assigned_to else None
        if assignee:
            first_level = direct_bosses(assignee, db)
            ids = [boss.id for manager in first_level for boss in direct_bosses(manager, db)]
        if not ids:
            ids = department_admin_ids(t.department_id, db)
    elif step.alert_target == ALERT_DEPARTMENT and step.alert_department_id:
        ids = department_admin_ids(step.alert_department_id, db)
    elif step.alert_target == ALERT_USER and step.alert_user_id:
        person = db.get(User, step.alert_user_id)
        ids = [person.id] if person and person.is_active else []
    return [i for i in dict.fromkeys(ids) if i != t.assigned_to]


def _least_loaded_user(user_ids: list, db: Session) -> User | None:
    """Elige una persona activa con menos tickets abiertos; empate por nombre."""
    if not user_ids:
        return None
    users = db.query(User).filter(User.id.in_(user_ids), User.is_active.is_(True)).all()
    if not users:
        return None
    counts = dict(
        db.query(Ticket.assigned_to, func.count(Ticket.id))
        .filter(Ticket.assigned_to.in_([u.id for u in users]), Ticket.status.in_(TICKET_ACTIVE_STATUSES))
        .group_by(Ticket.assigned_to)
        .all()
    )
    return min(users, key=lambda u: (counts.get(u.id, 0), (u.name or u.email or "").lower()))


def resolve_sla_action(t: Ticket, step: TicketCategoryStep, db: Session) -> tuple[list, object | None, object | None]:
    """Destinatarios y cambios de propiedad para el aviso/configuración del paso.

    Al asignar a un departamento, se mueve allí y queda sin responsable individual.
    Un jefe o persona se convierte en el asignado del ticket.
    """
    if step.alert_action != "assign":
        return alert_recipients(t, step, db), None, None

    if step.alert_target == ALERT_DEPARTMENT and step.alert_department_id:
        recipients = department_admin_ids(step.alert_department_id, db)
        return recipients, step.alert_department_id, None

    if step.alert_target == ALERT_USER and step.alert_user_id:
        person = db.get(User, step.alert_user_id)
        if person and person.is_active and person.department_id == t.department_id:
            return [person.id], t.department_id, person.id
        return [], None, None

    if step.alert_target == ALERT_BOSS:
        assignee = db.get(User, t.assigned_to) if t.assigned_to else None
        boss = pick_direct_boss(assignee, db) if assignee else None
        if boss:
            return [boss.id], t.department_id, boss.id
        # Sin responsable o sin jefe directo, la regla de aviso ya recurre a los
        # admins del departamento; al asignar, se elige uno por carga y nombre.
        admins = department_admin_ids(t.department_id, db)
        person = _least_loaded_user(admins, db)
        return ([person.id] if person else []), t.department_id, (person.id if person else None)

    if step.alert_target == ALERT_BOSS_OF_BOSS:
        assignee = db.get(User, t.assigned_to) if t.assigned_to else None
        candidates = []
        if assignee:
            first_level = direct_bosses(assignee, db)
            candidates = [boss.id for manager in first_level for boss in direct_bosses(manager, db)]
        person = _least_loaded_user(list(dict.fromkeys(candidates)), db)
        if not person:
            # Sin jefe de segundo nivel, conserva el respaldo de admins de departamento.
            person = _least_loaded_user(department_admin_ids(t.department_id, db), db)
        return ([person.id] if person else []), t.department_id, (person.id if person else None)

    return [], None, None


def breached_metrics(t: Ticket, now: datetime) -> list[str]:
    status = sla_status(t, now)
    return [m for m in SLA_METRICS if status[m] and status[m]["state"] == "breached"]


def run_sla_alerts(now: datetime | None = None) -> int:
    """Manda los avisos pendientes; devuelve cuántos mandó (por persona)."""
    now = now or datetime.utcnow()
    sent = 0
    with SessionLocal() as db:
        tickets = (
            db.query(Ticket)
            .options(
                selectinload(Ticket.status_history),
                selectinload(Ticket.category).selectinload(TicketCategory.steps),
            )
            .filter(
                Ticket.category_id.isnot(None), Ticket.step_position.isnot(None),
                Ticket.status.in_([TICKET_OPEN, TICKET_IN_PROGRESS]),
                (Ticket.sla_response_minutes.isnot(None)) | (Ticket.sla_resolution_minutes.isnot(None)),
            )
            .all()
        )
        for t in tickets:
            step = current_step(t)
            if not step or not step.alert_target:
                continue
            metrics = breached_metrics(t, now)
            if not metrics:
                continue
            recipients, assigned_department_id, assigned_user_id = resolve_sla_action(t, step, db)
            if not recipients:
                continue
            for metric in metrics:
                if step.alert_action == "assign":
                    # Un paso puede seguir vencido después de reasignarse. El
                    # aviso ya registrado para esa métrica marca que la acción
                    # automática ocurrió; evita subir de jefe cada minuto.
                    already_handled = db.query(TicketSlaAlert.id).filter(
                        TicketSlaAlert.ticket_id == t.id,
                        TicketSlaAlert.step_position == t.step_position,
                        TicketSlaAlert.metric == metric,
                    ).first()
                    if already_handled:
                        continue
                rows = [
                    {"id": uuid.uuid4(), "ticket_id": t.id, "step_position": t.step_position,
                     "metric": metric, "user_id": uid, "created_at": now}
                    for uid in recipients
                ]
                claimed = db.execute(
                    pg_insert(TicketSlaAlert).values(rows)
                    .on_conflict_do_nothing(constraint="uq_ticket_sla_alerts")
                    .returning(TicketSlaAlert.user_id)
                ).scalars().all()
                reassigned = False
                if claimed and step.alert_action == "assign":
                    if assigned_department_id is not None and t.department_id != assigned_department_id:
                        t.department_id = assigned_department_id
                        reassigned = True
                    if t.assigned_to != assigned_user_id:
                        t.assigned_to = assigned_user_id
                        reassigned = True
                db.commit()
                if claimed:
                    sent += len(claimed)
                    realtime.notify_users(
                        claimed,
                        title=(
                            f"Ticket asignado por SLA vencido ({METRIC_LABELS[metric]})"
                            if step.alert_action == "assign" and assigned_user_id
                            else f"Ticket enviado al departamento por SLA vencido ({METRIC_LABELS[metric]})"
                            if step.alert_action == "assign"
                            else f"SLA vencido ({METRIC_LABELS[metric]}) en el paso {t.step_position}"
                        ),
                        body=f"#{t.number} {t.title}", url=f"/tickets/{t.number}", kind="ticket_sla_alert",
                    )
                    if reassigned:
                        realtime.notify_ticket(t.id)
                        audit.log_action(
                            "ticket_sla_assign", resource_type="ticket", resource_id=t.id,
                            resource_name=f"#{t.number} {t.title}",
                            details=(
                                f"metric={metric} department_id={assigned_department_id} "
                                f"assigned_to={assigned_user_id}"
                            ),
                        )
    return sent
