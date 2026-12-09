"""Fail-closed Page ownership checks for Meta lead imports and retries."""
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from app.core.crypto import decrypt_str
from app.core.deps import INACTIVE_TENANT_STATUSES
from app.models.tenant import Tenant
from app.services import meta_page_registry


@dataclass
class AuthorizedPage:
    tenant: Tenant
    page_id: str
    encrypted_token: str
    generation: str
    connected_at: Optional[datetime]
    page_name: Optional[str] = None
    form_mode: str = 'legacy'
    selected_forms: Optional[list] = None
    form_revision: Optional[str] = None
    form_enabled_at: Optional[datetime] = None

    @property
    def id(self):
        return self.tenant.id

    @property
    def company_name(self):
        return self.tenant.company_name


def connection_version(owner):
    if isinstance(owner, AuthorizedPage):
        epoch = owner.tenant.integrations.facebook.meta_epoch
        base = hashlib.sha256(f"{owner.generation}:{epoch}".encode()).hexdigest() if epoch else owner.generation
        return hashlib.sha256(f'{base}:{owner.form_revision}'.encode()).hexdigest() if owner.form_revision else base
    # Legacy backfill: preserve the existing generation so authorized retries survive migration.
    fb = owner.integrations.facebook
    return fb.connection_id or hashlib.sha256(
        f"{owner.id}:{fb.account_id}:{fb.api_key}:{fb.last_sync_at}".encode()
    ).hexdigest()


def active(tenant):
    fb = tenant.integrations.facebook
    return (fb.is_enabled and bool(decrypt_str(fb.api_key))
            and (tenant.status or "ACTIVE").upper() not in INACTIVE_TENANT_STATUSES)


async def authorized_page(page_id):
    from app.core.database import get_document_by_id
    if not isinstance(page_id, str) or not page_id.isascii() or not page_id.isdigit():
        return None
    row = await meta_page_registry.pages().find_one({"_id": page_id, "state": "connected"})
    if not row or not row.get("generation") or not decrypt_str(row.get("token")):
        return None
    tenant = await get_document_by_id(Tenant, row["tenant_id"])
    if (not tenant or not tenant.integrations.facebook.is_enabled
            or tenant.integrations.facebook.connected_via != "oauth"
            or (tenant.status or "ACTIVE").upper() in INACTIVE_TENANT_STATUSES):
        return None
    # A conflicting legacy/manual mapping must fail closed, never choose an arbitrary tenant.
    if await Tenant.find_one({"integrations.facebook.account_id": page_id,
                              "integrations.facebook.connected_via": {"$in": ["oauth", "manual"]},
                              "_id": {"$ne": tenant.id}}):
        return None
    return AuthorizedPage(tenant, page_id, row["token"], row["generation"], row.get("connected_at"), row.get("name"), row.get("form_mode", "legacy"),
                          row.get("selected_forms"), row.get("form_revision"), row.get("form_enabled_at"))


def form_allowed(owner, form_id):
    if owner.form_mode == "legacy":
        return True
    return owner.form_mode == "selected" and any(f["id"] == str(form_id or "") for f in (owner.selected_forms or []))


def form_name(owner, form_id):
    return next((f["name"] for f in (owner.selected_forms or []) if f["id"] == str(form_id or "")), None)


def form_enabled_since(owner, form_id):
    record = next((f for f in (owner.selected_forms or []) if f["id"] == str(form_id or "")), {})
    return record.get("enabled_at") or owner.form_enabled_at


def event_after_connection(owner, event_time, form_id=None):
    """Reject notifications created before the Page connection or workspace reactivation."""
    if isinstance(owner, AuthorizedPage):
        connected = owner.connected_at
        epoch_at = owner.tenant.integrations.facebook.meta_epoch_at
        enabled_at = form_enabled_since(owner, form_id) if owner.form_mode == "selected" else None
        if enabled_at:
            if enabled_at.tzinfo is None:
                enabled_at = enabled_at.replace(tzinfo=timezone.utc)
            if epoch_at is None or enabled_at.timestamp() > (epoch_at if epoch_at.tzinfo else epoch_at.replace(tzinfo=timezone.utc)).timestamp():
                epoch_at = enabled_at
    else:
        connected = owner.integrations.facebook.last_sync_at
        epoch_at = None
    if not connected:
        return False
    if connected.tzinfo is None:
        connected = connected.replace(tzinfo=timezone.utc)
    if epoch_at:
        if epoch_at.tzinfo is None:
            epoch_at = epoch_at.replace(tzinfo=timezone.utc)
        connected = max(connected, epoch_at)
    return isinstance(event_time, int) and event_time >= int(connected.timestamp())


async def authorized_raw(raw, tenant_id=None):
    if (not raw.signature_verified or raw.field != "leadgen"
            or raw.distribution_status not in ("pending", "failed")
            or not raw.authorized_tenant_id or not raw.connection_version
            or not raw.leadgen_id or not raw.leadgen_id.isdigit()
            or (raw.expires_at and raw.expires_at <= datetime.utcnow())):
        return None
    owner = await authorized_page(raw.page_id)
    if not owner or str(owner.id) != raw.authorized_tenant_id:
        return None
    if tenant_id is not None and str(owner.id) != str(tenant_id):
        return None
    return owner if (connection_version(owner) == raw.connection_version
                     and form_allowed(owner, raw.form_id)
                     and event_after_connection(owner, raw.event_time, raw.form_id)) else None


async def authorized_manual(tenant_id, page_id, token):
    from app.core.database import get_document_by_id
    tenant = await get_document_by_id(Tenant, tenant_id)
    if not tenant or not active(tenant):
        return None
    fb = tenant.integrations.facebook
    if (fb.connected_via != "manual" or not page_id or not page_id.isdigit()
            or fb.account_id != page_id or decrypt_str(fb.api_key) != token):
        return None
    # Shared-app claims (including in-flight connections) always block manual routing.
    if await meta_page_registry.pages().find_one({"_id": page_id}):
        return None
    if await Tenant.find_one({"integrations.facebook.account_id": page_id,
                              "_id": {"$ne": tenant.id},
                              "integrations.facebook.connected_via": {"$in": ["oauth", "manual"]}}):
        return None
    return tenant
