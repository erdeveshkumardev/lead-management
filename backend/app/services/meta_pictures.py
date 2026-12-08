"""Bounded, tenant-scoped Facebook Page thumbnail retrieval.

Never expose Graph tokens or signed CDN URLs to the browser. Only connected
Pages are eligible, and the cache is bound to their authorization generation.
"""
import asyncio
import base64
import hashlib
from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.core.crypto import decrypt_str
from app.core.database import get_db
from app.core.net import validate_public_url
from app.services import meta_service, meta_page_registry

MAX_BYTES = 64 * 1024
MAX_BATCH = 12
COLLECTION = "meta_page_picture_cache"


def allowed_cdn_url(url):
    if not isinstance(url, str) or len(url) > 4096:
        return False
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return (parts.scheme == "https" and parts.port in (None, 443)
                and not parts.username and not parts.password and not parts.fragment
                and (host == "fbcdn.net" or host.endswith(".fbcdn.net")))
    except ValueError:
        return False


def image_mime(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def _download(url):
    if not allowed_cdn_url(url):
        return None
    parts, ip, port = await validate_public_url(url)
    host = parts.hostname
    literal = f"[{ip}]" if ":" in ip else ip
    pinned = urlunsplit(parts._replace(netloc=f"{literal}:{port}"))
    async with httpx.AsyncClient(timeout=httpx.Timeout(4.0), follow_redirects=False, trust_env=False) as client:
        async with client.stream("GET", pinned, headers={"Host": host, "Accept": "image/jpeg,image/png,image/webp"},
                                 extensions={"sni_hostname": host}) as response:
            if response.status_code != 200:
                return None
            mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                return None
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=8192):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    return None
            if image_mime(data) != mime:
                return None
            return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")


async def fetch_thumbnail(page_id, token):
    if not token or not page_id.isascii() or not page_id.isdigit():
        return None
    try:
        async def fetch():
            body = await meta_service._graph("GET", f"{page_id}/picture",
                {"redirect": "0", "width": 96, "height": 96, "access_token": token})
            data = body.get("data") or {}
            if not isinstance(data, dict) or data.get("is_silhouette"):
                return None
            return await _download(data.get("url"))
        return await asyncio.wait_for(fetch(), timeout=6)
    except (meta_service.MetaError, httpx.HTTPError, ValueError, asyncio.TimeoutError, OSError):
        return None


async def thumbnails(tenant_id, page_ids):
    ids = list(dict.fromkeys(page_ids))[:MAX_BATCH]
    if not ids:
        return {}
    rows = await meta_page_registry.pages().find({"tenant_id": tenant_id, "_id": {"$in": ids},
        "state": "connected"}, {"generation": 1, "token": 1}).to_list(length=MAX_BATCH)
    cache = get_db()[COLLECTION]
    gate = asyncio.Semaphore(4)

    async def one(row):
        pid, generation = row["_id"], row.get("generation")
        if not generation:
            return pid, None
        key = hashlib.sha256(f"{tenant_id}:{pid}:{generation}".encode()).hexdigest()
        now = datetime.utcnow()
        saved = await cache.find_one({"_id": key, "expires_at": {"$gt": now}})
        if saved:
            return pid, saved.get("image")
        async with gate:
            # A short, atomic lease prevents refresh storms across app replicas.
            from pymongo.errors import DuplicateKeyError
            from uuid import uuid4
            lease = uuid4().hex
            try:
                await cache.update_one({"_id": key, "expires_at": {"$lte": now}},
                    {"$set": {"image": None, "lease": lease, "tenant_id": tenant_id, "page_id": pid,
                              "expires_at": now + timedelta(seconds=30)}}, upsert=True)
            except DuplicateKeyError:
                return pid, None
            image = await fetch_thumbnail(pid, decrypt_str(row.get("token")))
            # Do not return or retain a thumbnail if ownership changed during retrieval.
            if not await meta_page_registry.pages().find_one({"_id": pid, "tenant_id": tenant_id,
                    "generation": generation, "state": "connected"}, {"_id": 1}):
                await cache.delete_one({"_id": key, "lease": lease})
                return pid, None
            await cache.update_one({"_id": key, "lease": lease}, {"$set": {
                "image": image, "expires_at": datetime.utcnow() + (timedelta(hours=12) if image else timedelta(minutes=10))
            }, "$unset": {"lease": ""}})
            return pid, image

    pairs = await asyncio.gather(*(one(row) for row in rows))
    # Recheck access for cached results too, never return a stale cross-workspace result.
    current = {row["_id"]: row.get("generation") async for row in meta_page_registry.pages().find(
        {"tenant_id": tenant_id, "_id": {"$in": ids}, "state": "connected"}, {"generation": 1})}
    original = {row["_id"]: row.get("generation") for row in rows}
    return {pid: image for pid, image in pairs if image and pid in current and current[pid] == original[pid]}
