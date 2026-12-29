# W9 监控与故障演练

## D1 kube-prometheus-stack
- kind ops-lab，release kps，namespace monitoring，chart 96.11.0
- 关键 values：Alertmanager 关闭、TLS/webhook 关闭、Prometheus 30090、Grafana 30091、retention 6h
- 离线导入镜像 7 个；Helm 安装与验证
- targets：26 个 active / 20 up；6 个 down 是 kind 单控制面未暴露的 kube-proxy×3、etcd、controller-manager、scheduler
- 访问：kind 只映射 30080，30090/30091 用 firewall + port-forward

## D2 ops-demo Grafana 面板
- Dashboard：ops-demo，UID `adskzpn`，7 个面板
- Running Pods / Pod Restarts / Pod CPU / Pod Memory / Not Ready Pods / Abnormal Waiting Reason / OOM / Exit 137
- 每个面板的 PromQL 和正常基线值

## D3 故障演练
### OOM
- oom-demo，memory limit 32Mi，python 分配 100Mi
- 结果：0/1、CrashLoopBackOff、Exit Code 137、Restart 5
- Reason 显示 Error、crictl oomKilled 为 null，但 137+limit+分配量 判定为 OOM
### 探针失败
- probe-demo，readiness/liveness 从 `/` 改为 `/not-healthy`
- 结果：0/1、CrashLoopBackOff、Restart 5，事件 404
- 恢复 `/` 后 1/1 Running
### 镜像错误
- bad-image，image `ops-journey-app:no-such-tag`
- 结果：0/1、ImagePullBackOff，事件 ErrImagePull → Back-off，Restart 0
- Grafana：NotReady=1、Abnormal Waiting Reason=bad-image/ImagePullBackOff、OOM 为空

## 结论与收尾
- 三个故障都能在 Grafana 上被识别
- W5 巡检调度器 24h 长稳由后续 W8 的 24h 观察补做覆盖：W6 任务 `W6-24h-local-01` 跨 3.7 天 141 次成功/0 失败，夜间 VM 关机无连续 24h；W8 连续 24h 观察覆盖集群/ops-app（W5 定时任务在 K8s 库中未单独留记录）。详见 `notes/w5-24h-observation.md`
- 项目 A 的 5 个取舍总结见 `notes/project-a-retrospective.md`
- `bad-image` 演练后已删除，default 命名空间恢复 7 个 Running Pod；`probe-demo`、`oom-demo` 已清理
