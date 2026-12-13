"""Admin authentication routes (/login, /logout)."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.auth import (
    SESSION_COOKIE_NAME,
    create_session_token,
    get_current_admin,
    verify_admin_credentials,
)

router = APIRouter(tags=["auth"])


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if get_current_admin(request):
        return RedirectResponse(url=next if next.startswith("/") else "/", status_code=303)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"next_url": next if next.startswith("/") else "/", "error": ""},
    )


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next_url: str = Form("/"),
):
    settings = request.app.state.settings
    safe_next = next_url if next_url.startswith("/") and not next_url.startswith("//") else "/"

    if not verify_admin_credentials(username, password, settings):
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "next_url": safe_next,
                "username": username,
                "error": "Sai tên đăng nhập hoặc mật khẩu. Vui lòng thử lại.",
            },
            status_code=401,
        )

    token = create_session_token(settings.admin_username, settings.secret_key)
    response = RedirectResponse(url=safe_next, status_code=303)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_max_age,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE_NAME)
    return response
