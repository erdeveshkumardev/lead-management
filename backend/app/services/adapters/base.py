from abc import ABC, abstractmethod
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


def first_value(data: Dict[str, Any], *keys: str) -> Optional[str]:
    """Returns the first non-empty value for the given keys (case-insensitive) as a stripped string."""
    if not isinstance(data, dict):
        return None
    lowered = {str(k).lower(): v for k, v in data.items()}
    for key in keys:
        value = data.get(key)
        if value in (None, ""):
            value = lowered.get(key.lower())
        if value not in (None, "") and not isinstance(value, (dict, list)):
            text = str(value).strip()
            if text:
                return text
    return None


class StandardLeadDTO(BaseModel):
    """
    Common Lead Format. Every channel adapter maps its vendor payload into this model.
    """
    tenant_id: str
    source: str
    source_lead_id: Optional[str] = None
    facebook_page_id: Optional[str] = None
    facebook_page_name: Optional[str] = None
    facebook_form_id: Optional[str] = None
    facebook_form_name: Optional[str] = None
    facebook_submitted_at: Optional[datetime] = None
    enquiry_at: Optional[datetime] = None

    full_name: str
    phone: str = ""
    email: Optional[str] = None
    company_name: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    address: Optional[str] = None
    gstin: Optional[str] = None

    product_inquired: Optional[str] = None
    inquiry_message: Optional[str] = None
    deal_value: float = 0.0
    category: Optional[str] = "WARM"

    custom_fields: Dict[str, Any] = Field(default_factory=dict)
    raw_payload: Dict[str, Any] = Field(default_factory=dict)


class BaseLeadAdapter(ABC):
    @abstractmethod
    def parse_payload(self, raw_data: Dict[str, Any], tenant_id: str) -> StandardLeadDTO:
        """Parse a third-party payload into the StandardLeadDTO."""


def parse_enquiry_time(value, *, assume_ist=False):
    """Parse explicit source timestamps; IndiaMART local times are IST. Never guess an unknown date."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        # A date without a clock time is insufficient for an enquiry timestamp.
        if len(value) < 16:
            return None
    except ValueError:
        dt = None
        if assume_ist:
            for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                try:
                    dt = datetime.strptime(value, fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            return None
    if dt.tzinfo is None:
        if not assume_ist:
            return None
        dt = dt.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
    return dt.astimezone(timezone.utc).replace(tzinfo=None)
