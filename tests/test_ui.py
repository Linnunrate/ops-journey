import csv
import io
import re

from sqlalchemy import select

from app.models.host import Host
from app.models.host_group import HostGroup

ADMIN = ("admin", "admin123456")
OPERATOR = ("operator", "operator12345")
VIEWER = ("viewer", "viewer12345")


def _login_ui(client, who=ADMIN):
    username, password = who
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/assets"
    return response


def _csv_bytes(rows, header="hostname,ip,ssh_port,username,auth_type,group,tags,remark"):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header.split(","))
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def test_login_flow_and_redirects(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "运维管理平台" in response.text

    bad = client.post(
        "/login",
        data={"username": "admin", "password": "wrong"},
        follow_redirects=False,
    )
    assert bad.status_code == 401
    assert "用户名或密码错误" in bad.text

    unauth = client.get("/assets", follow_redirects=False)
    assert unauth.status_code == 303
    assert unauth.headers["location"] == "/login"

    _login_ui(client)
    assert client.get("/", follow_redirects=False).headers["location"] == "/assets"
    assert client.get("/assets", follow_redirects=False).status_code == 200

    logout = client.post("/logout", follow_redirects=False)
    assert logout.status_code == 303
    assert client.get("/assets", follow_redirects=False).status_code == 303


def test_viewer_ui_is_read_only(client):
    _login_ui(client, VIEWER)

    page = client.get("/assets")
    assert page.status_code == 200
    assert "只读角色" in page.text
    assert "新增主机" not in page.text

    assert client.get("/assets/new").status_code == 403
    assert client.get("/assets/import").status_code == 403
    assert (
        client.post(
            "/assets/new",
            data={"hostname": "x", "ip": "10.0.0.9", "username": "devops"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/assets/import",
            files={"file": ("hosts.csv", _csv_bytes([]), "text/csv")},
        ).status_code
        == 403
    )


def test_operator_can_open_write_forms(client):
    _login_ui(client, OPERATOR)
    assert client.get("/assets/new").status_code == 200
    assert client.get("/assets/import").status_code == 200


def test_admin_host_crud_pages(client, db):
    _login_ui(client)

    new_page = client.get("/assets/new")
    assert new_page.status_code == 200
    assert "新增主机" in new_page.text

    created = client.post(
        "/assets/new",
        data={
            "hostname": "web-01",
            "ip": "192.168.152.101",
            "ssh_port": "22",
            "username": "devops",
            "auth_type": "password",
            "group_id": "",
            "tags": "web, prod",
            "remark": "第一台",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    location = created.headers["location"]
    match = re.fullmatch(r"/assets/(\d+)", location)
    assert match, location
    host_id = int(match.group(1))

    detail = client.get(location)
    assert detail.status_code == 200
    assert "web-01" in detail.text
    assert "192.168.152.101" in detail.text
    assert "prod" in detail.text
    assert "第一台" in detail.text

    edit_page = client.get(f"/assets/{host_id}/edit")
    assert edit_page.status_code == 200
    assert "编辑主机" in edit_page.text

    updated = client.post(
        f"/assets/{host_id}/edit",
        data={
            "hostname": "web-02",
            "ip": "192.168.152.102",
            "ssh_port": "2222",
            "username": "ops",
            "auth_type": "key",
            "group_id": "",
            "tags": "core",
            "remark": "",
        },
        follow_redirects=False,
    )
    assert updated.status_code == 303
    detail = client.get(f"/assets/{host_id}")
    assert "web-02" in detail.text
    assert "2222" in detail.text

    deleted = client.post(f"/assets/{host_id}/delete", follow_redirects=False)
    assert deleted.status_code == 303
    assert deleted.headers["location"] == "/assets"
    assert client.get(f"/assets/{host_id}").status_code == 404
    db.expire_all()
    assert db.scalar(select(Host.id)) is None


def test_create_duplicate_ip_shows_error(client, db):
    _login_ui(client)
    data = {
        "hostname": "web-01",
        "ip": "192.168.152.101",
        "ssh_port": "22",
        "username": "devops",
        "auth_type": "password",
        "group_id": "",
        "tags": "",
        "remark": "",
    }
    first = client.post("/assets/new", data=data, follow_redirects=False)
    assert first.status_code == 303

    second = client.post(
        "/assets/new", data={**data, "hostname": "web-02"}, follow_redirects=False
    )
    assert second.status_code == 400
    assert "IP 已存在" in second.text
    db.expire_all()
    assert len(list(db.scalars(select(Host)))) == 1


def test_assets_filters_and_pagination(client, db):
    group = HostGroup(name="web")
    db.add(group)
    db.flush()
    db.add_all(
        [
            Host(
                hostname=f"web-{i:02d}",
                ip=f"10.0.0.{i}",
                username="devops",
                group_id=group.id,
                tags=["prod"] if i % 2 else ["test"],
                status="online" if i == 1 else "unknown",
            )
            for i in range(1, 13)
        ]
    )
    db.add(Host(hostname="db-01", ip="10.0.1.1", username="devops", status="offline"))
    db.commit()
    _login_ui(client)

    page = client.get("/assets")
    assert page.status_code == 200
    assert "共 13 台主机" in page.text
    assert "第 1 / 2 页" in page.text
    assert "web-01" not in page.text  # 按 id 倒序，第 1 页只显示最新 10 条

    page2 = client.get("/assets?page=2")
    assert "web-01" in page2.text
    assert "第 2 / 2 页" in page2.text

    searched = client.get("/assets?q=db-01")
    assert "db-01" in searched.text
    assert "web-01" not in searched.text

    filtered = client.get(f"/assets?group_id={group.id}&status=online")
    assert "web-01" in filtered.text
    assert "web-02" not in filtered.text


def test_import_page_success_and_failure(client, db):
    _login_ui(client)

    ok = client.post(
        "/assets/import",
        files={
            "file": (
                "hosts.csv",
                _csv_bytes(
                    [
                        ["web-01", "192.168.152.101", "22", "devops", "password", "web", "web,prod", ""],
                        ["db-01", "192.168.152.102", "22", "devops", "key", "db", "db", ""],
                    ]
                ),
                "text/csv",
            )
        },
    )
    assert ok.status_code == 200
    assert "导入成功" in ok.text
    assert "写入 2 / 2 行" in ok.text
    db.expire_all()
    assert len(list(db.scalars(select(Host)))) == 2
    assert {g.name for g in db.scalars(select(HostGroup))} == {"web", "db"}

    bad = client.post(
        "/assets/import",
        files={
            "file": (
                "bad.csv",
                _csv_bytes(
                    [
                        ["bad-01", "not-an-ip", "22", "devops", "password", "", "", ""],
                        ["", "192.168.152.109", "22", "devops", "password", "", "", ""],
                    ]
                ),
                "text/csv",
            )
        },
    )
    assert bad.status_code == 200
    assert "导入失败" in bad.text
    assert "IP 地址格式不正确" in bad.text
    assert "主机名不能为空" in bad.text
    db.expire_all()
    assert len(list(db.scalars(select(Host)))) == 2

    non_utf8 = client.post(
        "/assets/import",
        files={"file": ("bad.csv", b"\xff\xfe\x00", "text/csv")},
    )
    assert non_utf8.status_code == 200
    assert "UTF-8" in non_utf8.text


def test_missing_host_returns_404_page(client):
    _login_ui(client)
    response = client.get("/assets/99999")
    assert response.status_code == 404
    assert "主机不存在" in response.text


def test_invalid_form_values_show_chinese_errors(client, db):
    _login_ui(client)
    data = {
        "hostname": "web-01",
        "ip": "192.168.152.101",
        "ssh_port": "abc",
        "username": "devops",
        "auth_type": "password",
        "group_id": "",
        "tags": "",
        "remark": "",
    }
    bad_port = client.post("/assets/new", data=data, follow_redirects=False)
    assert bad_port.status_code == 400
    assert "SSH 端口必须是 1-65535 的整数" in bad_port.text

    bad_group = client.post(
        "/assets/new",
        data={**data, "ssh_port": "22", "group_id": "abc"},
        follow_redirects=False,
    )
    assert bad_group.status_code == 400
    assert "分组 ID 不合法" in bad_group.text
    db.expire_all()
    assert db.scalar(select(Host.id)) is None


def test_edit_rejects_duplicate_ip(client, db):
    _login_ui(client)
    first = client.post(
        "/assets/new",
        data={
            "hostname": "web-01",
            "ip": "192.168.152.101",
            "ssh_port": "22",
            "username": "devops",
            "auth_type": "password",
            "group_id": "",
            "tags": "",
            "remark": "",
        },
        follow_redirects=False,
    )
    second = client.post(
        "/assets/new",
        data={
            "hostname": "web-02",
            "ip": "192.168.152.102",
            "ssh_port": "22",
            "username": "devops",
            "auth_type": "password",
            "group_id": "",
            "tags": "",
            "remark": "",
        },
        follow_redirects=False,
    )
    assert first.status_code == 303 and second.status_code == 303
    host2_id = int(second.headers["location"].rsplit("/", 1)[1])

    response = client.post(
        f"/assets/{host2_id}/edit",
        data={
            "hostname": "web-02",
            "ip": "192.168.152.101",
            "ssh_port": "22",
            "username": "devops",
            "auth_type": "password",
            "group_id": "",
            "tags": "",
            "remark": "",
        },
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert "IP 已存在" in response.text
    db.expire_all()
    host2 = db.get(Host, host2_id)
    assert host2.ip == "192.168.152.102"

def test_metrics_page_permissions(client, db):
    host = Host(
        hostname="metrics-01",
        ip="10.0.0.50",
        username="devops",
        auth_type="key",
        status="online",
    )
    db.add(host)
    db.commit()
    db.refresh(host)

    _login_ui(client, VIEWER)
    page = client.get(f"/metrics?host_id={host.id}")
    assert page.status_code == 200
    assert "metrics-01" in page.text
    assert "立即采集" not in page.text
    assert "清理 7 天前指标" not in page.text
    assert client.post(f"/assets/{host.id}/collect").status_code == 403
    assert client.post("/metrics/cleanup").status_code == 403

    client.post("/logout")
    _login_ui(client)
    page = client.get(f"/metrics?host_id={host.id}")
    assert page.status_code == 200
    assert "立即采集" in page.text
    assert "清理 7 天前指标" in page.text
