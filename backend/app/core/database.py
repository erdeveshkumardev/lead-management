import asyncio
import logging
from typing import Optional, Type, TypeVar

from beanie import Document, init_beanie
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.counter import SequenceCounter
from app.models.custom_field import CustomFieldDefinition
from app.models.facebook_raw_data import FacebookRawData
from app.models.invoice import Invoice
from app.models.lead import Lead
from app.models.masters import GlobalMasterItem
from app.models.meta_connection import MetaPendingConnection
from app.models.platform_config import PlatformConfig
from app.models.product import Product
from app.models.session import RefreshSession
from app.models.tenant import Tenant
from app.models.user import User

logger = logging.getLogger("app.database")

DOCUMENT_MODELS = [
    SequenceCounter,
    Tenant,
    User,
    CustomFieldDefinition,
    Lead,
    Product,
    Invoice,
    GlobalMasterItem,
    RefreshSession,
    AuditLog,
    PlatformConfig,
    MetaPendingConnection,
    FacebookRawData,
]

db_client: Optional[AsyncIOMotorClient] = None
_is_db_initialized: bool = False

T = TypeVar("T", bound=Document)


async def ensure_meta_page_index(db) -> None:
    """Keep OAuth Page ownership unique without indexing unconnected companies.

    mongomock 4.3 drops partialFilterExpression when creating IndexModels in bulk.
    Use create_index directly in both production and tests. Do not silently drop
    or replace a conflicting index while other workers may be writing.
    """
    collection = db["tenants"]
    name = "unique_meta_oauth_page"
    keys = [("integrations.facebook.account_id", 1)]
    partial = {"integrations.facebook.connected_via": "oauth"}

    def valid(spec):
        return (spec is not None and list(spec.get("key", [])) == keys
                and spec.get("unique") is True
                and spec.get("partialFilterExpression") == partial)

    existing = (await collection.index_information()).get(name)
    if existing is not None:
        if not valid(existing):
            raise RuntimeError("Invalid Meta Page index; stop writers and repair unique_meta_oauth_page")
        return
    await collection.create_index(keys, name=name, unique=True,
                                  partialFilterExpression=partial)
    if not valid((await collection.index_information()).get(name)):
        raise RuntimeError("Meta Page partial unique index verification failed")


async def init_db(max_retries: int = 5, retry_delay: float = 2.0, client: Optional[AsyncIOMotorClient] = None) -> None:
    global db_client, _is_db_initialized
    if _is_db_initialized:
        return
    for attempt in range(1, max_retries + 1):
        try:
            db_client = client or AsyncIOMotorClient(
                settings.MONGODB_URL,
                serverSelectionTimeoutMS=10000,
                connectTimeoutMS=10000,
                tz_aware=False,
                uuidRepresentation="standard",
            )
            if client is None:
                await db_client.admin.command("ping")
            await init_beanie(database=db_client[settings.DATABASE_NAME], document_models=DOCUMENT_MODELS)
            await ensure_meta_page_index(db_client[settings.DATABASE_NAME])
            from app.services.meta_page_registry import initialize
            await initialize(db_client[settings.DATABASE_NAME])
            _is_db_initialized = True
            logger.info("MongoDB connected and Beanie initialised (database=%s)", settings.DATABASE_NAME)
            return
        except Exception as exc:  # pragma: no cover - network failures
            # never log the connection string: it contains credentials
            logger.warning("MongoDB connection attempt %s/%s failed: %s", attempt, max_retries, type(exc).__name__)
            if attempt >= max_retries:
                raise
            await asyncio.sleep(retry_delay)


async def close_db() -> None:
    global db_client, _is_db_initialized
    if db_client is not None:
        db_client.close()
        logger.info("MongoDB connection closed.")
    db_client = None
    _is_db_initialized = False


def get_db():
    if db_client is None:
        raise RuntimeError("Database not initialised")
    return db_client[settings.DATABASE_NAME]


async def ping_db() -> bool:
    try:
        await get_db().command("ping")
        return True
    except Exception:
        return False


async def get_document_by_id(model_cls: Type[T], doc_id: Optional[str]) -> Optional[T]:
    """Strict lookup by ObjectId. Never falls back to another document (prevents cross-tenant leaks)."""
    if not doc_id:
        return None
    value = str(doc_id).strip()
    if not ObjectId.is_valid(value):
        return None
    return await model_cls.get(ObjectId(value))


async def save_tenant_changes(tenant, before: dict) -> None:
    """Persist only modified fields, not a stale copy of unrelated integrations.

    Take before = tenant.model_dump() immediately after loading a tenant.
    Nested integration/communication settings are patched field by field.
    """
    after = tenant.model_dump()
    changed = {}

    def diff(prefix, old, new):
        if isinstance(old, dict) and isinstance(new, dict):
            for key, value in new.items():
                diff(f"{prefix}.{key}" if prefix else key, old.get(key), value)
        elif old != new:
            changed[prefix] = new

    for key, value in after.items():
        if key in ("id", "revision_id"):
            continue
        if key in ("integrations", "communication_settings"):
            diff(key, before.get(key, {}), value)
        elif before.get(key) != value:
            changed[key] = value
    if changed:
        await tenant.get_motor_collection().update_one({"_id": tenant.id}, {"$set": changed})
