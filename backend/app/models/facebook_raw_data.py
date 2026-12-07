"""Platform-level raw Meta (Facebook / Instagram) Lead Ads webhook and Graph API records."""
from datetime import datetime
from typing import Any, Dict, List, Optional

from beanie import Document
from pydantic import Field
from pymongo import IndexModel


class FacebookRawData(Document):
    """
    Minimal delivery diagnostics, bound to the connection at receipt.
    Legacy payload fields are retained in the schema for migration only.
    """

    authorized_tenant_id: Optional[str] = None
    connection_version: Optional[str] = None
    expires_at: Optional[datetime] = None

    # Meta event identifiers
    page_id: Optional[str] = None
    leadgen_id: Optional[str] = None
    form_id: Optional[str] = None
    ad_id: Optional[str] = None
    adgroup_id: Optional[str] = None
    adset_id: Optional[str] = None
    campaign_id: Optional[str] = None

    webhook_object: Optional[str] = None
    entry_id: Optional[str] = None
    field: str = "leadgen"
    event_time: Optional[int] = None

    # Webhook delivery verification & raw copies
    signature_verified: bool = True
    source_ip: Optional[str] = None
    webhook_headers: Dict[str, Any] = Field(default_factory=dict)
    raw_webhook_payload: Dict[str, Any] = Field(default_factory=dict)
    raw_change_value: Dict[str, Any] = Field(default_factory=dict)

    # Meta Graph API lead details
    graph_fetch_status: str = "not_fetched"  # not_fetched | fetched | skipped_no_token | failed
    graph_fetch_error: Optional[str] = None
    graph_fetched_at: Optional[datetime] = None
    raw_graph_payload: Optional[Dict[str, Any]] = None

    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    company_name: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    campaign_name: Optional[str] = None
    adset_name: Optional[str] = None
    ad_name: Optional[str] = None
    platform: Optional[str] = None
    is_organic: Optional[bool] = None
    field_data: List[Dict[str, Any]] = Field(default_factory=list)
    extra_fields: Dict[str, Any] = Field(default_factory=dict)

    # Super Admin -> Company distribution tracking
    distribution_status: str = "pending"  # pending | distributed | auto_distributed | duplicate | failed
    distributed_tenant_id: Optional[str] = None
    distributed_company_name: Optional[str] = None
    distributed_lead_id: Optional[str] = None
    distributed_at: Optional[datetime] = None
    distributed_by: Optional[str] = None
    distribution_note: Optional[str] = None

    attempt_count: int = 0
    retryable: bool = False
    next_attempt_at: Optional[datetime] = None

    received_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    class Settings:
        name = "facebook_raw_data"
        indexes = [
            IndexModel([("expires_at", 1)], expireAfterSeconds=0, name="meta_raw_expiry"),
            [("received_at", -1)],
            [("page_id", 1), ("received_at", -1)],
            [("leadgen_id", 1), ("received_at", -1)],
            [("distribution_status", 1), ("received_at", -1)],
            [("distribution_status", 1), ("retryable", 1), ("next_attempt_at", 1)],
            [("authorized_tenant_id", 1), ("page_id", 1), ("leadgen_id", 1), ("connection_version", 1)],
            [("distributed_tenant_id", 1), ("received_at", -1)],
        ]
