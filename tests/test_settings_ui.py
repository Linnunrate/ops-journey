import json

from sqlalchemy import select

from app.core.config import settings
from app.core.security import verify_password
from app.models.audit import AuditLog
from app.models.user import User
from app.web import settings_routes

ADMIN = ("admin", "admin123456")
VIEWER = ("viewer", "viewer12345")
OPERATOR = ("operator", "operator12345")


def _login_ui(client, account=ADMIN):
    response = client.post(
        "/login",
        data={"username": account[0], "password": account[1]},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text


def _logout(client):
    response = client.post("/logout", follow_redirects=False)
    assert response.status_code == 303


def _users_by_name(db):
    db.rollback()
    return {user.username: user for user in db.scalars(select(User))}


def _audit_rows(db, action):
    db.rollback()
    return list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.action == action)
            .order_by(AuditLog.id)
        )
    )


def test_settings_access_control_and_navigation(client, db):
    users = _users_by_name(db)
    admin_id = users["admin"].id
    operator_id = users["operator"].id
    viewer_id = users["viewer"].id

    for path in (
        "/settings",
        "/settings/users/new",
        f"/settings/users/{viewer_id}/reset-password",
    ):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    response = client.post(
        f"/settings/users/{viewer_id}/toggle",
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/login"

    _login_ui(client, OPERATOR)
    for path in (
        "/settings",
        "/settings/users/new",
        f"/settings/users/{viewer_id}/reset-password",
    ):
        response = client.get(path)
        assert response.status_code == 403
        assert "只有管理员可以访问系统设置" in response.text

    forbidden_posts = (
        ("/settings/users/new", {"username": "blocked", "password": "blocked-pass-123"}),
        (f"/settings/users/{operator_id}/role", {"role": "viewer"}),
        (f"/settings/users/{viewer_id}/toggle", {}),
        (
            f"/settings/users/{viewer_id}/reset-password",
            {"password": "blocked-pass-123", "confirm_password": "blocked-pass-123"},
        ),
    )
    for path, data in forbidden_posts:
        assert client.post(path, data=data).status_code == 403

    users = _users_by_name(db)
    assert "blocked" not in users
    assert users["operator"].role == "operator"
    assert verify_password(OPERATOR[1], users["operator"].password_hash)
    assert verify_password(VIEWER[1], users["viewer"].password_hash)
    for action in ("user.create", "user.update", "user.password_reset"):
        assert _audit_rows(db, action) == []

    assets = client.get("/assets")
    assert assets.status_code == 200
    assert 'href="/settings"' not in assets.text
    assert "后续版本" not in assets.text
    _logout(client)

    _login_ui(client, VIEWER)
    assert client.get("/settings").status_code == 403
    _logout(client)

    _login_ui(client)
    page = client.get("/settings")
    assert page.status_code == 200
    assert "系统设置" in page.text
    assert "系统状态" in page.text
    assert "用户管理" in page.text
    for username in ("admin", "operator", "viewer"):
        assert username in page.text
    assert "当前账号" in page.text
    assert 'href="/settings"' in page.text
    assert "后续版本" not in page.text
    assert 'aria-label="admin 的角色"' not in page.text
    assert f'action="/settings/users/{admin_id}/toggle"' not in page.text
    assert f'action="/settings/users/{operator_id}/toggle"' in page.text
    assert f'action="/settings/users/{viewer_id}/toggle"' in page.text
    assert f'href="/settings/users/{admin_id}/reset-password"' in page.text
    assert _users_by_name(db)["admin"].role == "admin"


def test_settings_status_is_read_only_and_redacts_webhooks(client, monkeypatch):
    monkeypatch.setattr(settings, "app_version", "9.9.9-test")
    monkeypatch.setattr(settings, "access_token_expire_minutes", 90)
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    monkeypatch.setattr(settings_routes, "_scheduler_is_running", lambda: True)
    monkeypatch.setattr(
        settings,
        "dingtalk_webhook",
        "https://oapi.dingtalk.com/robot/send?access_token=SECRET-DINGTALK-TOKEN",
    )
    monkeypatch.setattr(
        settings,
        "wecom_webhook",
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=SECRET-WECOM-KEY",
    )

    _login_ui(client)
    page = client.get("/settings")
    assert page.status_code == 200
    assert "只读" in page.text
    assert "9.9.9-test" in page.text
    assert "运行中" in page.text
    assert "后台任务已启动" in page.text
    assert "90 分钟" in page.text
    assert page.text.count("已配置") == 2
    assert "钉钉通知" in page.text
    assert "企业微信通知" in page.text
    assert "SECRET-DINGTALK-TOKEN" not in page.text
    assert "SECRET-WECOM-KEY" not in page.text
    assert "oapi.dingtalk.com" not in page.text
    assert "qyapi.weixin.qq.com" not in page.text

    monkeypatch.setattr(settings, "access_token_expire_minutes", 1440)
    monkeypatch.setattr(settings, "scheduler_enabled", False)
    monkeypatch.setattr(settings_routes, "_scheduler_is_running", lambda: False)
    monkeypatch.setattr(settings, "dingtalk_webhook", "")
    monkeypatch.setattr(settings, "wecom_webhook", "")
    page = client.get("/settings")
    assert page.status_code == 200
    assert "未运行" in page.text
    assert "调度器开关未启用" in page.text
    assert "24 小时" in page.text
    assert page.text.count("未配置") == 2


def test_settings_create_user_validation_audit_and_duplicate(client, db):
    users = _users_by_name(db)
    admin_id = users["admin"].id

    _login_ui(client)
    bad_username = client.post(
        "/settings/users/new",
        data={"username": "x", "password": "valid-pass-123", "role": "viewer"},
    )
    assert bad_username.status_code == 400
    assert "用户名需为 3–64 位" in bad_username.text

    bad_password = client.post(
        "/settings/users/new",
        data={"username": "ui-bad-pass", "password": "short7", "role": "viewer"},
    )
    assert bad_password.status_code == 400
    assert "密码长度必须为 8–72 个字符。" in bad_password.text
    assert 'value="ui-bad-pass"' in bad_password.text
    assert 'value="short7"' not in bad_password.text

    bad_role = client.post(
        "/settings/users/new",
        data={"username": "ui-bad-role", "password": "valid-pass-123", "role": "owner"},
    )
    assert bad_role.status_code == 400
    assert "角色不合法。" in bad_role.text
    assert not _audit_rows(db, "user.create")
    assert "ui-bad-pass" not in _users_by_name(db)
    assert "ui-bad-role" not in _users_by_name(db)

    password = "ui-created-pass-123"
    created = client.post(
        "/settings/users/new",
        data={"username": "ui-created", "password": password, "role": "operator"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert created.headers["location"] == "/settings?msg=created"
    page = client.get(created.headers["location"])
    assert page.status_code == 200
    assert "用户已创建。" in page.text
    assert "ui-created" in page.text
    assert password not in page.text

    created_user = _users_by_name(db)["ui-created"]
    assert created_user.role == "operator"
    assert created_user.is_active is True
    assert verify_password(password, created_user.password_hash)
    logs = _audit_rows(db, "user.create")
    assert len(logs) == 1
    log = logs[0]
    assert log.user_id == admin_id
    assert log.resource_type == "user"
    assert log.resource_id == str(created_user.id)
    assert log.result == "success"
    assert log.ip
    assert log.detail == {"username": "ui-created", "role": "operator", "is_active": True}
    assert password not in json.dumps(log.detail, ensure_ascii=False)

    duplicate = client.post(
        "/settings/users/new",
        data={"username": "ui-created", "password": "another-pass-123", "role": "viewer"},
    )
    assert duplicate.status_code == 400
    assert "用户名已存在" in duplicate.text
    assert len(_audit_rows(db, "user.create")) == 1
    assert sum(1 for user in _users_by_name(db).values() if user.username == "ui-created") == 1


def test_settings_role_change_audit_validation_and_self_protection(client, db):
    users = _users_by_name(db)
    admin_id = users["admin"].id
    operator_id = users["operator"].id
    original_hash = users["admin"].password_hash

    _login_ui(client)
    response = client.post(
        f"/settings/users/{operator_id}/role",
        data={"role": "viewer"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/settings?msg=role_updated"
    page = client.get(response.headers["location"])
    assert page.status_code == 200
    assert "用户角色已保存。" in page.text

    users = _users_by_name(db)
    assert users["operator"].role == "viewer"
    assert users["operator"].is_active is True
    logs = _audit_rows(db, "user.update")
    assert len(logs) == 1
    log = logs[0]
    assert log.user_id == admin_id
    assert log.resource_type == "user"
    assert log.resource_id == str(operator_id)
    assert log.detail == {
        "username": "operator",
        "changes": {"role": {"from": "operator", "to": "viewer"}},
    }

    audit_page = client.get("/audit")
    assert audit_page.status_code == 200
    assert "修改用户" in audit_page.text
    assert "operator" in audit_page.text

    invalid_role = client.post(
        f"/settings/users/{operator_id}/role",
        data={"role": "owner"},
    )
    assert invalid_role.status_code == 400
    assert "角色不合法。" in invalid_role.text
    assert _users_by_name(db)["operator"].role == "viewer"
    assert len(_audit_rows(db, "user.update")) == 1

    self_demote = client.post(
        f"/settings/users/{admin_id}/role",
        data={"role": "viewer"},
    )
    assert self_demote.status_code == 400
    assert "不能停用或降级当前登录账号" in self_demote.text

    self_disable = client.post(f"/settings/users/{admin_id}/toggle", data={})
    assert self_disable.status_code == 400
    assert "不能停用或降级当前登录账号" in self_disable.text

    users = _users_by_name(db)
    assert users["admin"].role == "admin"
    assert users["admin"].is_active is True
    assert users["admin"].password_hash == original_hash
    assert len(_audit_rows(db, "user.update")) == 1

    missing_role = client.post("/settings/users/999999/role", data={"role": "viewer"})
    assert missing_role.status_code == 404
    assert "用户不存在" in missing_role.text
    missing_toggle = client.post("/settings/users/999999/toggle", data={})
    assert missing_toggle.status_code == 404
    assert "用户不存在" in missing_toggle.text


def test_settings_toggle_user_and_audit(client, db):
    viewer_id = _users_by_name(db)["viewer"].id
    _login_ui(client)

    disabled = client.post(
        f"/settings/users/{viewer_id}/toggle",
        follow_redirects=False,
    )
    assert disabled.status_code == 303
    assert disabled.headers["location"] == "/settings?msg=disabled"
    page = client.get(disabled.headers["location"])
    assert page.status_code == 200
    assert "用户已停用。" in page.text
    assert _users_by_name(db)["viewer"].is_active is False

    logs = _audit_rows(db, "user.update")
    assert len(logs) == 1
    assert logs[0].detail == {
        "username": "viewer",
        "changes": {"is_active": {"from": True, "to": False}},
    }

    enabled = client.post(
        f"/settings/users/{viewer_id}/toggle",
        follow_redirects=False,
    )
    assert enabled.status_code == 303
    assert enabled.headers["location"] == "/settings?msg=enabled"
    page = client.get(enabled.headers["location"])
    assert page.status_code == 200
    assert "用户已启用。" in page.text
    assert _users_by_name(db)["viewer"].is_active is True

    logs = _audit_rows(db, "user.update")
    assert len(logs) == 2
    assert logs[1].detail == {
        "username": "viewer",
        "changes": {"is_active": {"from": False, "to": True}},
    }


def test_settings_reset_password_flow_validation_and_audit(client, db):
    viewer = _users_by_name(db)["viewer"]
    viewer_id = viewer.id
    admin_id = _users_by_name(db)["admin"].id
    old_hash = viewer.password_hash

    _login_ui(client)
    page = client.get(f"/settings/users/{viewer_id}/reset-password")
    assert page.status_code == 200
    assert "重置密码" in page.text
    assert "viewer" in page.text
    assert "访问令牌在过期前仍有效" in page.text
    assert f'action="/settings/users/{viewer_id}/reset-password"' in page.text

    mismatch_password = "new-ui-pass-123"
    mismatch = client.post(
        f"/settings/users/{viewer_id}/reset-password",
        data={
            "password": mismatch_password,
            "confirm_password": "different-pass-456",
        },
    )
    assert mismatch.status_code == 400
    assert "两次输入的密码不一致。" in mismatch.text
    assert mismatch_password not in mismatch.text
    assert "different-pass-456" not in mismatch.text

    short_password = "short7"
    short = client.post(
        f"/settings/users/{viewer_id}/reset-password",
        data={"password": short_password, "confirm_password": short_password},
    )
    assert short.status_code == 400
    assert "密码长度必须为 8–72 个字符。" in short.text
    assert short_password not in short.text

    assert _users_by_name(db)["viewer"].password_hash == old_hash
    assert not _audit_rows(db, "user.password_reset")

    new_password = "new-ui-pass-123"
    reset = client.post(
        f"/settings/users/{viewer_id}/reset-password",
        data={"password": new_password, "confirm_password": new_password},
        follow_redirects=False,
    )
    assert reset.status_code == 303
    assert reset.headers["location"] == "/settings?msg=password_reset"
    page = client.get(reset.headers["location"])
    assert page.status_code == 200
    assert "密码已重置，新密码已生效。" in page.text
    assert new_password not in page.text

    viewer = _users_by_name(db)["viewer"]
    assert viewer.password_hash != old_hash
    assert not verify_password(VIEWER[1], viewer.password_hash)
    assert verify_password(new_password, viewer.password_hash)

    logs = _audit_rows(db, "user.password_reset")
    assert len(logs) == 1
    log = logs[0]
    assert log.user_id == admin_id
    assert log.resource_type == "user"
    assert log.resource_id == str(viewer_id)
    assert log.detail == {"username": "viewer"}
    assert new_password not in json.dumps(log.detail, ensure_ascii=False)

    audit_page = client.get("/audit")
    assert audit_page.status_code == 200
    assert "重置用户密码" in audit_page.text

    missing = client.get("/settings/users/999999/reset-password")
    assert missing.status_code == 404
    assert "用户不存在" in missing.text

    _logout(client)
    _login_ui(client, ("viewer", new_password))
    assets = client.get("/assets")
    assert assets.status_code == 200
    assert "viewer" in assets.text
