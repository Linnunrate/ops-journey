from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.core.config import settings
from app.web.alerts_routes import router as alerts_web_router
from app.web.routes import router as web_router
from app.core.audit_middleware import AuditMiddleware
from app.web.audit_routes import router as audit_web_router
from app.web.settings_routes import router as settings_web_router

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.scheduler_enabled:
        from app.services.scheduler import start_scheduler, stop_scheduler

        start_scheduler()
    yield
    if settings.scheduler_enabled:
        from app.services.scheduler import stop_scheduler

        stop_scheduler()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    debug=settings.debug,
    lifespan=lifespan,
)
app.add_middleware(AuditMiddleware)
app.include_router(api_router, prefix="/api/v1")
app.include_router(web_router)
app.include_router(audit_web_router)
app.include_router(alerts_web_router)
app.include_router(settings_web_router)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "version": settings.app_version}
