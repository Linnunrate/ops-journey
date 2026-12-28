from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import UserCreate, UserPasswordReset, UserUpdate
from app.services.audit_service import client_ip
from app.services.scheduler import scheduler
from app.services.user_service import (
    UserManagementError,
    create_user,
    list_users,
    reset_password,
    toggle_user,
    update_user,
)
from app.web.routes import _current_user, _error, _redirect_to_login, templates

router = APIRouter(include_in_schema=False)

ROLE_OPTIONS = (
    ("admin", "管理员"),
    ("operator", "运维"),
    ("viewer", "只读"),
)
ROLE_LABELS = dict(ROLE_OPTIONS)
SETTINGS_MESSAGES = {
    "created": "用户已创建。",
    "role_updated": "用户角色已保存。",
    "enabled": "用户已启用。",
    "disabled": "用户已停用。",
    "password_reset": "密码已重置，新密码已生效。",
}


def _require_admin(request: Request, db: Session):
    user = _current_user(request, db)
    if user is None:
        return None, _redirect_to_login()
    if user.role != "admin":
        return None, _error(
            request,
            user,
            403,
            "只有管理员可以访问系统设置",
            active="settings",
        )
    return user, None


def _scheduler_is_running() -> bool:
    return bool(scheduler.running)


def _system_status() -> dict:
    minutes = settings.access_token_expire_minutes
    if minutes % 60 == 0:
        session_label = f"{minutes // 60} 小时"
    else:
        session_label = f"{minutes} 分钟"
    return {
        "app_version": settings.app_version,
        "scheduler_running": _scheduler_is_running(),
        "scheduler_enabled": settings.scheduler_enabled,
        "session_label": session_label,
        "dingtalk_configured": bool(settings.dingtalk_webhook.strip()),
        "wecom_configured": bool(settings.wecom_webhook.strip()),
    }


def _settings_validation_message(exc: ValidationError) -> str:
    fields = {
        str(error["loc"][0])
        for error in exc.errors()
        if error.get("loc")
    }
    if "username" in fields:
        return "用户名需为 3–64 位字母、数字、下划线、点或短横线。"
    if "password" in fields:
        return "密码长度必须为 8–72 个字符。"
    if "role" in fields:
        return "角色不合法。"
    return "提交的内容不合法，请检查后重试。"


def _render_settings(
    request: Request,
    user: User,
    db: Session,
    *,
    message: str | None = None,
    error: str | None = None,
    status_code: int = 200,
):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "user": user,
            "active": "settings",
            "users": list_users(db),
            "roles": ROLE_OPTIONS,
            "role_labels": ROLE_LABELS,
            "status": _system_status(),
            "message": message,
            "error": error,
        },
        status_code=status_code,
    )


def _render_new_user_form(
    request: Request,
    user: User,
    *,
    values: dict[str, str],
    error: str | None,
):
    return templates.TemplateResponse(
        request,
        "settings_user_form.html",
        {
            "user": user,
            "active": "settings",
            "roles": ROLE_OPTIONS,
            "values": values,
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _render_password_form(
    request: Request,
    user: User,
    target: User,
    *,
    error: str | None,
):
    return templates.TemplateResponse(
        request,
        "settings_password.html",
        {
            "user": user,
            "active": "settings",
            "target": target,
            "error": error,
        },
        status_code=400 if error else 200,
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    msg: str = Query(default="", max_length=32),
    db: Session = Depends(get_db),
):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    return _render_settings(
        request,
        user,
        db,
        message=SETTINGS_MESSAGES.get(msg),
    )


@router.get("/settings/users/new", response_class=HTMLResponse)
def new_user_page(request: Request, db: Session = Depends(get_db)):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    return _render_new_user_form(
        request,
        user,
        values={"username": "", "role": "viewer"},
        error=None,
    )


@router.post("/settings/users/new", response_class=HTMLResponse)
def create_user_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    role: str = Form("viewer"),
    db: Session = Depends(get_db),
):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    clean_username = username.strip()
    values = {"username": clean_username, "role": role}
    try:
        payload = UserCreate(
            username=clean_username,
            password=password,
            role=role,
        )
        create_user(db, payload, actor=user, ip=client_ip(request))
    except ValidationError as exc:
        return _render_new_user_form(
            request,
            user,
            values=values,
            error=_settings_validation_message(exc),
        )
    except UserManagementError as exc:
        db.rollback()
        if exc.status_code == 403:
            return _error(request, user, 403, exc.message, active="settings")
        return _render_new_user_form(
            request,
            user,
            values=values,
            error=exc.message,
        )
    return RedirectResponse("/settings?msg=created", status_code=303)


@router.post("/settings/users/{user_id}/role")
def update_role_submit(
    request: Request,
    user_id: int,
    role: str = Form(""),
    db: Session = Depends(get_db),
):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    try:
        update_user(
            db,
            user_id,
            UserUpdate(role=role),
            actor=user,
            ip=client_ip(request),
        )
    except ValidationError as exc:
        return _render_settings(
            request,
            user,
            db,
            error=_settings_validation_message(exc),
            status_code=400,
        )
    except UserManagementError as exc:
        db.rollback()
        if exc.status_code in {403, 404}:
            return _error(
                request,
                user,
                exc.status_code,
                exc.message,
                active="settings",
            )
        return _render_settings(
            request,
            user,
            db,
            error=exc.message,
            status_code=400,
        )
    return RedirectResponse("/settings?msg=role_updated", status_code=303)


@router.post("/settings/users/{user_id}/toggle")
def toggle_user_submit(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    try:
        updated = toggle_user(
            db,
            user_id,
            actor=user,
            ip=client_ip(request),
        )
    except UserManagementError as exc:
        db.rollback()
        if exc.status_code in {403, 404}:
            return _error(
                request,
                user,
                exc.status_code,
                exc.message,
                active="settings",
            )
        return _render_settings(
            request,
            user,
            db,
            error=exc.message,
            status_code=400,
        )
    message_key = "enabled" if updated.is_active else "disabled"
    return RedirectResponse(f"/settings?msg={message_key}", status_code=303)


@router.get("/settings/users/{user_id}/reset-password", response_class=HTMLResponse)
def reset_password_page(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    target = db.get(User, user_id)
    if target is None:
        return _error(request, user, 404, "用户不存在", active="settings")
    return _render_password_form(request, user, target, error=None)


@router.post("/settings/users/{user_id}/reset-password", response_class=HTMLResponse)
def reset_password_submit(
    request: Request,
    user_id: int,
    password: str = Form(""),
    confirm_password: str = Form(""),
    db: Session = Depends(get_db),
):
    user, guard = _require_admin(request, db)
    if guard is not None:
        return guard
    target = db.get(User, user_id)
    if target is None:
        return _error(request, user, 404, "用户不存在", active="settings")
    if password != confirm_password:
        return _render_password_form(
            request,
            user,
            target,
            error="两次输入的密码不一致。",
        )
    try:
        payload = UserPasswordReset(password=password)
        reset_password(
            db,
            user_id,
            payload,
            actor=user,
            ip=client_ip(request),
        )
    except ValidationError as exc:
        return _render_password_form(
            request,
            user,
            target,
            error=_settings_validation_message(exc),
        )
    except UserManagementError as exc:
        db.rollback()
        if exc.status_code in {403, 404}:
            return _error(
                request,
                user,
                exc.status_code,
                exc.message,
                active="settings",
            )
        return _render_password_form(
            request,
            user,
            target,
            error=exc.message,
        )
    return RedirectResponse("/settings?msg=password_reset", status_code=303)
