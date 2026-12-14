from fastapi import APIRouter

from app.api.v1 import auth, groups, hosts, tags

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(hosts.router)
api_router.include_router(groups.router)
api_router.include_router(tags.router)
