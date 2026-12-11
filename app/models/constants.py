"""Constantes de los modelos (roles, estados, prioridades, catálogos)."""
import uuid

# ── Role constants ────────────────────────────────────────────────────────────
ROLE_SUPERADMIN = "superadmin"
ROLE_ADMIN = "admin"
ROLE_EMPLOYEE = "employee"
# Auditor: un empleado más de su departamento (lo gestiona su admin), pero con
# lectura de tareas y reportes de todos los departamentos.
ROLE_AUDITOR = "auditor"
ROLES = [ROLE_SUPERADMIN, ROLE_ADMIN, ROLE_AUDITOR, ROLE_EMPLOYEE]

# ── Department access levels (accesos extra a otros departamentos) ─────────────
ACCESS_VIEW = "view"
ACCESS_MANAGE = "manage"
ACCESS_LEVELS = [ACCESS_VIEW, ACCESS_MANAGE]

# ── Document status constants ─────────────────────────────────────────────────
# 'department' y 'admin' se retiraron: el propio department_id ya acota la
# creación (admin solo el suyo, superadmin el que elija) y "compartir" cubre
# el caso de dar acceso a alguien fuera de ese departamento.
STATUS_PUBLIC = "public"
STATUS_EMPLOYEE = "employee"
STATUS_CUSTOM = "custom"
STATUSES = [STATUS_PUBLIC, STATUS_EMPLOYEE, STATUS_CUSTOM]

# ── Project status constants ──────────────────────────────────────────────────
PROJECT_DRAFT = "draft"
PROJECT_ACTIVE = "active"
PROJECT_ON_HOLD = "on_hold"
PROJECT_COMPLETED = "completed"
PROJECT_STATUSES = [PROJECT_DRAFT, PROJECT_ACTIVE, PROJECT_ON_HOLD, PROJECT_COMPLETED]

# ── Task constants ────────────────────────────────────────────────────────────
TASK_PENDING = "pending"
TASK_IN_PROGRESS = "in_progress"
TASK_REVIEW = "review"
TASK_DONE = "done"
TASK_STATUSES = [TASK_PENDING, TASK_IN_PROGRESS, TASK_REVIEW, TASK_DONE]

PRIORITY_LOW = "low"
PRIORITY_MEDIUM = "medium"
PRIORITY_HIGH = "high"
PRIORITY_URGENT = "urgent"
TASK_PRIORITIES = [PRIORITY_LOW, PRIORITY_MEDIUM, PRIORITY_HIGH, PRIORITY_URGENT]

# ── Ticket constants ──────────────────────────────────────────────────────────
TICKET_INCIDENT = "incident"   # algo que dejó de funcionar
TICKET_REQUEST = "request"     # algo que se pide (acceso, alta, cambio…)
TICKET_KINDS = [TICKET_INCIDENT, TICKET_REQUEST]

TICKET_OPEN = "open"
TICKET_IN_PROGRESS = "in_progress"
TICKET_WAITING = "waiting"      # en espera del solicitante: pausa el SLA de resolución
TICKET_RESOLVED = "resolved"    # el solicitante lo confirma (cierra) o lo reabre
TICKET_CLOSED = "closed"
TICKET_STATUSES = [TICKET_OPEN, TICKET_IN_PROGRESS, TICKET_WAITING, TICKET_RESOLVED, TICKET_CLOSED]
TICKET_ACTIVE_STATUSES = [TICKET_OPEN, TICKET_IN_PROGRESS, TICKET_WAITING]

# Pasos de una categoría de tickets (PLAN_CATEGORIAS_TICKETS.md): a quién le toca.
STEP_DIRECT_BOSS = "direct_boss"   # jefe directo de quien reporta (app/tickets/hierarchy.py)
STEP_BOSS_OF_BOSS = "boss_of_boss" # jefe del jefe directo de quien reporta
STEP_DEPARTMENT = "department"     # un departamento; lo toma alguien de ahí
STEP_USER = "user"                 # una persona específica
STEP_TARGETS = [STEP_DIRECT_BOSS, STEP_BOSS_OF_BOSS, STEP_DEPARTMENT, STEP_USER]
# A quién avisar si se vence el SLA del paso.
ALERT_BOSS = "boss"
ALERT_DEPARTMENT = "department"
ALERT_USER = "user"
ALERT_TARGETS = [ALERT_BOSS, ALERT_DEPARTMENT, ALERT_USER]
SLA_METRICS = ["response", "resolution"]

# ── Task tag colors (paleta fija, mapeada a clases Tailwind en la plantilla) ───
TASK_TAG_COLORS = ["gray", "red", "orange", "yellow", "green", "blue", "indigo", "purple", "pink"]

# ── Calendar constants ────────────────────────────────────────────────────────
# Minutos antes del inicio en que llega el recordatorio. En eventos de todo el
# día cuenta en días completos (0 = ese día, 1440 = el día anterior) y llega a
# CALENDAR_ALL_DAY_REMINDER_HOUR hora local, no a medianoche.
CALENDAR_REMINDER_OPTIONS = [0, 5, 10, 15, 30, 60, 120, 1440]
# Confirmación de asistencia a una reunión (CalendarEventShare.response).
MEETING_RESPONSES = {"yes": "Asistirá", "maybe": "Tal vez", "no": "No asistirá"}
# Desde cuántos minutos antes del inicio se puede entrar a la sala.
MEETING_JOIN_EARLY_MINUTES = 15
CALENDAR_ALL_DAY_REMINDER_HOUR = 8
# Tope de calendarios ajenos (personas + departamentos) que alguien agrega a su vista.
CALENDAR_MAX_SUBSCRIPTIONS = 50

# ── Recurring task constants ──────────────────────────────────────────────────
FREQ_DAILY = "daily"
FREQ_WEEKLY = "weekly"
FREQ_MONTHLY = "monthly"
FREQ_CUSTOM = "custom"  # días específicos de la semana (p.ej. lun/mié/vie)
RECURRENCE_FREQUENCIES = [FREQ_DAILY, FREQ_WEEKLY, FREQ_MONTHLY, FREQ_CUSTOM]

# ── Conversation type constants ───────────────────────────────────────────────
CONV_DIRECT = "direct"
CONV_GROUP = "group"
CONV_TYPES = [CONV_DIRECT, CONV_GROUP]

# ── Asistente MAX ─────────────────────────────────────────────────────────────
# Usuario bot que crea la migración 053 (mismo id allá). Participa en todos los
# grupos y responde cuando lo mencionan (app/assistant).
ASSISTANT_BOT_ID = uuid.UUID("00000000-0000-4000-8000-00000000a1a1")
ASSISTANT_BOT_NAME = "MAX"

# ── Reactions (mensajes y comentarios) ────────────────────────────────────────
# Lista fija: valida el input y evita cargar un selector completo de emojis.
REACTION_EMOJIS = ["👍", "❤️", "😂", "😮", "😢", "🙏", "✅","😡"]
