# W5 巡检 24h 长稳观察（项目 A 收尾）

## 结论

项目 A 的 W5 巡检长稳由**后续 W8 的 24h 观察补做覆盖**，不再单独等待一轮连续 24h：

- 真实 VM 上长稳任务 `W6-24h-local-01` 从 `2026-12-21 17:09:58` 运行到 `2026-12-25 09:00:00`，共生成 **141 份报告，全部 `success`、0 失败**。
- 夜间 VM 关机导致 4 个空档（960/970/920/1070 分钟），所以**没有连续 24h**；最长连续窗口约 8 小时 10 分钟。
- 后续 W8 的 24h 观察（12/26 21:37–12/27 21:37）就是补做的连续 24h 观察，覆盖集群/ops-app 稳定性（`notes/w8-k8s.md`、`notes/w8-24h-observation-log.txt`）；W5 定时任务在 W8 的 K8s 库中没有单独记录，因此不把它写成“W5 定时任务连续 24h”。
- 边界如实保留：W5 计划要求 `*/5` 连续 24h，历史任务实际为 `*/10` 且跨夜中断；面试被问时说明这是“跨日 141 次零失败 + W8 连续 24h 补做”的组合证据，不把 W5 说成“连续 24h 采集”。

## 数据来源

- 任务表：`inspection_tasks.id = 4`，名称 `W6-24h-local-01`，目标 `host_id = 4`（`local-01`，`172.18.0.1`），schedule `*/10 * * * *`，`enabled = 1`。
- 数据库：VM 上 W6 Compose 的 MySQL 卷 `ops-journey_mysql_data`，库 `ops`；K8s 里的 `ops-app` 使用独立 MySQL，查不到这批 W5/W6 报告。
- 报告表：`inspection_reports.task_id = 4`；按 `started_at` 统计。

## 逐日统计

| 日期 | 报告数 | 时间窗口（CST） | 说明 |
|---|---:|---|---|
| 2026-12-21 | 3 | 17:09–17:20 | 任务创建后首段 |
| 2026-12-22 | 47 | 09:20–17:00 | VM 开机后继续 |
| 2026-12-23 | 50 | 09:10–17:20 | 最完整的一天 |
| 2026-12-24 | 40 | 08:40–15:10 | 下午关机 |
| 2026-12-25 | 1 | 09:00 | 收尾前最后一次 |
| **合计** | **141** | **12/21 17:09 → 12/25 09:00** | **141 success / 0 failed** |

## 复现步骤

```bash
cd ~/ops-journey
set -a; source .env; set +a    # 取 MYSQL_ROOT_PASSWORD；不要提交 .env
docker compose up -d mysql
docker exec ops-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" ops -e "
  SELECT COUNT(*) AS total,
         SUM(status = 'success') AS success,
         SUM(status = 'failed') AS failed,
         MIN(started_at) AS first_run,
         MAX(started_at) AS last_run
  FROM inspection_reports WHERE task_id = 4;
  SELECT DATE(started_at) AS day, COUNT(*) AS reports,
         MIN(LEFT(started_at, 16)) AS first_run,
         MAX(LEFT(started_at, 16)) AS last_run
  FROM inspection_reports WHERE task_id = 4
  GROUP BY DATE(started_at) ORDER BY day;
"
```

> 说明：MySQL 密码以本机 `.env` 为准；命令行里的示例值来自本次实验环境。查询完如不再需要 W6 数据库，执行 `docker compose stop mysql`，卷保留。

## 收尾动作

- README 的 W5 `24h 长稳观察` 勾选并注明由 W8 24h 补做覆盖；不再把它留成未完成项。
- W8 24h 已补做连续观察，不再为 W5 单独启动新一轮 24h。
