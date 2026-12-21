from fastapi import APIRouter

from app.api.v1 import alerts, auth, collect, groups, hosts, inspection, tags

from app.api.v1 import audit, alerts, auth, collect, groups, hosts, inspection, tags
api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(hosts.router)
api_router.include_router(collect.host_collect_router)
api_router.include_router(collect.collect_router)
api_router.include_router(collect.metrics_router)
api_router.include_router(groups.router)
api_router.include_router(tags.router)
api_router.include_router(alerts.rule_router)
api_router.include_router(alerts.event_router)
api_router.include_router(inspection.task_router)
api_router.include_router(inspection.report_router)
api_router.include_router(audit.router)
