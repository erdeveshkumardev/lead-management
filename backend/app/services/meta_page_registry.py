"""Canonical shared-app Page ownership. One document per Meta Page, including in-flight claims.

Do not release a claim before the external subscription operation has finished.
Legacy tenant Facebook settings remain a compatibility projection, never a routing source.
"""
from datetime import datetime, timedelta
from uuid import uuid4
from contextlib import asynccontextmanager

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core.database import get_db
from app.core.crypto import decrypt_str, encrypt_str

COLLECTION = "meta_page_connections"


def pages():
    return get_db()[COLLECTION]


def conflict():
    return HTTPException(status_code=409, detail={
        "code": "META_PAGE_ALREADY_CONNECTED",
        "message": "This Facebook Page is already connected to another workspace. Disconnect it there before connecting it here.",
    })


@asynccontextmanager
async def tenant_operation(tenant_id):
    """Serialize changes to the compatibility projection across API replicas."""
    async with _operation("meta_tenant_operations", tenant_id):
        yield


@asynccontextmanager
async def page_operation(page_id):
    """Serialize OAuth and legacy manual ownership changes for the same Page."""
    async with _operation("meta_page_operations", page_id):
        yield


@asynccontextmanager
async def _operation(collection, key):
    locks = get_db()[collection]
    operation = uuid4().hex
    now = datetime.utcnow()
    try:
        await locks.insert_one({"_id": key, "operation": operation,
                                "expires_at": now + timedelta(minutes=5)})
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail={
            "code": "META_OPERATION_IN_PROGRESS",
            "message": "Another Facebook connection operation is in progress. Refresh and try again.",
        })
    try:
        yield
    finally:
        await locks.delete_one({"_id": key, "operation": operation})


async def initialize(db):
    """Idempotent legacy backfill; run with all old-version writers stopped."""
    from app.services.meta_authorization import connection_version
    from app.models.tenant import Tenant
    col = db[COLLECTION]
    await col.create_index([("tenant_id", 1), ("state", 1)], name="meta_tenant_state")
    await db["meta_tenant_operations"].create_index("expires_at", expireAfterSeconds=0)
    await db["meta_page_operations"].create_index("expires_at", expireAfterSeconds=0)
    await db["meta_pending_connections"].create_index("expires_at", expireAfterSeconds=0, name="legacy_pending_expiry")
    migrations = db["schema_migrations"]
    migration_id = "meta_page_registry_v1"
    marker = await migrations.find_one({"_id": migration_id})
    if marker and marker.get("complete"):
        return
    owner = uuid4().hex
    try:
        await migrations.insert_one({"_id": migration_id, "owner": owner, "started_at": datetime.utcnow()})
    except DuplicateKeyError:
        marker = await migrations.find_one({"_id": migration_id})
        if marker and marker.get("complete"):
            return
        raise RuntimeError("Meta Page registry migration is already running; retry startup after it finishes.")
    try:
        async for tenant in Tenant.find({"integrations.facebook.connected_via": "oauth"}):
            fb = tenant.integrations.facebook
            if not fb.account_id or not fb.account_id.isdigit() or not fb.api_key:
                continue
            old = await col.find_one({"_id": fb.account_id})
            if old:
                if old["tenant_id"] != str(tenant.id):
                    raise RuntimeError("Conflicting Meta Page ownership during migration; repair before startup.")
                continue
            try:
                await col.insert_one({"_id": fb.account_id, "tenant_id": str(tenant.id),
                                      "name": fb.page_name or fb.account_id,
                                      "token": encrypt_str(fb.api_key), "generation": connection_version(tenant),
                                      "connected_at": fb.last_sync_at, "state": "connected",
                                      "connected_by": None, "legacy_migrated": True})
            except DuplicateKeyError:
                winner = await col.find_one({"_id": fb.account_id})
                if not winner or winner["tenant_id"] != str(tenant.id):
                    raise RuntimeError("Conflicting Meta Page ownership during migration.")

        await migrations.update_one({"_id": migration_id, "owner": owner}, {"$set": {"complete": True}})
    except Exception:
        await migrations.delete_one({"_id": migration_id, "owner": owner, "complete": {"$ne": True}})
        raise


async def connected_pages(tenant_id):
    return await pages().find({"tenant_id": tenant_id, "state": "connected"}).sort("_id", 1).to_list(length=None)


async def unfinished_pages(tenant_id):
    return await pages().find({"tenant_id": tenant_id, "state": {"$in": ["connecting", "disconnecting"]}},
        {"name": 1, "state": 1}).sort("_id", 1).to_list(length=None)


async def record_health(owner, health):
    """Ignore stale checks from a previous authorization generation."""
    await pages().update_one({"_id": owner.page_id, "tenant_id": str(owner.id),
                              "generation": owner.generation, "state": "connected"},
                             {"$set": {"health": health, "health_checked_at": datetime.utcnow()}})


def public_page(row, enabled=True):
    health = row.get("health", "unknown")
    status = "paused" if not enabled else ("reconnect_required" if health == "reconnect_required" else "connected")
    return {"page_id": row["_id"], "page_name": row["name"], "connected_at": row.get("connected_at"),
            "account_id": row.get("account_id"), "account_name": row.get("account_name"), "status": status,
            "health": health, "health_checked_at": row.get("health_checked_at"),
            "form_mode": row.get("form_mode", "legacy"), "selected_form_count": len(row.get("selected_forms", [])),
            "auto_reconcile": bool(row.get("auto_reconcile")), "last_history_sync_at": row.get("last_history_sync_at")}


async def sync_projection(tenant):
    """Keep older settings UI and legacy consumers compatible with the first Page."""
    from app.models.tenant import Tenant
    rows = await connected_pages(str(tenant.id))
    p = "integrations.facebook."
    if rows:
        primary = next((row for row in rows if row["_id"] == tenant.integrations.facebook.account_id), rows[0])
        fields = {"account_id": primary["_id"], "page_name": primary["name"],
                  "api_key": primary["token"], "connected_via": "oauth",
                  "connection_id": primary["generation"], "last_sync_at": primary.get("connected_at"),
                  "status": "Connected", "last_sync_status": "Page connected"}
    else:
        fields = {"account_id": None, "page_name": None, "api_key": None, "connected_via": None,
                  "connection_id": None, "last_sync_at": None,
                  "is_enabled": False, "status": "Not Configured", "last_sync_status": "Page disconnected"}
    await Tenant.get_motor_collection().update_one({"_id": tenant.id},
        {"$set": {**{p + k: v for k, v in fields.items()}, "updated_at": datetime.utcnow()}})
    return rows


async def connect(tenant, page, actor_id):
    async with page_operation(page['id']):
        return await _connect(tenant, page, actor_id)


async def _connect(tenant, page, actor_id):
    from app.models.tenant import Tenant
    from app.services import meta_service
    tid, pid = str(tenant.id), page["id"]
    operation = uuid4().hex
    had_connected = bool(await pages().find_one({"tenant_id": tid, "state": "connected"}, {"_id": 1}))
    token = decrypt_str(page["token"])
    if not token:
        raise HTTPException(status_code=400, detail="Facebook authorization is no longer valid. Sign in again.")
    other = await Tenant.find_one({"integrations.facebook.account_id": pid,
        "integrations.facebook.connected_via": {"$in": ["manual", "oauth"]}, "_id": {"$ne": tenant.id}})
    if other:
        raise conflict()
    old = await pages().find_one({"_id": pid})
    if old and old["tenant_id"] != tid:
        raise conflict()
    if old:
        # A fresh authorized OAuth selection by the same owner may recover a crashed
        # operation. The distributed Page lock is held throughout this operation.
        claim = {"_id": pid, "tenant_id": tid, "state": old["state"]}
        if "operation" in old:
            claim["operation"] = old["operation"]
        else:
            claim["operation"] = {"$exists": False}
        result = await pages().update_one(claim, {"$set": {"operation": operation}})
        if not result.modified_count:
            raise HTTPException(status_code=409, detail="Page operation changed. Refresh and retry.")
    else:
        try:
            await pages().insert_one({"_id": pid, "tenant_id": tid, "name": page["name"],
                                      "state": "connecting", "operation": operation, "form_mode": "pending"})
        except DuplicateKeyError:
            raise conflict()
    try:
        await meta_service.subscribe_page(pid, token)
    except meta_service.MetaError:
        if old:
            await pages().update_one({"_id": pid, "operation": operation}, {"$unset": {"operation": ""}})
        else:
            await pages().delete_one({"_id": pid, "operation": operation})
        raise
    result = await pages().update_one({"_id": pid, "tenant_id": tid, "operation": operation},
        {"$set": {"name": page["name"], "token": page["token"], "generation": uuid4().hex,
                  "connected_at": datetime.utcnow(), "state": "connected", "connected_by": actor_id,
                  "health": "unknown", "health_checked_at": None,
                  "account_id": page.get("account_id"), "account_name": page.get("account_name")},
         "$unset": {"operation": ""}})
    if not result.modified_count:
        raise HTTPException(status_code=409, detail="Page connection changed. Refresh and try again.")
    if not had_connected:
        await Tenant.get_motor_collection().update_one({"_id": tenant.id},
            {"$set": {"integrations.facebook.is_enabled": True}})
    return await sync_projection(tenant)


async def disconnect(tenant, page_id):
    async with page_operation(page_id):
        return await _disconnect(tenant, page_id)


async def _disconnect(tenant, page_id):
    from app.services import meta_service
    tid = str(tenant.id)
    operation = uuid4().hex
    row = await pages().find_one({"_id": page_id, "tenant_id": tid})
    if not row:
        raise HTTPException(status_code=404, detail="Facebook Page not found in this workspace.")
    if row["state"] == "connecting":
        raise HTTPException(status_code=409, detail="Complete a fresh Facebook reconnection before disconnecting this Page.")
    claim = {"_id": page_id, "tenant_id": tid, "state": row["state"]}
    if "operation" in row:
        claim["operation"] = row["operation"]
    else:
        claim["operation"] = {"$exists": False}
    result = await pages().update_one(claim, {"$set": {"state": "disconnecting", "operation": operation}})
    if not result.modified_count:
        raise HTTPException(status_code=409, detail="This Page has an unfinished connection operation. Contact support.")
    warning = None
    try:
        await meta_service.unsubscribe_page(page_id, decrypt_str(row["token"]) or "")
    except meta_service.MetaError:
        warning = "Disconnected locally. Meta did not confirm unsubscription; check the Page permissions."
    # Remove the compatibility projection before releasing global ownership.
    await sync_projection(tenant)
    await pages().delete_one({"_id": page_id, "tenant_id": tid, "operation": operation})
    return warning
