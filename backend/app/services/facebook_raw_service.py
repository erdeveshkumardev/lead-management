"""Platform-level storage, Graph API enrichment, and Page-ID distribution for raw Meta webhook events."""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Request

from app.core.crypto import decrypt_str
from app.core.validators import cap_json_size, clean_text, sanitize_flat_dict, sanitize_nested
from app.models.facebook_raw_data import FacebookRawData
from app.models.tenant import Tenant
from app.services.adapters.facebook import FacebookAdapter
from app.services.lead_service import process_and_save_lead

logger = logging.getLogger("app.meta.raw")

MAX_WEBHOOK_EVENTS = 50


def safe_webhook_headers(request: Request) -> Dict[str, Any]:
    """Captures non-secret delivery metadata from an incoming Meta webhook request."""
    sig = request.headers.get("x-hub-signature-256") or ""
    return {
        "content_type": clean_text(request.headers.get("content-type"), 120),
        "user_agent": clean_text(request.headers.get("user-agent"), 240),
        "signature_header_present": bool(sig),
        "signature_algorithm": sig.split("=", 1)[0].strip().lower() if "=" in sig else None,
    }


def extract_meta_webhook_events(payload: Dict[str, Any], max_events: int = MAX_WEBHOOK_EVENTS) -> List[Dict[str, Any]]:
    """
    Normalises standard Meta Page webhook entries, Meta Dashboard 'sample' payloads,
    or fallback raw webhook bodies into uniform event dictionaries.
    """
    events: List[Dict[str, Any]] = []
    webhook_object = clean_text(payload.get("object"), 40)

    for entry in (payload.get("entry") or [])[:max_events]:
        if not isinstance(entry, dict):
            continue
        entry_id = clean_text(entry.get("id"), 64)
        entry_time = _to_int(entry.get("time"))
        changes = entry.get("changes") or []
        if changes:
            for change in changes:
                if len(events) >= max_events:
                    break
                if not isinstance(change, dict):
                    continue
                value = change.get("value") if isinstance(change.get("value"), dict) else {}
                events.append({
                    "webhook_object": webhook_object or "page",
                    "entry_id": entry_id,
                    "event_time": _to_int(value.get("created_time")) or entry_time,
                    "field": clean_text(change.get("field"), 60) or "leadgen",
                    "value": value,
                })
        else:
            events.append({
                "webhook_object": webhook_object or "page",
                "entry_id": entry_id,
                "event_time": entry_time,
                "field": "entry",
                "value": entry,
            })

    if not events and isinstance(payload.get("sample"), dict):
        sample = payload["sample"]
        value = sample.get("value") if isinstance(sample.get("value"), dict) else {}
        events.append({
            "webhook_object": webhook_object or "sample",
            "entry_id": clean_text(value.get("page_id"), 64),
            "event_time": _to_int(value.get("created_time")),
            "field": clean_text(sample.get("field"), 60) or "leadgen",
            "value": value,
        })

    if not events:
        events.append({
            "webhook_object": webhook_object or "raw",
            "entry_id": clean_text(payload.get("page_id"), 64),
            "event_time": _to_int(payload.get("created_time")),
            "field": clean_text(payload.get("field"), 60) or (webhook_object or "raw"),
            "value": payload,
        })

    return events[:max_events]


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None and str(value).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _clean_field_data(raw_field_data: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_field_data, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for item in raw_field_data[:100]:
        if not isinstance(item, dict):
            continue
        name = clean_text(item.get("name"), 120)
        values = item.get("values")
        safe_values = [clean_text(v, 1000) or "" for v in values[:20]] if isinstance(values, list) else []
        if name:
            cleaned.append({"name": name, "values": safe_values})
    return cleaned


def apply_graph_lead_to_raw(raw: FacebookRawData, lead_obj: Dict[str, Any]) -> None:
    """Extracts Meta Graph API lead payload fields onto a FacebookRawData document."""
    dto = FacebookAdapter().parse_payload(lead_obj, tenant_id=raw.distributed_tenant_id or "system")
    raw.raw_graph_payload = cap_json_size(sanitize_nested(lead_obj))
    raw.graph_fetch_status = "fetched"
    raw.graph_fetch_error = None
    raw.graph_fetched_at = datetime.utcnow()

    raw.full_name = clean_text(dto.full_name, 200)
    raw.phone = clean_text(dto.phone, 40)
    raw.email = clean_text(dto.email, 254)
    raw.company_name = clean_text(dto.company_name, 200)
    raw.city = clean_text(dto.city, 100)
    raw.state = clean_text(dto.state, 100)

    raw.campaign_name = clean_text(lead_obj.get("campaign_name"), 200)
    raw.adset_name = clean_text(lead_obj.get("adset_name"), 200)
    raw.ad_name = clean_text(lead_obj.get("ad_name"), 200)
    raw.platform = clean_text(lead_obj.get("platform"), 40)
    raw.is_organic = lead_obj.get("is_organic") if isinstance(lead_obj.get("is_organic"), bool) else None
    raw.form_id = raw.form_id or clean_text(lead_obj.get("form_id"), 64)
    raw.ad_id = raw.ad_id or clean_text(lead_obj.get("ad_id"), 64)
    raw.campaign_id = raw.campaign_id or clean_text(lead_obj.get("campaign_id"), 64)
    raw.adset_id = raw.adset_id or clean_text(lead_obj.get("adset_id"), 64)
    raw.field_data = _clean_field_data(lead_obj.get("field_data"))
    raw.extra_fields = sanitize_flat_dict(dto.custom_fields)
    raw.updated_at = datetime.utcnow()


async def create_raw_record(
    *,
    raw_webhook_payload: Dict[str, Any],
    event: Dict[str, Any],
    webhook_headers: Dict[str, Any],
    source_ip: Optional[str],
    graph_fetch_status: str = "not_fetched",
) -> FacebookRawData:
    value = event.get("value") if isinstance(event.get("value"), dict) else {}
    page_id = clean_text(value.get("page_id") or event.get("entry_id"), 64)
    leadgen_id = clean_text(value.get("leadgen_id"), 64)

    record = FacebookRawData(
        page_id=page_id,
        leadgen_id=leadgen_id,
        form_id=clean_text(value.get("form_id"), 64),
        ad_id=clean_text(value.get("ad_id"), 64),
        adgroup_id=clean_text(value.get("adgroup_id"), 64),
        adset_id=clean_text(value.get("adset_id"), 64),
        campaign_id=clean_text(value.get("campaign_id"), 64),
        webhook_object=clean_text(event.get("webhook_object"), 40),
        entry_id=clean_text(event.get("entry_id"), 64),
        field=clean_text(event.get("field"), 60) or "leadgen",
        event_time=_to_int(event.get("event_time")),
        signature_verified=True,
        source_ip=clean_text(source_ip, 64),
        webhook_headers=webhook_headers,
        raw_webhook_payload=cap_json_size(sanitize_nested(raw_webhook_payload)),
        raw_change_value=cap_json_size(sanitize_nested(value)),
        graph_fetch_status=graph_fetch_status,
        distribution_status="pending",
    )
    await record.insert()
    return record


async def resolve_page_token_from_user_token(page_id: Optional[str], access_token: Optional[str]) -> Optional[str]:
    """If access_token is a System User / User token, asks Graph API for that Page's dedicated token."""
    if not page_id or not page_id.isdigit() or not access_token:
        return None
    from app.services import meta_service

    try:
        resp = await meta_service._graph("GET", page_id, {"fields": "access_token", "access_token": access_token})
        token = resp.get("access_token")
        return str(token) if token else None
    except meta_service.MetaError:
        return None


async def fetch_lead_with_optional_page_exchange(
    leadgen_id: str,
    access_token: Optional[str],
    *,
    page_id: Optional[str] = None,
    allow_page_token_exchange: bool = False,
) -> Optional[Dict[str, Any]]:
    from app.services import integration_service

    if not leadgen_id or not access_token:
        return None
    lead_obj = await integration_service.fetch_meta_lead(leadgen_id, access_token)
    if lead_obj or not allow_page_token_exchange:
        return lead_obj

    page_token = await resolve_page_token_from_user_token(page_id, access_token)
    if not page_token or page_token == access_token:
        return None
    return await integration_service.fetch_meta_lead(leadgen_id, page_token)


async def fetch_graph_for_raw(
    raw: FacebookRawData,
    access_token: Optional[str],
    *,
    allow_page_token_exchange: bool = True,
) -> Tuple[bool, Optional[str]]:
    """Fetches Meta Graph API lead details for a stored FacebookRawData record."""
    from app.services import integration_service

    if not raw.leadgen_id or not raw.leadgen_id.isdigit():
        raw.graph_fetch_status = "failed"
        raw.graph_fetch_error = "This event has no numeric leadgen_id to fetch from Meta Graph API."
        raw.updated_at = datetime.utcnow()
        await raw.save()
        return False, raw.graph_fetch_error

    if not access_token:
        raw.graph_fetch_status = "skipped_no_token"
        raw.graph_fetch_error = "No Page Access Token or Super Admin System Access Token is configured."
        raw.updated_at = datetime.utcnow()
        await raw.save()
        return False, raw.graph_fetch_error

    lead_obj = await fetch_lead_with_optional_page_exchange(
        raw.leadgen_id,
        access_token,
        page_id=raw.page_id,
        allow_page_token_exchange=allow_page_token_exchange,
    )
    if not lead_obj:
        err = integration_service.get_last_meta_fetch_error()
        raw.graph_fetch_status = "failed"
        raw.graph_fetch_error = err or "Meta Graph API did not return lead details (check leadgen_id or token permissions)."
        raw.updated_at = datetime.utcnow()
        await raw.save()
        return False, raw.graph_fetch_error

    lead_obj.setdefault("form_id", raw.form_id)
    lead_obj.setdefault("ad_id", raw.ad_id)
    lead_obj.setdefault("page_id", raw.page_id)
    apply_graph_lead_to_raw(raw, lead_obj)
    await raw.save()
    return True, None


async def distribute_raw_record(
    raw: FacebookRawData,
    tenant: Tenant,
    *,
    actor_id: Optional[str],
    actor_name: Optional[str],
    actor_email: Optional[str],
    auto_assign: bool = False,
    fallback_token: Optional[str] = None,
) -> Tuple[str, Optional[str], str]:
    """
    Turns a Super-Admin FacebookRawData document into a Lead in the chosen company's `leads` collection.
    Returns (outcome, lead_id, note) where outcome is 'created' | 'duplicate' | 'failed'.
    """
    if not raw.raw_graph_payload and raw.leadgen_id and raw.leadgen_id.isdigit():
        tenant_fb_token = decrypt_str(tenant.integrations.facebook.api_key) if tenant.integrations.facebook else None
        token = tenant_fb_token or fallback_token
        if token:
            await fetch_graph_for_raw(raw, token, allow_page_token_exchange=bool(token == fallback_token))

    source_payload = dict(raw.raw_graph_payload) if isinstance(raw.raw_graph_payload, dict) else dict(raw.raw_change_value or {})
    if raw.leadgen_id and not source_payload.get("id"):
        source_payload["id"] = raw.leadgen_id
    if raw.form_id and not source_payload.get("form_id"):
        source_payload["form_id"] = raw.form_id
    if raw.ad_id and not source_payload.get("ad_id"):
        source_payload["ad_id"] = raw.ad_id
    if raw.page_id and not source_payload.get("page_id"):
        source_payload["page_id"] = raw.page_id

    dto = FacebookAdapter().parse_payload(source_payload, str(tenant.id))
    try:
        lead, is_dup = await process_and_save_lead(
            dto,
            actor_id=actor_id,
            actor_name=actor_name or actor_email or "Super Admin",
            auto_assign=auto_assign,
        )
    except ValueError as exc:
        msg = raw.graph_fetch_error or str(exc)
        raw.distribution_status = "failed"
        raw.distribution_note = clean_text(msg, 500)
        raw.updated_at = datetime.utcnow()
        await raw.save()
        return "failed", None, raw.distribution_note or str(exc)

    raw.distribution_status = "duplicate" if is_dup else "distributed"
    raw.distributed_tenant_id = str(tenant.id)
    raw.distributed_company_name = tenant.company_name
    raw.distributed_lead_id = str(lead.id)
    raw.distributed_at = datetime.utcnow()
    raw.distributed_by = actor_email
    raw.distribution_note = (
        f"Merged into existing lead for {tenant.company_name}"
        if is_dup else f"Distributed to {tenant.company_name}"
    )
    raw.updated_at = datetime.utcnow()
    await raw.save()
    return ("duplicate" if is_dup else "created"), str(lead.id), raw.distribution_note


def serialize_raw_record(raw: FacebookRawData) -> Dict[str, Any]:
    return {
        "id": str(raw.id),
        "page_id": raw.page_id,
        "leadgen_id": raw.leadgen_id,
        "form_id": raw.form_id,
        "ad_id": raw.ad_id,
        "adgroup_id": raw.adgroup_id,
        "adset_id": raw.adset_id,
        "campaign_id": raw.campaign_id,
        "webhook_object": raw.webhook_object,
        "entry_id": raw.entry_id,
        "field": raw.field,
        "event_time": raw.event_time,
        "signature_verified": raw.signature_verified,
        "source_ip": raw.source_ip,
        "webhook_headers": raw.webhook_headers,
        "raw_webhook_payload": raw.raw_webhook_payload,
        "raw_change_value": raw.raw_change_value,
        "graph_fetch_status": raw.graph_fetch_status,
        "graph_fetch_error": raw.graph_fetch_error,
        "graph_fetched_at": raw.graph_fetched_at,
        "raw_graph_payload": raw.raw_graph_payload,
        "full_name": raw.full_name,
        "phone": raw.phone,
        "email": raw.email,
        "company_name": raw.company_name,
        "city": raw.city,
        "state": raw.state,
        "campaign_name": raw.campaign_name,
        "adset_name": raw.adset_name,
        "ad_name": raw.ad_name,
        "platform": raw.platform,
        "is_organic": raw.is_organic,
        "field_data": raw.field_data,
        "extra_fields": raw.extra_fields,
        "distribution_status": raw.distribution_status,
        "distributed_tenant_id": raw.distributed_tenant_id,
        "distributed_company_name": raw.distributed_company_name,
        "distributed_lead_id": raw.distributed_lead_id,
        "distributed_at": raw.distributed_at,
        "distributed_by": raw.distributed_by,
        "distribution_note": raw.distribution_note,
        "received_at": raw.received_at,
        "updated_at": raw.updated_at,
    }
