from fastapi import APIRouter

from app.api.v1 import (
    actions,
    audience,
    audit,
    auth,
    batch,
    brands,
    catalog_library,
    creatives,
    dashboard,
    live,
    live_analysis,
    live_recordings,
    m0,
    refresh,
    system,
    users,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(dashboard.router)
api_router.include_router(live.router)
api_router.include_router(live_analysis.router)
api_router.include_router(live_recordings.router)
api_router.include_router(live_recordings.hosts_router)
api_router.include_router(live_recordings.schedules_router)
api_router.include_router(live_recordings.personas_router)
api_router.include_router(live_recordings.catalog_router)
api_router.include_router(creatives.router)
api_router.include_router(catalog_library.router)
api_router.include_router(refresh.router)
api_router.include_router(batch.router)
api_router.include_router(actions.router)
api_router.include_router(audience.router)
api_router.include_router(audit.router)
api_router.include_router(m0.router)
api_router.include_router(brands.router)
api_router.include_router(system.router)
