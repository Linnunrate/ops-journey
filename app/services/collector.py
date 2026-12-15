from __future__ import annotations

import io
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime

import paramiko
from sqlalchemy.orm import Session

from app.core.crypto import decrypt_secret
from app.models.host import Host
from app.models.metric import Metric

CONNECT_TIMEOUT = 10
COMMAND_TIMEOUT = 15
MAX_WORKERS = 10
RETRIES = 1

METRIC_NAMES = (
    "cpu_percent",
    "mem_percent",
    "disk_percent",
    "load1",
    "net_rx_bps",
    "net_tx_bps",
)

REMOTE_COMMAND = r"""
LC_ALL=C
read cpu u1 n1 s1 i1 w1 irq1 sirq1 st1 rest < /proc/stat
net1=$(awk -F: '/:/ && $1 !~ /lo/ {gsub(/^ +/, "", $2); split($2, a, /[ ]+/); rx += a[1]; tx += a[9]} END {printf "%.0f %.0f", rx, tx}' /proc/net/dev)
set -- $net1
rx1=$1
tx1=$2
sleep 1
read cpu u2 n2 s2 i2 w2 irq2 sirq2 st2 rest2 < /proc/stat
net2=$(awk -F: '/:/ && $1 !~ /lo/ {gsub(/^ +/, "", $2); split($2, a, /[ ]+/); rx += a[1]; tx += a[9]} END {printf "%.0f %.0f", rx, tx}' /proc/net/dev)
set -- $net2
rx2=$1
tx2=$2
total1=$((u1 + n1 + s1 + i1 + w1 + irq1 + sirq1 + st1))
total2=$((u2 + n2 + s2 + i2 + w2 + irq2 + sirq2 + st2))
dtotal=$((total2 - total1))
didle=$((i2 - i1))
cpu=$(awk -v t="$dtotal" -v i="$didle" 'BEGIN { if (t <= 0) print "0.00"; else printf "%.2f", 100 * (t - i) / t }')
mem=$(awk '/MemTotal/ {t=$2} /MemAvailable/ {a=$2} END {if (t <= 0) print "0.00"; else printf "%.2f", (t-a) * 100 / t}' /proc/meminfo)
disk=$(df -P / | awk 'NR==2 {gsub(/%/, "", $5); print $5}')
load=$(cut -d" " -f1 /proc/loadavg)
net_rx_bps=$(awk -v a="$rx1" -v b="$rx2" 'BEGIN {printf "%.2f", b - a}')
net_tx_bps=$(awk -v a="$tx1" -v b="$tx2" 'BEGIN {printf "%.2f", b - a}')
echo "cpu_percent=$cpu"
echo "mem_percent=$mem"
echo "disk_percent=$disk"
echo "load1=$load"
echo "net_rx_bps=$net_rx_bps"
echo "net_tx_bps=$net_tx_bps"
"""


class CollectError(Exception):
    """Raised when a host cannot be collected."""


@dataclass
class HostTarget:
    id: int
    hostname: str
    ip: str
    ssh_port: int
    username: str
    auth_type: str
    secret: str


@dataclass
class CollectResult:
    host_id: int
    hostname: str
    ip: str
    status: str
    metrics: dict[str, float] = field(default_factory=dict)
    error: str | None = None
    collected_at: datetime | None = None


def _load_private_key(secret: str) -> paramiko.PKey:
    for cls in (paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey):
        try:
            return cls.from_private_key(io.StringIO(secret))
        except Exception:
            continue
    raise CollectError("私钥解析失败：请检查 key 内容")


def _connect(target: HostTarget) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {
        "hostname": target.ip,
        "port": target.ssh_port,
        "username": target.username,
        "timeout": CONNECT_TIMEOUT,
        "banner_timeout": CONNECT_TIMEOUT,
        "auth_timeout": CONNECT_TIMEOUT,
        "look_for_keys": False,
        "allow_agent": False,
    }
    if target.auth_type == "key":
        kwargs["pkey"] = _load_private_key(target.secret)
    elif target.auth_type == "password":
        kwargs["password"] = target.secret
    else:
        raise CollectError(f"不支持的认证类型：{target.auth_type}")
    try:
        client.connect(**kwargs)
    except Exception:
        client.close()
        raise
    return client


def _parse_metrics(output: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for line in output.splitlines():
        if "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip()
        if key not in METRIC_NAMES:
            continue
        try:
            values[key] = float(raw.strip())
        except ValueError:
            raise CollectError(f"指标 {key} 不是数字：{raw.strip()!r}") from None
    missing = [name for name in METRIC_NAMES if name not in values]
    if missing:
        raise CollectError(f"指标解析失败，缺少：{', '.join(missing)}")
    return values


def _describe_error(exc: Exception) -> str:
    if isinstance(exc, CollectError):
        return str(exc)
    if isinstance(exc, paramiko.AuthenticationException):
        return "SSH 认证失败：用户名、密码或私钥错误"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"连接超时（{CONNECT_TIMEOUT}s）"
    if isinstance(exc, paramiko.SSHException):
        return f"SSH 错误：{exc}"
    if isinstance(exc, (ConnectionRefusedError, OSError)):
        return f"连接失败：{exc}"
    return f"采集失败：{type(exc).__name__}: {exc}"


def _collect_remote(target: HostTarget) -> dict[str, float]:
    client = None
    try:
        client = _connect(target)
        _, stdout, stderr = client.exec_command(REMOTE_COMMAND, timeout=COMMAND_TIMEOUT)
        output = stdout.read().decode("utf-8", errors="replace")
        error = stderr.read().decode("utf-8", errors="replace").strip()
        code = stdout.channel.recv_exit_status()
        if code != 0:
            raise CollectError(f"远端命令失败（exit {code}）：{error[:200]}")
        return _parse_metrics(output)
    finally:
        if client is not None:
            client.close()


def _collect_with_retry(target: HostTarget) -> CollectResult:
    last_error = ""
    for attempt in range(RETRIES + 1):
        try:
            metrics = _collect_remote(target)
            return CollectResult(
                host_id=target.id,
                hostname=target.hostname,
                ip=target.ip,
                status="online",
                metrics=metrics,
                collected_at=datetime.now(),
            )
        except Exception as exc:
            last_error = _describe_error(exc)
            if attempt < RETRIES:
                time.sleep(1)
    return CollectResult(
        host_id=target.id,
        hostname=target.hostname,
        ip=target.ip,
        status="offline",
        error=last_error or "采集失败",
    )


def collect_hosts(
    db: Session,
    hosts: list[Host],
    concurrency: int = MAX_WORKERS,
) -> list[CollectResult]:
    results: list[CollectResult] = []
    targets: list[HostTarget] = []
    for host in hosts:
        if not host.secret_encrypted:
            results.append(
                CollectResult(
                    host_id=host.id,
                    hostname=host.hostname,
                    ip=host.ip,
                    status="offline",
                    error="未配置凭据：请先编辑主机并填写 secret",
                )
            )
            continue
        try:
            secret = decrypt_secret(host.secret_encrypted)
        except Exception as exc:
            results.append(
                CollectResult(
                    host_id=host.id,
                    hostname=host.hostname,
                    ip=host.ip,
                    status="offline",
                    error=f"凭据解密失败：{exc}",
                )
            )
            continue
        targets.append(
            HostTarget(
                id=host.id,
                hostname=host.hostname,
                ip=host.ip,
                ssh_port=host.ssh_port,
                username=host.username,
                auth_type=host.auth_type,
                secret=secret,
            )
        )

    if targets:
        workers = max(1, min(concurrency, len(targets)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_collect_with_retry, target) for target in targets]
            for future in as_completed(futures):
                results.append(future.result())

    results.sort(key=lambda item: item.host_id)
    for result in results:
        host = db.get(Host, result.host_id)
        if host is None:
            continue
        if result.error:
            host.status = "offline"
            host.last_error = result.error
        else:
            host.status = "online"
            host.last_error = None
            host.last_collected_at = result.collected_at
            for name, value in result.metrics.items():
                db.add(
                    Metric(
                        host_id=host.id,
                        metric=name,
                        value=value,
                        collected_at=result.collected_at,
                    )
                )
    db.commit()
    return results
