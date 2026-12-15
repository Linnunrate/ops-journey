import csv
import io
import ipaddress
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.host import Host
from app.models.host_group import HostGroup
from app.schemas.host import HostImportError, HostImportResult

MAX_ROWS = 100
REQUIRED_COLUMNS = ("hostname", "ip", "username")
KNOWN_COLUMNS = ("hostname", "ip", "ssh_port", "username", "auth_type", "group", "group_name", "tags", "remark")
GROUP_COLUMN = "group"


def _split_tags(raw: str) -> list[str]:
    parts = re.split(r"[,;|]", raw or "")
    result: list[str] = []
    for part in parts:
        tag = part.strip()
        if tag and tag not in result:
            result.append(tag)
    return result


def import_hosts_csv(db: Session, text: str) -> HostImportResult:
    """Validate then atomically import hosts from CSV.

    The first row is the header. Data starts at row 2.
    If any row has an error, nothing is imported and all errors are returned.
    """
    if text is None or not text.strip():
        return HostImportResult(
            imported=0,
            total=0,
            errors=[HostImportError(row=1, field="file", message="CSV 内容为空")],
        )

    text = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return HostImportResult(
            imported=0,
            total=0,
            errors=[HostImportError(row=1, field="header", message="CSV 缺少表头")],
        )

    reader.fieldnames = [
        (name or "").strip().lower() for name in reader.fieldnames if name is not None
    ]
    missing = [name for name in REQUIRED_COLUMNS if name not in reader.fieldnames]
    if missing:
        return HostImportResult(
            imported=0,
            total=0,
            errors=[
                HostImportError(
                    row=1,
                    field="header",
                    message="缺少必填列: " + ", ".join(missing),
                )
            ],
        )

    rows = list(reader)
    total = len(rows)
    if total == 0:
        return HostImportResult(
            imported=0,
            total=0,
            errors=[HostImportError(row=2, field="file", message="CSV 没有数据行")],
        )
    if total > MAX_ROWS:
        return HostImportResult(
            imported=0,
            total=total,
            errors=[
                HostImportError(
                    row=1,
                    field="file",
                    message=f"最多一次导入 {MAX_ROWS} 行，当前 {total} 行",
                )
            ],
        )

    existing_ips = set(db.scalars(select(Host.ip)))
    groups = {group.name: group for group in db.scalars(select(HostGroup))}
    seen_ips: set[str] = set()
    errors: list[HostImportError] = []
    parsed: list[dict] = []

    for row_number, raw in enumerate(rows, start=2):
        row_errors: list[HostImportError] = []

        def add(field: str, message: str) -> None:
            row_errors.append(
                HostImportError(row=row_number, field=field, message=message)
            )

        def value(name: str) -> str:
            raw_value = raw.get(name)
            return raw_value.strip() if isinstance(raw_value, str) else ""

        hostname = value("hostname")
        ip_raw = value("ip")
        username = value("username")
        ssh_port_raw = value("ssh_port") or "22"
        auth_type = value("auth_type") or "password"
        group_name = value(GROUP_COLUMN) or value("group_name")
        tags_raw = value("tags")
        remark = value("remark")

        if not hostname:
            add("hostname", "主机名不能为空")
        elif len(hostname) > 128:
            add("hostname", "主机名最长 128 字符")

        ip = ""
        if not ip_raw:
            add("ip", "IP 不能为空")
        else:
            try:
                ip = str(ipaddress.ip_address(ip_raw))
            except ValueError:
                add("ip", "IP 地址格式不正确")
            else:
                if ip in existing_ips:
                    add("ip", "IP 已存在")
                elif ip in seen_ips:
                    add("ip", "文件内 IP 重复")
                else:
                    seen_ips.add(ip)

        if not username:
            add("username", "用户名不能为空")
        elif len(username) > 64:
            add("username", "用户名最长 64 字符")

        try:
            ssh_port = int(ssh_port_raw)
            if ssh_port < 1 or ssh_port > 65535:
                raise ValueError
        except ValueError:
            ssh_port = 0
            add("ssh_port", "SSH 端口必须是 1-65535 的整数")

        if auth_type not in ("password", "key"):
            add("auth_type", "认证方式只能是 password 或 key")

        if len(group_name) > 64:
            add("group", "分组名最长 64 字符")

        tags = _split_tags(tags_raw)
        if len(tags) > 20:
            add("tags", "标签最多 20 个")
        for tag in tags:
            if len(tag) > 32:
                add("tags", f"标签过长（最多 32 字符）: {tag}")
                break

        if len(remark) > 255:
            add("remark", "备注最长 255 字符")

        if row_errors:
            errors.extend(row_errors)
            continue

        parsed.append(
            {
                "hostname": hostname,
                "ip": ip,
                "ssh_port": ssh_port,
                "username": username,
                "auth_type": auth_type,
                "group_name": group_name or None,
                "tags": tags or None,
                "remark": remark or None,
            }
        )

    if errors:
        return HostImportResult(imported=0, total=total, errors=errors)

    try:
        for row in parsed:
            group_name = row["group_name"]
            if group_name and group_name not in groups:
                group = HostGroup(name=group_name)
                db.add(group)
                groups[group_name] = group
        db.flush()

        for row in parsed:
            group_name = row["group_name"]
            host = Host(
                hostname=row["hostname"],
                ip=row["ip"],
                ssh_port=row["ssh_port"],
                username=row["username"],
                auth_type=row["auth_type"],
                group_id=groups[group_name].id if group_name else None,
                tags=row["tags"],
                status="unknown",
                remark=row["remark"],
            )
            db.add(host)
        db.commit()
    except IntegrityError:
        db.rollback()
        return HostImportResult(
            imported=0,
            total=total,
            errors=[
                HostImportError(row=0, field="file", message="入库冲突，请检查 IP 是否重复")
            ],
        )

    return HostImportResult(imported=len(parsed), total=total, errors=[])
