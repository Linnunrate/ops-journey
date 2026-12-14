from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.host import Host
from app.models.host_group import HostGroup
from app.models.user import User
from app.schemas.group import GroupCreate, GroupNode, GroupUpdate

router = APIRouter(prefix="/groups", tags=["groups"])


def _get_group_or_404(db: Session, group_id: int) -> HostGroup:
    group = db.get(HostGroup, group_id)
    if group is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found",
        )
    return group


def _ensure_parent(
    db: Session,
    parent_id: int | None,
    group_id: int | None = None,
) -> None:
    if parent_id is None:
        return
    if group_id is not None and parent_id == group_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A group cannot be its own parent",
        )
    parent = db.get(HostGroup, parent_id)
    if parent is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Parent group not found",
        )
    if group_id is None:
        return

    current: HostGroup | None = parent
    seen: set[int] = set()
    while current is not None:
        if current.id == group_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Group hierarchy would create a cycle",
            )
        if current.id in seen:
            break
        seen.add(current.id)
        current = (
            db.get(HostGroup, current.parent_id)
            if current.parent_id is not None
            else None
        )


def _group_counts(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(Host.group_id, func.count(Host.id))
        .where(Host.group_id.is_not(None))
        .group_by(Host.group_id)
    ).all()
    return {int(group_id): int(count) for group_id, count in rows}


def _build_tree(
    db: Session,
    root_id: int | None = None,
) -> list[GroupNode]:
    counts = _group_counts(db)
    groups = list(db.scalars(select(HostGroup).order_by(HostGroup.id)))

    by_parent: dict[int | None, list[HostGroup]] = {}
    for group in groups:
        by_parent.setdefault(group.parent_id, []).append(group)

    def build(group: HostGroup, path: set[int]) -> GroupNode:
        if group.id in path:
            return GroupNode(
                id=group.id,
                name=group.name,
                parent_id=group.parent_id,
                description=group.description,
                host_count=counts.get(group.id, 0),
                children=[],
            )
        next_path = path | {group.id}
        return GroupNode(
            id=group.id,
            name=group.name,
            parent_id=group.parent_id,
            description=group.description,
            host_count=counts.get(group.id, 0),
            children=[
                build(child, next_path) for child in by_parent.get(group.id, [])
            ],
        )

    if root_id is not None:
        root = _get_group_or_404(db, root_id)
        return [build(root, set())]

    return [build(group, set()) for group in by_parent.get(None, [])]


@router.get("", response_model=list[GroupNode], summary="List group tree")
def list_groups(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[GroupNode]:
    return _build_tree(db)


@router.post(
    "",
    response_model=GroupNode,
    status_code=status.HTTP_201_CREATED,
    summary="Create group",
)
def create_group(
    payload: GroupCreate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> GroupNode:
    _ensure_parent(db, payload.parent_id)
    group = HostGroup(**payload.model_dump())
    db.add(group)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Group name already exists",
        )
    db.refresh(group)
    return GroupNode(
        id=group.id,
        name=group.name,
        parent_id=group.parent_id,
        description=group.description,
        host_count=0,
        children=[],
    )


@router.get("/{group_id}", response_model=GroupNode, summary="Get group subtree")
def get_group(
    group_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GroupNode:
    return _build_tree(db, root_id=group_id)[0]


@router.patch("/{group_id}", response_model=GroupNode, summary="Update group")
def update_group(
    group_id: int,
    payload: GroupUpdate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> GroupNode:
    group = _get_group_or_404(db, group_id)
    data = payload.model_dump(exclude_unset=True)

    if "name" in data and data["name"] is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="name cannot be null",
        )
    if "parent_id" in data:
        _ensure_parent(db, data["parent_id"], group_id=group_id)

    for key, value in data.items():
        setattr(group, key, value)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Group name already exists",
        )
    db.refresh(group)
    return _build_tree(db, root_id=group.id)[0]


@router.delete(
    "/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete group",
)
def delete_group(
    group_id: int,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Response:
    group = _get_group_or_404(db, group_id)
    host_count = db.scalar(
        select(func.count()).select_from(Host).where(Host.group_id == group_id)
    ) or 0
    child_count = db.scalar(
        select(func.count())
        .select_from(HostGroup)
        .where(HostGroup.parent_id == group_id)
    ) or 0
    if host_count or child_count:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Group still contains hosts or child groups",
        )
    db.delete(group)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
