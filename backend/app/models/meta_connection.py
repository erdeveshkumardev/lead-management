from datetime import datetime
from typing import Dict, List

from beanie import Document
from pymongo import IndexModel
from pydantic import Field


class MetaPendingConnection(Document):
    """
    The Facebook Pages a company administrator may choose from, right after signing in with Facebook.
    Page tokens are stored ENCRYPTED and the record is deleted once a Page has been chosen (or after it expires).
    """
    tenant_id: str
    session_id: str
    user_id: str
    pages: List[Dict[str, str]] = Field(default_factory=list)  # {"id", "name", "token" (encrypted)}
    created_at: datetime = Field(default_factory=datetime.utcnow)
    expires_at: datetime

    class Settings:
        name = "meta_pending_connections_v2"

        indexes = [
            IndexModel([("tenant_id", 1), ("user_id", 1)], unique=True, name="meta_pending_user"),
            IndexModel([("expires_at", 1)], expireAfterSeconds=0, name="meta_pending_expiry"),
        ]
