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
