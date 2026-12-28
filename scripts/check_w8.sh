#!/usr/bin/env bash
set -uo pipefail

LOG=notes/w8-24h-observation-log.txt
{
 echo "===== $(date '+%F %T %Z') ====="
 echo "--- nodes ---"
 kubectl get nodes --no-headers
 echo "--- workloads ---"
 kubectl get pods -A -o wide --no-headers | grep -E 'ops-app|ops-mysql|ingress-nginx|demo-nginx|demo-config|ops-demo' || true
 echo "--- deploy ---"
 kubectl get deploy ops-app ops-mysql ops-demo demo-nginx demo-config
 echo "--- ingress ---"
 kubectl get ingress
 echo "--- bad states ---"
 kubectl get pods -A --no-headers | grep -E 'ImagePullBackOff|ErrImagePull|CrashLoopBackOff|OOMKilled' || true
 echo "--- disk ---"
 df -h / | tail -1
} | tee -a "$LOG"
