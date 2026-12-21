from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.db.session import get_db
from app.models.user import User
from app.schemas.audit import AuditLogList, AuditLogOut
from app.services.audit_service import list_audit_logs

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=AuditLogList, summary="List audit logs")
def list_audit(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    action: str | None = Query(default=None, max_length=64),
    resource_type: str | None = Query(default=None, max_length=32),
    user_id: int | None = Query(default=None, ge=1),
    keyword: str | None = Query(default=None, max_length=128),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> AuditLogList:
    rows, total = list_audit_logs(
        db,
        page=page,
        page_size=page_size,
        action=action or None,
        resource_type=resource_type or None,
        user_id=user_id,
        keyword=keyword or None,
        start=start,
        end=end,
    )
    items = [
        AuditLogOut(
            id=log.id,
            user_id=log.user_id,
            username=username,
            action=log.action,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            detail=log.detail,
            ip=log.ip,
            result=log.result,
            created_at=log.created_at,
        )
        for log, username in rows
    ]
    return AuditLogList(items=items, total=total, page=page, page_size=page_size)
