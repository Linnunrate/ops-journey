import math
import re
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import create_access_token, decode_token, verify_password
from app.core.metrics import METRIC_LABELS, METRIC_META
from app.db.session import get_db
from app.models.host import Host
from app.models.metric import Metric
from app.models.host_group import HostGroup
from app.models.inspection import InspectionReport, InspectionTask
from app.models.user import User
from app.schemas.host import HostCreate, HostImportError, HostImportResult, HostUpdate
from app.schemas.inspection import InspectionTaskCreate, InspectionTaskUpdate
from app.services.audit_service import client_ip, record_audit
from app.services.host_import import import_hosts_csv
from app.services.collect_service import collect_hosts, purge_old_metrics
from app.services.inspection_service import (
    InspectionError,
    create_report,
    create_task,
    delete_task,
    list_reports,
    list_tasks,
    report_file,
    report_out,
    retry_report,
    run_report,
    update_task,
)
from app.services.scheduler import sync_scheduler

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter(include_in_schema=False)
COOKIE_NAME = "access_token"
WRITE_ROLES = ("admin", "operator")
INSPECTION_MESSAGES = {
    "created": "巡检任务已创建。",
    "updated": "巡检任务已更新。",
    "deleted": "巡检任务已删除。",
    "ran": "巡检已提交，正在运行。",
    "retried": "已提交重试，正在运行。",
    "enabled": "巡检任务已启用。",
    "disabled": "巡检任务已停用。",
}


def _current_user(request: Request, db: Session) -> User | None:
    token = request.cookies.get(COOKIE_NAME)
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


def _can_write(user: User) -> bool:
    return user.role in WRITE_ROLES


def _redirect_to_login() -> RedirectResponse:
    return RedirectResponse("/login", status_code=303)


def _error(request: Request, user: User | None, code: int, message: str, active: str = "assets"):
    return templates.TemplateResponse(
        request,
        "error.html",
        {"user": user, "status_code": code, "message": message, "active": active},
        status_code=code,
    )


def _parse_tags(raw: str) -> list[str] | None:
    tags: list[str] = []
    for part in re.split(r"[,;|]", raw or ""):
        tag = part.strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags or None


def _parse_group_id(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        raise ValueError("分组 ID 不合法") from None
    if value < 1:
        raise ValueError("分组 ID 不合法")
    return value


def _parse_ssh_port(raw: str) -> int:
    try:
        value = int((raw or "22").strip())
    except (TypeError, ValueError):
        raise ValueError("SSH 端口必须是 1-65535 的整数") from None
    if value < 1 or value > 65535:
        raise ValueError("SSH 端口必须是 1-65535 的整数")
    return value


def _form_values(
    hostname: str,
    ip: str,
    ssh_port: str,
    username: str,
    auth_type: str,
    group_id: str,
    tags: str,
    remark: str,
) -> dict[str, str]:
    return {
        "hostname": hostname,
        "ip": ip,
        "ssh_port": ssh_port,
        "username": username,
        "auth_type": auth_type,
        "group_id": group_id,
        "tags": tags,
        "remark": remark,
    }


def _validation_message(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts: list[str] = []
        for item in exc.errors():
            loc = ".".join(str(x) for x in item.get("loc", []))
            message = item.get("msg", "校验失败")
            if "invalid IP address" in message:
                message = "IP 地址格式不正确"
            elif "tag too long" in message:
                message = "标签过长（最多 32 字符）"
            elif "String should have at most" in message:
                message = "字段过长"
            elif "String should have at least" in message:
                message = "字段不能为空"
            parts.append(f"{loc}: {message}" if loc else message)
        return "；".join(parts) or "表单校验失败"
    return str(exc)


def _parse_target(raw: str) -> tuple[str, int | None]:
    value = (raw or "all").strip()
    if value == "all":
        return "all", None
    if ":" in value:
        kind, target = value.split(":", 1)
        if kind in ("group", "host"):
            try:
                target_id = int(target)
            except ValueError:
                target_id = 0
            if target_id > 0:
                return kind, target_id
    raise ValueError("巡检目标不合法")


def _target_value(task: InspectionTask) -> str:
    if task.target_type == "all":
        return "all"
    return f"{task.target_type}:{task.target_id}"


def _inspection_values(task: InspectionTask | None = None) -> dict:
    if task is None:
        return {
            "name": "",
            "target": "all",
            "schedule": "*/5 * * * *",
            "metrics": [key for key, _, _ in METRIC_META],
            "enabled": True,
        }
    return {
        "name": task.name,
        "target": _target_value(task),
        "schedule": task.schedule,
        "metrics": task.metrics or [key for key, _, _ in METRIC_META],
        "enabled": task.enabled,
    }


def _inspection_options(db: Session) -> tuple[list[HostGroup], list[Host]]:
    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.id)))
    hosts = list(db.scalars(select(Host).order_by(Host.id)))
    return groups, hosts


def _inspection_form(
    request: Request,
    user: User,
    *,
    task: InspectionTask | None,
    groups: list[HostGroup],
    hosts: list[Host],
    values: dict,
    error: str | None,
    action: str,
    heading: str,
):
    return templates.TemplateResponse(
        request,
        "inspection_form.html",
        {
            "user": user,
            "active": "inspection",
            "task": task,
            "groups": groups,
            "hosts": hosts,
            "values": values,
            "error": error,
            "action": action,
            "heading": heading,
            "metric_meta": METRIC_META,
        },
    )


def _host_form(
    request: Request,
    user: User,
    *,
    host: Host | None,
    groups: list[HostGroup],
    values: dict[str, str],
    error: str | None,
    action: str,
    heading: str,
):
    return templates.TemplateResponse(
        request,
        "asset_form.html",
        {
            "user": user,
            "active": "assets",
            "host": host,
            "groups": groups,
            "values": values,
            "error": error,
            "action": action,
            "heading": heading,
        },
        status_code=400 if error else 200,
    )


@router.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    return RedirectResponse("/assets" if user else "/login", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is not None:
        return RedirectResponse("/assets", status_code=303)
    return templates.TemplateResponse(
        request, "login.html", {"error": None, "username": ""}
    )


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    clean_username = username.strip()
    user = db.scalar(select(User).where(User.username == clean_username))
    if (
        user is None
        or not user.is_active
        or not verify_password(password, user.password_hash)
    ):
        record_audit(
            db,
            user=user,
            action="auth.login_failed",
            resource_type="auth",
            resource_id=user.id if user is not None else None,
            detail={"username": clean_username, "method": "web", "reason": "invalid_credentials"},
            ip=client_ip(request),
            result="failure",
        )
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "用户名或密码错误", "username": clean_username},
            status_code=401,
        )
    record_audit(
        db,
        user=user,
        action="auth.login",
        resource_type="auth",
        resource_id=user.id,
        detail={"username": user.username, "method": "web"},
        ip=client_ip(request),
        result="success",
    )
    token, expires_in = create_access_token(str(user.id), user.role)
    response = RedirectResponse("/assets", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=expires_in,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.get("/assets", response_class=HTMLResponse)
def assets_page(
    request: Request,
    q: str = Query("", max_length=128),
    group_id: str = Query(""),
    host_status: str = Query("", alias="status", max_length=16),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()

    keyword = q.strip()
    filters = []
    if keyword:
        like = f"%{keyword}%"
        filters.append(or_(Host.hostname.ilike(like), Host.ip.ilike(like)))
    filter_group: int | None = None
    if group_id.strip():
        try:
            filter_group = int(group_id)
        except ValueError:
            filter_group = None
        if filter_group is not None:
            filters.append(Host.group_id == filter_group)
    if host_status:
        filters.append(Host.status == host_status)

    page_size = 10
    count_stmt = select(func.count()).select_from(Host)
    list_stmt = select(Host)
    if filters:
        count_stmt = count_stmt.where(*filters)
        list_stmt = list_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0
    pages = max(1, math.ceil(total / page_size))
    current_page = min(max(page, 1), pages)
    hosts = list(
        db.scalars(
            list_stmt.order_by(Host.id.desc())
            .offset((current_page - 1) * page_size)
            .limit(page_size)
        )
    )
    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.name)))
    group_names = {group.id: group.name for group in groups}
    return templates.TemplateResponse(
        request,
        "assets.html",
        {
            "user": user,
            "active": "assets",
            "hosts": hosts,
            "groups": groups,
            "group_names": group_names,
            "total": total,
            "page": current_page,
            "pages": pages,
            "keyword": keyword,
            "group_id": group_id,
            "status": host_status,
            "can_write": _can_write(user),
        },
    )


@router.get("/assets/new", response_class=HTMLResponse)
def new_host_page(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能新增主机")
    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.name)))
    return _host_form(
        request,
        user,
        host=None,
        groups=groups,
        values=_form_values("", "", "22", "", "password", "", "", ""),
        error=None,
        action="/assets/new",
        heading="新增主机",
    )


@router.post("/assets/new", response_class=HTMLResponse)
def create_host_submit(
    request: Request,
    hostname: str = Form(""),
    ip: str = Form(""),
    ssh_port: str = Form("22"),
    username: str = Form(""),
    auth_type: str = Form("password"),
    group_id: str = Form(""),
    tags: str = Form(""),
    remark: str = Form(""),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能新增主机")

    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.name)))
    values = _form_values(hostname, ip, ssh_port, username, auth_type, group_id, tags, remark)
    try:
        payload = HostCreate(
            hostname=hostname.strip(),
            ip=ip.strip(),
            ssh_port=_parse_ssh_port(ssh_port),
            username=username.strip(),
            auth_type=auth_type,
            group_id=_parse_group_id(group_id),
            tags=_parse_tags(tags),
            remark=remark.strip() or None,
        )
    except (ValidationError, ValueError) as exc:
        return _host_form(
            request, user, host=None, groups=groups, values=values,
            error=_validation_message(exc), action="/assets/new", heading="新增主机",
        )

    if payload.group_id is not None and db.get(HostGroup, payload.group_id) is None:
        return _host_form(
            request, user, host=None, groups=groups, values=values,
            error="分组不存在", action="/assets/new", heading="新增主机",
        )
    if db.scalar(select(Host.id).where(Host.ip == payload.ip)) is not None:
        return _host_form(
            request, user, host=None, groups=groups, values=values,
            error="IP 已存在", action="/assets/new", heading="新增主机",
        )

    host = Host(**payload.model_dump(exclude={"secret"}), status="unknown")
    db.add(host)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _host_form(
            request, user, host=None, groups=groups, values=values,
            error="IP 已存在", action="/assets/new", heading="新增主机",
        )
    db.refresh(host)
    return RedirectResponse(f"/assets/{host.id}", status_code=303)


@router.get("/assets/import", response_class=HTMLResponse)
def import_page(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能导入主机")
    return templates.TemplateResponse(
        request,
        "import.html",
        {"user": user, "active": "assets", "result": None, "can_write": True},
    )


@router.post("/assets/import", response_class=HTMLResponse)
async def import_submit(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能导入主机")

    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        result = HostImportResult(
            imported=0,
            total=0,
            errors=[HostImportError(row=0, field="file", message="CSV 必须是 UTF-8 编码")],
        )
    else:
        if len(raw) > 1024 * 1024:
            result = HostImportResult(
                imported=0,
                total=0,
                errors=[HostImportError(row=0, field="file", message="CSV 文件不能超过 1MB")],
            )
        else:
            result = import_hosts_csv(db, text)

    return templates.TemplateResponse(
        request,
        "import.html",
        {"user": user, "active": "assets", "result": result, "can_write": True},
    )


@router.get("/assets/{host_id}", response_class=HTMLResponse)
def host_detail_page(host_id: int, request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    host = db.get(Host, host_id)
    if host is None:
        return _error(request, user, 404, "主机不存在")
    group = db.get(HostGroup, host.group_id) if host.group_id else None
    return templates.TemplateResponse(
        request,
        "asset_detail.html",
        {
            "user": user,
            "active": "assets",
            "host": host,
            "group": group,
            "can_write": _can_write(user),
            "collect_status": request.query_params.get("collect"),
        },
    )


@router.get("/assets/{host_id}/edit", response_class=HTMLResponse)
def edit_host_page(host_id: int, request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能编辑主机")
    host = db.get(Host, host_id)
    if host is None:
        return _error(request, user, 404, "主机不存在")
    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.name)))
    values = _form_values(
        host.hostname,
        host.ip,
        str(host.ssh_port),
        host.username,
        host.auth_type,
        str(host.group_id or ""),
        ", ".join(host.tags or []),
        host.remark or "",
    )
    return _host_form(
        request,
        user,
        host=host,
        groups=groups,
        values=values,
        error=None,
        action=f"/assets/{host.id}/edit",
        heading=f"编辑主机：{host.hostname}",
    )


@router.post("/assets/{host_id}/edit", response_class=HTMLResponse)
def edit_host_submit(
    host_id: int,
    request: Request,
    hostname: str = Form(""),
    ip: str = Form(""),
    ssh_port: str = Form("22"),
    username: str = Form(""),
    auth_type: str = Form("password"),
    group_id: str = Form(""),
    tags: str = Form(""),
    remark: str = Form(""),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能编辑主机")
    host = db.get(Host, host_id)
    if host is None:
        return _error(request, user, 404, "主机不存在")

    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.name)))
    values = _form_values(hostname, ip, ssh_port, username, auth_type, group_id, tags, remark)
    try:
        payload = HostUpdate(
            hostname=hostname.strip(),
            ip=ip.strip(),
            ssh_port=_parse_ssh_port(ssh_port),
            username=username.strip(),
            auth_type=auth_type,
            group_id=_parse_group_id(group_id),
            tags=_parse_tags(tags),
            remark=remark.strip() or None,
        )
    except (ValidationError, ValueError) as exc:
        return _host_form(
            request, user, host=host, groups=groups, values=values,
            error=_validation_message(exc), action=f"/assets/{host.id}/edit",
            heading=f"编辑主机：{host.hostname}",
        )

    if payload.group_id is not None and db.get(HostGroup, payload.group_id) is None:
        return _host_form(
            request, user, host=host, groups=groups, values=values,
            error="分组不存在", action=f"/assets/{host.id}/edit",
            heading=f"编辑主机：{host.hostname}",
        )
    duplicate = db.scalar(
        select(Host.id).where(Host.ip == payload.ip, Host.id != host.id)
    )
    if duplicate is not None:
        return _host_form(
            request, user, host=host, groups=groups, values=values,
            error="IP 已存在", action=f"/assets/{host.id}/edit",
            heading=f"编辑主机：{host.hostname}",
        )

    for key, value in payload.model_dump(exclude={"secret"}).items():
        setattr(host, key, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _host_form(
            request, user, host=host, groups=groups, values=values,
            error="IP 已存在", action=f"/assets/{host.id}/edit",
            heading=f"编辑主机：{host.hostname}",
        )
    db.refresh(host)
    return RedirectResponse(f"/assets/{host.id}", status_code=303)


@router.post("/assets/{host_id}/delete")
def delete_host_submit(host_id: int, request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能删除主机")
    host = db.get(Host, host_id)
    if host is None:
        return _error(request, user, 404, "主机不存在")
    db.delete(host)
    db.commit()
    return RedirectResponse("/assets", status_code=303)
@router.get("/metrics", response_class=HTMLResponse)
def metrics_page(
    request: Request,
    host_id: int | None = Query(None, ge=1),
    cleaned: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()

    hosts = list(db.scalars(select(Host).order_by(Host.id)))
    host: Host | None = None
    if host_id is not None:
        host = db.get(Host, host_id)
        if host is None:
            return _error(request, user, 404, "主机不存在", active="metrics")
    elif hosts:
        host = hosts[0]

    rows: list[Metric] = []
    latest: dict[str, Metric] = {}
    if host is not None:
        rows = list(
            db.scalars(
                select(Metric)
                .where(Metric.host_id == host.id)
                .order_by(Metric.collected_at.desc(), Metric.id.desc())
                .limit(200)
            )
        )
        for row in rows:
            latest.setdefault(row.metric, row)

    metric_cards = [
        {
            "key": key,
            "label": label,
            "unit": unit,
            "value": latest[key].value if key in latest else None,
        }
        for key, label, unit in METRIC_META
    ]

    return templates.TemplateResponse(
        request,
        "metrics.html",
        {
            "user": user,
            "active": "metrics",
            "hosts": hosts,
            "host": host,
            "rows": rows,
            "metrics": metric_cards,
            "metric_labels": {key: label for key, label, _ in METRIC_META},
            "can_write": _can_write(user),
            "can_admin": user.role == "admin",
            "cleaned": cleaned,
        },
    )


@router.post("/assets/{host_id}/collect")
def collect_host_submit(host_id: int, request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能采集主机")

    host = db.get(Host, host_id)
    if host is None:
        return _error(request, user, 404, "主机不存在")

    result = collect_hosts(db, [host], purge=False).results[0]
    outcome = "ok" if result.success else "error"
    return RedirectResponse(
        f"/assets/{host_id}?collect={outcome}",
        status_code=303,
    )


@router.post("/metrics/cleanup")
def cleanup_metrics_submit(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if user.role != "admin":
        return _error(request, user, 403, "只有管理员可以清理指标", active="metrics")

    deleted = purge_old_metrics(db, days=7)
    return RedirectResponse(f"/metrics?cleaned={deleted}", status_code=303)


@router.get("/inspection", response_class=HTMLResponse)
def inspection_page(
    request: Request,
    task_id: int | None = Query(None, ge=1),
    msg: str | None = Query(None, max_length=32),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()

    tasks = list_tasks(db)
    task_names = {task.id: task.name for task in tasks}
    all_reports = list_reports(db, limit=50)
    latest_by_task: dict[int, InspectionReport] = {}
    for report in all_reports:
        latest_by_task.setdefault(report.task_id, report)

    reports = list_reports(db, task_id=task_id, limit=50)
    rows = []
    for report in reports:
        out = report_out(report, task_name=task_names.get(report.task_id))
        rows.append(
            {
                "report": report,
                "out": out,
                "task_name": out.task_name,
            }
        )
    running = any(
        report.status in ("pending", "running") for report in all_reports
    )
    return templates.TemplateResponse(
        request,
        "inspection.html",
        {
            "user": user,
            "active": "inspection",
            "tasks": tasks,
            "rows": rows,
            "latest_by_task": latest_by_task,
            "task_filter": task_id,
            "running": running,
            "message": INSPECTION_MESSAGES.get(msg or ""),
            "can_write": _can_write(user),
            "metric_labels": METRIC_LABELS,
        },
    )


@router.get("/inspection/tasks/new")
def new_inspection_page(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能新建巡检任务", active="inspection")
    groups, hosts = _inspection_options(db)
    return _inspection_form(
        request,
        user,
        task=None,
        groups=groups,
        hosts=hosts,
        values=_inspection_values(),
        error=None,
        action="/inspection/tasks/new",
        heading="新建巡检任务",
    )


@router.post("/inspection/tasks/new")
def new_inspection_submit(
    request: Request,
    name: str = Form(default=""),
    target: str = Form(default="all"),
    schedule: str = Form(default="*/5 * * * *"),
    metrics: list[str] | None = Form(default=None),
    enabled: str = Form(default=""),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能新建巡检任务", active="inspection")

    groups, hosts = _inspection_options(db)
    values = {
        "name": name,
        "target": target,
        "schedule": schedule,
        "metrics": metrics or [],
        "enabled": enabled == "1",
    }
    try:
        target_type, target_id = _parse_target(target)
        payload = InspectionTaskCreate(
            name=name,
            target_type=target_type,
            target_id=target_id,
            schedule=schedule,
            metrics=metrics,
            enabled=enabled == "1",
        )
        create_task(db, payload)
    except (ValidationError, ValueError, InspectionError) as exc:
        return _inspection_form(
            request,
            user,
            task=None,
            groups=groups,
            hosts=hosts,
            values=values,
            error=_validation_message(exc),
            action="/inspection/tasks/new",
            heading="新建巡检任务",
        )
    sync_scheduler(db)
    return RedirectResponse("/inspection?msg=created", status_code=303)


@router.get("/inspection/tasks/{task_id}/edit")
def edit_inspection_page(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能编辑巡检任务", active="inspection")
    task = db.get(InspectionTask, task_id)
    if task is None:
        return _error(request, user, 404, "巡检任务不存在", active="inspection")
    groups, hosts = _inspection_options(db)
    return _inspection_form(
        request,
        user,
        task=task,
        groups=groups,
        hosts=hosts,
        values=_inspection_values(task),
        error=None,
        action=f"/inspection/tasks/{task.id}/edit",
        heading=f"编辑巡检任务：{task.name}",
    )


@router.post("/inspection/tasks/{task_id}/edit")
def edit_inspection_submit(
    task_id: int,
    request: Request,
    name: str = Form(default=""),
    target: str = Form(default="all"),
    schedule: str = Form(default="*/5 * * * *"),
    metrics: list[str] | None = Form(default=None),
    enabled: str = Form(default=""),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能编辑巡检任务", active="inspection")
    task = db.get(InspectionTask, task_id)
    if task is None:
        return _error(request, user, 404, "巡检任务不存在", active="inspection")

    groups, hosts = _inspection_options(db)
    values = {
        "name": name,
        "target": target,
        "schedule": schedule,
        "metrics": metrics or [],
        "enabled": enabled == "1",
    }
    try:
        target_type, target_id = _parse_target(target)
        payload = InspectionTaskUpdate(
            name=name,
            target_type=target_type,
            target_id=target_id,
            schedule=schedule,
            metrics=metrics,
            enabled=enabled == "1",
        )
        update_task(db, task, payload)
    except (ValidationError, ValueError, InspectionError) as exc:
        return _inspection_form(
            request,
            user,
            task=task,
            groups=groups,
            hosts=hosts,
            values=values,
            error=_validation_message(exc),
            action=f"/inspection/tasks/{task.id}/edit",
            heading=f"编辑巡检任务：{task.name}",
        )
    sync_scheduler(db)
    return RedirectResponse("/inspection?msg=updated", status_code=303)


@router.post("/inspection/tasks/{task_id}/run")
def run_inspection_submit(
    task_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能执行巡检任务", active="inspection")
    task = db.get(InspectionTask, task_id)
    if task is None:
        return _error(request, user, 404, "巡检任务不存在", active="inspection")
    report = create_report(db, task, trigger="manual")
    background_tasks.add_task(run_report, report.id)
    return RedirectResponse("/inspection?msg=ran", status_code=303)


@router.post("/inspection/tasks/{task_id}/toggle")
def toggle_inspection_submit(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能启停巡检任务", active="inspection")
    task = db.get(InspectionTask, task_id)
    if task is None:
        return _error(request, user, 404, "巡检任务不存在", active="inspection")
    task.enabled = not task.enabled
    db.commit()
    sync_scheduler(db)
    return RedirectResponse(
        f"/inspection?msg={'enabled' if task.enabled else 'disabled'}",
        status_code=303,
    )


@router.post("/inspection/tasks/{task_id}/delete")
def delete_inspection_submit(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能删除巡检任务", active="inspection")
    task = db.get(InspectionTask, task_id)
    if task is None:
        return _error(request, user, 404, "巡检任务不存在", active="inspection")
    delete_task(db, task)
    sync_scheduler(db)
    return RedirectResponse("/inspection?msg=deleted", status_code=303)


@router.post("/inspection/reports/{report_id}/retry")
def retry_inspection_submit(
    report_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能重试巡检", active="inspection")
    report = db.get(InspectionReport, report_id)
    if report is None:
        return _error(request, user, 404, "巡检报告不存在", active="inspection")
    try:
        retry = retry_report(db, report_id)
    except InspectionError as exc:
        return _error(request, user, 400, str(exc), active="inspection")
    background_tasks.add_task(run_report, retry.id)
    return RedirectResponse("/inspection?msg=retried", status_code=303)


@router.get("/inspection/reports/{report_id}")
def inspection_report_page(
    report_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    report = db.get(InspectionReport, report_id)
    if report is None:
        return _error(request, user, 404, "巡检报告不存在", active="inspection")
    path = report_file(report)
    if path is None:
        return _error(request, user, 404, "巡检报告文件不存在", active="inspection")
    return HTMLResponse(path.read_text(encoding="utf-8"))


@router.get("/inspection/reports/{report_id}/download")
def download_inspection_report(
    report_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    report = db.get(InspectionReport, report_id)
    if report is None:
        return _error(request, user, 404, "巡检报告不存在", active="inspection")
    path = report_file(report)
    if path is None:
        return _error(request, user, 404, "巡检报告文件不存在", active="inspection")
    return FileResponse(
        path,
        media_type="text/html",
        filename=f"inspection-report-{report.id}.html",
    )
