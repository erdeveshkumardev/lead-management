"""Explicit Form selection and resumable, authorized historical retrieval.

This flow never replays pre-connection webhooks. Each batch is obtained directly
from the selected Page's authorized Graph Form edge. Jobs store only metadata.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.crypto import decrypt_str
from app.core.database import get_db
from app.services import meta_authorization as auth, meta_page_registry as registry, meta_service
from app.services.adapters.facebook import FacebookAdapter
from app.services.lead_service import process_and_save_lead

RANGES = {"7": 7, "30": 30, "60": 60, "90": 90, "all": None}
COLLECTION = "meta_history_jobs"


def jobs():
    return get_db()[COLLECTION]


def numeric(value):
    return isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 40


def next_cursor(body):
    paging = body.get("paging") or {}
    if not paging.get("next"):
        return None
    cursor = (paging.get("cursors") or {}).get("after")
    if not isinstance(cursor, str) or not cursor or len(cursor) > 4096:
        raise ValueError("Invalid Meta pagination cursor")
    return cursor


async def graph_forms(owner):
    """Enumerate all accessible forms; no filter that hides archived forms."""
    token = decrypt_str(owner.encrypted_token)
    forms = {}
    cursor = None
    fields = "id,name,status,questions,leads_count,expired_leads_count"
    for _ in range(100):
        params = {"fields": fields, "limit": 100, "access_token": token}
        if cursor:
            params["after"] = cursor
        try:
            body = await meta_service._graph("GET", f"{owner.page_id}/leadgen_forms", params)
        except meta_service.MetaError as exc:
            if exc.code != 100 or fields == "id,name,status":
                raise
            fields = "id,name,status,questions"
            try:
                body = await meta_service._graph("GET", f"{owner.page_id}/leadgen_forms", {**params, "fields": fields})
            except meta_service.MetaError as fallback:
                if fallback.code != 100:
                    raise
                fields = "id,name,status"
                body = await meta_service._graph("GET", f"{owner.page_id}/leadgen_forms", {**params, "fields": fields})
        if not isinstance(body.get("data"), list):
            raise ValueError("Meta did not return a Form list")
        for item in body["data"]:
            if isinstance(item, dict) and numeric(str(item.get("id") or "")):
                fid = str(item["id"])
                questions = []
                for q in (item.get("questions") or [])[:100] if isinstance(item.get("questions"), list) else []:
                    if not isinstance(q, dict):
                        continue
                    key = str(q.get("key") or q.get("type") or "").strip().lower()
                    if key == "phone":
                        key = "phone_number"
                    if key and len(key) <= 150:
                        questions.append({"key": key, "label": str(q.get("label") or key)[:200]})
                forms[fid] = {"id": fid, "name": str(item.get("name") or fid)[:150],
                              "status": str(item.get("status") or "UNKNOWN")[:30], "questions": questions,
                              "leads_count": item.get("leads_count") if type(item.get("leads_count")) is int else None,
                              "expired_leads_count": item.get("expired_leads_count") if type(item.get("expired_leads_count")) is int else None}
        after = next_cursor(body)
        if not after:
            return list(forms.values())
        if after == cursor:
            raise ValueError("Repeated Meta pagination cursor")
        cursor = after
    raise ValueError("Too many Forms to enumerate safely; contact support")


async def owned(tid, page_id):
    if not numeric(page_id):
        raise HTTPException(400, "Invalid Facebook Page ID.")
    owner = await auth.authorized_page(page_id)
    if not owner or str(owner.id) != tid:
        # Do not disclose ownership of another workspace's Page.
        raise HTTPException(404, "Active Facebook Page not found in this workspace.")
    return owner


def public_job(job):
    if not job:
        return None
    return {"id": job["_id"], **{key: job.get(key) for key in (
        "page_id", "period", "kind", "status", "created_at", "updated_at", "finished_at",
        "form_index", "forms_total", "imported", "duplicates", "failed", "skipped", "error")}}


async def history(tid, pid):
    rows = await jobs().find({"tenant_id": tid, "page_id": pid}).sort("created_at", -1).limit(10).to_list(length=10)
    return [public_job(row) for row in rows]


async def enqueue(owner, period, actor_id=None, *, kind="manual", form_id=None):
    if period not in RANGES or owner.form_mode != "selected" or not owner.selected_forms:
        raise HTTPException(400, "Select at least one Form and a valid import range first.")
    forms = [f["id"] for f in owner.selected_forms if form_id is None or f["id"] == form_id]
    if not forms:
        raise HTTPException(400, "The requested Form is not selected.")
    now = datetime.utcnow()
    cutoff = now - timedelta(days=RANGES[period]) if RANGES[period] else None
    if kind == "automatic":
        # Future-only setup must never silently become a historical import.
        bounds = [x for x in (cutoff, owner.connected_at,
                              owner.tenant.integrations.facebook.meta_epoch_at) if x]
        cutoff = max(x.replace(tzinfo=None) for x in bounds)
    version = auth.connection_version(owner)
    active = f"{owner.id}:{owner.page_id}"
    # Old jobs are not allowed to block a new authorized generation.
    await jobs().update_many({"active_key": active, "version": {"$ne": version}},
        {"$set": {"status": "cancelled", "error": "Page authorization or Form selection changed.",
                  "finished_at": now, "expires_at": now + timedelta(days=30)}, "$unset": {"active_key": "", "lease": ""}})
    doc = {"_id": uuid4().hex, "tenant_id": str(owner.id), "page_id": owner.page_id,
           "active_key": active, "version": version, "generation": owner.generation, "form_revision": owner.form_revision, "period": period, "kind": kind,
           "actor_id": actor_id, "forms": forms, "forms_total": len(forms), "form_index": 0,
           "cursor": None, "cutoff": cutoff, "upper_bound": now, "status": "queued",
           "next_run_at": now, "lease_until": now, "attempts": 0,
           "imported": 0, "duplicates": 0, "failed": 0, "skipped": 0,
           "created_at": now, "updated_at": now}
    try:
        await jobs().insert_one(doc)
    except DuplicateKeyError:
        existing = await jobs().find_one({"active_key": active})
        if existing:
            raise HTTPException(409, "A lead sync is already in progress for this Page.")
        raise
    return public_job(doc)


async def finish(job, status, error=None):
    now = datetime.utcnow()
    await jobs().update_one({"_id": job["_id"], "lease": job["lease"]},
        {"$set": {"status": status, "error": error, "finished_at": now, "updated_at": now,
                  "expires_at": now + timedelta(days=30)}, "$unset": {"active_key": "", "lease": ""}})
    if status in ("completed", "partial"):
        await registry.pages().update_one({"_id": job["page_id"], "tenant_id": job["tenant_id"],
            "generation": job.get("generation"), "form_revision": job.get("form_revision")}, {"$set": {"last_history_sync_at": now}})


async def valid_owner(job):
    owner = await auth.authorized_page(job["page_id"])
    if (not owner or str(owner.id) != job["tenant_id"] or auth.connection_version(owner) != job["version"]
            or owner.form_mode != "selected"):
        return None
    return owner


def submitted_at(item):
    try:
        value = datetime.fromisoformat(str(item["created_time"]).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, TypeError, KeyError):
        return None


async def step(job):
    owner = await valid_owner(job)
    if not owner:
        await finish(job, "cancelled", "Page access or Form selection changed.")
        return
    job["form_revision"] = owner.form_revision
    index = job["form_index"]
    if index >= len(job["forms"]):
        await finish(job, "partial" if job["failed"] else "completed",
                     "Some records could not be imported. Review the failed count." if job["failed"] else None)
        if job["failed"]:
            from app.services.support_service import capture
            await capture(job["tenant_id"], origin="integration", category="functional", event="meta_history_records_rejected",
                          module="meta", resource_id=job["page_id"])
        return
    fid = job["forms"][index]
    if not auth.form_allowed(owner, fid):
        await finish(job, "cancelled", "Form is no longer selected.")
        return
    params = {"fields": "id,created_time,ad_id,form_id,field_data", "limit": 20,
              "access_token": decrypt_str(owner.encrypted_token)}
    if job["cursor"]:
        params["after"] = job["cursor"]
    body = await meta_service._graph("GET", f"{fid}/leads", params)
    rows = body.get("data")
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError("Invalid Meta lead response")
    after = next_cursor(body)
    if after and after == job["cursor"]:
        raise ValueError("Repeated Meta pagination cursor")
    counts = {"imported": 0, "duplicates": 0, "failed": 0, "skipped": 0}
    for item in rows:
        owner = await valid_owner(job)
        if not owner or not auth.form_allowed(owner, fid):
            await finish(job, "cancelled", "Page access or Form selection changed.")
            return
        if not isinstance(item, dict) or not numeric(str(item.get("id") or "")):
            counts["failed"] += 1
            continue
        if (item.get("form_id") and str(item["form_id"]) != fid) or (item.get("page_id") and str(item["page_id"]) != owner.page_id):
            counts["failed"] += 1
            continue
        date = submitted_at(item)
        if not date:
            counts["failed"] += 1
            continue
        enabled_at = auth.form_enabled_since(owner, fid) if job["kind"] == "automatic" else None
        if date > job["upper_bound"] or (job.get("cutoff") and date < job["cutoff"]) or (enabled_at and date < enabled_at.replace(tzinfo=None)):
            counts["skipped"] += 1
            continue
        dto = FacebookAdapter().parse_payload({**item, "form_id": fid, "page_id": owner.page_id}, job["tenant_id"])
        dto.facebook_page_id = owner.page_id
        dto.facebook_page_name = owner.page_name
        dto.facebook_form_id = fid
        dto.facebook_form_name = auth.form_name(owner, fid)
        dto.facebook_submitted_at = date
        # Shared ingestion claims protect against concurrent webhook and history imports.
        from app.services.meta_form_mapping import apply
        try:
            assignee = await apply(owner, dto, item)
            _, duplicate = await process_and_save_lead(dto, actor_id=job.get("actor_id"), assignee=assignee,
                actor_name="Meta historical sync" if job["kind"] == "manual" else "Meta reconciliation",
                email_notify=job["kind"] != "manual")
        except ValueError:
            counts["failed"] += 1
            continue
        counts["duplicates" if duplicate else "imported"] += 1
    now = datetime.utcnow()
    await jobs().update_one({"_id": job["_id"], "lease": job["lease"]},
        {"$inc": counts, "$set": {"form_index": index + (0 if after else 1), "cursor": after,
            "status": "queued", "attempts": 0, "next_run_at": now, "lease_until": now, "updated_at": now},
         "$unset": {"lease": ""}})


async def run_once(limit=2):
    """Claim bounded batches independently of the realtime webhook worker."""
    for _ in range(limit):
        now = datetime.utcnow()
        lease = uuid4().hex
        job = await jobs().find_one_and_update(
            {"status": {"$in": ["queued", "running"]}, "next_run_at": {"$lte": now}, "lease_until": {"$lte": now}},
            {"$set": {"status": "running", "lease": lease, "lease_until": now + timedelta(minutes=5),
                      "updated_at": now}}, sort=[("next_run_at", 1)], return_document=ReturnDocument.AFTER)
        if not job:
            return
        try:
            # Serialize against disconnect and Form changes while committing a bounded batch.
            async def guarded():
                async with registry.tenant_operation(job["tenant_id"]):
                    async with registry.page_operation(job["page_id"]):
                        await step(job)
            await asyncio.wait_for(guarded(), timeout=120)
        except Exception as exc:
            from app.services.support_service import capture
            code = getattr(exc, "code", None)
            busy = isinstance(exc, HTTPException) and exc.status_code == 409
            attempts = job["attempts"] + (0 if busy else 1)
            if attempts >= 4 or code in (10, 190, 200):
                await finish(job, "failed", "Meta sync failed. Check permissions and reconnect if necessary, then retry.")
                await capture(job["tenant_id"], origin="integration", category="integration", severity="high",
                              event="meta_history_sync_failed", module="meta", resource_id=job["page_id"], exc=exc, error_code=code)
            else:
                delay = 15 if busy else min(900, 30 * 2 ** attempts)
                await jobs().update_one({"_id": job["_id"], "lease": lease},
                    {"$set": {"status": "queued", "attempts": attempts, "updated_at": datetime.utcnow(),
                        "lease_until": datetime.utcnow(), "next_run_at": datetime.utcnow() + timedelta(seconds=delay)},
                     "$unset": {"lease": ""}})


async def schedule_reconciliation(limit=4):
    now = datetime.utcnow()
    rows = await registry.pages().find({"state": "connected", "form_mode": "selected",
        "auto_reconcile": True, "next_history_sync_at": {"$lte": now}}).sort("next_history_sync_at", 1).limit(limit).to_list(length=limit)
    for row in rows:
        # Claim schedule slot before provider work; another replica cannot enqueue it again.
        claimed = await registry.pages().update_one({"_id": row["_id"], "tenant_id": row["tenant_id"],
            "generation": row["generation"], "form_revision": row.get("form_revision"),
            "next_history_sync_at": row["next_history_sync_at"]},
            {"$set": {"next_history_sync_at": now + timedelta(hours=6)}})
        if not claimed.modified_count:
            continue
        try:
            async with registry.tenant_operation(row["tenant_id"]):
                async with registry.page_operation(row["_id"]):
                    owner = await auth.authorized_page(row["_id"])
                    current = await registry.pages().find_one({"_id": row["_id"], "tenant_id": row["tenant_id"],
                        "generation": row["generation"], "form_revision": row.get("form_revision"), "auto_reconcile": True})
                    if current and owner and str(owner.id) == row["tenant_id"]:
                        await enqueue(owner, "7", kind="automatic")
        except HTTPException:
            pass


async def worker_loop(stop):
    import logging
    logger = logging.getLogger("app.meta.history")
    while not stop.is_set():
        try:
            await schedule_reconciliation()
            await run_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Meta history worker iteration failed (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=3)
        except asyncio.TimeoutError:
            pass
