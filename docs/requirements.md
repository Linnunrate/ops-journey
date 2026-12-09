# 轻量运维平台需求文档 v0.1

- 项目：ops-journey（项目 A）
- 版本：v0.1
- 日期：2026-12-09
- 作者：刘俊成
- 状态：草案；W1 评审后冻结 MVP 范围

## 1. 目标与非目标

### 目标
1. 一个页面维护 50–200 台 Linux 主机资产。
2. 不装 Agent，通过 SSH 批量采集 CPU/内存/磁盘/负载/网络。
3. 定时巡检并生成可下载的 HTML 报告。
4. 阈值告警推送到钉钉/企微，10 秒内送达。
5. 管理员/运维/只读三种角色，关键操作可审计。

### 非目标（MVP 不做）
- 不替代 Prometheus/Grafana，不做长期时序存储；metrics 保留 7 天。
- 不做工单/审批、自动发现、多租户、移动端、AI 根因。
- 不支持 Windows 主机。
- 不做告警升级、值班表、电话/短信。

## 2. 角色与权限

| 能力 | 管理员 | 运维 | 只读 |
| --- | --- | --- | --- |
| 资产查看 | ✓ | ✓ | ✓ |
| 资产增删改/导入 | ✓ | ✓ | ✗ |
| 触发采集 | ✓ | ✓ | ✗ |
| 巡检任务增删改/执行 | ✓ | ✓ | ✗ |
| 巡检报告查看/下载 | ✓ | ✓ | ✓ |
| 告警规则增删改 | ✓ | ✓ | ✗ |
| 告警查看/确认 | ✓ | ✓ | ✗ |
| 审计日志查看 | ✓ | ✓ | ✗ |
| 用户管理 | ✓ | ✗ | ✗ |

权限必须在 API 层校验；前端隐藏按钮不算数。未登录返回 401，越权返回 403。

## 3. 五个 MVP 功能

### F1 资产管理与批量导入
- 主机字段：hostname、ip、ssh_port、username、auth_type（password/key）、group、tags、status、remark。
- 支持增删改查、按分组/标签/关键字筛选、分页。
- CSV 导入 100 条以内；错误行返回行号和字段原因；重复 IP 拦截。
- 验收：100 条导入成功；错误提示可定位；只读角色写接口返回 403。

### F2 无 Agent 采集
- 使用 paramiko SSH 连接，支持密码/密钥两种认证。
- 指标：CPU 使用率、内存使用率、磁盘使用率、负载、网络流量。
- 并发 10，单机超时 10 秒；单台失败不影响其他主机。
- 手动触发 + 定时采集；失败记录原因，支持重试 3 次。
- 验收：50 台模拟主机全量采集 < 60 秒；失败主机有明确错误；不装 Agent。

### F3 巡检任务与 HTML 报告
- 任务配置：目标主机/分组、指标集合、执行周期、是否启用。
- APScheduler 定时执行；支持手动执行一次。
- 报告内容：巡检时间、主机总数、异常主机、每台指标表格、失败原因。
- 报告可下载 HTML；任务失败可重试；执行日志可追溯。
- 验收：定时任务稳定运行 24 小时；报告可下载并包含异常明细。

### F4 告警规则与通知
- 规则字段：指标、比较符、阈值、持续 N 次、级别、静默窗口、通知渠道。
- 告警收敛：同一主机同一指标 5 分钟内只通知一次；恢复时发恢复通知。
- 渠道：钉钉/企微 Webhook；10 秒内送达；失败重试 2 次并记录。
- 验收：阈值触发、恢复通知、重复告警被收敛、Webhook 10 秒内收到。

### F5 审计与权限
- 审计动作：登录、资产增删改、批量导入、任务执行、告警确认、用户变更。
- 审计字段：操作人、动作、资源类型、资源 ID、时间、来源 IP、结果。
- 支持按时间/操作人/动作筛选。
- 验收：只读角色无法写；关键操作全部有审计记录。

## 4. 非功能需求
- 部署：`docker compose up -d` 后 3 分钟内可访问登录页。
- 接口：FastAPI 自动生成 `/docs`；核心接口有 pytest，覆盖率 ≥ 60%。
- 安全：密码和 SSH 凭据加密存储，不落明文；JWT 登录；登录失败 5 次锁 10 分钟。
- 性能：50 台主机采集 < 60 秒；列表接口分页，单页 ≤ 50 条。
- 可维护：ruff + pytest 进 CI；README 含架构图、部署步骤、常见问题。
- 数据：MySQL 8；metrics 保留 7 天，定时清理。

## 5. 数据模型（首版 9 张表）
| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| users | id, username, password_hash, role, is_active | 三角色 |
| hosts | id, hostname, ip, ssh_port, username, auth_type, secret_encrypted, group_id, tags JSON, status | 资产主表 |
| host_groups | id, name, parent_id | 分组树 |
| metrics | id, host_id, metric, value, collected_at | 7 天时序 |
| inspection_tasks | id, name, target_type, target_id, metrics JSON, schedule, enabled | 巡检任务 |
| inspection_reports | id, task_id, status, summary JSON, html_path, started_at, finished_at | 报告 |
| alert_rules | id, name, metric, operator, threshold, duration, severity, silence_minutes, channels JSON, enabled | 告警规则 |
| alert_events | id, rule_id, host_id, metric, value, status, triggered_at, acknowledged_by, acknowledged_at | 告警事件 |
| audit_logs | id, user_id, action, resource_type, resource_id, detail JSON, ip, created_at | 审计 |

说明：tags、channels 用 JSON 字段，不单独建表；比原计划多 report/audit 两张，属于必要拆分。

## 6. API 草案（首版约 18 个）
- 认证：POST /api/auth/login、GET /api/auth/me
- 资产：GET/POST /api/hosts、GET/PUT/DELETE /api/hosts/{id}、POST /api/hosts/import
- 采集：GET /api/hosts/{id}/metrics、POST /api/hosts/{id}/collect
- 巡检：GET/POST /api/tasks、POST /api/tasks/{id}/run、GET /api/reports/{id}
- 告警：GET/POST /api/alert-rules、GET /api/alerts、POST /api/alerts/{id}/ack
- 审计：GET /api/audit-logs

## 7. 里程碑
- W2：数据模型 + JWT + 资产 CRUD + Alembic。
- W3：CSV 导入 + 前端资产页 + RBAC。
- W4：SSH 采集 + 并发 + 错误处理。
- W5：APScheduler + 巡检报告。
- W6：告警规则 + 收敛 + Webhook + 审计 + Docker Compose。
- W7：K8s 基础，项目 A 冻结功能。

## 8. 待确认（W2 第一天定）
1. 前端：Vue3 + Element Plus，还是 Jinja2 + Bootstrap？先 API 优先，W3 再定。
2. 数据库：统一 MySQL 8（compose 起），不用 SQLite，避免 SQL 差异。
3. 告警渠道：先钉钉 Webhook，企微后加。
4. 采集频率默认 5 分钟；metrics 保留 7 天。
