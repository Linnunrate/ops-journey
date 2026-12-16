#!/usr/bin/env bash
set -euo pipefail

COUNT="${COUNT:-50}"
IMAGE="${IMAGE:-linuxserver/openssh-server:latest}"
NETWORK="${NETWORK:-ops-bench}"
NET_PREFIX="${NET_PREFIX:-172.28.0}"
FIRST_IP="${FIRST_IP:-11}"
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
SSH_USER="${SSH_USER:-devops}"
PUBKEY="${PUBKEY:-$(cat ~/.ssh/ops_collector.pub)}"

docker network inspect "$NETWORK" >/dev/null 2>&1 || \
  docker network create --subnet "${NET_PREFIX}.0/16" "$NETWORK"

for i in $(seq -w 1 "$COUNT"); do
  n=$((10#$i))
  ip="${NET_PREFIX}.$((FIRST_IP + n - 1))"
  name="bench-$i"
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --network "$NETWORK" --ip "$ip" \
    -e PUID="$PUID" -e PGID="$PGID" -e TZ="${TZ:-Asia/Shanghai}" \
    -e USER_NAME="$SSH_USER" \
    -e PUBLIC_KEY="$PUBKEY" \
    -e PASSWORD_ACCESS=false -e SUDO_ACCESS=false \
    "$IMAGE" >/dev/null
done

echo "started $COUNT sshd containers on $NETWORK (${NET_PREFIX}.${FIRST_IP} .. ${NET_PREFIX}.$((FIRST_IP + COUNT - 1)))"
echo "wait a few seconds, then run: .venv/bin/python scripts/bench_collect.py"
