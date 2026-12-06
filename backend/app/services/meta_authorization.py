"""Fail-closed Page ownership checks for Meta lead imports and retries."""
import hashlib
from datetime import datetime, timezone
from app.core.crypto import decrypt_str
from app.core.deps import INACTIVE_TENANT_STATUSES
from app.models.tenant import Tenant


def connection_version(tenant):
    fb = tenant.integrations.facebook
    # Existing OAuth connections remain usable without a forced reconnect.
    return fb.connection_id or hashlib.sha256(
        f"{tenant.id}:{fb.account_id}:{fb.api_key}:{fb.last_sync_at}".encode()
    ).hexdigest()


def active(tenant):
    fb = tenant.integrations.facebook
    return (fb.is_enabled and bool(decrypt_str(fb.api_key))
            and (tenant.status or "ACTIVE").upper() not in INACTIVE_TENANT_STATUSES)


async def authorized_page(page_id):
    if not isinstance(page_id, str) or not page_id.isdigit():
        return None
    owners = await Tenant.find({"integrations.facebook.account_id": page_id,
                                "integrations.facebook.connected_via": "oauth"}).to_list()
    return owners[0] if len(owners) == 1 and active(owners[0]) else None


def event_after_connection(tenant, event_time):
    """Reject notifications created before this connection; UTC, second precision."""
    connected = tenant.integrations.facebook.last_sync_at
    if not connected:
        # Legacy OAuth connections without a timestamp must be reauthorized.
        return False
    if connected.tzinfo is None:
        connected = connected.replace(tzinfo=timezone.utc)
    return isinstance(event_time, int) and event_time >= int(connected.timestamp())


async def authorized_raw(raw, tenant_id=None):
    # Never bind a previously unmapped/legacy event to a newly connected company.
    if (not raw.signature_verified or raw.field != "leadgen"
            or raw.distribution_status not in ("pending", "failed")
            or not raw.authorized_tenant_id or not raw.connection_version
            or not raw.leadgen_id or not raw.leadgen_id.isdigit()
            or (raw.expires_at and raw.expires_at <= datetime.utcnow())):
        return None
    tenant = await authorized_page(raw.page_id)
    if not tenant or str(tenant.id) != raw.authorized_tenant_id:
        return None
    if tenant_id is not None and str(tenant.id) != str(tenant_id):
        return None
    return tenant if (connection_version(tenant) == raw.connection_version
                      and event_after_connection(tenant, raw.event_time)) else None


async def authorized_manual(tenant_id, page_id, token):
    from app.core.database import get_document_by_id
    tenant = await get_document_by_id(Tenant, tenant_id)
    if not tenant or not active(tenant):
        return None
    fb = tenant.integrations.facebook
    if (fb.connected_via != "manual" or not page_id or not page_id.isdigit()
            or fb.account_id != page_id or decrypt_str(fb.api_key) != token):
        return None
    # A company-specific app must not bypass an existing shared-app mapping.
    if await Tenant.find_one({"integrations.facebook.account_id": page_id,
                              "_id": {"$ne": tenant.id},
                              "integrations.facebook.connected_via": {"$in": ["oauth", "manual"]}}):
        return None
    return tenant
