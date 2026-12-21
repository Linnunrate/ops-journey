from datetime import datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.services.audit_service import (
    AUDIT_ACTION_LABELS,
    AUDIT_RESOURCE_LABELS,
    list_audit_logs,
)
from app.web.routes import _current_user, _error, _redirect_to_login, templates

router = APIRouter(include_in_schema=False)

PAGE_SIZE = 20


def _parse_datetime(raw: str | None) -> datetime | None:
    value = (raw or "").strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@router.get("/audit", response_class=HTMLResponse)
def audit_page(
    request: Request,
    action: str = Query(default="", max_length=64),
    resource_type: str = Query(default="", max_length=32),
    user_id: str = Query(default="", max_length=16),
    keyword: str = Query(default="", max_length=128),
    start: str = Query(default="", max_length=32),
    end: str = Query(default="", max_length=32),
    page: int = Query(default=1, ge=1),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if user.role not in ("admin", "operator"):
        return _error(request, user, 403, "当前角色无权查看审计日志", active="audit")

    error = None
    start_dt = _parse_datetime(start)
    end_dt = _parse_datetime(end)
    if (start.strip() and start_dt is None) or (end.strip() and end_dt is None):
        error = "时间格式不正确，已忽略时间筛选。"
        start_dt = None
        end_dt = None

    uid = None
    if user_id.strip():
        try:
            uid = int(user_id)
        except ValueError:
            error = "用户 ID 必须是整数，已忽略该筛选。"
            uid = None

    rows, total = list_audit_logs(
        db,
        page=page,
        page_size=PAGE_SIZE,
        action=action.strip() or None,
        resource_type=resource_type.strip() or None,
        user_id=uid,
        keyword=keyword.strip() or None,
        start=start_dt,
        end=end_dt,
    )

    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    filters = {
        "action": action.strip(),
        "resource_type": resource_type.strip(),
        "user_id": user_id.strip(),
        "keyword": keyword.strip(),
        "start": start.strip(),
        "end": end.strip(),
    }
    filters = {key: value for key, value in filters.items() if value}

    def page_url(page_number: int) -> str:
        return "/audit?" + urlencode({**filters, "page": page_number})

    users = list(db.scalars(select(User).order_by(User.id)))
    return templates.TemplateResponse(
        request,
        "audit.html",
        {
            "user": user,
            "active": "audit",
            "rows": [{"log": log, "username": username} for log, username in rows],
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "prev_url": page_url(page - 1) if page > 1 else None,
            "next_url": page_url(page + 1) if page < total_pages else None,
            "action_labels": AUDIT_ACTION_LABELS,
            "resource_labels": AUDIT_RESOURCE_LABELS,
            "actions": sorted(AUDIT_ACTION_LABELS.items(), key=lambda item: item[1]),
            "resource_types": sorted(
                AUDIT_RESOURCE_LABELS.items(), key=lambda item: item[1]
            ),
            "users": users,
            "selected_action": action,
            "selected_resource_type": resource_type,
            "selected_user_id": user_id.strip(),
            "keyword": keyword,
            "start": start,
            "end": end,
            "error": error,
        },
    )
