"""
Lightweight Server-Sent Events (SSE) hub + optional MongoDB Change Stream watcher.

Designed for near-zero server and database overhead:
  * Zero polling and zero extra MongoDB queries when idle or when events fire.
  * In-process events deliver immediately (< 5 ms) to open browser tabs.
  * A single shared MongoDB Change Stream cursor per backend instance syncs inserts/updates
    made by other servers or workers (e.g. VPS webhooks while viewing local/another node)
    with deduplication so events are never delivered twice.
  * Strict tenant isolation and RBAC filtering (staff only receive their own leads).
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional, Set

from bson import Decimal128, ObjectId

logger = logging.getLogger("app.realtime")

MAX_TOTAL_SUBSCRIBERS = 500
MAX_SUBSCRIBERS_PER_USER = 8
QUEUE_MAXSIZE = 64
HEARTBEAT_SECONDS = 25.0
MAX_STREAM_SECONDS = 600.0
_DEDUP_TTL_SECONDS = 20.0
_DEDUP_MAX_ENTRIES = 512


@dataclass(eq=False)
class Subscriber:
    tenant_id: str
    user_id: str
    can_view_all: bool
    created_at: float = field(default_factory=time.monotonic)
    replaced: bool = False
    queue: asyncio.Queue[Optional[str]] = field(default_factory=lambda: asyncio.Queue(maxsize=QUEUE_MAXSIZE))


_by_tenant: Dict[str, Set[Subscriber]] = {}
_by_user: Dict[str, Set[Subscriber]] = {}
_total_count = 0
_recent_keys: Dict[str, float] = {}


def _drop_oldest_put(queue: asyncio.Queue[Optional[str]], message: Optional[str]) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:
        pass


def subscribe(tenant_id: str, user_id: str, can_view_all: bool) -> Optional[Subscriber]:
    """Registers an SSE listener. Evicts the oldest tab for the same user beyond MAX_SUBSCRIBERS_PER_USER."""
    global _total_count
    user_subs = _by_user.get(user_id)
    if user_subs and len(user_subs) >= MAX_SUBSCRIBERS_PER_USER:
        oldest = min(user_subs, key=lambda s: s.created_at)
        oldest.replaced = True
        unsubscribe(oldest)
        _drop_oldest_put(oldest.queue, None)

    if _total_count >= MAX_TOTAL_SUBSCRIBERS:
        logger.warning("SSE subscriber limit reached (%s)", MAX_TOTAL_SUBSCRIBERS)
        return None

    sub = Subscriber(tenant_id=tenant_id, user_id=user_id, can_view_all=can_view_all)
    _by_tenant.setdefault(tenant_id, set()).add(sub)
    _by_user.setdefault(user_id, set()).add(sub)
    _total_count += 1
    return sub


def unsubscribe(sub: Subscriber) -> None:
    global _total_count
    removed = False
    t_subs = _by_tenant.get(sub.tenant_id)
    if t_subs and sub in t_subs:
        t_subs.discard(sub)
        removed = True
        if not t_subs:
            _by_tenant.pop(sub.tenant_id, None)
    u_subs = _by_user.get(sub.user_id)
    if u_subs and sub in u_subs:
        u_subs.discard(sub)
        if not u_subs:
            _by_user.pop(sub.user_id, None)
    if removed:
        _total_count = max(0, _total_count - 1)


def close_all() -> None:
    """Signals every open SSE stream to exit cleanly (used during server shutdown / test cleanup)."""
    global _total_count
    for subs in list(_by_tenant.values()):
        for sub in list(subs):
            _drop_oldest_put(sub.queue, None)
    _by_tenant.clear()
    _by_user.clear()
    _total_count = 0
    _recent_keys.clear()


def _ms_stamp(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return f"{value:%Y-%m-%dT%H:%M:%S}.{value.microsecond // 1000:03d}"
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.rstrip("Z"))
        return f"{dt:%Y-%m-%dT%H:%M:%S}.{dt.microsecond // 1000:03d}"
    except ValueError:
        return text[:23]


def _dedup_key(event_type: str, lead_id: str, lead: Optional[Dict[str, Any]]) -> str:
    stamp = _ms_stamp(lead.get("updated_at") or lead.get("created_at")) if lead else ""
    return f"{event_type}:{lead_id}:{stamp}"


def _remember_event(key: str) -> None:
    now = time.monotonic()
    if len(_recent_keys) >= _DEDUP_MAX_ENTRIES:
        expired = [k for k, ts in _recent_keys.items() if now - ts > _DEDUP_TTL_SECONDS]
        for k in expired:
            _recent_keys.pop(k, None)
        if len(_recent_keys) >= _DEDUP_MAX_ENTRIES:
            _recent_keys.clear()
    _recent_keys[key] = now


def _seen_recently(key: str) -> bool:
    ts = _recent_keys.get(key)
    if ts is None:
        return False
    if time.monotonic() - ts > _DEDUP_TTL_SECONDS:
        _recent_keys.pop(key, None)
        return False
    return True


def _format_sse(event_name: str, data: Dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str, separators=(',', ':'))}\n\n"


def publish_lead_event(
    event_type: str,
    tenant_id: str,
    *,
    lead: Optional[Dict[str, Any]] = None,
    lead_id: Optional[str] = None,
    assigned_to_user_id: Optional[str] = None,
    previous_assignee_id: Optional[str] = None,
    is_duplicate: bool = False,
    from_change_stream: bool = False,
) -> None:
    """Delivers a lead event immediately to eligible active listeners in the same tenant."""
    resolved_id = lead_id or (str(lead.get("_id") or lead.get("id") or "") if lead else "")
    key = _dedup_key(event_type, resolved_id, lead)

    if from_change_stream:
        if _seen_recently(key):
            return
    else:
        _remember_event(key)

    subs = _by_tenant.get(tenant_id)
    if not subs:
        return  # fast path: zero JSON serialization when no browser tabs are open for this company

    frame_primary: Optional[str] = None
    frame_removed: Optional[str] = None

    for sub in list(subs):
        if sub.can_view_all or (assigned_to_user_id and sub.user_id == assigned_to_user_id):
            if frame_primary is None:
                payload: Dict[str, Any] = {"lead_id": resolved_id}
                if lead is not None:
                    payload["lead"] = lead
                if is_duplicate:
                    payload["is_duplicate"] = True
                frame_primary = _format_sse(event_type, payload)
            _drop_oldest_put(sub.queue, frame_primary)
        elif previous_assignee_id and sub.user_id == previous_assignee_id:
            if frame_removed is None:
                frame_removed = _format_sse("lead_removed", {"lead_id": resolved_id})
            _drop_oldest_put(sub.queue, frame_removed)


def publish_tenant_refresh(tenant_id: str, reason: str, details: Optional[Dict[str, Any]] = None) -> None:
    """Sends a single lightweight refresh hint after bulk operations (CSV import, batch sync)."""
    subs = _by_tenant.get(tenant_id)
    if not subs:
        return
    frame = _format_sse("leads_refresh", {"reason": reason, **(details or {})})
    for sub in list(subs):
        _drop_oldest_put(sub.queue, frame)


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, Decimal128):
        return float(value.to_decimal())
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


def _serialize_change_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Produces a lean JSON-safe summary matching serialize_lead_summary()."""
    out: Dict[str, Any] = {}
    for k, v in doc.items():
        if k in ("raw_payload", "timeline", "follow_ups", "revision_id"):
            continue
        out[k] = _json_safe(v)
    oid = str(doc.get("_id") or "")
    out["_id"] = out["id"] = oid
    return out


def handle_change_event(change: Dict[str, Any]) -> None:
    """Translates a MongoDB Change Stream event into an SSE event for active subscribers."""
    op = change.get("operationType")
    if op not in ("insert", "update", "replace"):
        return
    doc = change.get("fullDocument")
    if not isinstance(doc, dict):
        return
    tenant_id = str(doc.get("tenant_id") or "")
    if not tenant_id or not _by_tenant.get(tenant_id):
        return

    lead_id = str(doc.get("_id") or "")
    if doc.get("is_deleted"):
        publish_lead_event(
            "lead_deleted",
            tenant_id,
            lead_id=lead_id,
            assigned_to_user_id=doc.get("assigned_to_user_id"),
            from_change_stream=True,
        )
        return

    summary = _serialize_change_doc(doc)
    if op == "insert":
        event_type = "lead_created"
        is_dup = False
    else:
        event_type = "lead_updated"
        timeline = doc.get("timeline") or []
        last_item = timeline[-1] if isinstance(timeline, list) and timeline else {}
        updated_fields = (change.get("updateDescription") or {}).get("updatedFields") or {}
        touched_timeline = any(str(k).startswith("timeline") for k in updated_fields)
        is_dup = bool(
            touched_timeline
            and isinstance(last_item, dict)
            and last_item.get("activity_type") == "DUPLICATE_INQUIRY"
        )

    publish_lead_event(
        event_type,
        tenant_id,
        lead=summary,
        lead_id=lead_id,
        assigned_to_user_id=doc.get("assigned_to_user_id"),
        is_duplicate=is_dup,
        from_change_stream=True,
    )


async def watch_lead_changes(stop: asyncio.Event) -> None:
    """
    Single background Change Stream listener for the leads collection.
    Forwards writes from external servers / workers (such as the live VPS or another replica)
    to local SSE listeners with zero polling. Exits quietly on standalone MongoDB without oplog.
    """
    from pymongo.errors import OperationFailure

    from app.core.database import get_db

    resume_token = None
    while not stop.is_set():
        try:
            kwargs: Dict[str, Any] = {"full_document": "updateLookup", "max_await_time_ms": 5000}
            if resume_token is not None:
                kwargs["resume_after"] = resume_token
            async with get_db()["leads"].watch(**kwargs) as stream:
                logger.info("MongoDB Change Stream watcher active on leads collection")
                async for change in stream:
                    if stop.is_set():
                        break
                    resume_token = change.get("_id") or resume_token
                    try:
                        handle_change_event(change)
                    except Exception:
                        logger.exception("Failed to process lead change stream event")
        except asyncio.CancelledError:
            break
        except OperationFailure as exc:
            # Standalone MongoDB (no replica set) does not support Change Streams: stop gracefully
            if getattr(exc, "code", None) in (40573, 136):
                logger.info("MongoDB Change Streams unavailable on standalone server; using in-process SSE only.")
                break
            logger.warning("Change stream error (code=%s); retrying shortly", getattr(exc, "code", None))
            resume_token = None
        except Exception as exc:
            logger.warning("Change stream disconnected (%s); retrying shortly", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            pass
