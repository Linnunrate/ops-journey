# ops-journey

轻量运维平台，Python 运维开发实习项目。目标是覆盖“资产管理 → 无 Agent 采集 → 巡检报告 → 告警 → 审计”的闭环，并继续做到 K8s 部署、Helm、Prometheus/Grafana 监控与故障演练。

当前进度（2026-12-29）：W1–W9 已完成并合并到 `main`（PR #1–#9）；项目 A 已完成验收收尾（W5 24h 由 W8 24h 补做覆盖 + 5 个取舍 + 设置页/用户管理，PR #10 已合并 75f3b30）；W10 项目 B 尚未开始。

## 技术栈

- Python 3.11 + FastAPI + Pydantic v2
- SQLAlchemy 2.0 + Alembic + MySQL 8.4
- JWT（PyJWT）+ bcrypt（passlib）
- Jinja2 服务端模板 + 自研轻量 CSS（无 CDN、无前端构建链）
- APScheduler（巡检/告警调度）+ Paramiko（SSH 无 Agent 采集）+ cryptography（Fernet 凭据加密）
- Docker Compose（MySQL/App）+ kind Kubernetes（1 控 2 工）+ Helm
- kube-prometheus-stack（Prometheus + Grafana + kube-state-metrics + node-exporter）
- pytest + httpx + pytest-cov；ruff；GitHub Actions CI

## 目录结构

```text
app/
  api/v1/          auth / hosts / groups / tags / inspection / alerts / audit 路由
  core/            配置、JWT、密码哈希、加密
  db/              Base 与 Session
  models/          9 张核心表
  schemas/         请求与响应模型
  services/        host_import、collector、collect_service、inspection_service、scheduler、alert_service、audit_service、user_service
  web/             routes.py / alerts_routes.py / audit_routes.py / settings_routes.py 服务端页面路由
  templates/       Jinja2 模板（登录、资产、指标、巡检、报告、告警、审计、设置）
  static/          app.css
alembic/           数据库迁移
k8s/               kind 配置与 K8s 部署清单
monitoring/        kube-prometheus-stack values、ops-demo dashboard JSON、3 个故障演练 YAML
docs/              需求文档、项目原型、架构说明、设置页设计
notes/             W1 Linux/Git、W7 K8s、W8 24h、W9 监控演练、W5 24h 证据、项目 A 5 个取舍
scripts/           seed_user.py、bench_collect.py、bench_sshd.sh、check_w8.sh
tests/             API/服务/页面测试（122 个）
docker-compose.yml MySQL 服务
```

## 快速启动

```bash
cp .env.example .env
# 修改 .env 里的 MySQL 密码和 SECRET_KEY
docker compose up -d mysql
docker compose ps

python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

alembic upgrade head

python scripts/seed_user.py --username admin --password 'change-me-admin' --role admin
python scripts/seed_user.py --username viewer01 --password 'change-me-viewer' --role viewer

uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

访问 `http://127.0.0.1:8000/docs` 查看 Swagger。

## 测试

测试使用独立的 `ops_test` 数据库，不会动开发库 `ops`。

首次准备测试库：

```bash
docker exec -it ops-mysql mysql -uroot -p
```

进入 MySQL 后执行：

```sql
CREATE DATABASE IF NOT EXISTS ops_test
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
GRANT ALL PRIVILEGES ON ops_test.* TO 'ops'@'%';
FLUSH PRIVILEGES;
```

运行：

```bash
pytest -q
pytest -q --cov=app --cov-report=term-missing
```

当前结果（2026-12-29）：**122 passed**，覆盖率 **85%**（`pytest -q --cov=app --cov-report=term`；W9 设置页/用户管理后）；`ruff check app tests` 与 `git diff --check` 均通过。

如果测试库密码与默认值不同，用环境变量覆盖：

```bash
TEST_DATABASE_URL='mysql+pymysql://ops:你的密码@127.0.0.1:3306/ops_test?charset=utf8mb4' pytest -q
```

## API 摘要

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/health` | 健康检查 | 公开 |
| POST | `/api/v1/auth/login` | OAuth2 表单登录 | 公开 |
| POST | `/api/v1/auth/login/json` | JSON 登录 | 公开 |
| GET | `/api/v1/auth/me` | 当前用户 | 登录 |
| GET/POST | `/api/v1/auth/users` | 用户列表/创建 | admin |
| PATCH | `/api/v1/auth/users/{user_id}` | 修改角色/启停（禁止自降级/自停用，保留至少一个启用管理员） | admin |
| POST | `/api/v1/auth/users/{user_id}/reset-password` | 重置密码（审计不记录密码） | admin |
| GET/POST | `/api/v1/hosts` | 主机列表/创建 | 登录 / admin+operator |
| POST | `/api/v1/hosts/import` | CSV 批量导入（≤100 行） | admin+operator |
| GET/PATCH/DELETE | `/api/v1/hosts/{host_id}` | 主机详情/更新/删除 | 登录 / admin+operator |
| GET/POST | `/api/v1/groups` | 分组树/创建 | 登录 / admin+operator |
| GET/PATCH/DELETE | `/api/v1/groups/{group_id}` | 分组子树/更新/删除 | 登录 / admin+operator |
| GET | `/api/v1/tags` | 标签及主机数 | 登录 |
| POST | `/api/v1/hosts/{host_id}/collect` | 单主机采集 | admin+operator |
| POST | `/api/v1/collect` | 批量采集 | admin+operator |
| GET | `/api/v1/hosts/{host_id}/metrics` | 最近指标 | 登录 |
| POST | `/api/v1/metrics/cleanup` | 清理 7 天前指标 | admin+operator |
| GET/POST | `/api/v1/inspection/tasks` | 巡检任务列表/创建 | 登录 / admin+operator |
| GET/PATCH/DELETE | `/api/v1/inspection/tasks/{task_id}` | 巡检任务详情/更新/删除 | 登录 / admin+operator |
| POST | `/api/v1/inspection/tasks/{task_id}/run` | 立即执行巡检（202，后台生成报告） | admin+operator |
| GET | `/api/v1/inspection/reports` | 巡检报告列表（支持 `task_id`） | 登录 |
| GET | `/api/v1/inspection/reports/{report_id}` | 报告详情（含 summary） | 登录 |
| GET | `/api/v1/inspection/reports/{report_id}/download` | 下载 HTML 报告 | 登录 |
| POST | `/api/v1/inspection/reports/{report_id}/retry` | 重试失败报告（仅 failed） | admin+operator |
| GET/POST | `/api/v1/alert-rules` | 告警规则列表/创建 | 登录 / admin+operator |
| GET/PATCH/DELETE | `/api/v1/alert-rules/{rule_id}` | 告警规则详情/更新/删除 | 登录 / admin+operator |
| GET | `/api/v1/alerts` | 告警事件列表 | 登录 |
| GET | `/api/v1/alerts/{event_id}` | 告警事件详情 | 登录 |
| POST | `/api/v1/alerts/{event_id}/ack` | 确认告警（resolved 返回 409） | admin+operator |
| GET | `/api/v1/audit-logs` | 审计日志（动作/资源/用户/关键词/时间筛选） | admin+operator |

主机列表支持：`page`、`page_size`、`keyword`、`group_id`、`status`、`tag`。

## Web 页面

| 路径 | 说明 |
|---|---|
| `/login` | 登录页，写入 HttpOnly Cookie `access_token` |
| `/assets` | 资产列表：搜索、分组/状态筛选、分页（每页 10 条） |
| `/assets/new` | 新增主机（admin/operator） |
| `/assets/{id}` | 资产详情、编辑/删除入口 |
| `/assets/{id}/edit` | 编辑主机（admin/operator） |
| `/assets/import` | CSV 导入页与导入结果/错误明细 |
| `/metrics` | 指标页：6 个指标卡、最近采集记录、立即采集/清理（写操作仅 admin+operator） |
| `/inspection` | 巡检页：任务列表、报告列表、运行状态自动刷新（每 3 秒） |
| `/inspection/tasks/new` | 新建巡检任务（cron、范围、指标、启用） |
| `/inspection/tasks/{id}/edit` | 编辑巡检任务（admin/operator） |
| `/inspection/reports/{id}` | 在线查看巡检报告 HTML |
| `/inspection/reports/{id}/download` | 下载巡检报告 HTML |
| `/alerts` | 告警中心：规则/事件/静默 Tab、事件确认 |
| `/alerts/rules/new`、`/alerts/rules/{id}/edit` | 告警规则新建/编辑/启停/删除 |
| `/audit` | 审计日志页面（admin/operator） |
| `/settings` | 设置页：用户列表、创建用户、改角色、启停、重置密码、只读系统状态（仅 admin） |
| `/settings/users/new`、`/settings/users/{id}/reset-password` | 用户创建/重置密码页面（仅 admin） |

页面覆盖资产台账、指标采集、巡检报告、告警与审计；当前登录用户通过 Cookie 识别，未登录跳转 `/login`；viewer 隐藏写按钮并由后端返回 403。

设置页的写操作走 `user_service`：角色变更、启停、重置密码与审计记录在同一事务内提交；不允许停用自己、不降级自己、不留下 0 个启用管理员；全新密码/哈希不进入审计 `detail`。页面只隐藏入口，真正权限仍由 API 依赖层校验。

CSV 导入规则：UTF-8（支持 BOM）、首行表头、最多 100 行、最大 1MB；必填 `hostname,ip,username`，可选 `ssh_port,auth_type,group,tags,remark`；任何一行有错则整批不导入，错误返回行号/字段/原因。

## 角色

- `admin`：全部权限，用户管理
- `operator`：资产、分组读写，不能管理用户
- `viewer`：只读

权限在 API 层校验，前端隐藏按钮不作为安全边界。

## W5 验收（已合并 PR #5）

- [x] D1 APScheduler 调度器 + `SCHEDULER_ENABLED` 开关 + `sync_jobs` 增删改同步（`Asia/Shanghai`，`CronTrigger.from_crontab`）
- [x] D2 巡检服务：范围解析、指标采集、异常阈值判定、`inspection_reports` 状态流转、HTML 报告落盘、失败重试、任务删除清理报告文件
- [x] D3 巡检任务/报告 API（`/api/v1/inspection/tasks`、`/api/v1/inspection/reports`，401/403/404/409/422）
- [x] D4 巡检页面：任务列表/新建/编辑/启停/立即执行，报告列表/在线查看/下载/重试；运行中每 3 秒自动刷新
- [x] D5 测试：`pytest -q` → **42 passed**，覆盖率约 **80%**（W5 新增 7 个测试）
- [x] 真实 VM 联调：`local-01` 手动巡检成功（1/1，HTML 6310 bytes）；`* * * * *` 定时触发成功（report #2，`trigger=scheduled`）
- [x] 长稳观察（W8 24h 补做覆盖，2026-12-29 收尾）：W5 定时采集由 W6 任务 `W6-24h-local-01` 跨 3.7 天生成 **141 份报告、141 success / 0 failed** 证明调度稳定；夜间 VM 关机导致 4 个空档，未形成 W5 连续 24h。后续 W8 的 24h 观察（12/26 21:37–12/27 21:37）就是补做的连续 24h 稳定性观察，覆盖集群/ops-app（W5 定时任务在 W8 的 K8s 库中未单独留记录）。证据与边界见 `notes/w5-24h-observation.md`；不再单独补测。
- [x] PR 创建与合并（PR #5；补合到 main `d4c9c30`）

巡检报告默认保存到 `reports/inspection_{report_id}.html`（已加入 `.gitignore`）；任务删除时清理对应报告文件。阈值：CPU/内存 ≥85%、磁盘 ≥80%、load1 ≥2 记为异常；采集失败也计入异常。

### 项目 A 收尾：5 个取舍

完整版见 `notes/project-a-retrospective.md`，面试按“选择 → 代价 → 边界”复述：

1. **无 Agent SSH 采集**：50 台 benchmark 5.98s/300 指标；代价是并发/超时/密钥轮换受限，定位 50 台级，规模上去换 Agent 或 Prometheus exporter。
2. **线程池 + 单机超时隔离**：失败只写 `last_error`，不阻塞整批；默认并发 10、单机超时 10s；更快需要连接复用/异步 SSH/压测目标机。
3. **APScheduler + 后台线程 + HTML 落盘**：单实例最简单，失败可重试、删任务清报告；没有分布式锁，跨夜依赖 VM 开机；生产换队列/Redis 锁/CronJob。
4. **规则轮询 + 连续 N 次 + 静默窗**：事件/通知解耦，通知失败不影响落库；单实例评估、7 天指标保留；生产接 Alertmanager 或独立告警平台。
5. **API RBAC + 页面隐藏 + 设置页服务级审计**：权限在 API 强制，设置页变更与审计同事务、密码不入审计、保留最后一个启用管理员；审计中间件仍是 best-effort，生产补 SSO/MFA/分区留存。

## W4 验收（已合并 PR #3）

- [x] D1 主机采集字段 + Fernet 凭据加密（`e814cb9`）
- [x] D2 SSH 无 Agent 采集器（`61521c7`）
- [x] D3 采集/指标 API + 7 天清理（`23ead08`）
- [x] D4 指标页面 + 采集/清理按钮（`10fbcf4`）
- [x] D5 50 台 sshd 容器采集基准：50/50 成功，耗时 5.98s，300 条指标（限制 60s）
- [x] W4 PR #3 已合并（`aae4598`，2026-12-16）

### D5 基准复现

```bash
# 1) 启动 50 台 sshd 容器（172.28.0.11-60，端口 2222，密钥 ~/.ssh/ops_collector）
bash scripts/bench_sshd.sh

# 2) 自动创建/更新 bench-01..bench-50 并全量采集
.venv/bin/python scripts/bench_collect.py

# 清理容器
docker rm -f $(docker ps -aq --filter name=bench-)
```

`bench_collect.py` 会读取 `~/.ssh/ops_collector` 私钥并加密写入 `hosts.secret_encrypted`，不会回显明文。

W4 合并后在 `main` 上复跑：`35 passed`；PR #3 共 20 files / `+1001 -17`。

## W2 验收（已合并 PR #1）

- [x] D1 FastAPI 骨架 + `/health` + `/docs`
- [x] D2 MySQL Compose + 9 张表 + Alembic
- [x] D3 JWT 登录 + 三角色 + 401/403
- [x] D4 资产 CRUD + 分页/关键词/筛选
- [x] D5 分组树 + 标签聚合 + 非空删除保护
- [x] D6 pytest + README
- [x] D7 自审、合并 PR #1

## W3 验收（已合并 PR #2）

- [x] D1 登录页 + Cookie 会话 + 角色菜单隔离
- [x] D2 资产列表：搜索/分组/状态/分页
- [x] D3 资产新增/编辑/删除页面 + 表单校验
- [x] D4 CSV 导入（服务层 + API + 页面 + 错误明细）
- [x] D5 页面联调 + 只读/未登录权限
- [x] D6 pytest + README 更新
- [x] D7 自审、提交 PR #2 并合并（`3e48154`，2026-12-15）

W3 合并后在 `main` 上复跑：`34 passed`，覆盖率约 `89%`；PR #2 共 20 files / `+2076 -4`。

## 说明

- `.env` 不入库；`SECRET_KEY`、数据库密码不要提交。
- `docs/requirements.md` 是 W2 的范围基线，原型在 `docs/prototype/`。
- 当前数据库模型按需求文档实现 9 张表；标签用 `hosts.tags` JSON 字段，暂不做独立标签表。
- W2 已合并到 `main`（PR #1，2026-12-14）；W3 已合并（PR #2，`3e48154`，2026-12-15）；W4 已合并（PR #3，`aae4598`，2026-12-16）；W5 已合并（PR #5，补合 main `d4c9c30`，2026-12-16）；W6 已合并（PR #6，`577641c`，2026-12-21）；W7 已合并（PR #7，`2cdac05`，2026-12-22）；W8 已合并（PR #8，`fad7d85`，2026-12-28）；W9 已合并（PR #9，`5473f40`，2026-12-28）。

## W6 验收（已合并 PR #6）

- [x] D1 告警规则 CRUD + 校验（`75fd3f1`）
- [x] D2 告警评估器 + 每分钟调度（`02df3b2`）
- [x] D3 告警事件 API + 恢复 + 多通道通知（`38ab3bc`、`2b26467`）
- [x] D4 告警中心页面 + 确认告警（`d306679`）
- [x] D5 审计日志：服务/API/中间件/登录审计/`/audit` 页面（`af5116e`）
- [x] D6a Docker Compose app + `.dockerignore`（`192c4cb`、`71cbf20`）
- [x] D6b GitHub Actions CI + 架构文档 + 测试库密码说明（`80e8190`、`b551f60`）
- [x] D6 演示材料 / 3 分钟视频（2:58 已录制）
- [x] D7 自审、PR、合并

当前验证：

- `pytest -q`：94 passed（main 复跑）
- GitHub Actions CI：通过（2m32s）
- Docker Compose：`ops-app` / `ops-mysql` 均 healthy
- 50 台 bench 主机：50/50 成功，5.98s，300 条指标
- 告警：规则 → 评估器 → 事件 → 确认/恢复 + 钉钉/企微 Webhook
- 审计：登录、资产变更、巡检执行、告警操作可查

架构说明见 `docs/architecture.md`。

## W7 验收（已合并 PR #7）

- [x] D1 kind 集群：1 control-plane + 2 workers，K8s v1.32.2，3/3 Ready
- [x] D2 nginx Deployment/NodePort：3/3 Running，NodePort 30080 返回 200（`27a8515`）
- [x] D3 ConfigMap/Secret：环境变量与卷挂载验证通过（`7957bbd`）
- [x] D4 MySQL + ops-journey app：PVC 5Gi Bound，ops-app 1/1 Running，alembic/seed/登录成功（`e13d0c7`、`fb4e8b9`）
- [x] D5 自愈与排障：删 Pod 自动重建、rollout restart、扩缩容、endpoints 更新（`a31a4ca`）
- [x] D6 W7 笔记与 README
- [x] D7 PR 合并（`2cdac05`，2026-12-22）

W7 验证记录：

- `kubectl get nodes -o wide`：3 个节点 Ready
- `kubectl get pods -l app=ops-app`：1/1 Running，`/health` 200
- 删除 Pod 后：旧 Pod `...-jq2qn`（worker2）→ 新 Pod `...-d4sqr`（worker），9 秒 Ready
- 扩容 2 副本：endpoints 为 `10.244.1.11:8000,10.244.2.9:8000`
- `pytest -q`：94 passed（W7 未改应用代码）

K8s 学习记录见 `notes/w7-k8s.md`。

## W8 验收（已合并 PR #8）

- [x] D1 kind 集群基线：3 节点 Ready，K8s v1.32.2；requests/limits、startup/readiness/liveness 探针验证
- [x] D2 Service/CNI/Ingress：NodePort 30080 返回 200；Ingress `demo.local` 返回 200
- [x] D3 故障演练：删 Pod 约 12s 自愈；OOMKilled（Exit Code 137）；错误镜像 ImagePullBackOff
- [x] D4 Helm 与回滚：`nginx:1.27-alpine`，revision 1 → 2，`helm rollback ops-demo 1` 成功
- [x] D5 24h 稳定性观察：2026-12-26 21:37:20 → 2026-12-27 21:37:20；12 次检查，无新增异常重启；Ingress 30080 持续 200；磁盘 2.9–3.0G
- [x] D6 W8 笔记 + README
- [x] D7 提交 PR 并合并（PR #8，fad7d85，2026-12-28）

当前验证：

- `pytest -q`：94 passed（W8 未改应用代码）
- `kubectl get nodes`：3/3 Ready
- Ingress：`30080` 返回 200
- 24h 观察：通过，详见 `notes/w8-k8s.md` 与 `notes/w8-24h-observation-log.txt`
- 观察期唯一重启增长项：`demo-config` 21→45，为 `sleep 3600` 后正常退出（Completed，Exit 0），预期内

W8 学习与演练记录见 `notes/w8-k8s.md`。

## W9 验收（已合并 PR #9）

- [x] D1 kube-prometheus-stack：`helm install kps prometheus-community/kube-prometheus-stack`（chart 96.11.0，namespace `monitoring`；7 个镜像经 `docker save --platform linux/amd64` + `kind load image-archive` 离线导入）；Prometheus 30090、Grafana 30091 通过 firewall + `kubectl port-forward --address 0.0.0.0` 访问。
- [x] D2 ops-demo Grafana 面板：UID `adskzpn`，7 个面板——Running Pods、Pod Restarts (10m)、Pod CPU、Pod Memory、Not Ready Pods、Abnormal Waiting Reason、OOM / Exit 137；PromQL 与正常基线见 `monitoring/grafana-dashboard-ops-demo.json`。
- [x] D3 三类故障演练：OOM（32Mi/100Mi，Exit 137、CrashLoopBackOff、Restart 5）、探针失败（`/not-healthy` 404，恢复后 1/1 Running）、错误镜像（`ops-journey-app:no-such-tag`，ImagePullBackOff、Restart 0）；演练清单在 `monitoring/drills/`，记录见 `notes/w9-monitoring.md`。
- [x] D4 项目 A 遗留：补齐 README W5/W6/W8 差异；设置页与用户管理已完成（PR #10 已合并 75f3b30）；W5 24h 由 W8 24h 补做覆盖与 5 个取舍见 `notes/w5-24h-observation.md`、`notes/project-a-retrospective.md`。
- [x] D5 PR 与合并（PR #9，`5473f40`，2026-12-28）。

当前验证：

- `kubectl get nodes`：3/3 Ready（`ops-lab`，kind 1 控 2 工）
- `kubectl -n monitoring get pods`：Prometheus 2/2、Grafana 3/3、kube-state-metrics 1/1、node-exporter 3/3、operator 1/1 Running
- Prometheus targets：**26 active / 20 up**；6 个 down 是 kind 单控制面未暴露的 kube-proxy×3、etcd、controller-manager、scheduler（预期）
- PromQL：`count(up == 1)` = 20；`sum(kube_pod_status_phase{namespace="default",phase="Running"})` = 7；三类演练期间 `NotReady` 与 `Abnormal Waiting Reason`/`OOM` 面板可见
- 故障演练后 `bad-image` 已删除、`NotReady=0`；`probe-demo`/`oom-demo` 清理完成

> 说明：kube-prometheus-stack 是离线镜像 + 本地 values；`monitoring/values-kps.yaml` 关闭了 Alertmanager 和 admission webhook TLS，仅用于 kind 实验环境，不是生产告警配置。

## 设置页 / 用户管理（PR #10 已合并 75f3b30）

- 仅 `admin` 可访问 `/settings`；可查看用户列表、创建用户、改角色（admin/operator/viewer）、启停、重置密码；只读展示系统状态（版本、scheduler 开关、session 时长、钉钉/企微是否配置，均不返回密钥）。
- 服务级规则：不能停用/降级自己；必须保留至少一个启用管理员；用户变更与审计同一事务提交，审计不记录明文密码或哈希。
- API：`GET/POST /api/v1/auth/users`、`PATCH /api/v1/auth/users/{user_id}`、`POST /api/v1/auth/users/{user_id}/reset-password`；Web：`/settings`、`/settings/users/new`、`/settings/users/{user_id}/reset-password`。
- 验证：`pytest -q` → **122 passed**（原 94 + 28 个 settings/user 测试）；`ruff check app tests` 全绿；`git diff --check` 干净；未新增数据库迁移（沿用 9 张表）。
- 部署验证（kind `ops-lab`）：`ops-journey-app:settings-20261229` 镜像已加载 3 节点；`k8s/ops-app.yaml` 已固定该 tag；admin 登录后 `GET /settings` **200**，viewer 访问 `/settings` **403**，`GET /api/v1/auth/users` admin **200**；审计日志可见 `auth.login` 记录。
- 设计与交付记录：`docs/superpowers/specs/2026-12-28-settings-page-design.md`、`docs/superpowers/plans/2026-12-28-settings-page-plan.md`。
