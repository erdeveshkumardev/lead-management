"""
Meta (Facebook / Instagram) Lead Ads.

  Super admin  : /meta/platform...   enters the platform's Meta app (App ID, App Secret) once and sees the
                                     addresses to paste into the Meta developer dashboard.
  Company admin: /meta/status, /meta/connect/..., /meta/disconnect
                                     "Connect with Facebook": sign in, choose a Page, done.
  Facebook     : /meta/callback      where Facebook sends the person back after the sign-in.

Shared integration diagnostics expose delivery metadata only; Page tokens and lead payloads are not exposed.
"""
import logging
from uuid import uuid4
from pymongo.errors import DuplicateKeyError
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.core import rate_limiter
from app.core.audit import audit
from app.core.config import settings
from app.core.crypto import decrypt_str, encrypt_str, looks_masked, mask_secret
from app.core.database import get_document_by_id
from app.core.deps import INACTIVE_TENANT_STATUSES, AuthContext, get_client_ip, require_permission, require_roles, resolve_tenant_id
from app.core.security import constant_time_equals
from app.models.meta_connection import MetaPendingConnection
from app.models.tenant import Tenant, generate_verify_token
from app.models.user import User
from app.services import meta_service
from app.services.meta_service import MetaError

logger = logging.getLogger("app.meta")
router = APIRouter(prefix="/meta", tags=["Meta (Facebook) Lead Ads"])

superadmin = require_roles("super_admin")
company_settings = require_permission("settings_manage")

_APP_ID_RE = re.compile(r"^\d{6,20}$")
_CONFIG_ID_RE = re.compile(r"^\d{6,30}$")
_APP_SECRET_RE = re.compile(r"^[A-Za-z0-9]{16,64}$")
_ACCESS_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-|.:]{20,1024}$")
_COOKIE_PATH = f"{settings.API_V1_STR}/meta"


# =============================================================== platform (super admin)
class PlatformUpdate(BaseModel):
    app_id: Optional[str] = Field(default=None, max_length=30)
    app_secret: Optional[str] = Field(default=None, max_length=128)
    system_access_token: Optional[str] = Field(default=None, max_length=1024)
    login_config_id: Optional[str] = Field(default=None, max_length=30)
    graph_version: Optional[str] = Field(default=None, max_length=10)


def _platform_view(cfg) -> Dict[str, Any]:
    return {
        "configured": meta_service.is_ready(cfg),
        "app_id": (cfg.meta_app_id or "") if cfg else "",
        "has_app_secret": bool(cfg and cfg.meta_app_secret),
        "app_secret": mask_secret(cfg.meta_app_secret) if cfg else "",
        "has_system_token": bool(cfg and cfg.meta_system_access_token),
        "system_access_token": mask_secret(cfg.meta_system_access_token) if cfg else "",
        "login_config_id": (cfg.meta_login_config_id or "") if cfg else "",
        "graph_version": cfg.meta_graph_version if cfg else settings.META_GRAPH_API_VERSION,
        "verify_token": (decrypt_str(cfg.meta_verify_token) or "") if cfg else "",
        "webhook_url": meta_service.webhook_url(),
        "redirect_uri": meta_service.redirect_uri(),
        "permissions": meta_service.SCOPES,
        "updated_at": cfg.updated_at if cfg else None,
    }


@router.get("/platform")
async def get_platform_settings(ctx: AuthContext = Depends(superadmin)):
    cfg = await meta_service.get_platform_config(create=True)
    return {"status": "success", **_platform_view(cfg)}


@router.put("/platform")
async def update_platform_settings(payload: PlatformUpdate, ctx: AuthContext = Depends(superadmin)):
    cfg = await meta_service.get_platform_config(create=True)
    changed = []
    if payload.app_id is not None:
        app_id = payload.app_id.strip()
        if app_id and not _APP_ID_RE.match(app_id):
            raise HTTPException(status_code=400, detail="The App ID must be the number shown in Meta for Developers (digits only).")
        if app_id != (cfg.meta_app_id or ""):
            cfg.meta_app_id = app_id or None
            changed.append("app_id")
    if payload.app_secret is not None and not looks_masked(payload.app_secret):
        secret = payload.app_secret.strip()
        if secret and not _APP_SECRET_RE.match(secret):
            raise HTTPException(status_code=400, detail="The App Secret looks wrong (letters and digits only, usually 32 characters).")
        if secret != (decrypt_str(cfg.meta_app_secret) or ""):
            cfg.meta_app_secret = encrypt_str(secret) if secret else None
            changed.append("app_secret")
    if payload.system_access_token is not None and not looks_masked(payload.system_access_token):
        token = payload.system_access_token.strip()
        if token and not _ACCESS_TOKEN_RE.match(token):
            raise HTTPException(status_code=400, detail="The Meta Access Token format looks wrong (no spaces allowed, min 20 chars).")
        if token != (decrypt_str(cfg.meta_system_access_token) or ""):
            cfg.meta_system_access_token = encrypt_str(token) if token else None
            changed.append("system_access_token")
    if payload.login_config_id is not None:
        config_id = payload.login_config_id.strip()
        if config_id and not _CONFIG_ID_RE.match(config_id):
            raise HTTPException(status_code=400, detail="The Configuration ID (config_id) must be digits only from Facebook Login for Business.")
        if config_id != (cfg.meta_login_config_id or ""):
            cfg.meta_login_config_id = config_id or None
            changed.append("login_config_id")
    if payload.graph_version is not None:
        version = payload.graph_version.strip()
        if not meta_service.valid_graph_version(version):
            raise HTTPException(status_code=400, detail="The Graph API version must look like v25.0.")
        if version != cfg.meta_graph_version:
            cfg.meta_graph_version = version
            changed.append("graph_version")
    if changed:
        cfg.updated_at = datetime.utcnow()
        cfg.updated_by = ctx.email
        await cfg.save()
    await audit("meta.platform_updated", ctx=ctx, entity_type="platform", entity_id="meta",
                details={"changed": ", ".join(changed) or "nothing"})  # never the values
    return {"status": "success", "message": "Meta app settings saved.", **_platform_view(cfg)}


@router.post("/platform/regenerate-verify-token")
async def regenerate_platform_verify_token(ctx: AuthContext = Depends(superadmin)):
    cfg = await meta_service.get_platform_config(create=True)
    cfg.meta_verify_token = encrypt_str(generate_verify_token())
    cfg.updated_at = datetime.utcnow()
    cfg.updated_by = ctx.email
    await cfg.save()
    await audit("meta.platform_verify_token_rotated", ctx=ctx, entity_type="platform", entity_id="meta")
    return {"status": "success", "message": "New verify token created. Paste it into the Webhooks screen of your Meta app.",
            **_platform_view(cfg)}


@router.post("/platform/test")
async def test_platform_settings(ctx: AuthContext = Depends(superadmin)):
    """Checks with Meta that the App ID and App Secret belong together."""
    await rate_limiter.enforce(f"metatest:{ctx.user_id}", 6, 60, "Too many tests. Please wait a minute.")
    cfg = await meta_service.get_platform_config()
    if not meta_service.is_ready(cfg):
        raise HTTPException(status_code=400, detail="Enter and save the App ID and App Secret first.")
    try:
        await meta_service.verify_app_credentials(cfg)
    except MetaError as exc:
        await audit("meta.platform_test", ctx=ctx, entity_type="platform", entity_id="meta", status="failure")
        raise HTTPException(status_code=400, detail=str(exc))
    await audit("meta.platform_test", ctx=ctx, entity_type="platform", entity_id="meta")
    return {"status": "success", "message": "Meta accepted the App ID and App Secret."}


# =============================================================== company (Connect with Facebook)
class SelectPageRequest(BaseModel):
    page_id: str = Field(min_length=1, max_length=40)


async def _company_tenant(ctx: AuthContext) -> Tenant:
    tenant_id = await resolve_tenant_id(ctx)  # also refuses platform administrators
    tenant = await get_document_by_id(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Company not found")
    return tenant


def _connection_view(tenant: Tenant) -> Dict[str, Any]:
    fb = tenant.integrations.facebook
    via_login = fb.connected_via == "oauth" and bool(fb.api_key and fb.account_id)
    return {
        "connected": via_login,
        "page_id": fb.account_id if via_login else None,
        "page_name": fb.page_name if via_login else None,
        "connected_via": fb.connected_via,
        "is_enabled": fb.is_enabled,
    }


async def _pending_pages(tenant_id: str, user_id: str):
    pending = await MetaPendingConnection.find_one({"tenant_id": tenant_id, "user_id": user_id})
    if pending and pending.expires_at <= datetime.utcnow():
        await MetaPendingConnection.get_motor_collection().delete_one({"_id": pending.id, "session_id": pending.session_id})
        return None
    return pending


@router.get("/status")
async def meta_status(ctx: AuthContext = Depends(company_settings)):
    tenant = await _company_tenant(ctx)
    cfg = await meta_service.get_platform_config()
    pending = await _pending_pages(str(tenant.id), ctx.user_id)
    pending_pages = pending.pages if pending else []
    page_ids = [p["id"] for p in pending_pages]
    owners = await Tenant.get_motor_collection().find(
        {"integrations.facebook.account_id": {"$in": page_ids},
         "integrations.facebook.connected_via": {"$in": ["oauth", "manual"]}},
        {"integrations.facebook.account_id": 1},
    ).to_list(length=None) if page_ids else []
    ownership = {}
    for owner in owners:
        pid = owner["integrations"]["facebook"]["account_id"]
        ownership.setdefault(pid, set()).add(str(owner["_id"]))
    pages = [{"id": p["id"], "name": p["name"],
              "availability": ("unavailable" if ownership.get(p["id"], set()) - {str(tenant.id)}
                               else "connected" if tenant.integrations.facebook.connected_via == "oauth"
                               and tenant.integrations.facebook.account_id == p["id"] else "available")}
             for p in pending_pages]
    return {"status": "success", "platform_ready": meta_service.is_ready(cfg),
            "permissions": meta_service.SCOPES, **_connection_view(tenant), "pending_pages": pages}


@router.post("/connect/start")
async def connect_start(request: Request, response: Response, ctx: AuthContext = Depends(company_settings)):
    tenant = await _company_tenant(ctx)
    await rate_limiter.enforce(f"metastart:{ctx.user_id}", 10, 300, "Too many attempts. Please wait a few minutes.")
    cfg = await meta_service.get_platform_config()
    if not meta_service.is_ready(cfg):
        raise HTTPException(status_code=409, detail="The platform administrator has not set up the Meta app yet. "
                                                    "Ask them to complete Meta settings first.")
    nonce = meta_service.new_nonce()
    state = meta_service.make_state(str(tenant.id), ctx.user_id, nonce)
    # The nonce is also kept in a cookie of THIS browser, so a login link cannot be used from another person's browser.
    response.set_cookie(meta_service.NONCE_COOKIE, nonce, max_age=meta_service.STATE_TTL_SECONDS, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path=_COOKIE_PATH)
    await audit("meta.connect_started", ctx=ctx, entity_type="tenant", entity_id=str(tenant.id))
    return {"status": "success", "url": await meta_service.authorize_url(cfg, state)}


@router.get("/callback", include_in_schema=False)
async def connect_callback(request: Request, code: Optional[str] = None, state: Optional[str] = None,
                           error: Optional[str] = None):
    """Facebook sends the browser back here. Only short, fixed result codes are passed on to the web page."""
    home = (settings.FRONTEND_BASE_URL or "").strip(" /") + "/"

    def back(result: str, reason: Optional[str] = None, keep_cookie: bool = False) -> RedirectResponse:
        query = {"meta": result}
        if reason:
            query["reason"] = reason
        redirect = RedirectResponse(f"{home}?{urlencode(query)}", status_code=303)
        if not keep_cookie:
            redirect.delete_cookie(meta_service.NONCE_COOKIE, path=_COOKIE_PATH)
        return redirect

    await rate_limiter.enforce(f"metacb:{get_client_ip(request)}", 30, 60, "Too many requests. Please retry later.")
    try:
        claims = meta_service.read_state(state or "")
    except jwt.InvalidTokenError:
        return back("error", "state", keep_cookie=True)  # a stray or forged call must not end a genuine sign-in
    if not constant_time_equals(request.cookies.get(meta_service.NONCE_COOKIE), claims.get("nonce")):
        return back("error", "state", keep_cookie=True)  # not the browser that started the sign-in
    if error or not code:
        return back("error", "denied")  # the person pressed "Cancel" on Facebook

    cfg = await meta_service.get_platform_config()
    if not meta_service.is_ready(cfg):
        return back("error", "platform")

    tenant_id, user_id = str(claims["tid"]), str(claims["sub"])
    tenant = await get_document_by_id(Tenant, tenant_id)
    user = await get_document_by_id(User, user_id)
    allowed = bool(
        tenant and user and user.is_active and user.tenant_id == tenant_id
        and (tenant.status or "ACTIVE").upper() not in INACTIVE_TENANT_STATUSES
        and (user.role == "company_admin" or (user.permissions or {}).get("settings_manage"))
    )
    if not allowed:
        return back("error", "tenant")

    try:
        user_token = await meta_service.extend_user_token(cfg, await meta_service.exchange_code(cfg, code))
        pages = await meta_service.list_pages(user_token)
    except MetaError as exc:
        logger.warning("Meta sign-in could not be completed: %s", exc)
        return back("error", "meta")
    if not pages:
        return back("error", "nopages")

    now = datetime.utcnow()
    try:
        await MetaPendingConnection.get_motor_collection().update_one(
            {"tenant_id": tenant_id, "user_id": user_id},
            {"$set": {"session_id": uuid4().hex,
                      "pages": [{"id": p["id"], "name": p["name"], "token": encrypt_str(p["token"])} for p in pages],
                      "created_at": now,
                      "expires_at": now + timedelta(minutes=meta_service.PENDING_TTL_MINUTES)}},
            upsert=True,
        )
    except DuplicateKeyError:
        return back("error", "state")
    await audit("meta.pages_loaded", request=request, tenant_id=tenant_id, actor_id=user_id,
                actor_email=str(user.email), actor_role=user.role, entity_type="tenant", entity_id=tenant_id,
                details={"pages": len(pages)})
    return back("connected")


@router.post("/connect/select")
async def connect_select(payload: SelectPageRequest, ctx: AuthContext = Depends(company_settings)):
    tenant = await _company_tenant(ctx)
    tenant_id = str(tenant.id)
    pending = await _pending_pages(tenant_id, ctx.user_id)
    if not pending or pending.user_id != ctx.user_id:
        raise HTTPException(status_code=400, detail="The Facebook sign-in has expired. Click \"Connect with Facebook\" again.")
    page = next((p for p in pending.pages if p.get("id") == payload.page_id), None)
    if not page:
        raise HTTPException(status_code=404, detail="That Page is not in your list. Click \"Connect with Facebook\" again.")

    # one Facebook Page can feed only one company
    other = await Tenant.find_one({"integrations.facebook.account_id": page["id"],
                                   "integrations.facebook.connected_via": {"$in": ["oauth", "manual"]},
                                   "_id": {"$ne": tenant.id}})
    if other:
        raise HTTPException(status_code=409, detail={
            "code": "META_PAGE_ALREADY_CONNECTED",
            "message": "This Facebook Page is already connected to another workspace. Disconnect it there before connecting it here.",
        })

    fb = tenant.integrations.facebook
    page_token = decrypt_str(page["token"])
    try:
        await meta_service.subscribe_page(page["id"], page_token or "")
    except MetaError as exc:
        await audit("meta.page_connect_failed", ctx=ctx, entity_type="tenant", entity_id=tenant_id, status="failure",
                    details={"page_id": page["id"]})
        raise HTTPException(status_code=400, detail=str(exc))

    if fb.connected_via == "oauth" and fb.account_id and fb.account_id != page["id"]:
        try:  # leaving the previous Page: stop its notifications
            await meta_service.unsubscribe_page(fb.account_id, decrypt_str(fb.api_key) or "")
        except MetaError:
            pass

    fb.is_enabled = True
    fb.api_key = page["token"]  # already encrypted
    fb.account_id = page["id"]
    fb.page_name = page["name"]
    fb.connected_via = "oauth"
    fb.connection_id = uuid4().hex
    fb.status = "Connected"
    fb.last_sync_at = datetime.utcnow()
    fb.last_sync_status = "Page connected"
    tenant.updated_at = datetime.utcnow()
    try:
        await tenant.save()
    except DuplicateKeyError:
        # Do not unsubscribe: a concurrent winning connection owns the subscription.
        raise HTTPException(status_code=409, detail={"code": "META_PAGE_ALREADY_CONNECTED", "message": "This Facebook Page is already connected to another workspace. Disconnect it there before connecting it here."})
    await MetaPendingConnection.get_motor_collection().delete_one({"_id": pending.id, "session_id": pending.session_id})
    await audit("meta.page_connected", ctx=ctx, entity_type="tenant", entity_id=tenant_id,
                details={"page_id": page["id"], "page_name": page["name"]})
    return {"status": "success", "message": f"Facebook Page \"{page['name']}\" is connected. New leads will arrive automatically.",
            **_connection_view(tenant)}


@router.post("/disconnect")
async def disconnect(ctx: AuthContext = Depends(company_settings)):
    tenant = await _company_tenant(ctx)
    fb = tenant.integrations.facebook
    if fb.connected_via != "oauth" or not fb.account_id:
        raise HTTPException(status_code=400, detail="No Facebook Page is connected through Facebook sign-in.")
    page_id = fb.account_id
    try:
        await meta_service.unsubscribe_page(page_id, decrypt_str(fb.api_key) or "")
    except MetaError as exc:  # e.g. the token was already revoked: the local connection is removed anyway
        logger.info("Page %s could not be unsubscribed at Meta: %s", page_id, exc)
    fb.api_key = None
    fb.account_id = None
    fb.page_name = None
    fb.connected_via = None
    fb.connection_id = None
    fb.is_enabled = False
    fb.status = "Not Configured"
    fb.last_sync_status = "Page disconnected"
    tenant.updated_at = datetime.utcnow()
    await tenant.save()
    await audit("meta.page_disconnected", ctx=ctx, entity_type="tenant", entity_id=str(tenant.id), details={"page_id": page_id})
    return {"status": "success", "message": "Facebook Page disconnected.", **_connection_view(tenant)}
