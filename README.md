# ops-journey

轻量运维平台，Python 运维开发实习项目。目标是覆盖“资产管理 → 无 Agent 采集 → 巡检报告 → 告警”的最小闭环，同时练习 FastAPI、MySQL、Docker、Alembic、JWT 和 pytest。

当前进度：W2 完成（D1–D7）。已完成 FastAPI 骨架、MySQL 容器、核心数据模型、JWT 登录与三种角色、资产 CRUD、分组树、标签聚合、API 测试和 W2 自审。

## 技术栈

- Python 3.11 + FastAPI + Pydantic v2
- SQLAlchemy 2.0 + Alembic + MySQL 8.4
- JWT（PyJWT）+ bcrypt（passlib）
- Docker Compose（MySQL）
- pytest + httpx + pytest-cov

## 目录结构

```text
app/
  api/v1/          auth / hosts / groups / tags 路由
  core/            配置与 JWT、密码哈希
  db/              Base 与 Session
  models/          9 张核心表
  schemas/         请求与响应模型
alembic/           数据库迁移
docs/              需求文档与项目原型
notes/             W1 Linux/Git 学习记录
scripts/           seed_user.py 初始用户脚本
tests/             API 测试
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

当前结果：`14 passed`，覆盖率约 `93%`。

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
| GET/POST | `/api/v1/hosts` | 主机列表/创建 | 登录 / admin+operator |
| GET/PATCH/DELETE | `/api/v1/hosts/{host_id}` | 主机详情/更新/删除 | 登录 / admin+operator |
| GET/POST | `/api/v1/groups` | 分组树/创建 | 登录 / admin+operator |
| GET/PATCH/DELETE | `/api/v1/groups/{group_id}` | 分组子树/更新/删除 | 登录 / admin+operator |
| GET | `/api/v1/tags` | 标签及主机数 | 登录 |

主机列表支持：`page`、`page_size`、`keyword`、`group_id`、`status`、`tag`。

## 角色

- `admin`：全部权限，用户管理
- `operator`：资产、分组读写，不能管理用户
- `viewer`：只读

权限在 API 层校验，前端隐藏按钮不作为安全边界。

## 当前 W2 验收

- [x] D1 FastAPI 骨架 + `/health` + `/docs`
- [x] D2 MySQL Compose + 9 张表 + Alembic
- [x] D3 JWT 登录 + 三角色 + 401/403
- [x] D4 资产 CRUD + 分页/关键词/筛选
- [x] D5 分组树 + 标签聚合 + 非空删除保护
- [x] D6 pytest + README
- [x] D7 自审、合并 PR #1

## 说明

- `.env` 不入库；`SECRET_KEY`、数据库密码不要提交。
- `docs/requirements.md` 是 W2 的范围基线，原型在 `docs/prototype/`。
- 当前数据库模型按需求文档实现 9 张表；标签用 `hosts.tags` JSON 字段，暂不做独立标签表。
- W2 已合并到 `main`（PR #1，2026-12-14）；后续从 `main` 拉新分支继续。
