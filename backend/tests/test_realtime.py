"""Tests for the lightweight real-time SSE hub, RBAC filtering, and tenant isolation."""
import json
import secrets

import pytest

from app.core.crypto import encrypt_str
from app.services import realtime
from app.services.adapters.base import StandardLeadDTO
from app.services.lead_service import process_and_save_lead
from tests.conftest import bearer, login, make_tenant, make_user


@pytest.fixture(autouse=True)
def clear_realtime_hub():
    realtime.close_all()
    yield
    realtime.close_all()


def _parse_sse(raw: str):
    event = None
    data = None
    for line in raw.strip().splitlines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data = json.loads(line.split(":", 1)[1].strip())
    return event, data


async def test_realtime_tenant_isolation_and_staff_rbac():
    t1 = await make_tenant("Realtime Alpha")
    t2 = await make_tenant("Realtime Beta", state_code="27")
    admin1 = await make_user(str(t1.id), "company_admin", "a1@rt.example")
    staff1 = await make_user(str(t1.id), "staff", "s1@rt.example")
    staff2 = await make_user(str(t1.id), "staff", "s2@rt.example")
    admin2 = await make_user(str(t2.id), "company_admin", "a2@rt.example")

    sub_admin1 = realtime.subscribe(str(t1.id), str(admin1.id), can_view_all=True)
    sub_staff1 = realtime.subscribe(str(t1.id), str(staff1.id), can_view_all=False)
    sub_staff2 = realtime.subscribe(str(t1.id), str(staff2.id), can_view_all=False)
    sub_admin2 = realtime.subscribe(str(t2.id), str(admin2.id), can_view_all=True)
    assert all(s is not None for s in (sub_admin1, sub_staff1, sub_staff2, sub_admin2))

    # Lead owned by staff1 in tenant 1: only admin1 and staff1 should receive it
    dto = StandardLeadDTO(
        tenant_id=str(t1.id),
        source="website",
        full_name="Priya Verma",
        phone="9820099111",
        product_inquired="CRM Demo",
        raw_payload={"internal_secret": "must_never_leak"},
    )
    lead, is_dup = await process_and_save_lead(dto, assignee=(str(staff1.id), staff1.full_name))
    assert not is_dup

    ev, payload = _parse_sse(sub_admin1.queue.get_nowait())
    assert ev == "lead_created"
    assert payload["lead"]["full_name"] == "Priya Verma"
    assert "raw_payload" not in payload["lead"]
    assert "timeline" not in payload["lead"]

    ev_s1, payload_s1 = _parse_sse(sub_staff1.queue.get_nowait())
    assert ev_s1 == "lead_created"
    assert payload_s1["lead"]["_id"] == str(lead.id)

    assert sub_staff2.queue.empty()
    assert sub_admin2.queue.empty()

    # Reassignment from staff1 -> staff2 removes from staff1 and delivers to staff2
    realtime.publish_lead_event(
        "lead_updated",
        str(t1.id),
        lead={"_id": str(lead.id), "full_name": "Priya Verma", "assigned_to_user_id": str(staff2.id)},
        assigned_to_user_id=str(staff2.id),
        previous_assignee_id=str(staff1.id),
    )
    ev_rm, p_rm = _parse_sse(sub_staff1.queue.get_nowait())
    assert ev_rm == "lead_removed"
    assert p_rm["lead_id"] == str(lead.id)

    ev_s2, p_s2 = _parse_sse(sub_staff2.queue.get_nowait())
    assert ev_s2 == "lead_updated"
    assert p_s2["lead_id"] == str(lead.id)


async def test_realtime_connection_cap_and_bounded_queue():
    subs = [realtime.subscribe("t1", "u1", True) for _ in range(realtime.MAX_SUBSCRIBERS_PER_USER + 2)]
    # Oldest tabs receive None close sentinel so only MAX_SUBSCRIBERS_PER_USER remain active
    assert subs[0].queue.get_nowait() is None
    assert subs[1].queue.get_nowait() is None
    active = subs[-1]

    for i in range(realtime.QUEUE_MAXSIZE + 10):
        realtime.publish_lead_event("lead_created", "t1", lead={"_id": f"id-{i}", "full_name": f"Lead {i}"})
    assert active.queue.qsize() == realtime.QUEUE_MAXSIZE
    # Oldest messages were dropped; latest message survived
    drained = [active.queue.get_nowait() for _ in range(realtime.QUEUE_MAXSIZE)]
    _, last_payload = _parse_sse(drained[-1])
    assert last_payload["lead_id"] == f"id-{realtime.QUEUE_MAXSIZE + 9}"


async def test_sse_endpoint_auth_and_website_webhook_emit(client):
    unauth = await client.get("/api/v1/events/leads")
    assert unauth.status_code == 401

    sa = await make_user("system", "super_admin", "sa-sse@example.com")
    sa_login = await login(client, sa.email)
    sa_resp = await client.get("/api/v1/events/leads", headers=bearer(sa_login["access_token"]))
    assert sa_resp.status_code == 403

    # Company website webhook immediately notifies active company admin listener
    token = secrets.token_urlsafe(16)
    tenant = await make_tenant("WagOrbit Live")
    tenant.integrations.website.is_enabled = True
    tenant.integrations.website.webhook_token = encrypt_str(token)
    await tenant.save()
    admin = await make_user(str(tenant.id), "company_admin", "admin@wagorbit.example")

    sub = realtime.subscribe(str(tenant.id), str(admin.id), can_view_all=True)
    resp = await client.post(
        f"/api/v1/webhooks/website/{tenant.id}/{token}",
        json={"name": "Website Buyer", "phone": "9820012345", "product": "LeadCRM"},
        headers={"Origin": "https://wagorbit.com"},
    )
    assert resp.status_code == 200, resp.text
    ev, payload = _parse_sse(sub.queue.get_nowait())
    assert ev == "lead_created"
    assert payload["lead"]["full_name"] == "Website Buyer"
    assert payload["lead"]["source"] == "website"


async def test_change_stream_cross_server_sync_and_deduplication():
    from datetime import datetime
    from bson import ObjectId

    t1 = await make_tenant("Cross Server Alpha")
    admin = await make_user(str(t1.id), "company_admin", "admin@cs.example")
    staff = await make_user(str(t1.id), "staff", "staff@cs.example")

    sub_admin = realtime.subscribe(str(t1.id), str(admin.id), can_view_all=True)
    sub_staff = realtime.subscribe(str(t1.id), str(staff.id), can_view_all=False)

    # 1. External insert (e.g. written by VPS webhook while local browser is watching)
    ext_id = ObjectId()
    created_dt = datetime(2026, 12, 2, 19, 48, 36, 163000)
    realtime.handle_change_event({
        "operationType": "insert",
        "fullDocument": {
            "_id": ext_id,
            "tenant_id": str(t1.id),
            "source": "website",
            "full_name": "Keshav",
            "phone": "9820012345",
            "stage": "NEW",
            "assigned_to_user_id": None,
            "raw_payload": {"secret": "hidden"},
            "timeline": [{"activity_type": "LEAD_CREATED", "note": "x"}],
            "follow_ups": [],
            "created_at": created_dt,
            "updated_at": created_dt,
        },
    })
    ev, payload = _parse_sse(sub_admin.queue.get_nowait())
    assert ev == "lead_created"
    assert payload["lead"]["full_name"] == "Keshav"
    assert payload["lead"]["created_at"] == "2026-12-02T19:48:36.163000"
    assert "raw_payload" not in payload["lead"]
    assert "timeline" not in payload["lead"]
    assert sub_staff.queue.empty()  # unassigned lead must not leak to staff

    # 2. In-process publish with microsecond precision deduplicates Change Stream ms-truncated event
    local_id = ObjectId()
    py_dt = datetime(2026, 12, 2, 19, 50, 10, 421987)
    bson_dt = datetime(2026, 12, 2, 19, 50, 10, 421000)
    realtime.publish_lead_event(
        "lead_created",
        str(t1.id),
        lead={"_id": str(local_id), "full_name": "Local Lead", "updated_at": py_dt.isoformat()},
    )
    assert sub_admin.queue.qsize() == 1
    _ = sub_admin.queue.get_nowait()

    realtime.handle_change_event({
        "operationType": "insert",
        "fullDocument": {
            "_id": local_id,
            "tenant_id": str(t1.id),
            "full_name": "Local Lead",
            "created_at": bson_dt,
            "updated_at": bson_dt,
        },
    })
    assert sub_admin.queue.empty()  # deduplicated!

    # 3. External duplicate re-inquiry update sets is_duplicate=True
    realtime.handle_change_event({
        "operationType": "update",
        "updateDescription": {"updatedFields": {"timeline": [], "updated_at": datetime(2026, 12, 2, 19, 55, 0)}},
        "fullDocument": {
            "_id": ext_id,
            "tenant_id": str(t1.id),
            "source": "website",
            "full_name": "Keshav",
            "assigned_to_user_id": str(staff.id),
            "timeline": [{"activity_type": "DUPLICATE_INQUIRY", "note": "re-inquired"}],
            "updated_at": datetime(2026, 12, 2, 19, 55, 0),
        },
    })
    ev_u, p_u = _parse_sse(sub_admin.queue.get_nowait())
    assert ev_u == "lead_updated"
    assert p_u["is_duplicate"] is True
    ev_us, p_us = _parse_sse(sub_staff.queue.get_nowait())
    assert ev_us == "lead_updated"
    assert p_us["lead_id"] == str(ext_id)

    # 4. Soft delete via Change Stream emits lead_deleted
    realtime.handle_change_event({
        "operationType": "update",
        "fullDocument": {
            "_id": ext_id,
            "tenant_id": str(t1.id),
            "is_deleted": True,
            "assigned_to_user_id": str(staff.id),
        },
    })
    ev_d, p_d = _parse_sse(sub_admin.queue.get_nowait())
    assert ev_d == "lead_deleted"
    assert p_d["lead_id"] == str(ext_id)
    ev_ds, _ = _parse_sse(sub_staff.queue.get_nowait())
    assert ev_ds == "lead_deleted"
