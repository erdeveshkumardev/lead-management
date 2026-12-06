"""Minimal Meta delivery diagnostics and retries for the original authorized connection."""
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Request

from app.core.validators import clean_text
from app.services import meta_authorization
from app.models.facebook_raw_data import FacebookRawData
from app.models.tenant import Tenant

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

    entries = payload.get("entry")
    for entry in (entries if isinstance(entries, list) else [])[:max_events]:
        if not isinstance(entry, dict):
            continue
        entry_id = clean_text(entry.get("id"), 64)
        entry_time = _to_int(entry.get("time"))
        changes = entry.get("changes")
        changes = changes if isinstance(changes, list) else []
        if changes:
            for change in changes:
                if len(events) >= max_events:
                    break
                if not isinstance(change, dict):
                    continue
                value = change.get("value") if isinstance(change.get("value"), dict) else {}
                events.append({
                    "standard_entry": webhook_object == "page",
                    "webhook_object": webhook_object or "page",
                    "entry_id": entry_id,
                    "event_time": _to_int(value.get("created_time")) or entry_time,
                    "field": clean_text(change.get("field"), 60) or "unknown",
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


def _numeric_id(value: Any) -> Optional[str]:
    result = str(value or "")
    return result if result.isascii() and result.isdigit() and len(result) <= 64 else None


async def create_raw_record(
    *,
    raw_webhook_payload: Dict[str, Any],
    event: Dict[str, Any],
    webhook_headers: Dict[str, Any],
    source_ip: Optional[str],
    graph_fetch_status: str = "not_fetched",
    tenant: Optional[Tenant] = None,
) -> FacebookRawData:
    value = event.get("value") if isinstance(event.get("value"), dict) else {}
    page_id = _numeric_id(value.get("page_id") or event.get("entry_id"))
    leadgen_id = _numeric_id(value.get("leadgen_id"))

    record = FacebookRawData(
        page_id=page_id,
        leadgen_id=leadgen_id,
        form_id=_numeric_id(value.get("form_id")),
        ad_id=_numeric_id(value.get("ad_id")),
        adgroup_id=_numeric_id(value.get("adgroup_id")),
        adset_id=_numeric_id(value.get("adset_id")),
        campaign_id=_numeric_id(value.get("campaign_id")),
        webhook_object="page" if event.get("standard_entry") else "other",
        entry_id=_numeric_id(event.get("entry_id")),
        field="leadgen" if event.get("field") == "leadgen" else "other",
        event_time=_to_int(event.get("event_time")),
        signature_verified=True,
        authorized_tenant_id=str(tenant.id) if tenant else None,
        connection_version=meta_authorization.connection_version(tenant) if tenant else None,
        expires_at=datetime.utcnow() + timedelta(days=30 if tenant else 7),
        graph_fetch_status=graph_fetch_status,
        distribution_status="pending" if tenant else "quarantined",
    )
    await record.insert()
    return record


def clear_raw_payloads(raw: FacebookRawData) -> None:
    for key in ("raw_graph_payload", "full_name", "phone", "email", "company_name", "city",
                "state", "campaign_name", "adset_name", "ad_name", "platform", "is_organic",
                "source_ip", "graph_fetch_error", "distribution_note"):
        setattr(raw, key, None)
    for key in ("raw_webhook_payload", "raw_change_value", "webhook_headers", "extra_fields"):
        setattr(raw, key, {})
    raw.field_data = []


async def distribute_raw_record(
    raw: FacebookRawData, tenant: Tenant, *, actor_id: Optional[str],
    actor_name: Optional[str], actor_email: Optional[str], auto_assign: bool = False,
) -> Tuple[str, Optional[str], str]:
    """Retry only the original, still-authorized connection. No duplicate raw PII copy."""
    from app.services.integration_service import ingest_authorized_meta_event
    if not await meta_authorization.authorized_raw(raw, str(tenant.id)):
        return "failed", None, "Original Page connection is not authorized."
    return await ingest_authorized_meta_event(raw, str(tenant.id), actor_id=actor_id,
        actor_name=actor_name, actor_email=actor_email, auto_assign=auto_assign)


def serialize_raw_record(raw: FacebookRawData) -> Dict[str, Any]:
    # Explicit allowlist: never expose historical payloads, contact info, or external errors.
    fields = ("page_id", "leadgen_id", "form_id", "ad_id", "field", "event_time",
              "signature_verified", "graph_fetch_status", "graph_fetched_at",
              "distribution_status", "authorized_tenant_id", "distributed_tenant_id",
              "distributed_company_name", "received_at", "updated_at", "expires_at")
    result = {key: getattr(raw, key) for key in fields}
    result["id"] = str(raw.id)
    if raw.graph_fetch_status == "failed":
        result["graph_fetch_error"] = "Lead import failed. Check the original Page connection and permissions."
    return result
