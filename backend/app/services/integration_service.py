"""Outbound integrations: Meta Graph API lead retrieval and IndiaMART Pull API sync."""
from contextvars import ContextVar
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import httpx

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


def get_last_meta_fetch_error() -> Optional[str]:
    return _last_meta_fetch_error.get()


_META_LEAD_FIELDS = "id,created_time,field_data,form_id,ad_id,ad_name,adset_name,campaign_id,campaign_name,platform,is_organic"
_META_LEAD_FIELDS_BASIC = "id,created_time,field_data,form_id,ad_id,campaign_id"


async def fetch_meta_lead(leadgen_id: str, page_access_token: str) -> Optional[Dict[str, Any]]:
    _last_meta_fetch_error.set(None)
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


async def process_meta_leadgen(
    tenant_id: Optional[str],
    page_access_token: Optional[str],
    event: Dict[str, Any],
    *,
    raw_record_id: Optional[str] = None,
    tenant_name: Optional[str] = None,
    allow_platform_page_token_exchange: bool = False,
) -> None:
    """Background task: fetch the full lead from Graph API, update facebook_raw_data, and ingest if mapped to a company."""
    from app.core.database import get_document_by_id
    from app.models.facebook_raw_data import FacebookRawData
    from app.services.facebook_raw_service import apply_graph_lead_to_raw, resolve_page_token_from_user_token

    raw = await get_document_by_id(FacebookRawData, raw_record_id) if raw_record_id else None
    leadgen_id = str(event.get("leadgen_id") or "")
    if not leadgen_id or not page_access_token:
        logger.warning("Meta leadgen event skipped: missing leadgen_id or Access Token (tenant=%s)", tenant_id)
        if raw:
            raw.graph_fetch_status = "skipped_no_token"
            raw.graph_fetch_error = "Missing leadgen_id or Meta Access Token."
            raw.updated_at = datetime.utcnow()
            await raw.save()
        return
    try:
        lead_obj = await fetch_meta_lead(leadgen_id, page_access_token)
        if not lead_obj and allow_platform_page_token_exchange:
            page_id = str(event.get("page_id") or (raw.page_id if raw else "") or "")
            exchanged = await resolve_page_token_from_user_token(page_id, page_access_token)
            if exchanged and exchanged != page_access_token:
                lead_obj = await fetch_meta_lead(leadgen_id, exchanged)

        if not lead_obj:
            if raw:
                raw.graph_fetch_status = "failed"
                raw.graph_fetch_error = get_last_meta_fetch_error() or "Meta Graph API returned no lead details."
                raw.updated_at = datetime.utcnow()
                await raw.save()
            return

        lead_obj.setdefault("form_id", event.get("form_id"))
        lead_obj.setdefault("ad_id", event.get("ad_id"))
        lead_obj.setdefault("page_id", event.get("page_id"))
        if raw:
            apply_graph_lead_to_raw(raw, lead_obj)

        if tenant_id:
            dto = FacebookAdapter().parse_payload(lead_obj, tenant_id)
            lead, is_dup = await process_and_save_lead(dto)
            if raw:
                raw.distribution_status = "duplicate" if is_dup else "auto_distributed"
                raw.distributed_tenant_id = tenant_id
                raw.distributed_company_name = tenant_name
                raw.distributed_lead_id = str(lead.id)
                raw.distributed_at = datetime.utcnow()
                raw.distributed_by = "SYSTEM_AUTO"
                raw.distribution_note = (
                    f"Auto-merged as duplicate inquiry in {tenant_name or tenant_id}"
                    if is_dup else f"Auto-distributed via Page connection to {tenant_name or tenant_id}"
                )

        if raw:
            raw.updated_at = datetime.utcnow()
            await raw.save()
    except Exception as exc:
        logger.exception("Failed to process Meta leadgen event (tenant=%s)", tenant_id)
        if raw:
            raw.graph_fetch_status = "failed"
            raw.graph_fetch_error = str(exc)[:300]
            raw.updated_at = datetime.utcnow()
            await raw.save()


def _indiamart_time(dt: datetime) -> str:
    # IndiaMART expects IST in the form DD-Mon-YYYYHH:MM:SS
    return dt.strftime("%d-%b-%Y%H:%M:%S")


async def sync_indiamart_for_tenant(tenant: Tenant) -> Tuple[int, int, str]:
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
        message = f"IndiaMART request failed: {type(exc).__name__}"
        await _save_sync_state(tenant, None, message)
        return 0, 0, message

    code = str(data.get("CODE", ""))
    if code not in ("200", "204"):
        message = f"IndiaMART returned {code or resp.status_code}: {str(data.get('MESSAGE') or '')[:200]}"
        await _save_sync_state(tenant, None, message)
        return 0, 0, message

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
