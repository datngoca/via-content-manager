"""Authentication helpers: Admin session cookie and n8n X-API-Key verification."""

from __future__ import annotations

import hmac
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import Settings

SESSION_COOKIE_NAME = "viaops_session"


def _get_serializer(secret_key: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=secret_key, salt="viaops-admin-session")


def create_session_token(username: str, secret_key: str) -> str:
    serializer = _get_serializer(secret_key)
    return serializer.dumps({"u": username})


def verify_session_token(token: str, secret_key: str, max_age: int) -> Optional[str]:
    serializer = _get_serializer(secret_key)
    try:
        data = serializer.loads(token, max_age=max_age)
        username = data.get("u")
        return str(username) if username else None
    except (BadSignature, SignatureExpired):
        return None


def verify_admin_credentials(username: str, password: str, settings: Settings) -> bool:
    user_ok = hmac.compare_digest(username.strip(), settings.admin_username)
    pass_ok = hmac.compare_digest(password, settings.admin_password)
    return user_ok and pass_ok


def get_current_admin(request: Request) -> Optional[str]:
    settings: Settings = request.app.state.settings
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    username = verify_session_token(token, settings.secret_key, settings.session_max_age)
    if username and hmac.compare_digest(username, settings.admin_username):
        return username
    return None


def require_admin_redirect(request: Request) -> str:
    """Dependency for Admin UI routes; raises 303 redirect to /login if unauthenticated."""
    user = get_current_admin(request)
    if not user:
        next_url = request.url.path
        if request.url.query:
            next_url = f"{next_url}?{request.url.query}"
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": f"/login?next={next_url}"},
        )
    return user


def require_n8n_api_key(
    request: Request,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> str:
    """Dependency for /api/n8n/* endpoints authenticated via X-API-Key header."""
    settings: Settings = request.app.state.settings
    if not x_api_key or not hmac.compare_digest(x_api_key.strip(), settings.n8n_api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
        )
    return x_api_key
