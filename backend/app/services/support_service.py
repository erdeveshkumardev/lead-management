"""Tenant-scoped, bounded support telemetry. Never store request bodies or exception messages."""
import asyncio
import hashlib
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from traceback import extract_tb
from uuid import uuid4

from pymongo import ReturnDocument

from app.core.database import get_db

logger = logging.getLogger("app.support")
STATUSES = ("open", "investigating", "waiting", "resolved")
CATEGORIES = ("functional", "technical", "integration", "performance", "other")
SEVERITIES = ("low", "medium", "high", "critical")
CLIENT_EVENTS = ("network_error", "invalid_response", "functional_failure", "browser_error", "unhandled_rejection", "render_error")
MODULES = ("leads", "kanban", "dashboard", "invoices", "products", "settings", "team", "masters", "meta", "communication", "other")
_ID = re.compile(r"^[a-fA-F0-9]{24}$")
_ROUTE = re.compile(r"^[A-Za-z0-9_/{}/-]{1,180}$")
_SYMBOL = re.compile(r"^[A-Za-z0-9_.<>-]{1,100}$")
# Best-effort protection for deliberately submitted human text; never use this as
# a justification for collecting arbitrary request bodies or browser state.
_SECRET = re.compile(r"(?i)\b(?:password|passwd|secret|access[_ -]?token|refresh[_ -]?token|api[_ -]?key|authorization|cookie)\s*[:=]\s*[^\r\n]+")
_EMAIL = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d ()-]{7,}\d(?!\w)")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_.~+/=-]+")
_REQUEST_ID = re.compile(r"^(?:[a-fA-F0-9]{32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})$")
_URL = re.compile(r"https?://[^\s]+", re.I)


def collection():
    return get_db()["support_issues"]


def safe_text(value, limit=3000):
    text = str(value or "")[:limit * 2]
    for pattern in (_SECRET, _BEARER, _JWT, _URL, _EMAIL, _PHONE):
        text = pattern.sub("[redacted]", text)
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)[:limit].strip()


def safe_symbol(value, fallback="Unknown"):
    return value if isinstance(value, str) and _SYMBOL.fullmatch(value) else fallback


def stack_frames(exc):
    if exc is None:
        return []
    # No source lines, locals, exception strings, absolute paths or query parameters.
    return [{"file": safe_symbol(Path(frame.filename).name), "function": safe_symbol(frame.name),
             "line": frame.lineno} for frame in extract_tb(exc.__traceback__)[-15:]]


async def capture(tenant_id, *, actor_id=None, actor_role=None, origin="backend", category="technical",
                  severity="medium", event="request_failure", module="other", route=None,
                  method=None, http_status=None, request_id=None, exc=None, resource_id=None, error_code=None):
    """Best effort: grouped occurrence counts and last eight metadata-only samples."""
    if not isinstance(tenant_id, str) or not _ID.fullmatch(tenant_id):
        return
    try:
        from app.core.rate_limiter import hit
        async def persist():
            # Avoid a failing dependency generating unbounded telemetry writes.
            if not await hit(f"support-auto:{tenant_id}", 120, 60):
                return
            now = datetime.utcnow()
            safe_route = route if isinstance(route, str) and _ROUTE.fullmatch(route) else None
            error_type = safe_symbol(type(exc).__name__) if exc else None
            code = safe_symbol(str(error_code), None) if error_code is not None else None
            frames = stack_frames(exc)
            event_code = safe_symbol(event)
            actor = actor_id if isinstance(actor_id, str) and _ID.fullmatch(actor_id) else None
            module_name = module if module in MODULES else "other"
            signature = "|".join(str(v or "") for v in (tenant_id, actor, origin, event_code, module_name,
                safe_route, http_status, code, error_type, frames[-1] if frames else None, resource_id, now.date()))
            issue_id = hashlib.sha256(signature.encode()).hexdigest()
            sample = {"at": now, "request_id": request_id if isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id) else None,
                      "http_status": http_status, "error_code": code,
                      "exception_type": error_type, "frames": frames,
                      "resource_id": safe_symbol(resource_id, None)}
            await collection().update_one({"_id": issue_id}, {
                "$setOnInsert": {"tenant_id": tenant_id, "actor_id": actor, "actor_role": safe_symbol(actor_role, None),
                    "origin": origin, "category": category, "severity": severity, "event": event_code,
                    "module": module_name, "route": safe_route, "method": safe_symbol(method, None),
                    "title": event_code.replace("_", " ").capitalize(), "description": "",
                    "status": "open", "created_at": now, "replies": []},
                "$set": {"last_seen_at": now, "expires_at": now + timedelta(days=30)},
                "$inc": {"occurrences": 1},
                "$push": {"samples": {"$each": [sample], "$slice": -8}}
            }, upsert=True)
        await asyncio.wait_for(persist(), timeout=1.0)
    except Exception as error:
        logger.warning("Support telemetry unavailable (%s)", type(error).__name__)


async def capture_request(request, status, exc=None):
    ctx = getattr(request.state, "auth", None)
    if not ctx or ctx.is_super_admin:
        return
    route = getattr(request.scope.get("route"), "path", None)
    if not route or "/support/" in route or "/auth/" in route or "/webhooks/" in route:
        return
    if status not in (400, 409, 422, 429) and status < 500:
        return
    from app.core.request_context import get_request_id
    parts = route.split("/")
    module = next((part for part in parts if part in MODULES), "other")
    detail = getattr(exc, "detail", None)
    code = detail.get("code") if isinstance(detail, dict) else None
    await capture(ctx.tenant_id, actor_id=ctx.user_id, actor_role=ctx.role, category="technical" if status >= 500 else "functional",
                  severity="high" if status >= 500 else "medium", event="api_failure" if status >= 500 else "operation_rejected",
                  module=module, route=route, method=request.method, http_status=status,
                  request_id=get_request_id(), exc=exc if status >= 500 else None, error_code=code)


async def create_manual(ctx, title, description, category, severity, module):
    now = datetime.utcnow()
    doc = {"_id": uuid4().hex, "tenant_id": ctx.tenant_id, "actor_id": ctx.user_id,
           "actor_role": ctx.role, "origin": "manual", "event": "user_report",
           "title": safe_text(title, 160), "description": safe_text(description),
           "category": category, "severity": severity, "module": module, "status": "open",
           "occurrences": 1, "created_at": now, "last_seen_at": now, "samples": [], "replies": []}
    await collection().insert_one(doc)
    return doc


async def update_ticket(query, ctx, status, reply):
    now = datetime.utcnow()
    values = {"last_seen_at": now}
    if status is not None:
        values["status"] = status
    update = {"$set": values}
    if status == "resolved":
        # Keep auto telemetry at its existing shorter retention period.
        current = await collection().find_one(query, {"origin": 1})
        if current and current["origin"] == "manual":
            values["expires_at"] = now + timedelta(days=180)
    elif status is not None:
        current = await collection().find_one(query, {"origin": 1})
        if current and current["origin"] == "manual":
            update["$unset"] = {"expires_at": ""}
    if reply:
        update["$push"] = {"replies": {"$each": [{"at": now, "role": ctx.role,
            "text": safe_text(reply, 1500)}], "$slice": -50}}
    return await collection().find_one_and_update(query, update, return_document=ReturnDocument.AFTER)
