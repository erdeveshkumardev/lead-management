"""Durable processing of authenticated Meta delivery records across API replicas."""
import asyncio
import logging
from datetime import datetime
from typing import Optional

from app.models.facebook_raw_data import FacebookRawData
from app.services.integration_service import ingest_authorized_meta_event
from app.services.meta_authorization import authorized_raw

logger = logging.getLogger("app.meta.worker")


async def _process(raw):
    try:
        if not await authorized_raw(raw):
            # Do not rebind a stale event to a new connection.
            await FacebookRawData.get_motor_collection().update_one(
                {"_id": raw.id, "distribution_status": {"$in": ["pending", "failed"]}},
                {"$set": {"distribution_status": "failed", "graph_fetch_status": "failed",
                          "graph_fetch_error": "Original Page connection is not authorized.",
                          "retryable": False, "next_attempt_at": None, "updated_at": datetime.utcnow()}})
            return
        await ingest_authorized_meta_event(raw, raw.authorized_tenant_id)
    except Exception as exc:
        logger.warning("Meta worker job failed (%s)", type(exc).__name__)


async def run_meta_jobs_once(limit=20):
    """Read a bounded batch; per-lead claims in the ingest service serialize across workers."""
    now = datetime.utcnow()
    docs = await FacebookRawData.find({
        "signature_verified": True, "authorized_tenant_id": {"$ne": None},
        "expires_at": {"$gt": now},
        "$or": [{"distribution_status": "pending"},
                {"distribution_status": "failed", "retryable": True,
                 "next_attempt_at": {"$lte": now}, "attempt_count": {"$lt": 5}}],
    }).sort("received_at").limit(limit).to_list()
    for i in range(0, len(docs), 4):
        await asyncio.gather(*(_process(raw) for raw in docs[i:i + 4]))
    return len(docs)


async def meta_worker_loop(stop: asyncio.Event):
    while not stop.is_set():
        try:
            await run_meta_jobs_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Meta worker iteration failed (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=2)
        except asyncio.TimeoutError:
            pass
