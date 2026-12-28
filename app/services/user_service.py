from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.user import User
from app.schemas.auth import UserCreate, UserPasswordReset, UserUpdate
from app.services.audit_service import record_audit

VALID_ROLES = {"admin", "operator", "viewer"}


class UserManagementError(Exception):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.id)))


def create_user(
    db: Session,
    payload: UserCreate,
    *,
    actor: User,
    ip: str | None = None,
) -> User:
    existing = db.scalar(select(User.id).where(User.username == payload.username))
    if existing is not None:
        raise UserManagementError("用户名已存在", 409)

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    try:
        db.flush()
        record_audit(
            db,
            user=actor,
            action="user.create",
            resource_type="user",
            resource_id=user.id,
            detail={
                "username": user.username,
                "role": user.role,
                "is_active": user.is_active,
            },
            ip=ip,
            commit=False,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise UserManagementError("用户名已存在", 409) from exc
    db.refresh(user)
    return user


def update_user(
    db: Session,
    user_id: int,
    payload: UserUpdate,
    *,
    actor: User,
    ip: str | None = None,
) -> User:
    # All user mutations take locks in the same order: active admins, then target.
    # This serializes role/activation changes so the last active admin cannot be
    # removed concurrently.
    active_admins = list(
        db.scalars(
            select(User)
            .where(User.role == "admin", User.is_active.is_(True))
            .order_by(User.id)
            .with_for_update()
        )
    )
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        db.rollback()
        raise UserManagementError("用户不存在", 404)

    new_role = payload.role if payload.role is not None else target.role
    new_active = payload.is_active if payload.is_active is not None else target.is_active
    if new_role not in VALID_ROLES:
        db.rollback()
        raise UserManagementError("角色不合法", 422)

    if target.id == actor.id and (
        not new_active or (target.role == "admin" and new_role != "admin")
    ):
        db.rollback()
        raise UserManagementError("不能停用或降级当前登录账号", 409)

    was_active_admin = target.role == "admin" and target.is_active
    will_be_active_admin = new_role == "admin" and new_active
    if was_active_admin and not will_be_active_admin:
        other_active_admins = [admin for admin in active_admins if admin.id != target.id]
        if not other_active_admins:
            db.rollback()
            raise UserManagementError("至少保留一个启用中的管理员", 409)

    changes: dict = {}
    if new_role != target.role:
        changes["role"] = {"from": target.role, "to": new_role}
    if new_active != target.is_active:
        changes["is_active"] = {"from": target.is_active, "to": new_active}

    if not changes:
        db.commit()
        db.refresh(target)
        return target

    target.role = new_role
    target.is_active = new_active
    record_audit(
        db,
        user=actor,
        action="user.update",
        resource_type="user",
        resource_id=target.id,
        detail={"username": target.username, "changes": changes},
        ip=ip,
        commit=False,
    )
    db.commit()
    db.refresh(target)
    return target


def reset_password(
    db: Session,
    user_id: int,
    payload: UserPasswordReset,
    *,
    actor: User,
    ip: str | None = None,
) -> User:
    # Use the same lock order as update_user so audit foreign-key checks cannot
    # form a lock cycle with a concurrent update.
    list(
        db.scalars(
            select(User)
            .where(User.role == "admin", User.is_active.is_(True))
            .order_by(User.id)
            .with_for_update()
        )
    )
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        db.rollback()
        raise UserManagementError("用户不存在", 404)

    target.password_hash = hash_password(payload.password)
    record_audit(
        db,
        user=actor,
        action="user.password_reset",
        resource_type="user",
        resource_id=target.id,
        detail={"username": target.username},
        ip=ip,
        commit=False,
    )
    db.commit()
    db.refresh(target)
    return target
