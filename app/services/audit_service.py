from fastapi import Request
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.user import User

AUDIT_ACTION_LABELS = {
    "auth.login": "登录",
    "auth.login_failed": "登录失败",
    "host.create": "新增主机",
    "host.update": "修改主机",
    "host.delete": "删除主机",
    "host.import": "批量导入主机",
    "host.collect": "采集主机",
    "group.create": "新增分组",
    "group.update": "修改分组",
    "group.delete": "删除分组",
    "metrics.cleanup": "清理指标",
    "inspection_task.create": "新建巡检任务",
    "inspection_task.update": "修改巡检任务",
    "inspection_task.delete": "删除巡检任务",
    "inspection_task.toggle": "启停巡检任务",
    "inspection.run": "手动执行巡检",
    "inspection.retry": "重试巡检",
    "inspection.scheduled": "定时执行巡检",
    "alert_rule.create": "新建告警规则",
    "alert_rule.update": "修改告警规则",
    "alert_rule.delete": "删除告警规则",
    "alert_rule.toggle": "启停告警规则",
    "alert.ack": "确认告警",
    "user.create": "创建用户",
    "user.update": "修改用户",
    "user.password_reset": "重置用户密码",
}

def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None
 
AUDIT_RESOURCE_LABELS = {
    "auth": "认证",
    "user": "用户",
    "host": "主机",
    "group": "分组",
    "metrics": "指标",
    "inspection": "巡检",
    "alert_rule": "告警规则",
    "alert_event": "告警事件",
    "system": "系统",
}

def record_audit(
    db: Session,
    *,
    user: User | None,
    action: str,
    resource_type: str,
    resource_id: int | str | None = None,
    detail: dict | None = None,
    ip: str | None = None,
    result: str = "success",
    commit: bool = True,
) -> AuditLog:
    log = AuditLog(
        user_id=user.id if user is not None else None,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        detail=detail,
        ip=ip,
        result=result,
    )
    db.add(log)
    if commit:
        db.commit()
    return log


def list_audit_logs(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    action: str | None = None,
    resource_type: str | None = None,
    user_id: int | None = None,
    keyword: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[list[tuple[AuditLog, str | None]], int]:
    base = select(AuditLog, User.username).outerjoin(
        User, User.id == AuditLog.user_id
    )
    count_stmt = select(func.count()).select_from(AuditLog).outerjoin(
        User, User.id == AuditLog.user_id
    )

    filters = []
    if action:
        filters.append(AuditLog.action == action)
    if resource_type:
        filters.append(AuditLog.resource_type == resource_type)
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if start is not None:
        filters.append(AuditLog.created_at >= start)
    if end is not None:
        filters.append(AuditLog.created_at <= end)
    if keyword:
        pattern = f"%{keyword.strip()}%"
        filters.append(
            or_(
                AuditLog.action.ilike(pattern),
                AuditLog.resource_type.ilike(pattern),
                AuditLog.resource_id.ilike(pattern),
                AuditLog.ip.ilike(pattern),
                User.username.ilike(pattern),
            )
        )

    if filters:
        base = base.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.execute(
        base.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return [(row[0], row[1]) for row in rows], total
