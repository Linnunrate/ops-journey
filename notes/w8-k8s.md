# W8 K8s 调度/存储/网络/排障

## D1 基线（2026-12-23）

- 3 节点 Ready：ops-lab-control-plane、ops-lab-worker、ops-lab-worker2；k8s v1.32.2
- 工作负载：ops-app 1/1、ops-mysql 1/1、demo-nginx 3/3、demo-config 1/1
- PVC：ops-mysql-data 5Gi Bound
- ops-app resources：requests 100m/128Mi，limits 500m/256Mi；QoS Burstable
- 探针：startupProbe（period 5s，failureThreshold 30）、readiness、liveness 均已设置
- 启动时出现一次 Startup probe failed，随后 1/1 Running、RESTARTS 0

## D2 Service + CNI + 链路（2026-12-23）

- Service/Endpoints：
  - demo-nginx NodePort 80:30080 -> 10.244.1.3:80 / 10.244.1.4:80 / 10.244.2.2:80
  - ops-app ClusterIP 10.96.243.31:8000 -> 10.244.2.6:8000
  - ops-mysql ClusterIP 10.96.147.5:3306 -> 10.244.1.2:3306
- DNS：ops-app 内解析 ops-mysql = 10.96.147.5
- CNI：kindnet；DNS：CoreDNS；kube-proxy 在每个节点
- NodePort 实测：http://127.0.0.1:30080 -> 200
- 外部访问链路：
### D2 存储链路

- StorageClass：standard（default），rancher.io/local-path，WaitForFirstConsumer
- PVC：ops-mysql-data 5Gi，Bound 到 pvc-203bb0ab-496d-4b19-b891-035684e23c36
- PV 绑定到 default/ops-mysql-data，reclaimPolicy Delete
- local-path-provisioner 在 local-path-storage，运行于 ops-lab-control-plane
- 实际卷落在 ops-lab-worker 节点本地目录

## D2 Ingress（2026-12-23）

- ingress-nginx：controller v1.12.1、kube-webhook-certgen v1.5.2；controller 1/1 Running，admission-create / admission-patch 两个 Job 均 Complete
- 镜像加载：`kind load image-archive` 报 `content digest ... not found`，改用 `docker cp` 到节点 `/var/tmp` 后 `ctr -n k8s.io images import --digests --snapshotter overlayfs` 成功
- IngressClass：nginx
- Ingress：`demo-ingress`，host `demo.local` -> `demo-nginx:80`，path `/` Prefix
- 验证：`kubectl port-forward -n ingress-nginx svc/ingress-nginx-controller 18080:80` 后 `curl -H 'Host: demo.local' http://127.0.0.1:18080` 返回 200
- 注意：VM 根分区 17G，清理无卷/镜像后仍约 96%（约 700MB 可用）；继续加镜像前需扩容或清理

## D3 故障演练（2026-12-24）

1. 删除 Pod 自愈
   - `kubectl delete pod -l app=ops-app --wait=false`
   - 旧 Pod rpgm2 被删，新 Pod 5lnbz 约 12s 后 1/1 Running，Restart Count 0，调度到 worker
2. OOMKilled
   - 临时 Pod `oom-demo`：image `ops-journey-app:latest`，memory limit 32Mi，Python 分配 100Mi
   - 结果：`Reason: OOMKilled`，`Exit Code: 137`
3. 错误镜像
   - Deployment `bad-image`，image `ops-journey-app:no-such-tag`
   - 结果：`ErrImagePull` -> `ImagePullBackOff`；事件 `Failed to pull image ... registry-1.docker.io ... connection refused`
   - 结论：离线环境下必须预先 `docker load` / `kind load` 或 `ctr images import`，不能依赖运行时拉取

## D4 Helm 与回滚（2026-12-24）

- Helm v3.16.2；`helm create charts/ops-demo`
- release `ops-demo`，chart `ops-demo-0.1.0`
- 镜像坑：kind 节点只有 `nginx:1.27-alpine`，没有 `nginx:1.27.5`；Helm 里 tag 必须用 `1.27-alpine`
- 修复：`helm uninstall` 后重新 `helm install`，`--set image.tag=1.27-alpine`
- 验证：`kubectl port-forward svc/ops-demo 18081:80` -> HTTP 200
- upgrade：replicaCount 1 -> 3，revision 2
- rollback：`helm rollback ops-demo 1`，replicas 回到 1
- 结论：Helm revision 可回滚；回滚目标必须是正常 revision

## D5 24h 稳定性观察（2026-12-26 21:37:20 – 2026-12-27 21:37:20）

- 观察窗口：2026-12-26 21:37:20 CST 至 2026-12-27 21:37:20 CST；每 2 小时执行一次 `scripts/check_w8.sh`，共 12 次，日志见 `notes/w8-24h-observation-log.txt`。
- 观察前约 1 分钟 VM 重启（21:36:17），因此以 21:37:20 作为新基线；基线重启数：demo-config=21、demo-nginx=4、ops-app=6、ops-mysql=4、ingress-nginx=3、ops-demo=2。
- 结果：**通过**。全程 3 节点 Ready；ops-app、ops-mysql、ops-demo、demo-nginx、ingress-nginx 无新增重启，无 ImagePullBackOff / CrashLoopBackOff / OOMKilled；Ingress 30080 持续返回 200；磁盘剩余 2.9–3.0G。
- demo-config 重启数由 21 增至 45（+24）：manifest 中 `sleep 3600` 后容器以 Exit Code 0 正常退出（Reason: Completed），属于每小时一次的预期重启，不计为异常。
- 结论：W8 24h 稳定性观察通过；W8 可进入 D6 文档与 PR 收尾。

