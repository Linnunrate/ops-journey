#!/usr/bin/env python3
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from app.core.crypto import encrypt_secret
from app.db.session import SessionLocal
from app.models.host import Host
from app.models.metric import Metric
from app.services.collect_service import collect_hosts


def ensure_bench_hosts(db, args) -> list[Host]:
    private_key = Path(args.key).expanduser().read_text(encoding="utf-8")
    hosts: list[Host] = []
    for index in range(args.count):
        name = f"{args.prefix}-{index + 1:02d}"
        ip = f"{args.subnet}.{args.first_ip + index}"
        host = db.scalar(select(Host).where(Host.hostname == name))
        if host is None:
            host = Host(
                hostname=name,
                ip=ip,
                ssh_port=args.port,
                username=args.user,
                auth_type="key",
                status="unknown",
                remark="D5 benchmark",
            )
            db.add(host)
        else:
            host.ip = ip
            host.ssh_port = args.port
            host.username = args.user
            host.auth_type = "key"
        host.secret_encrypted = encrypt_secret(private_key)
        hosts.append(host)
    db.commit()
    for host in hosts:
        db.refresh(host)
    return hosts


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 50-host SSH collection")
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--prefix", default="bench")
    parser.add_argument("--subnet", default="172.28.0")
    parser.add_argument("--first-ip", type=int, default=11)
    parser.add_argument("--port", type=int, default=2222)
    parser.add_argument("--user", default="devops")
    parser.add_argument("--key", default="~/.ssh/ops_collector")
    parser.add_argument("--limit", type=float, default=60.0)
    args = parser.parse_args()

    with SessionLocal() as db:
        hosts = ensure_bench_hosts(db, args)
        print(f"hosts ready: {len(hosts)}")

        started = time.monotonic()
        result = collect_hosts(db, hosts)
        elapsed = time.monotonic() - started

        ids = [host.id for host in hosts]
        metric_count = db.scalar(
            select(func.count()).select_from(Metric).where(Metric.host_id.in_(ids))
        )
        print(
            f"total={result.total} success={result.success} failed={result.failed} "
            f"elapsed={elapsed:.2f}s duration_ms={result.duration_ms} "
            f"metrics={metric_count}"
        )

        failed = [item for item in result.results if not item.success]
        for item in failed[:10]:
            print(f"FAILED {item.hostname} {item.ip}: {item.error}")

        ok = result.failed == 0 and elapsed <= args.limit
        print(f"BENCH {'PASS' if ok else 'FAIL'} (limit={args.limit:.0f}s)")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
