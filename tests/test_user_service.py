import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.security import hash_password, verify_password
from app.models.audit import AuditLog
from app.models.user import User
from app.schemas.auth import UserCreate, UserPasswordReset, UserUpdate
from app.services.user_service import (
    UserManagementError,
    create_user,
    reset_password,
    toggle_user,
    update_user,
)


def _get_user(db, username: str) -> User:
    user = db.scalar(select(User).where(User.username == username))
    assert user is not None
    return user


def _audit_logs(db) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).order_by(AuditLog.id)))


def _other_session(db):
    return sessionmaker(
        bind=db.get_bind(),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )()


def test_create_user_hashes_password_and_audits_once(db):
    admin = _get_user(db, "admin")
    password = "new-pass-123"

    created = create_user(
        db,
        UserCreate(username="new.operator", password=password, role="operator"),
        actor=admin,
        ip="192.168.152.88",
    )

    assert created.id is not None
    assert created.username == "new.operator"
    assert created.role == "operator"
    assert created.is_active is True
    assert created.password_hash != password
    assert verify_password(password, created.password_hash)

    logs = _audit_logs(db)
    assert len(logs) == 1
    log = logs[0]
    assert log.user_id == admin.id
    assert log.action == "user.create"
    assert log.resource_type == "user"
    assert log.resource_id == str(created.id)
    assert log.ip == "192.168.152.88"
    assert log.detail == {
        "username": "new.operator",
        "role": "operator",
        "is_active": True,
    }
    assert password not in str(log.detail)
    assert created.password_hash not in str(log.detail)


def test_create_user_rejects_duplicate_without_audit(db):
    admin = _get_user(db, "admin")

    with pytest.raises(UserManagementError) as exc:
        create_user(
            db,
            UserCreate(username="viewer", password="another-pass", role="viewer"),
            actor=admin,
            ip="127.0.0.1",
        )

    assert exc.value.status_code == 409
    assert exc.value.message == "用户名已存在"
    assert _audit_logs(db) == []
    assert len(list(db.scalars(select(User)))) == 3


def test_update_user_applies_partial_changes_and_audits_before_after(db):
    admin = _get_user(db, "admin")
    viewer = _get_user(db, "viewer")

    updated = update_user(
        db,
        viewer.id,
        UserUpdate(role="operator"),
        actor=admin,
        ip="10.0.0.4",
    )
    assert updated.role == "operator"
    assert updated.is_active is True

    updated = update_user(
        db,
        viewer.id,
        UserUpdate(is_active=False),
        actor=admin,
        ip="10.0.0.4",
    )
    assert updated.role == "operator"
    assert updated.is_active is False

    logs = _audit_logs(db)
    assert len(logs) == 2
    assert [log.action for log in logs] == ["user.update", "user.update"]
    assert logs[0].resource_id == str(viewer.id)
    assert logs[0].detail == {
        "username": "viewer",
        "changes": {"role": {"from": "viewer", "to": "operator"}},
    }
    assert logs[0].ip == "10.0.0.4"
    assert logs[1].detail == {
        "username": "viewer",
        "changes": {"is_active": {"from": True, "to": False}},
    }


def test_update_user_noop_does_not_audit(db):
    admin = _get_user(db, "admin")
    viewer = _get_user(db, "viewer")

    result = update_user(
        db,
        viewer.id,
        UserUpdate(role="viewer"),
        actor=admin,
    )

    assert result.role == "viewer"
    assert result.is_active is True
    assert _audit_logs(db) == []


def test_update_user_reads_fresh_state_after_concurrent_change(db):
    admin = _get_user(db, "admin")
    viewer = _get_user(db, "viewer")
    assert viewer.is_active is True

    with _other_session(db) as other:
        concurrently_updated = other.get(User, viewer.id)
        assert concurrently_updated is not None
        concurrently_updated.is_active = False
        other.commit()

    updated = update_user(
        db,
        viewer.id,
        UserUpdate(is_active=False),
        actor=admin,
    )

    assert updated.is_active is False
    assert _audit_logs(db) == []


def test_toggle_user_uses_locked_state_and_audits_fresh_transition(db):
    admin = _get_user(db, "admin")
    viewer = _get_user(db, "viewer")
    assert viewer.is_active is True

    with _other_session(db) as other:
        concurrently_updated = other.get(User, viewer.id)
        assert concurrently_updated is not None
        concurrently_updated.is_active = False
        other.commit()

    toggled = toggle_user(db, viewer.id, actor=admin)

    assert toggled.is_active is True
    logs = _audit_logs(db)
    assert len(logs) == 1
    assert logs[0].detail == {
        "username": "viewer",
        "changes": {"is_active": {"from": False, "to": True}},
    }


def test_user_management_missing_user_returns_404(db):
    admin = _get_user(db, "admin")

    with pytest.raises(UserManagementError) as update_exc:
        update_user(db, 999999, UserUpdate(is_active=False), actor=admin)
    assert update_exc.value.status_code == 404
    assert update_exc.value.message == "用户不存在"

    with pytest.raises(UserManagementError) as reset_exc:
        reset_password(
            db,
            999999,
            UserPasswordReset(password="reset-pass-123"),
            actor=admin,
        )
    assert reset_exc.value.status_code == 404
    assert reset_exc.value.message == "用户不存在"


@pytest.mark.parametrize(
    "payload",
    [
        UserUpdate(role="viewer"),
        UserUpdate(role="operator"),
        UserUpdate(is_active=False),
        UserUpdate(role="viewer", is_active=False),
    ],
)
def test_admin_cannot_disable_or_demote_self(db, payload):
    admin = _get_user(db, "admin")

    with pytest.raises(UserManagementError) as exc:
        update_user(db, admin.id, payload, actor=admin)

    assert exc.value.status_code == 409
    assert exc.value.message == "不能停用或降级当前登录账号"
    current = _get_user(db, "admin")
    assert current.role == "admin"
    assert current.is_active is True
    assert _audit_logs(db) == []


def test_revoked_actor_cannot_create_update_or_reset(db):
    second = User(
        username="second.admin",
        password_hash=hash_password("second-pass-123"),
        role="admin",
        is_active=True,
    )
    db.add(second)
    db.commit()
    db.refresh(second)

    # Defensive guard: simulate a caller whose own admin rights were already
    # revoked out-of-band; target is now the only active administrator.
    second.role = "viewer"
    db.commit()
    target = _get_user(db, "admin")
    viewer = _get_user(db, "viewer")
    viewer_id = viewer.id
    operations = (
        lambda: update_user(db, target.id, UserUpdate(is_active=False), actor=second),
        lambda: reset_password(
            db,
            viewer_id,
            UserPasswordReset(password="changed-pass-789"),
            actor=second,
        ),
        lambda: create_user(
            db,
            UserCreate(username="revoked-actor-user", password="new-pass-789"),
            actor=second,
        ),
    )

    for operation in operations:
        with pytest.raises(UserManagementError) as exc:
            operation()
        assert exc.value.status_code == 403
        assert exc.value.message == "只有启用中的管理员可以执行此操作"

    current = _get_user(db, "admin")
    assert current.is_active is True
    assert current.role == "admin"
    viewer = _get_user(db, "viewer")
    assert viewer.role == "viewer"
    assert verify_password("viewer12345", viewer.password_hash)
    assert len(list(db.scalars(select(User)))) == 4
    assert _audit_logs(db) == []


def test_reset_password_uses_new_hash_and_audits_without_secret(db):
    admin = _get_user(db, "admin")
    viewer = _get_user(db, "viewer")
    old_hash = viewer.password_hash
    new_password = "reset-pass-456"

    updated = reset_password(
        db,
        viewer.id,
        UserPasswordReset(password=new_password),
        actor=admin,
        ip="10.0.0.9",
    )

    assert updated.password_hash != old_hash
    assert not verify_password("viewer12345", updated.password_hash)
    assert verify_password(new_password, updated.password_hash)
    logs = _audit_logs(db)
    assert len(logs) == 1
    log = logs[0]
    assert log.user_id == admin.id
    assert log.action == "user.password_reset"
    assert log.resource_type == "user"
    assert log.resource_id == str(viewer.id)
    assert log.ip == "10.0.0.9"
    assert log.detail == {"username": "viewer"}
    assert new_password not in str(log.detail)
    assert updated.password_hash not in str(log.detail)


def test_user_management_payload_validation():
    with pytest.raises(ValidationError):
        UserUpdate()

    for password in ("short", "x" * 73):
        with pytest.raises(ValidationError):
            UserPasswordReset(password=password)

    valid = UserPasswordReset(password="x" * 72)
    assert valid.password == "x" * 72
