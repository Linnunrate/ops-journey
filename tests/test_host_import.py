from sqlalchemy import select

from app.models.host import Host
from app.models.host_group import HostGroup
from app.services.host_import import import_hosts_csv

HEADER = "hostname,ip,ssh_port,username,auth_type,group,tags,remark\n"


def test_import_valid_csv_creates_hosts_and_groups(db):
    text = HEADER + (
        "web-01,192.168.152.101,22,devops,password,web,\"web,prod\",Web 服务器\n"
        "db-01,192.168.152.102,22,devops,key,db,\"db,prod\",数据库\n"
    )
    result = import_hosts_csv(db, text)

    assert result.imported == 2
    assert result.total == 2
    assert result.errors == []

    hosts = list(db.scalars(select(Host).order_by(Host.id)))
    assert [h.hostname for h in hosts] == ["web-01", "db-01"]
    assert [h.ip for h in hosts] == ["192.168.152.101", "192.168.152.102"]
    assert hosts[0].tags == ["web", "prod"]
    assert hosts[0].status == "unknown"
    assert hosts[0].remark == "Web 服务器"

    groups = {g.name: g for g in db.scalars(select(HostGroup))}
    assert set(groups) == {"web", "db"}
    assert hosts[0].group_id == groups["web"].id
    assert hosts[1].auth_type == "key"


def test_import_rejects_whole_batch_on_any_error(db):
    text = HEADER + (
        "ok-01,192.168.152.101,22,devops,password,new-group,prod,ok\n"
        "bad-01,not-an-ip,22,devops,password,,,\n"
        ",192.168.152.102,22,devops,password,,,\n"
        "dup-01,192.168.152.103,22,devops,password,,,\n"
        "dup-02,192.168.152.103,22,devops,password,,,\n"
        "port-01,192.168.152.104,70000,devops,password,,,\n"
    )
    result = import_hosts_csv(db, text)

    assert result.imported == 0
    assert result.total == 6
    assert db.scalar(select(Host.id)) is None
    assert db.scalar(select(HostGroup.id)) is None

    reasons = {(e.row, e.field, e.message) for e in result.errors}
    assert (3, "ip", "IP 地址格式不正确") in reasons
    assert (4, "hostname", "主机名不能为空") in reasons
    assert (6, "ip", "文件内 IP 重复") in reasons
    assert (7, "ssh_port", "SSH 端口必须是 1-65535 的整数") in reasons


def test_import_rejects_existing_ip(db):
    db.add(Host(hostname="old", ip="192.168.152.101", username="devops"))
    db.commit()
    result = import_hosts_csv(
        db,
        HEADER + "new-01,192.168.152.101,22,devops,password,,,\n",
    )
    assert result.imported == 0
    assert any(e.message == "IP 已存在" for e in result.errors)


def test_import_missing_required_column(db):
    result = import_hosts_csv(db, "hostname,ip\nweb-01,192.168.152.101\n")
    assert result.imported == 0
    assert result.errors[0].field == "header"
    assert "username" in result.errors[0].message


def test_import_empty_and_too_many_rows(db):
    empty = import_hosts_csv(db, "")
    assert empty.errors[0].field == "file"

    rows = "".join(
        f"h-{i:03d},10.0.0.{i},22,devops,password,,,\n" for i in range(1, 102)
    )
    too_many = import_hosts_csv(db, HEADER + rows)
    assert too_many.imported == 0
    assert too_many.total == 101
    assert "最多一次导入 100 行" in too_many.errors[0].message


def test_import_accepts_utf8_bom_and_alternate_tag_separators(db):
    text = "\ufeff" + HEADER + "web-01,192.168.152.101,22,devops,key,web,\"a;b|c\",\n"
    result = import_hosts_csv(db, text)
    assert result.imported == 1
    host = db.scalar(select(Host))
    assert host.tags == ["a", "b", "c"]
