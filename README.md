# Knowledge Base

Plataforma interna que combina **base de conocimiento documental** con herramientas de **colaboración organizacional**: gestión documental con búsqueda híbrida y Q&A con IA, más mensajería en tiempo real, tareas (incluidas recurrentes), proyectos, reportes y notificaciones, todo con control de acceso por roles, departamentos y zonas.

## Características

### Conocimiento documental
- **Gestión de documentos** — subida a Wasabi S3, extracción de texto (PDF, DOCX, PPTX, XLSX, TXT…), re-indexado automático al editar
- **Búsqueda híbrida** — OpenSearch combinando BM25 (léxica) + kNN vectorial (embeddings **Voyage**) con **reranking**, filtrada por visibilidad, departamento y zona
- **Q&A con IA** — RAG sobre los documentos vía OpenRouter; respuestas cacheadas en Valkey

### Colaboración organizacional
- **Mensajería** — chat en tiempo real (SSE) con adjuntos; incluye aviso global tipo "Unirse" (timbre de llamada) por usuario. El feed carga los últimos 50 mensajes ("Ver anteriores" para el resto) y solo pide los nuevos. En grupos, `@Nombre` menciona a un participante y `@todos` a todo el grupo (autocompletado al escribir `@`); los mencionados reciben una notificación `chat_mention` en notificationservice. Purga automática de mensajes antiguos por retención
- **MAX en el chat** — el asistente está en todos los grupos como un participante más. Al mencionarlo (`@MAX`) responde en el mismo chat con el contexto de la conversación y tools de lectura (documentos, fragmentos, tareas, seguimientos, mensajes) que solo usan lo que **todos** los participantes pueden ver. Puede proponer tareas o seguimientos como tarjetas que solo quien lo invocó confirma (se crean con sus permisos; el origen queda en `Task.context`). Límites en Valkey: 5/min y 50/día por persona, 30/h por grupo, una invocación a la vez por chat y máx. 6 tools por respuesta (`app/assistant`, ajustables en `app/config.py`)
- **Reacciones** — emojis (lista fija) en mensajes del chat y en comentarios de tareas y del calendario; una por persona (elegir otro la cambia, repetir la misma la quita); se actualizan en vivo sin recargar el feed ni la tarea
- **Tareas** — asignación y seguimiento, con **evidencias** (archivos) y **tareas recurrentes** que se materializan automáticamente por un scheduler diario
- **Tickets** (`/tickets`, `app/tickets`) — **incidencias** y **solicitudes** a un departamento, con folio secuencial (`#1024`, va en la URL: `/tickets/1024`). Sin recurrencia, fecha límite, proyecto ni calendario. Los ven el solicitante, el asignado y todo el departamento receptor (más quien lo supervise); los atiende ese departamento (estado, asignación, tipo/prioridad, transferir a otro depto). Estados: Abierto → En atención ⇄ En espera → Resuelto → Cerrado (el solicitante confirma y cierra, o reabre). **SLA** de primera respuesta y de resolución en horas laborales (`work_hours`), por prioridad: default en `ticket_sla_hours` (`app/config.py`), cada departamento lo ajusta en `/tickets/sla`; "En espera" pausa la resolución y cada ticket guarda la meta con la que nació. Comentarios (hilos, emojis, stickers, reacciones) y evidencias reutilizan los partials de tareas (`tasks/_comments_section.html`, `tasks/_evidences.html`). El widget de reportes crea tickets (incidencia, o solicitud si Jev detecta que piden una mejora)
- **Proyectos** — agrupación de trabajo
- **Reportes** — dashboard de métricas
- **Notificaciones** — avisos in-app

### Plataforma
- **RBAC granular** — superadmin / admin / auditor / empleado (rol y departamento vienen del puesto en hoss). El admin gestiona su departamento; en los departamentos **acotados por sucursal** (Comercial) solo la gente de sus sucursales de hoss, salvo que su puesto cubra todas. El superadmin puede dar a cualquier persona acceso **ver** o **gestionar** a otros departamentos (solo en knowledge; gestionar no incluye administrar usuarios)
- **Autenticación** — JWT en cookies httpOnly, Argon2id, TOTP opcional por usuario (2FA de dos pasos). **SSO opcional con hoss-api** como proveedor de identidad del staff (con aprovisionamiento automático de usuarios)
- **Avatares** — bucket separado en Wasabi, redimensionado a 256×256 JPEG con Pillow
- **Audit log** — registro de todas las acciones y búsquedas, con retención configurable (visible solo para superadmin)
- **Rate limiting** — límite por IP con SlowAPI

## Stack

| Capa | Tecnología |
|---|---|
| Backend | FastAPI + Jinja2 (SSR) |
| Base de datos | PostgreSQL (SQLAlchemy + Alembic) |
| Búsqueda | OpenSearch (BM25 + kNN híbrido) |
| Embeddings / rerank | Voyage AI (`voyage-4-large`, `rerank-2.5`) |
| Almacenamiento | Wasabi S3-compatible (boto3) |
| Cache / rate limit / realtime | Valkey (Redis-compatible) |
| IA (Q&A) | OpenRouter (`qwen/qwen3.7-flash` por defecto) |
| Identidad (opcional) | SSO con hoss-api |
| Frontend | HTMX + Alpine.js + Tailwind (CLI) |

## Servicios externos requeridos

- **PostgreSQL** — base de datos principal
- **OpenSearch** — índices de documentos y chunks (BM25 + vectores kNN)
- **Wasabi** — buckets separados para documentos, avatares, evidencias de tareas y adjuntos de chat
- **OpenRouter** — API key para el modelo de lenguaje del Q&A
- **Voyage AI** — API key para embeddings y reranking de la búsqueda

**Opcionales:**
- **Valkey / Redis** — caché de respuestas RAG y canal de mensajería en tiempo real (SSE). La app funciona sin él con degradación graceful, pero el timbre de llamadas requiere Valkey
- **hoss-api** — proveedor de identidad del staff. `/auth/login` manda al login de hoss-front (`/sso/authorize?site=knowledge&next=…`, setting `hoss_front_url`), que regresa con un código de un solo uso a `POST /auth/sso`; la extensión entra por el mismo `POST /auth/sso`. knowledge no ve contraseñas. Tras `GET /auth/logout` se muestra "Cerraste sesión" (`/auth/login?logged_out=1`) en vez de redirigir, porque hoss-front aún tiene sesión y volvería a entrar solo. Cerrar sesión: `GET /auth/logout`

## Variables de entorno

Copia `.env.example` a `.env` y rellena los valores. Solo los secretos y las URLs son obligatorios; los nombres de bucket, modelos y retenciones tienen valores por defecto en `app/config.py`.

```env
# Base de datos
DB_URL=postgresql://user:password@localhost:5432/knowledge

# OpenSearch
OPENSEARCH_URL=https://user:password@localhost:9200

# Wasabi S3 (credenciales secretas; los buckets/región/endpoint tienen default en config.py)
WASABI_ACCESS_KEY=
WASABI_SECRET_KEY=
# Opcionales (override de defaults):
# WASABI_BUCKET_NAME=knowledgehoss
# WASABI_AVATAR_BUCKET_NAME=hossavatars
# WASABI_EVIDENCE_BUCKET_NAME=hossevidences
# WASABI_CHATS_BUCKET_NAME=hosschats

# Auth (genera con: openssl rand -hex 32)
JWT_SECRET=
CSRF_SECRET=
JWT_EXPIRE_MINUTES=480

# OpenRouter (Q&A)
OPENROUTER_API_KEY=
OPENROUTER_MODEL=qwen/qwen3.7-flash

# Voyage AI (embeddings + rerank de la búsqueda)
VOYAGE_API_KEY=
# VOYAGE_EMBEDDING_MODEL=voyage-4-large
# VOYAGE_EMBEDDING_DIM=2048
# VOYAGE_RERANK_MODEL=rerank-2.5

# Opcionales
VALKEY_URL=valkeys://default:password@host:port
HOSS_API_URL=                 # SSO con hoss-api
HOSS_SSO_CLIENT_SECRET=       # mismo valor que SSO_SECRET_KNOWLEDGE en hoss-api (código de un solo uso y token de sitio)
# MESSAGE_RETENTION_DAYS=30
# AUDIT_RETENTION_DAYS=30
# CLEANUP_HOUR_UTC=3
```

## Ejecución con Docker

### Build y run básico

```bash
docker build -t knowledge .
docker run -p 8000:8000 --env-file .env knowledge
```

### Docker Compose (stack completo)

```yaml
services:
  app:
    build: .
    ports:
      - "8000:8000"
    env_file: .env
    depends_on:
      - postgres
      - opensearch

  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: knowledge
      POSTGRES_USER: knowledge
      POSTGRES_PASSWORD: secret
    volumes:
      - pgdata:/var/lib/postgresql/data

  opensearch:
    image: opensearchproject/opensearch:2
    environment:
      - discovery.type=single-node
      - OPENSEARCH_INITIAL_ADMIN_PASSWORD=Admin@1234
    volumes:
      - osdata:/usr/share/opensearch/data

volumes:
  pgdata:
  osdata:
```

Las migraciones de base de datos se ejecutan automáticamente al iniciar el contenedor (`alembic upgrade head`).

## Procesos en background

Al arrancar (`lifespan` en `main.py`), la app lanza:
- **Generación de tareas recurrentes** — catch-up idempotente al iniciar (por si el server reinició pasada la hora del scheduler) + generación diaria de las tareas debidas (`app/tasks/recurring.py`).
- **Limpieza de mensajería** — loop que purga mensajes de chat más antiguos que `MESSAGE_RETENTION_DAYS` a la hora `CLEANUP_HOUR_UTC` (`app/messaging/cleanup.py`).

## Desarrollo local

Requiere [uv](https://docs.astral.sh/uv/) y Node (para generar los estilos).

```bash
# Instalar dependencias
uv sync

# Copiar y rellenar variables de entorno
cp .env.example .env

# Aplicar migraciones
uv run alembic upgrade head

# Estilos: genera app/assets/tailwind.css y lo regenera al editar plantillas
npx tailwindcss@3.4.17 -c tailwind/tailwind.config.js -i tailwind/input.css -o app/assets/tailwind.css --watch

# Iniciar servidor con recarga automática (en otra terminal)
uv run uvicorn main:app --reload
```

La app queda disponible en `http://localhost:8000`.

### Estilos (Tailwind)

`app/assets/tailwind.css` es generado (no está en git): la imagen de Docker lo
construye en su primera etapa y en local lo genera el comando `--watch` de
arriba. Tailwind solo incluye las clases que encuentra escritas completas en
`app/templates`, `app/assets/*.js` y los `.py`; una clase armada con variables
(`bg-{{ color }}-100`) no se detecta y hay que agregarla al `safelist` de
`tailwind/tailwind.config.js`.

### Archivos estáticos (`app/assets`)

En las plantillas se referencian con `{{ asset('archivo.ext') }}`, que agrega
`?v=<fecha de modificación>`: con eso `/assets` responde con caché de un año
(`immutable`) y el navegador no vuelve a pedirlos hasta que el archivo cambie.
Las imágenes van al tamaño en que se muestran (2× para pantallas retina) y en
WebP; un PNG de 1000 px para un icono de 40 px se descarga entero.

Las URLs firmadas de Wasabi para avatares y archivos del chat se reutilizan
50 min (`storage._stable_url`), para que el navegador las tenga en caché en vez
de bajar la misma imagen con una firma nueva en cada página.

## Primer inicio de sesión

El primer usuario registrado (`/auth/register`) obtiene automáticamente el rol **superadmin**. El enlace de registro desaparece en cuanto existe al menos un usuario.

Desde el superadmin puedes crear departamentos y zonas. Los usuarios llegan de hoss al primer inicio de sesión (SSO); en `/users/` se filtran por departamento y rol y se editan. Sin SSO, se pueden pre-registrar por la API (`POST /api/users`).

## Migraciones de base de datos

```bash
# Aplicar todas las migraciones pendientes
uv run alembic upgrade head

# Crear una nueva migración
uv run alembic revision --autogenerate -m "descripcion"

# Ver historial
uv run alembic history
```

> Si la base de datos ya existe con tablas creadas fuera de Alembic, marca la revisión actual antes de migrar:
> ```bash
> uv run alembic stamp <revision>
> uv run alembic upgrade head
> ```
