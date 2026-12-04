"""Platform-wide settings that belong to the whole installation, not to one company (managed by the super admin)."""
from datetime import datetime
from typing import Optional

from beanie import Document, Indexed
from pydantic import Field


class PlatformConfig(Document):
    """
    One document per settings group; today only key == "meta" (the Meta / Facebook developer app that every
    company connects its Facebook Pages through). Secret fields are stored ENCRYPTED (see app.core.crypto).
    """
    key: Indexed(str, unique=True)
    meta_app_id: Optional[str] = None
    meta_app_secret: Optional[str] = None  # encrypted
    meta_verify_token: Optional[str] = None  # encrypted; typed into Meta's webhook screen once
    meta_system_access_token: Optional[str] = None  # encrypted; optional Super Admin token for unmapped Graph fetches
    meta_login_config_id: Optional[str] = None  # Facebook Login for Business Configuration ID (config_id)
    meta_graph_version: str = "v25.0"
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    updated_by: Optional[str] = None

    class Settings:
        name = "platform_config"
