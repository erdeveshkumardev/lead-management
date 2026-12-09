"""Outbound integrations: Meta Graph API lead retrieval and IndiaMART Pull API sync."""
import asyncio
import hashlib
from contextvars import ContextVar
from uuid import uuid4
from pymongo.errors import DuplicateKeyError
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.crypto import decrypt_str
from app.core.timeutil import _zone
from app.models.tenant import Tenant
from app.services.adapters.facebook import FacebookAdapter
from app.services.adapters.indiamart import IndiaMARTAdapter, extract_indiamart_records
from app.services.lead_service import process_and_save_lead

logger = logging.getLogger("app.integrations")
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_last_meta_fetch_error: ContextVar[Optional[str]] = ContextVar("last_meta_fetch_error", default=None)
_last_meta_fetch_retryable: ContextVar[bool] = ContextVar("last_meta_fetch_retryable", default=False)
_last_meta_fetch_code: ContextVar[Optional[int]] = ContextVar("last_meta_fetch_code", default=None)


def get_last_meta_fetch_error() -> Optional[str]:
    return _last_meta_fetch_error.get()


_META_LEAD_FIELDS = "id,created_time,field_data,form_id,ad_id,ad_name,adset_name,campaign_id,campaign_name,platform,is_organic"
_META_LEAD_FIELDS_BASIC = "id,created_time,field_data,form_id,ad_id,campaign_id"


async def fetch_meta_lead(leadgen_id: str, page_access_token: str) -> Optional[Dict[str, Any]]:
    _last_meta_fetch_error.set(None)
    _last_meta_fetch_retryable.set(False)
    _last_meta_fetch_code.set(None)
    if not leadgen_id.isdigit():
        _last_meta_fetch_error.set("Invalid numeric leadgen_id.")
        return None
    from app.services.meta_service import graph_version  # local import: meta_service is only needed here

    url = f"https://graph.facebook.com/{await graph_version()}/{leadgen_id}"
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        for fields in (_META_LEAD_FIELDS, _META_LEAD_FIELDS_BASIC):
            resp = await client.get(url, params={"access_token": page_access_token, "fields": fields})
            if resp.status_code == 200:
                _last_meta_fetch_error.set(None)
                return resp.json()
            try:
                error = (resp.json() or {}).get("error") or {}
            except ValueError:
                error = {}
            _last_meta_fetch_code.set(error.get("code"))
            _last_meta_fetch_retryable.set(resp.status_code == 429 or resp.status_code >= 500
                or error.get("code") in (1, 2, 4, 17, 32, 613) or error.get("is_transient") is True)
            msg = str(error.get("message") or "").strip()[:200]
            _last_meta_fetch_error.set(
                f"HTTP {resp.status_code}"
                + (f" (code {error.get('code')})" if error.get("code") is not None else "")
                + (f": {msg}" if msg else "")
            )
            # code 190 = token expired / revoked, 10 and 200 = a permission is missing (see the app's App Review status)
            logger.warning("Meta Graph lead fetch failed (status=%s code=%s subcode=%s)",
                           resp.status_code, error.get("code"), error.get("error_subcode"))
            if resp.status_code != 400 or error.get("code") in (190, 10, 200):
                break  # a second try with fewer fields only helps when Meta rejected a field name
    return None


async def ingest_authorized_meta_event(raw, tenant_id, *, actor_id=None, actor_name=None,
                                       actor_email=None, auto_assign=False):
    """Serialize the exact external lead across replicas, retries and duplicate notifications."""
    from app.core.database import get_db, get_document_by_id
    from app.models.facebook_raw_data import FacebookRawData
    from app.services import meta_authorization
    if not await meta_authorization.authorized_raw(raw, tenant_id):
        return "failed", None, "Original Page connection is not authorized."
    key = hashlib.sha256(f"{tenant_id}:{raw.page_id}:{raw.leadgen_id}".encode()).hexdigest()
    owner = uuid4().hex
    now = datetime.utcnow()
    claims = get_db()["meta_event_claims"]
    try:
        await claims.update_one({"_id": key, "lease_until": {"$lte": now}},
            {"$set": {"owner": owner, "lease_until": now + timedelta(minutes=3),
                      "expires_at": now + timedelta(minutes=10)}}, upsert=True)
    except DuplicateKeyError:
        return "busy", None, "This lead is already being processed."
    try:
        current = await get_document_by_id(FacebookRawData, str(raw.id))
        if not current or not await meta_authorization.authorized_raw(current, tenant_id):
            return "failed", None, "Original Page connection is not authorized."
        # Duplicate delivery after a successful import: no additional Graph API call.
        previous = await FacebookRawData.find_one({
            "authorized_tenant_id": tenant_id, "page_id": current.page_id,
            "leadgen_id": current.leadgen_id, "connection_version": current.connection_version,
            "distribution_status": {"$in": ["distributed", "auto_distributed", "duplicate"]},
            "distributed_lead_id": {"$ne": None},
        })
        if previous:
            from app.services.facebook_raw_service import clear_raw_payloads
            clear_raw_payloads(current)
            current.distribution_status = "duplicate"
            current.graph_fetch_status = "fetched"
            current.graph_fetched_at = previous.graph_fetched_at
            current.distributed_tenant_id = tenant_id
            current.distributed_company_name = previous.distributed_company_name
            current.distributed_lead_id = previous.distributed_lead_id
            current.distributed_at = datetime.utcnow()
            current.retryable = False
            current.next_attempt_at = None
            await current.save()
            return "duplicate", current.distributed_lead_id, "Lead already imported."
        current.attempt_count += 1
        current.retryable = False
        current.next_attempt_at = None
        await current.save()
        try:
            return await asyncio.wait_for(_ingest_authorized_meta_event(current, tenant_id,
                actor_id=actor_id, actor_name=actor_name, actor_email=actor_email,
                auto_assign=auto_assign), timeout=90)
        except asyncio.TimeoutError:
            await _record_meta_failure(current, retryable=True)
            return "failed", None, "Meta lead import timed out. Retry scheduled."
    finally:
        await claims.delete_one({"_id": key, "owner": owner})


async def _record_meta_failure(raw, *, retryable, exc=None):
    raw.graph_fetch_status = "failed"
    raw.graph_fetch_error = "Lead import failed."
    raw.distribution_status = "failed"
    raw.retryable = bool(retryable and raw.attempt_count < 5)
    raw.next_attempt_at = (datetime.utcnow() + timedelta(seconds=min(900, 30 * 2 ** raw.attempt_count))
                           if raw.retryable else None)
    raw.updated_at = datetime.utcnow()
    await raw.save()
    from app.services.support_service import capture
    await capture(raw.authorized_tenant_id, origin="integration", category="integration", severity="high" if not raw.retryable else "medium",
                  event="meta_lead_import_failed", module="meta", resource_id=raw.page_id, exc=exc,
                  error_code=_last_meta_fetch_code.get())


async def _ingest_authorized_meta_event(raw, tenant_id, *, actor_id=None, actor_name=None,
                                       actor_email=None, auto_assign=False):
    from app.services import meta_authorization
    tenant = await meta_authorization.authorized_raw(raw, tenant_id)
    if not tenant:
        return "failed", None, "Original Page connection is not authorized."
    from app.services.facebook_raw_service import clear_raw_payloads
    clear_raw_payloads(raw)
    _last_meta_fetch_retryable.set(False)
    _last_meta_fetch_code.set(None)
    from app.services.meta_page_registry import record_health
    try:
        lead_obj = await fetch_meta_lead(raw.leadgen_id or "", decrypt_str(tenant.encrypted_token))
        if not lead_obj:
            if _last_meta_fetch_code.get() in (190, 10, 200):
                await record_health(tenant, "reconnect_required")
            elif _last_meta_fetch_retryable.get():
                await record_health(tenant, "temporary_error")
            raise ValueError("Graph lead fetch failed")
        if str(lead_obj.get("id")) != raw.leadgen_id:
            raise ValueError("Lead ID mismatch")
        if lead_obj.get("page_id") and str(lead_obj["page_id"]) != raw.page_id:
            raise ValueError("Page ID mismatch")
        if raw.form_id and lead_obj.get("form_id") and str(lead_obj["form_id"]) != raw.form_id:
            raise ValueError("Form ID mismatch")
        if lead_obj.get("created_time"):
            created_at = datetime.fromisoformat(str(lead_obj["created_time"]).replace("Z", "+00:00"))
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if not meta_authorization.event_after_connection(tenant, int(created_at.timestamp()), raw.form_id):
                raise ValueError("Lead predates this Page connection")
        tenant = await meta_authorization.authorized_raw(raw, tenant_id)
        if not tenant:
            raise ValueError("Connection changed during fetch")
        lead_obj["page_id"] = raw.page_id
        lead_obj.setdefault("form_id", raw.form_id)
        lead_obj.setdefault("ad_id", raw.ad_id)
        dto = FacebookAdapter().parse_payload(lead_obj, tenant_id)
        dto.facebook_page_id = tenant.page_id
        dto.facebook_page_name = tenant.page_name
        dto.facebook_form_id = str(lead_obj.get("form_id") or "") or None
        dto.facebook_form_name = meta_authorization.form_name(tenant, dto.facebook_form_id)
        if lead_obj.get("created_time"):
            dto.facebook_submitted_at = created_at
        from app.services.meta_form_mapping import apply
        assignee = await apply(tenant, dto, lead_obj)
        lead, is_dup = await process_and_save_lead(dto, assignee=assignee,
            actor_id=actor_id, actor_name=actor_name or "Meta integration", auto_assign=auto_assign)
        await record_health(tenant, "healthy")
        raw.graph_fetch_status = "fetched"
        raw.graph_fetch_error = None
        raw.graph_fetched_at = datetime.utcnow()
        raw.distribution_status = "duplicate" if is_dup else ("distributed" if actor_id else "auto_distributed")
        raw.distributed_tenant_id = tenant_id
        raw.distributed_company_name = tenant.company_name
        raw.distributed_lead_id = str(lead.id)
        raw.distributed_at = datetime.utcnow()
        raw.distributed_by = actor_email or "SYSTEM_AUTO"
        raw.updated_at = datetime.utcnow()
        await raw.save()
        return ("duplicate" if is_dup else "created"), str(lead.id), "Lead imported into its authorized workspace."
    except Exception as exc:
        logger.warning("Meta import failed (tenant=%s)", tenant_id)
        await _record_meta_failure(raw, retryable=isinstance(exc, (httpx.HTTPError, asyncio.TimeoutError)) or (isinstance(exc, HTTPException) and exc.status_code in (409, 429, 503)) or _last_meta_fetch_retryable.get(), exc=exc)
        return "failed", None, "Lead import failed. Check Page connection and permissions."


async def process_meta_leadgen(tenant_id, page_access_token, event, *, raw_record_id=None,
                               tenant_name=None):
    from app.core.database import get_document_by_id
    from app.models.facebook_raw_data import FacebookRawData
    from app.services import meta_authorization
    if not tenant_id:
        return
    if raw_record_id:
        raw = await get_document_by_id(FacebookRawData, raw_record_id)
        if raw:
            await ingest_authorized_meta_event(raw, tenant_id)
        return
    # Legacy company-specific signed webhook: explicit Page ID + company token.
    page_id = str(event.get("page_id") or "")
    if not await meta_authorization.authorized_manual(tenant_id, page_id, page_access_token):
        return
    leadgen_id = str(event.get("leadgen_id") or "")
    lead_obj = await fetch_meta_lead(leadgen_id, page_access_token)
    if not lead_obj or str(lead_obj.get("id")) != leadgen_id:
        return
    if lead_obj.get("page_id") and str(lead_obj["page_id"]) != page_id:
        return
    owner = await meta_authorization.authorized_manual(tenant_id, page_id, page_access_token)
    if not owner:
        return
    lead_obj["page_id"] = page_id
    lead_obj.setdefault("form_id", event.get("form_id"))
    lead_obj.setdefault("ad_id", event.get("ad_id"))
    dto = FacebookAdapter().parse_payload(lead_obj, tenant_id)
    dto.facebook_page_id = page_id
    dto.facebook_page_name = owner.integrations.facebook.page_name
    await process_and_save_lead(dto)


def _indiamart_time(dt: datetime) -> str:
    # IndiaMART expects IST in the form DD-Mon-YYYYHH:MM:SS
    return dt.strftime("%d-%b-%Y%H:%M:%S")


async def sync_indiamart_for_tenant(tenant: Tenant) -> Tuple[int, int, str]:
    """A shared claim prevents scheduled and manually triggered pulls from overlapping."""
    from app.core.database import get_db, get_document_by_id
    from app.core.deps import INACTIVE_TENANT_STATUSES
    tid = str(tenant.id)
    current = await get_document_by_id(Tenant, tid)
    if not current or (current.status or "ACTIVE").upper() in INACTIVE_TENANT_STATUSES:
        return 0, 0, "Company is inactive."
    cfg = current.integrations.indiamart
    if not cfg.is_enabled or not (decrypt_str(cfg.crm_key) or decrypt_str(cfg.api_key)):
        return 0, 0, "IndiaMART integration is disabled or the CRM key is missing."
    claims = get_db()["indiamart_sync_claims"]
    now = datetime.utcnow()
    owner = uuid4().hex
    try:
        await claims.update_one({"_id": tid, "next_allowed_at": {"$lte": now}, "lease_until": {"$lte": now}},
            {"$set": {"owner": owner, "next_allowed_at": now + timedelta(minutes=5),
                      "lease_until": now + timedelta(minutes=15), "expires_at": now + timedelta(days=1)}},
            upsert=True)
    except DuplicateKeyError:
        return 0, 0, "IndiaMART sync is already running or was attempted within the last 5 minutes."
    try:
        return await _sync_indiamart_for_tenant(current)
    finally:
        await claims.update_one({"_id": tid, "owner": owner}, {"$set": {"lease_until": datetime.utcnow()}})


async def _sync_indiamart_for_tenant(tenant: Tenant) -> Tuple[int, int, str]:
    """
    Pulls leads since the last successful sync (max 7-day window allowed by IndiaMART).
    Returns (created, duplicates, status_message).
    """
    cfg = tenant.integrations.indiamart
    crm_key = decrypt_str(cfg.crm_key) or decrypt_str(cfg.api_key)
    if not cfg.is_enabled or not crm_key:
        return 0, 0, "IndiaMART integration is disabled or the CRM key is missing."

    zone = _zone()
    now_local = datetime.now(zone)
    since_utc = cfg.last_sync_at or (datetime.utcnow() - timedelta(days=1))
    since_local = since_utc.replace(tzinfo=timezone.utc).astimezone(zone)
    if now_local - since_local > timedelta(days=7):
        since_local = now_local - timedelta(days=7) + timedelta(minutes=1)

    params = {
        "glusr_crm_key": crm_key,
        "start_time": _indiamart_time(since_local),
        "end_time": _indiamart_time(now_local),
    }
    created = duplicates = 0
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(settings.INDIAMART_PULL_URL, params=params)
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") or resp.text.startswith("{") else {}
    except Exception as exc:
        from app.services.support_service import capture
        await capture(str(tenant.id), origin="integration", category="integration", event="indiamart_sync_failed", module="settings", exc=exc)
        message = f"IndiaMART request failed: {type(exc).__name__}"
        await _save_sync_state(tenant, None, message)
        return 0, 0, message

    code = str(data.get("CODE", ""))
    if code not in ("200", "204"):
        from app.services.support_service import capture
        await capture(str(tenant.id), origin="integration", category="integration", event="indiamart_provider_rejected",
                      module="settings", http_status=resp.status_code, error_code=code if code.isdigit() and len(code) <= 5 else None)
        message = f"IndiaMART returned {code or resp.status_code}: {str(data.get('MESSAGE') or '')[:200]}"
        await _save_sync_state(tenant, None, message)
        return 0, 0, message

    from app.core.database import get_document_by_id
    from app.core.deps import INACTIVE_TENANT_STATUSES
    current = await get_document_by_id(Tenant, str(tenant.id))
    if (not current or (current.status or "ACTIVE").upper() in INACTIVE_TENANT_STATUSES
            or not current.integrations.indiamart.is_enabled
            or (decrypt_str(current.integrations.indiamart.crm_key) or decrypt_str(current.integrations.indiamart.api_key)) != crm_key):
        return 0, 0, "IndiaMART configuration changed during sync. No fetched leads were imported."
    adapter = IndiaMARTAdapter()
    records = [r for r in extract_indiamart_records(data) if r.get("UNIQUE_QUERY_ID")]
    bulk = len(records) > 5
    for record in records:
        try:
            _, is_dup = await process_and_save_lead(adapter.parse_payload(record, str(tenant.id)), notify=not bulk)
            duplicates += int(is_dup)
            created += int(not is_dup)
        except ValueError:
            continue
    if bulk and (created or duplicates):
        from app.services.realtime import publish_tenant_refresh

        publish_tenant_refresh(str(tenant.id), "indiamart_sync", {"created": created, "duplicates": duplicates})
    message = f"Synced: {created} new, {duplicates} duplicate/updated"
    await _save_sync_state(tenant, datetime.utcnow(), message)
    return created, duplicates, message


async def _save_sync_state(tenant: Tenant, synced_at: Optional[datetime], message: str) -> None:
    update: Dict[str, Any] = {"integrations.indiamart.last_sync_status": message[:300]}
    if synced_at:
        update["integrations.indiamart.last_sync_at"] = synced_at
        update["integrations.indiamart.status"] = "Connected"
    else:
        update["integrations.indiamart.status"] = "Error"
    await Tenant.get_motor_collection().update_one({"_id": tenant.id}, {"$set": update})
