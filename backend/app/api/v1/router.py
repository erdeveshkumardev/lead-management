from fastapi import APIRouter

from app.api.v1.endpoints import (
    analytics,
    audit,
    auth,
    events,
    invoices,
    leads,
    masters,
    meta,
    products,
    profile,
    settings_communication,
    super_admin,
    support,
    team,
    tenants,
    webhooks,
)

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(profile.router)
api_router.include_router(super_admin.router)
api_router.include_router(team.router)
api_router.include_router(webhooks.router)
api_router.include_router(leads.router)
api_router.include_router(invoices.router)
api_router.include_router(products.router)
api_router.include_router(analytics.router)
api_router.include_router(tenants.router)
api_router.include_router(masters.router)
api_router.include_router(settings_communication.router)
api_router.include_router(audit.router)
api_router.include_router(meta.router)
api_router.include_router(events.router)

api_router.include_router(support.router)
