# W7 K8s 基础

## D1 集群

- kind：v0.27.0
- kubectl：v1.32.0
- 集群：ops-lab（1 control-plane + 2 worker）
- Kubernetes：v1.32.2
- context：kind-ops-lab
- kubeconfig：~/.kube/config
- 节点：
  - ops-lab-control-plane  172.19.0.2
  - ops-lab-worker         172.19.0.4
  - ops-lab-worker2        172.19.0.3
- API Server：https://127.0.0.1:40803

## 遇到的问题

- kind 配置 YAML 缩进写错，报 `did not find expected key`；改用 JSON 形式后成功。
- 重复执行 `kind create cluster` 报 `node(s) already exist`，集群已存在，无需重建。
## D5 自愈与排障演练

- 删除旧 Pod `ops-app-74fdf56664-jq2qn`（ops-lab-worker2，10.244.2.8）后，Deployment 自动重建新 Pod `ops-app-74fdf56664-d4sqr`（ops-lab-worker，10.244.1.10），9 秒 Ready。
- `kubectl rollout restart deployment/ops-app` 后，新 ReplicaSet `ops-app-6c6d697c47` 接管，Pod `ops-app-6c6d697c47-wpvdm`（ops-lab-worker2，10.244.2.9）Running。
- 扩容 `replicas=2` 后两个 Pod：`wpvdm`（10.244.2.9）和 `jz2lb`（10.244.1.11），`kubectl get endpoints ops-app` 显示 `10.244.1.11:8000,10.244.2.9:8000`。
- 缩回 `replicas=1` 后，`jz2lb` 被删除，只保留 `wpvdm`；旧 ReplicaSet 已缩到 0。
- 排查命令：`kubectl describe pod`、`kubectl logs deployment/ops-app`、`kubectl get events --sort-by=.lastTimestamp`、`kubectl get endpoints ops-app`。
