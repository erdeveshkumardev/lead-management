"""
Meta (Facebook / Instagram) Lead Ads.

  Super admin  : /meta/platform...   enters the platform's Meta app (App ID, App Secret) once and sees the
                                     addresses to paste into the Meta developer dashboard.
  Company admin: /meta/status, /meta/connect/..., /meta/disconnect
                                     "Connect with Facebook": sign in, choose a Page, done.
  Facebook     : /meta/callback      where Facebook sends the person back after the sign-in.

Shared integration diagnostics expose delivery metadata only; Page tokens and lead payloads are not exposed.
"""
import asyncio
import logging
from uuid import uuid4
from pymongo.errors import DuplicateKeyError
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, List, Literal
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
from app.services import meta_service, meta_page_registry
from app.services.meta_service import MetaError
from app.services.meta_form_mapping import FormMapping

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
    page_id: str = Field(min_length=1, max_length=40, pattern=r"^[0-9]+$")


class SelectPagesRequest(BaseModel):
    page_ids: List[str] = Field(min_length=1, max_length=10)


async def _company_tenant(ctx: AuthContext) -> Tenant:
    tenant_id = await resolve_tenant_id(ctx)  # also refuses platform administrators
    tenant = await get_document_by_id(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Company not found")
    return tenant


async def _connection_view(tenant: Tenant) -> Dict[str, Any]:
    fb = tenant.integrations.facebook
    rows = await meta_page_registry.connected_pages(str(tenant.id))
    primary = next((row for row in rows if row["_id"] == fb.account_id), rows[0] if rows else None)
    return {
        "connected": bool(rows),
        "page_id": primary["_id"] if primary else None,
        "page_name": primary["name"] if primary else None,
        "connected_via": "oauth" if rows else fb.connected_via,
        "is_enabled": fb.is_enabled,
        "connected_pages": [meta_page_registry.public_page(row, fb.is_enabled) for row in rows],
        "unfinished_pages": [{"page_id": row["_id"], "page_name": row["name"], "state": row["state"]}
                             for row in await meta_page_registry.unfinished_pages(str(tenant.id))],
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
    if page_ids:
        async for row in meta_page_registry.pages().find({"_id": {"$in": page_ids}}, {"tenant_id": 1, "state": 1}):
            ownership.setdefault(row["_id"], set()).add(row["tenant_id"])
    view = await _connection_view(tenant)
    connected_ids = {p["page_id"] for p in view["connected_pages"]}
    pages = [{"id": p["id"], "name": p["name"],
              "availability": ("unavailable" if ownership.get(p["id"], set()) - {str(tenant.id)}
                               else "connected" if p["id"] in connected_ids else "available")}
             for p in pending_pages]
    return {"status": "success", "platform_ready": meta_service.is_ready(cfg),
            "permissions": meta_service.SCOPES, **view, "pending_pages": pages}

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
        identity = await meta_service.login_identity(user_token)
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
                      "pages": [{"id": p["id"], "name": p["name"], "token": encrypt_str(p["token"]), **identity} for p in pages],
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


async def _connect_pages(ids, ctx, *, single=False):
    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    ids = list(dict.fromkeys(ids))
    if not ids or any(not pid.isascii() or not pid.isdigit() or len(pid) > 40 for pid in ids):
        raise HTTPException(status_code=400, detail="Invalid Facebook Page selection.")
    async with meta_page_registry.tenant_operation(tid):
        tenant = await _company_tenant(ctx)
        pending = await _pending_pages(tid, ctx.user_id)
        if not pending:
            raise HTTPException(status_code=400, detail="The Facebook sign-in has expired. Click Connect with Facebook again.")
        allowed = {p["id"]: p for p in pending.pages}
        if any(pid not in allowed for pid in ids):
            raise HTTPException(status_code=404, detail="A selected Page is not in your authorized list. Sign in again.")
        results = []
        for pid in ids:
            page = allowed[pid]
            try:
                await meta_page_registry.connect(tenant, page, ctx.user_id)
                results.append({"page_id": pid, "page_name": page["name"], "status": "connected"})
                await audit("meta.page_connected", ctx=ctx, entity_type="tenant", entity_id=tid,
                            details={"page_id": pid, "page_name": page["name"]})
            except (MetaError, HTTPException) as exc:
                await audit("meta.page_connect_failed", ctx=ctx, entity_type="tenant", entity_id=tid,
                            status="failure", details={"page_id": pid})
                if single:
                    if isinstance(exc, HTTPException):
                        raise
                    raise HTTPException(status_code=400, detail=str(exc))
                detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                message = detail.get("message", "Page connection failed.") if isinstance(detail, dict) else str(detail)
                results.append({"page_id": pid, "page_name": page["name"], "status": "failed", "message": message,
                                "code": detail.get("code") if isinstance(detail, dict) else "META_CONNECT_FAILED"})
        succeeded = {row["page_id"] for row in results if row["status"] == "connected"}
        session_query = {"_id": pending.id, "session_id": pending.session_id}
        if len(succeeded) == len(ids):
            await MetaPendingConnection.get_motor_collection().delete_one(session_query)
        elif succeeded:
            await MetaPendingConnection.get_motor_collection().update_one(session_query,
                {"$pull": {"pages": {"id": {"$in": list(succeeded)}}}})
        tenant = await _company_tenant(ctx)
        message = (f"{len(succeeded)} Facebook Page(s) connected." if len(succeeded) == len(ids)
                   else f"{len(succeeded)} of {len(ids)} Pages connected. Review the remaining results.")
        return {"status": "success" if len(succeeded) == len(ids) else "partial",
                "message": message, "results": results, **await _connection_view(tenant)}


@router.post("/connect/select")
async def connect_select(payload: SelectPageRequest, ctx: AuthContext = Depends(company_settings)):
    return await _connect_pages([payload.page_id], ctx, single=True)


@router.post("/connect/select-many")
async def connect_many(payload: SelectPagesRequest, ctx: AuthContext = Depends(company_settings)):
    return await _connect_pages(payload.page_ids, ctx)


@router.post("/disconnect")
async def disconnect(page_id: Optional[str] = None, ctx: AuthContext = Depends(company_settings)):
    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    async with meta_page_registry.tenant_operation(tid):
        tenant = await _company_tenant(ctx)
        rows = await meta_page_registry.connected_pages(tid)
        if not page_id:
            if len(rows) != 1:
                raise HTTPException(status_code=400, detail="Select a connected Facebook Page to disconnect.")
            page_id = rows[0]["_id"]
        if not page_id.isascii() or not page_id.isdigit() or len(page_id) > 40:
            raise HTTPException(status_code=400, detail="Invalid Facebook Page ID.")
        warning = await meta_page_registry.disconnect(tenant, page_id)
        await audit("meta.page_disconnected", ctx=ctx, entity_type="tenant", entity_id=tid,
                    details={"page_id": page_id})
        tenant = await _company_tenant(ctx)
        return {"status": "success", "message": warning or "Facebook Page disconnected.",
                "warning": warning, **await _connection_view(tenant)}


@router.post("/pages/{page_id}/check")
async def check_page_connection(page_id: str, ctx: AuthContext = Depends(company_settings)):
    from app.services import meta_authorization
    from app.core.crypto import decrypt_str

    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    if not page_id.isascii() or not page_id.isdigit() or len(page_id) > 40:
        raise HTTPException(status_code=400, detail="Invalid Facebook Page ID.")
    row = await meta_page_registry.pages().find_one({"_id": page_id, "tenant_id": tid, "state": "connected"})
    if not row:
        raise HTTPException(status_code=404, detail="Facebook Page not found in this workspace.")
    await rate_limiter.enforce(f"metahealth:{tid}:{page_id}", 2, 60, "Please wait before checking this Page again.")
    owner = await meta_authorization.authorized_page(page_id)
    if not owner or str(owner.id) != tid:
        raise HTTPException(status_code=409, detail="Enable the integration or reconnect this Page before checking it.")
    result = await meta_service.check_page_health(page_id, decrypt_str(owner.encrypted_token) or "")
    await meta_page_registry.record_health(owner, result)
    return {"status": "success", "health": result, **await _connection_view(await _company_tenant(ctx))}


class PagePicturesRequest(BaseModel):
    page_ids: List[str] = Field(min_length=1, max_length=12)


@router.post("/pages/pictures")
async def page_pictures(payload: PagePicturesRequest, response: Response,
                        ctx: AuthContext = Depends(company_settings)):
    """Decorative profile photos only. Access is restricted to the current workspace."""
    from app.services.meta_pictures import thumbnails
    tenant = await _company_tenant(ctx)
    if any(not pid.isascii() or not pid.isdigit() or len(pid) > 40 for pid in payload.page_ids):
        raise HTTPException(400, "Invalid Facebook Page ID.")
    response.headers["Cache-Control"] = "private, no-store"
    # An optional image should never prevent the connection manager from loading.
    if not await rate_limiter.hit(f"meta-pictures:{tenant.id}", 20, 60):
        return {"images": {}}
    return {"images": await thumbnails(str(tenant.id), payload.page_ids)}


class FormSelectionRequest(BaseModel):
    form_ids: List[str] = Field(min_length=1, max_length=10000)
    history_range: Literal["0", "7", "30", "60", "90", "all"] = "0"
    auto_reconcile: bool = True
    mappings: Optional[Dict[str, FormMapping]] = Field(default=None, max_length=10000)


class HistoryRequest(BaseModel):
    period: Literal["7", "30", "60", "90", "all"] = "all"
    form_id: Optional[str] = None


async def _load_forms(owner):
    from app.services import meta_history
    try:
        return await asyncio.wait_for(meta_history.graph_forms(owner), timeout=45)
    except (MetaError, ValueError, asyncio.TimeoutError):
        raise HTTPException(502, "Could not load Facebook Forms. Check Page access and Leads Access permissions, then retry.")


@router.get("/pages/{page_id}/forms")
async def page_forms(page_id: str, ctx: AuthContext = Depends(company_settings)):
    from app.services import meta_history, meta_authorization, meta_form_mapping
    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    owner = await meta_history.owned(tid, page_id)
    await rate_limiter.enforce(f"metaforms:{tid}:{page_id}", 12, 60)
    forms = await _load_forms(owner)
    current = await meta_history.owned(tid, page_id)
    if meta_authorization.connection_version(current) != meta_authorization.connection_version(owner):
        raise HTTPException(409, "Connection changed. Refresh Forms and try again.")
    row = await meta_page_registry.pages().find_one({"_id": page_id, "tenant_id": tid})
    return {"forms": forms, "selected_ids": [f["id"] for f in current.selected_forms or []],
            "form_mode": current.form_mode, "auto_reconcile": bool(row.get("auto_reconcile")),
            "jobs": await meta_history.history(tid, page_id),
            "mappings": {f["id"]: f.get("mapping", {}) for f in current.selected_forms or []},
            "mapping_options": await meta_form_mapping.options(tid), "can_assign": ctx.has("leads_assign")}


@router.put("/pages/{page_id}/forms")
async def save_page_forms(page_id: str, payload: FormSelectionRequest, ctx: AuthContext = Depends(company_settings)):
    from app.services import meta_history, meta_authorization, meta_form_mapping
    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    ids = list(dict.fromkeys(payload.form_ids))
    if not ids or any(not meta_history.numeric(fid) for fid in ids):
        raise HTTPException(400, "Select at least one valid Facebook Form.")
    await rate_limiter.enforce(f"metaformsave:{tid}:{page_id}", 8, 60)
    owner = await meta_history.owned(tid, page_id)
    catalog = {f["id"]: f for f in await _load_forms(owner)}
    if any(fid not in catalog for fid in ids):
        raise HTTPException(400, "A selected Form is not accessible from this Facebook Page. Refresh the Form list.")
    async with meta_page_registry.tenant_operation(tid):
        async with meta_page_registry.page_operation(page_id):
            current = await meta_history.owned(tid, page_id)
            if meta_authorization.connection_version(current) != meta_authorization.connection_version(owner):
                raise HTTPException(409, "Connection changed. Refresh Forms and try again.")
            now = datetime.utcnow()
            old = {f["id"]: f for f in current.selected_forms or []}
            supplied = payload.mappings or {}
            if any(fid not in ids for fid in supplied):
                raise HTTPException(400, "Configure mappings only for selected Forms.")
            selected = []
            for fid in ids:
                record = {key: catalog[fid][key] for key in ("id", "name", "status")}
                prior = old.get(fid, {})
                record["enabled_at"] = prior.get("enabled_at") or (current.form_enabled_at if fid in old else None) or now
                if fid in supplied:
                    record["mapping"] = await meta_form_mapping.validate(tid, supplied[fid], catalog[fid]["questions"], ctx.has("leads_assign"))
                elif prior.get("mapping"):
                    record["mapping"] = prior["mapping"]
                selected.append(record)
            changed = (current.form_mode != "selected" or set(ids) != set(old)
                       or any(f.get("mapping", {}) != old.get(f["id"], {}).get("mapping", {}) for f in selected))
            active = await meta_history.jobs().find_one({"active_key": f"{tid}:{page_id}"})
            if active and not changed and payload.history_range != "0":
                raise HTTPException(409, "A lead sync is already running for this Page.")
            values = {"form_mode": "selected", "selected_forms": selected,
                      "auto_reconcile": payload.auto_reconcile, "next_history_sync_at": now + timedelta(hours=6)}
            if changed:
                values.update({"form_revision": uuid4().hex, "form_enabled_at": current.form_enabled_at or now})
            await meta_page_registry.pages().update_one({"_id": page_id, "tenant_id": tid,
                "generation": current.generation, "state": "connected"}, {"$set": values})
            current = await meta_history.owned(tid, page_id)
            if changed:
                await meta_history.jobs().update_many({"active_key": f"{tid}:{page_id}",
                    "version": {"$ne": meta_authorization.connection_version(current)}},
                    {"$set": {"status": "cancelled", "error": "Form selection changed.", "finished_at": now,
                              "expires_at": now + timedelta(days=30)}, "$unset": {"active_key": "", "lease": ""}})
            job = await meta_history.enqueue(current, payload.history_range, ctx.user_id) if payload.history_range != "0" else None
    await audit("meta.forms_configured", ctx=ctx, entity_type="tenant", entity_id=tid,
                details={"page_id": page_id, "selected_count": len(ids), "history_range": payload.history_range})
    return {"status": "success", "selected_ids": ids, "job": job}


@router.post("/pages/{page_id}/history", status_code=202)
async def start_history(page_id: str, payload: HistoryRequest, ctx: AuthContext = Depends(company_settings)):
    from app.services import meta_history
    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    await rate_limiter.enforce(f"metahistory:{tid}:{page_id}", 6, 300)
    async with meta_page_registry.tenant_operation(tid):
        async with meta_page_registry.page_operation(page_id):
            owner = await meta_history.owned(tid, page_id)
            job = await meta_history.enqueue(owner, payload.period, ctx.user_id, form_id=payload.form_id)
    await audit("meta.history_requested", ctx=ctx, entity_type="tenant", entity_id=tid,
                details={"page_id": page_id, "range": payload.period, "form_id": payload.form_id})
    return {"status": "success", "job": job}


@router.get("/pages/{page_id}/history")
async def page_history(page_id: str, ctx: AuthContext = Depends(company_settings)):
    from app.services import meta_history
    tenant = await _company_tenant(ctx)
    tid = str(tenant.id)
    # Permit viewing previous runs of a paused connection, but not another workspace.
    if not await meta_page_registry.pages().find_one({"_id": page_id, "tenant_id": tid}):
        raise HTTPException(404, "Facebook Page not found in this workspace.")
    return {"jobs": await meta_history.history(tid, page_id)}
