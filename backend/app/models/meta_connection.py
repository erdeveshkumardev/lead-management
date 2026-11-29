from datetime import datetime
from typing import Dict, List

from beanie import Document, Indexed
from pydantic import Field


class MetaPendingConnection(Document):
    """
    The Facebook Pages a company administrator may choose from, right after signing in with Facebook.
    Page tokens are stored ENCRYPTED and the record is deleted once a Page has been chosen (or after it expires).
    """
    tenant_id: Indexed(str, unique=True)
    user_id: str
    pages: List[Dict[str, str]] = Field(default_factory=list)  # {"id", "name", "token" (encrypted)}
    created_at: datetime = Field(default_factory=datetime.utcnow)
    expires_at: datetime

    class Settings:
        name = "meta_pending_connections"
