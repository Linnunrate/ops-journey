# 架构说明

## 组件图

```mermaid
flowchart TB
    U[浏览器] -->|Cookie / JWT| F[FastAPI]
    F --> W[Jinja2 页面]
    F --> A[API v1]
    W --> S[Service 层]
    A --> S
    S --> DB[(MySQL 8.4)]
    S --> C[SSH 采集器 Paramiko]
    C --> H[Linux 主机]
    S --> E[告警评估器]
    E --> N[钉钉 / 企微 Webhook]
    SCH[APScheduler] --> I[巡检服务]
    S --> I
    I --> DB
    I --> R[HTML 巡检报告]
    S --> AU[审计中间件]
    AU --> DB
