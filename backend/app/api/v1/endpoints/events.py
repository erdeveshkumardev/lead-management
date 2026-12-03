"""Server-Sent Events (SSE) stream for instant lead notifications and live UI updates."""
import asyncio
import time
from typing import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.core import rate_limiter
from app.core.deps import AuthContext, get_current_user, resolve_tenant_id
from app.services import realtime

router = APIRouter(prefix="/events", tags=["Real-Time Events"])


@router.get("/leads")
async def stream_lead_events(ctx: AuthContext = Depends(get_current_user)):
    """
    Streams lead creation/update events for the authenticated company user.
    Zero polling: sits idle in memory until a lead event is emitted for this tenant/user.
    """
    tid = await resolve_tenant_id(ctx)
    await rate_limiter.enforce(f"sse:{ctx.user_id}", 30, 60, "Too many live stream reconnects. Please wait a minute.")

    sub = realtime.subscribe(tid, ctx.user_id, ctx.has("leads_view_all"))
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live notification capacity reached. Please try again shortly.",
            headers={"Retry-After": "30"},
        )

    async def event_stream() -> AsyncIterator[str]:
        deadline = time.monotonic() + realtime.MAX_STREAM_SECONDS
        try:
            yield ": connected\n\n"
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield "event: reconnect\ndata: {}\n\n"
                    break
                try:
                    msg = await asyncio.wait_for(
                        sub.queue.get(),
                        timeout=min(realtime.HEARTBEAT_SECONDS, remaining),
                    )
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if msg is None:
                    ev_name = "replaced" if sub.replaced else "reconnect"
                    yield f"event: {ev_name}\ndata: {{}}\n\n"
                    break
                yield msg
        except asyncio.CancelledError:
            pass
        finally:
            realtime.unsubscribe(sub)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
