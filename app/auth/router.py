from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user, require_auth
from app.auth.provisioning import provision_from_identity
from app.auth.utils import (
    AUTH_COOKIE,
    create_access_token,
    generate_csrf_token,
    session_expiry,
    set_auth_cookie,
)
from app.database import get_db
from app.assistant import limits as assistant_limits
from app.config import settings
from app.auth import hoss
from app.models import Department
from app.templating import templates

router = APIRouter(prefix="/auth", tags=["auth"])


# ── Login ─────────────────────────────────────────────────────────────────────
# knowledge no pide contraseña: /auth/login manda al login de hoss-front
# (/sso/authorize), que regresa con un código de un solo uso a POST /auth/sso, igual
# que el handoff de la extensión (identidad.md, Pendiente 4).

def _access_page(
    request: Request, error: str | None = None, status_code: int = 200, logged_out: bool = False
):
    return templates.TemplateResponse(
        request, "access.html", {"error": error, "logged_out": logged_out}, status_code=status_code
    )


def _policy_expiry(identity: dict) -> datetime | None:
    """Cierre del horario permitido (`session_max_until` de hoss-api) en UTC naive."""
    value = identity.get("session_max_until")
    if not value:
        return None
    try:
        until = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return until.astimezone(timezone.utc).replace(tzinfo=None)


def _open_session(user, identity: dict, next_url: str | None) -> RedirectResponse:
    expires_at = session_expiry(_policy_expiry(identity))
    access = create_access_token(str(user.id), user.role, user.department_id, expires_at)
    resp = RedirectResponse(next_url or "/documents/", status_code=302)
    set_auth_cookie(resp, access, expires_at)
    return resp


def _hoss_login_url(next_url: str | None) -> str:
    params = {"site": hoss.SITE, **({"next": next_url} if next_url else {})}
    return f"{settings.hoss_front_url.rstrip('/')}/sso/authorize?{urlencode(params)}"


@router.get("/login")
def login_page(
    request: Request,
    next: str | None = None,
    logged_out: bool = False,
    user=Depends(get_current_user),
):
    if user:
        return RedirectResponse(_safe_next(next) or "/documents/", status_code=302)
    # Recién cerrada la sesión no se redirige: hoss-front aún tiene la suya y la
    # persona volvería a entrar sola. La página ofrece entrar de nuevo.
    if logged_out:
        return _access_page(request, logged_out=True)
    return RedirectResponse(_hoss_login_url(_safe_next(next)), status_code=302)


# ── Logout ────────────────────────────────────────────────────────────────────
def _safe_logout_next(next_url: str | None) -> str | None:
    """Destino tras cerrar sesión: solo https dentro de hoss.com.mx (la cadena de
    cierre de sesión de HossExtension pasa por cada sitio y termina en hoss-front)."""
    if not next_url:
        return None
    parts = urlsplit(next_url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host == "hoss.com.mx" or host.endswith(".hoss.com.mx")):
        return None
    return next_url


@router.get("/logout")
def logout(next: str | None = None):
    """Borra la cookie de sesión. Es GET y sin CSRF a propósito: lo abre
    HossExtension (o la app de escritorio) como navegación encadenada por todos
    los sitios, y lo peor que puede hacer un tercero es cerrarte la sesión."""
    resp = RedirectResponse(_safe_logout_next(next) or "/auth/login?logged_out=1", status_code=302)
    resp.delete_cookie(AUTH_COOKIE, httponly=True, samesite="lax")
    return resp


# ── SSO handoff desde hoss-front ────────────────────────────────────────────────

def _safe_next(next_url: str | None) -> str | None:
    """Solo rutas relativas de este sitio: evita usar el handoff como open redirect."""
    if not next_url or not next_url.startswith("/") or next_url.startswith(("//", "/\\")):
        return None
    return next_url


@router.post("/sso")
async def sso_handoff(
    request: Request,
    token: str = Form(...),
    next: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Recibe un código de un solo uso de hoss-api, lo canjea y abre sesión local. Sin segundo
    login. El token viaja por POST para no filtrarlo en URL/referer/logs.
    `next`: ruta a la que ir al entrar (p. ej. la de una notificación de la
    extensión); sin ella, a /documents/."""
    try:
        identity = await hoss.identity_from_bearer(token)
    except hoss.AccessDenied:
        return _access_page(request, "No tienes acceso a Knowledge Base.", 403)
    if not identity:
        return _access_page(request, "Tu sesión de Hoss expiró.", 401)

    user = provision_from_identity(identity, db)
    if not user or not user.is_active:
        return _access_page(request, "Tu usuario está desactivado.", 403)

    return _open_session(user, identity, _safe_next(next))


# ── Profile ───────────────────────────────────────────────────────────────────

@router.get("/profile", response_class=HTMLResponse)
def profile_page(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_auth),
):
    dept = (
        db.query(Department).filter(Department.id == user.department_id).first()
        if user.department_id
        else None
    )
    csrf = generate_csrf_token(str(user.id))
    return templates.TemplateResponse(
        request, "profile.html",
        {"current_user": user, "dept": dept, "csrf_token": csrf, "ai_usage": assistant_limits.daily_usage(user.id),
         "image_usage": assistant_limits.image_usage(user.id),
         "image_credits": settings.image_extra_credits + 1},
    )


# Nombre y avatar son identidad compartida: los administra hoss-api (SSO) y se
# sincronizan al iniciar sesión (ver provisioning.py). knowledge ya no edita el
# nombre ni sube avatares: el avatar vive en Bunny (sistema/avatars), se cambia
# desde hoss-front y aquí solo se arma su URL (storage.get_avatar_url).

