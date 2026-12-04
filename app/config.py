from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Database
    db_url: str

    # OpenSearch
    opensearch_url: str

    # Valkey / Redis-compatible cache
    valkey_url: str = ""

    # Peticiones que tardan más que esto (ms) se registran como WARNING (app.timing).
    slow_request_ms: int = 500

    # Chat retention
    message_retention_days: int = 30
    cleanup_hour_utc: int = 3  # daily purge runs at this UTC hour

    # Hora local del negocio (México no tiene horario de verano desde 2022 → UTC-6 fijo).
    local_utc_offset_hours: int = -6
    recurring_hour_local: int = 6  # las tareas recurrentes se generan a esta hora local

    # Audit / search log retention
    audit_retention_days: int = 30

    # Tareas: días en "Listo" antes de archivarse automáticamente del Kanban
    task_archive_after_days: int = 7
    # Hora local a partir de la cual se avisa de tareas que vencen hoy/mañana
    task_due_reminder_hour_local: int = 8
    # Horario laboral con el que se mide el "Tiempo por estado": noches y días
    # no listados (domingo) no cuentan. Día (0=lunes … 6=domingo) → [abre, cierra]
    # en hora local (UTC-6). La jornada real es 8–18 (sábado 8–14) en cada zona;
    # se cierra una hora después para cubrir las sucursales con 1 h de desfase.
    work_hours: dict[int, list[int]] = {
        0: [8, 19], 1: [8, 19], 2: [8, 19], 3: [8, 19], 4: [8, 19], 5: [8, 15],
    }
    # SLA de tickets por prioridad: [primera respuesta, resolución] en horas
    # laborales (mismo work_hours). Cada departamento puede sobrescribirlo en
    # /tickets/sla (TicketSlaPolicy).
    ticket_sla_hours: dict[str, list[float]] = {
        "urgent": [1, 4], "high": [2, 8], "medium": [4, 24], "low": [8, 48],
    }
    # Fracción de la meta consumida a partir de la cual el SLA se marca "por vencer".
    ticket_sla_warning_ratio: float = 0.75

    # Wasabi S3-compatible — solo las credenciales son secretas (van en .env).
    # Los nombres de bucket, región y endpoint son estables y viven aquí.
    wasabi_access_key: str
    wasabi_secret_key: str
    wasabi_bucket_name: str = "knowledgehoss"
    wasabi_evidence_bucket_name: str = "hossevidences"
    wasabi_chats_bucket_name: str = "hosschats"
    wasabi_whiteboards_bucket_name: str = "hosswhiteboards"
    wasabi_region: str = "us-east-1"
    wasabi_endpoint_url: str = "https://s3.wasabisys.com"

    # Auth
    jwt_secret: str
    jwt_expire_minutes: int = 480
    csrf_secret: str

    # SSO con hoss-api (proveedor de identidad del staff).
    hoss_api_url: str = ""
    # client_secret de knowledge en el SSO (SSO_SECRET_KNOWLEDGE en hoss-api, mismo
    # valor). Con él: canjea los códigos de un solo uso (handoff y widget) y pide
    # token de sitio para sincronizar el catálogo sin guardar tokens de usuario.
    hoss_sso_client_secret: str = ""
    # Login del staff: /auth/login manda aquí (/sso/authorize de hoss-front).
    hoss_front_url: str = "https://app.hoss.com.mx"

    # OpenRouter (LLM for Q&A)
    openrouter_api_key: str
    openrouter_model: str = "qwen/qwen3.7-flash"

    # Asistente MAX en el chat (app/assistant). Vacío = usa openrouter_model;
    # necesita un modelo con tool calling.
    assistant_model: str = ""
    assistant_max_tool_calls: int = 6
    assistant_max_tokens: int = 1200
    assistant_context_messages: int = 30
    # Límites de uso (Valkey): invocaciones por usuario y por grupo.
    assistant_user_per_minute: int = 5
    assistant_user_per_day: int = 50
    assistant_conv_per_hour: int = 30
    # Landing sin sesión: preguntas por IP cada 24 h.
    assistant_anon_per_day: int = 10
    # Transcripción de audios del chat (OpenRouter /audio/transcriptions). Cada
    # transcripción nueva cuesta 1 consulta del cupo diario de quien la pide.
    transcription_model: str = "openai/whisper-large-v3-turbo"
    transcription_max_mb: int = 20
    # Imágenes que genera MAX en el chat (OpenRouter /images). Cada una cuesta
    # `image_extra_credits` consultas además de la invocación (1 + 3 = 4) y hay
    # un tope aparte de `image_per_day` imágenes por persona cada 24 h.
    image_model: str = "recraft/recraft-v4.1-flash"
    image_extra_credits: int = 3
    image_per_day: int = 4
    image_max_per_invocation: int = 2
    # Una invocación a la vez por chat; el lock se suelta al responder.
    assistant_busy_ttl_seconds: int = 60

    # Widget de reportes: Jev (TypeSafe) vía OpenRouter, con la misma API key,
    # clasifica departamento y severidad. Versión fijada (no el alias -latest)
    # para que los umbrales no cambien solos con un release nuevo.
    jev_model: str = "typesafe/jev-1.13"
    jev_timeout_seconds: float = 8.0
    # Departamento al que cae un reporte cuando Jev no está seguro o falla.
    report_triage_department: str = "Sistemas"
    # Orígenes (coma-separados) que pueden llamar /api/issue-reports desde el
    # widget, p. ej. "https://app.hoss.com.mx,https://meta.hoss.com.mx".
    report_widget_origins: str = ""

    # Stickers de mssgs-stickers.com para el chat (vacío = sin stickers).
    mssgs_stickers_api_key: str = ""

    # Voyage AI (embeddings + rerank)
    voyage_api_key: str
    voyage_embedding_model: str = "voyage-4-large"
    voyage_embedding_dim: int = 2048
    voyage_rerank_model: str = "rerank-2.5"

    # Servicio central de notificaciones (notificationservice, vía RabbitMQ).
    # Vacío = no se publican; las notificaciones propias de knowledge siguen igual.
    # public_url: base para volver absolutas las URLs (se abren desde la extensión).
    rabbitmq_url: str = ""
    public_url: str = "https://comunicacion.hoss.com.mx"

    # Mux (videos de Capacitación, app/trainings/mux.py). Token de acceso
    # (Video: read/write), secreto del webhook y llave de firma para
    # reproducción firmada (MUX_SIGNING_KEY_PRIVATE: el PEM en base64 tal como
    # lo entrega Mux). Sin llave de firma los videos se crean con playback público.
    mux_token_id: str = ""
    mux_token_secret: str = ""
    mux_webhook_secret: str = ""
    mux_signing_key_id: str = ""
    mux_signing_key_private: str = ""
    # Idioma de los subtítulos automáticos (es, en, pt, fr, de, it o "auto").
    mux_captions_language: str = "es"


    @property
    def report_widget_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.report_widget_origins.split(",") if o.strip()]

    @property
    def sqlalchemy_url(self) -> str:
        return self.db_url.replace("postgres://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
