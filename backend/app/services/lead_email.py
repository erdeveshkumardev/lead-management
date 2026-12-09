"""Durable best-effort new-lead e-mail jobs, isolated from lead ingestion."""
import asyncio
import logging
from datetime import datetime, timedelta
from uuid import uuid4

from pymongo import ReturnDocument

from app.core.database import get_db, get_document_by_id
from app.models.lead import Lead
from app.models.tenant import Tenant
from app.models.user import User
from app.services.notification_service import NotificationService
from app.core.config import settings

logger = logging.getLogger(__name__)
COLLECTION = "lead_email_jobs"
MAX_ATTEMPTS = 4


def jobs():
    return get_db()[COLLECTION]


async def enqueue(lead):
    now = datetime.utcnow()
    # One job per new CRM record. Do not store customer answers or recipient addresses.
    await jobs().update_one(
        {"_id": str(lead.id)},
        {"$setOnInsert": {"tenant_id": lead.tenant_id, "status": "queued",
                          "attempts": 0, "next_run_at": now, "lease_until": now,
                          "created_at": now, "expires_at": now + timedelta(days=7)}},
        upsert=True,
    )


async def deliver(job):
    tenant = await get_document_by_id(Tenant, job["tenant_id"])
    if not tenant or not tenant.is_active or tenant.status == "SUSPENDED":
        return "skipped"
    lead = await get_document_by_id(Lead, job["_id"])
    if not lead or lead.tenant_id != job["tenant_id"] or lead.is_deleted:
        return "skipped"

    # Never trust an address supplied by a lead, nor send to a platform super admin.
    # Resolve the registered company admin against a current active account.
    query = {"tenant_id": job["tenant_id"], "role": "company_admin", "is_active": True}
    primary = (tenant.company_admin_email or "").strip().lower()
    users = User.get_motor_collection()
    projection = {"email": 1, "receive_email_notifications": 1}
    admin = await users.find_one({**query, "email": primary}, projection) if primary else None
    if admin is None:
        admin = await users.find_one(query, projection, sort=[("created_at", 1), ("_id", 1)])
    if not admin or not admin.get("email") or not admin.get("receive_email_notifications", True):
        return "skipped"
    if not tenant.communication_settings.email.is_enabled and not settings.smtp_enabled:
        return "not_configured"

    # Minimal notification: customer contact details stay behind authenticated CRM access.
    portal = (settings.FRONTEND_BASE_URL or "").rstrip("/")
    body = (
        "A new lead has been received in your company workspace.\n\n"
        f"Source: {lead.source}\n"
        f"Lead reference: {lead.id}\n\n"
        "Sign in to LeadCRM and open All Leads to view the enquiry.\n"
        f"{portal}\n"
    )
    result = await NotificationService.send_email(tenant, str(admin["email"]),
                                                   "New lead received | LeadCRM", body)
    return str(result.get("status", "error"))


async def run_once(limit=4):
    for _ in range(limit):
        now = datetime.utcnow()
        lease = uuid4().hex
        job = await jobs().find_one_and_update(
            {"status": {"$in": ["queued", "running"]}, "next_run_at": {"$lte": now},
             "lease_until": {"$lte": now}, "expires_at": {"$gt": now}},
            {"$set": {"status": "running", "lease": lease,
                      "lease_until": now + timedelta(minutes=5)}, "$inc": {"attempts": 1}},
            sort=[("next_run_at", 1)], return_document=ReturnDocument.AFTER,
        )
        if not job:
            return
        try:
            outcome = await asyncio.wait_for(deliver(job), timeout=90)
        except Exception as exc:
            logger.warning("New lead notification attempt failed (%s)", type(exc).__name__)
            outcome = "error"
        now = datetime.utcnow()
        if outcome in ("success", "skipped", "not_configured"):
            values = {"status": outcome, "finished_at": now}
        elif job["attempts"] >= MAX_ATTEMPTS:
            values = {"status": "failed", "finished_at": now}
            logger.warning("New lead notification exhausted its retries")
        else:
            values = {"status": "queued", "next_run_at": now + timedelta(seconds=60 * 2 ** job["attempts"]),
                      "lease_until": now}
        await jobs().update_one({"_id": job["_id"], "lease": lease},
                                {"$set": values, "$unset": {"lease": ""}})


async def worker_loop(stop):
    while not stop.is_set():
        try:
            await run_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Lead e-mail worker iteration failed (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass
