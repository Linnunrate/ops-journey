import json

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.crypto import encrypt_secret
from app.db.session import get_db
from app.models.host import Host
from app.models.host_group import HostGroup
from app.models.user import User
from app.schemas.host import (
    HostCreate,
    HostImportResult,
    HostList,
    HostOut,
    HostUpdate,
)
from app.services.host_import import import_hosts_csv

router = APIRouter(prefix="/hosts", tags=["hosts"])


def _get_host_or_404(db: Session, host_id: int) -> Host:
    host = db.get(Host, host_id)
    if host is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Host not found",
        )
    return host


def _ensure_group_exists(db: Session, group_id: int | None) -> None:
    if group_id is not None and db.get(HostGroup, group_id) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Host group not found",
        )


def _ensure_ip_available(
    db: Session,
    ip: str,
    exclude_host_id: int | None = None,
) -> None:
    stmt = select(Host.id).where(Host.ip == ip)
    if exclude_host_id is not None:
        stmt = stmt.where(Host.id != exclude_host_id)
    if db.scalar(stmt) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="IP address already exists",
        )


@router.get("", response_model=HostList, summary="List hosts")
def list_hosts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str | None = Query(default=None, max_length=128),
    group_id: int | None = Query(default=None, ge=1),
    host_status: str | None = Query(default=None, alias="status", max_length=16),
    tag: str | None = Query(default=None, min_length=1, max_length=32),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HostList:
    filters = []
    if keyword:
        like = f"%{keyword.strip()}%"
        filters.append(or_(Host.hostname.ilike(like), Host.ip.ilike(like)))
    if group_id is not None:
        filters.append(Host.group_id == group_id)
    if host_status:
        filters.append(Host.status == host_status)
    if tag:
        filters.append(func.json_contains(Host.tags, json.dumps(tag)))

    count_stmt = select(func.count()).select_from(Host)
    list_stmt = select(Host)
    if filters:
        count_stmt = count_stmt.where(*filters)
        list_stmt = list_stmt.where(*filters)

    total = db.scalar(count_stmt) or 0
    items = list(
        db.scalars(
            list_stmt
            .order_by(Host.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return HostList(items=items, total=total, page=page, page_size=page_size)


@router.post(
    "",
    response_model=HostOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create host",
)
def create_host(
    payload: HostCreate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Host:
    _ensure_group_exists(db, payload.group_id)
    _ensure_ip_available(db, payload.ip)

    data = payload.model_dump()
    secret = data.pop("secret", None)
    host = Host(**data, status="unknown")
    if secret:
        host.secret_encrypted = encrypt_secret(secret)
    db.add(host)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="IP address already exists",
        )
    db.refresh(host)
    return host


@router.post(
    "/import",
    response_model=HostImportResult,
    summary="Import hosts from CSV",
)
async def import_hosts(
    file: UploadFile = File(...),
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> HostImportResult:
    raw = await file.read()
    if len(raw) > 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="CSV 文件不能超过 1MB",
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CSV 必须是 UTF-8 编码",
        )

    result = import_hosts_csv(db, text)
    if result.errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=result.model_dump(),
        )
    return result


@router.get("/{host_id}", response_model=HostOut, summary="Get host")
def get_host(
    host_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Host:
    return _get_host_or_404(db, host_id)


@router.patch("/{host_id}", response_model=HostOut, summary="Update host")
def update_host(
    host_id: int,
    payload: HostUpdate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Host:
    host = _get_host_or_404(db, host_id)
    data = payload.model_dump(exclude_unset=True)
    secret = data.pop("secret", None)

    for field in ("hostname", "ip", "ssh_port", "username", "auth_type"):
        if field in data and data[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{field} cannot be null",
            )

    if "group_id" in data:
        _ensure_group_exists(db, data["group_id"])
    if "ip" in data and data["ip"] != host.ip:
        _ensure_ip_available(db, data["ip"], exclude_host_id=host.id)

    for key, value in data.items():
        setattr(host, key, value)

    if secret is not None:
        host.secret_encrypted = encrypt_secret(secret) if secret else None

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="IP address already exists",
        )
    db.refresh(host)
    return host


@router.delete(
    "/{host_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete host",
)
def delete_host(
    host_id: int,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Response:
    host = _get_host_or_404(db, host_id)
    db.delete(host)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
