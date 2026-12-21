import logging
import re
from collections.abc import Awaitable, Callable

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.core.security import decode_token
from app.db.session import SessionLocal
from app.models.user import User
from app.services.audit_service import client_ip, record_audit

logger = logging.getLogger(__name__)

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
WRITE_ROLES = ("admin", "operator")

_PATH_RULES: list[tuple[str, str, str, str]] = [
    # auth / users
    ("POST", "/api/v1/auth/users", "user.create", "user"),
    ("POST", "/assets/new", "host.create", "host"),
    ("POST", "/assets/{host_id}/edit", "host.update", "host"),
    ("POST", "/assets/{host_id}/delete", "host.delete", "host"),
    ("POST", "/assets/import", "host.import", "host"),
    ("POST", "/api/v1/hosts/import", "host.import", "host"),
    ("POST", "/api/v1/hosts", "host.create", "host"),
    ("PATCH", "/api/v1/hosts/{host_id}", "host.update", "host"),
    ("DELETE", "/api/v1/hosts/{host_id}", "host.delete", "host"),
    ("POST", "/api/v1/hosts/{host_id}/collect", "host.collect", "host"),
    ("POST", "/api/v1/collect", "host.collect", "host"),
    ("POST", "/api/v1/metrics/cleanup", "metrics.cleanup", "metrics"),
    # groups
    ("POST", "/api/v1/groups", "group.create", "group"),
    ("PATCH", "/api/v1/groups/{group_id}", "group.update", "group"),
    ("DELETE", "/api/v1/groups/{group_id}", "group.delete", "group"),
    # alert rules
    ("POST", "/api/v1/alert-rules", "alert_rule.create", "alert_rule"),
    ("PATCH", "/api/v1/alert-rules/{rule_id}", "alert_rule.update", "alert_rule"),
    ("DELETE", "/api/v1/alert-rules/{rule_id}", "alert_rule.delete", "alert_rule"),
    ("POST", "/alerts/rules/new", "alert_rule.create", "alert_rule"),
    ("POST", "/alerts/rules/{rule_id}/edit", "alert_rule.update", "alert_rule"),
    ("POST", "/alerts/rules/{rule_id}/toggle", "alert_rule.toggle", "alert_rule"),
    ("POST", "/alerts/rules/{rule_id}/delete", "alert_rule.delete", "alert_rule"),
    # alert events
    ("POST", "/api/v1/alert-events/{event_id}/ack", "alert.ack", "alert_event"),
    ("POST", "/alerts/events/{event_id}/ack", "alert.ack", "alert_event"),
    # inspection tasks
    ("POST", "/api/v1/inspection/tasks", "inspection_task.create", "inspection"),
    ("PATCH", "/api/v1/inspection/tasks/{task_id}", "inspection_task.update", "inspection"),
    ("DELETE", "/api/v1/inspection/tasks/{task_id}", "inspection_task.delete", "inspection"),
    ("POST", "/api/v1/inspection/tasks/{task_id}/run", "inspection.run", "inspection"),
    ("POST", "/api/v1/inspection/reports/{report_id}/retry", "inspection.retry", "inspection"),
    ("POST", "/inspection/tasks/new", "inspection_task.create", "inspection"),
    ("POST", "/inspection/tasks/{task_id}/edit", "inspection_task.update", "inspection"),
    ("POST", "/inspection/tasks/{task_id}/toggle", "inspection_task.toggle", "inspection"),
    ("POST", "/inspection/tasks/{task_id}/delete", "inspection_task.delete", "inspection"),
    ("POST", "/inspection/tasks/{task_id}/run", "inspection.run", "inspection"),
    ("POST", "/inspection/reports/{report_id}/retry", "inspection.retry", "inspection"),
]

_SKIP_PATHS = {
    "/health",
    "/login",
    "/logout",
    "/api/v1/auth/login",
    "/api/v1/auth/login/json",
    "/docs",
    "/redoc",
    "/openapi.json",
}


def _match_rule(method: str, path: str) -> tuple[str, str, str | None] | None:
    for rule_method, pattern, action, resource_type in _PATH_RULES:
        if rule_method != method:
            continue
        regex = "^" + re.sub(r"\{[^/]+\}", lambda _: r"(?P<id>\d+)", pattern) + "$"
        match = re.match(regex, path)
        if match:
            resource_id = match.groupdict().get("id")
            return action, resource_type, resource_id
    return None


def _get_user(request: Request, db) -> User | None:
    token = None
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        return None
    try:
        payload = decode_token(token)
    except Exception:
        return None
    if payload.get("type") != "access" or not payload.get("sub"):
        return None
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    return user


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method not in MUTATING_METHODS:
            return await call_next(request)

        path = request.url.path
        if path in _SKIP_PATHS or path.startswith("/static/") or path.endswith("/favicon.ico"):
            return await call_next(request)

        matched = _match_rule(request.method, path)
        if matched is None:
            return await call_next(request)

        response = await call_next(request)
        action, resource_type, resource_id = matched

        try:
            with SessionLocal() as db:
                user = _get_user(request, db)
                record_audit(
                    db,
                    user=user,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    detail={
                        "method": request.method,
                        "path": path,
                        "status_code": response.status_code,
                    },
                    ip=client_ip(request),
                    result="success" if response.status_code < 400 else "failure",
                )
        except Exception:
            logger.exception("audit write failed: %s %s", request.method, path)

        return response
