"""Support centre privacy, ownership, capture grouping and manual workflow contracts."""
import json

from app.services import support_service as support
from tests.test_platform_security import platform_admin


async def test_manual_support_ticket_scoping_and_resolution(world):
    staff = world.staff_a
    payload = {"title": "Cannot update lead stage", "description": "The stage does not change after clicking Save. password: demo-private-value",
               "module": "leads", "category": "functional", "severity": "high"}
    created = await staff.post("/api/v1/support/tickets", json=payload)
    assert created.status_code == 201, created.text
    row = created.json()
    ticket = "/api/v1/support/tickets/" + row["id"]
    assert row["tenant_id"] == str(world.tenant_a.id)
    assert "demo-private-value" not in created.text
    assert (await world.staff_a2.get(ticket)).status_code == 404
    assert (await world.admin_b.get(ticket)).status_code == 404
    assert (await world.admin_a.get(ticket)).status_code == 200
    assert (await staff.patch(ticket, json={"status": "resolved"})).status_code == 403

    client, root = await platform_admin()
    listed = await client.get("/api/v1/support/tickets", headers=root, params={"tenant_id": str(world.tenant_a.id)})
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["actor_name"] == "Sana Sales"
    result = await client.patch(ticket, headers=root, json={"status": "resolved", "reply": "The stage update was corrected."})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "resolved"
    visible = (await staff.get(ticket)).json()
    assert visible["replies"][0]["text"] == "The stage update was corrected."
    assert "samples" not in visible
    await client.aclose()


async def test_automatic_capture_is_private_grouped_and_sanitized(world):
    path = "/api/v1/support/capture"
    for _ in range(3):
        assert (await world.staff_a.post(path, json={"event": "browser_error", "module": "kanban"})).status_code == 202
    tid = str(world.tenant_a.id)
    automatic = await support.collection().find_one({"tenant_id": tid, "event": "browser_error"})
    assert automatic["occurrences"] == 3
    assert len(automatic["samples"]) == 3
    assert (await world.staff_a.get("/api/v1/support/tickets")).json()["total"] == 0
    assert (await world.admin_a.get("/api/v1/support/tickets")).json()["total"] == 0
    assert (await world.admin_b.get("/api/v1/support/tickets/" + automatic["_id"])).status_code == 404
    assert (await world.admin_a.get("/api/v1/support/tickets/" + automatic["_id"])).status_code == 404

    try:
        raise RuntimeError("password=very-private-secret customer@example.com")
    except RuntimeError as exc:
        await support.capture(tid, event="test_failure", exc=exc, route="/api/v1/leads/{lead_id}", http_status=500)
    root_client, root = await platform_admin()
    res = await root_client.get("/api/v1/support/tickets", headers=root, params={"tenant_id": tid})
    assert res.status_code == 200 and res.json()["total"] == 2
    error = next(row for row in res.json()["items"] if row["event"] == "test_failure")
    details = await root_client.get("/api/v1/support/tickets/" + error["id"], headers=root)
    assert details.status_code == 200
    assert details.json()["samples"][0]["exception_type"] == "RuntimeError"
    assert details.json()["samples"][0]["frames"]
    assert "very-private-secret" not in details.text and "customer@example.com" not in details.text
    assert "password=" not in json.dumps(details.json())
    await root_client.aclose()


async def test_authenticated_functional_api_error_is_captured(world):
    response = await world.admin_a.post("/api/v1/leads/", json={"full_name": "No Contact"})
    assert response.status_code == 400, response.text
    issue = await support.collection().find_one({"tenant_id": str(world.tenant_a.id),
                                                 "event": "operation_rejected"})
    assert issue is not None
    assert issue["samples"][0]["http_status"] == 400
    assert issue["route"].endswith("/leads/")
    assert "No Contact" not in str(issue)


async def test_manual_redaction_covers_bearer_and_labelled_credentials():
    text = support.safe_text("API key: demo-secret\nAuthorization: Bearer sample-token\nContact me at demo@example.com")
    assert "demo-secret" not in text and "sample-token" not in text and "demo@example.com" not in text


async def test_historical_page_name_lookup_never_uses_other_workspace(world):
    from app.models.lead import Lead
    from app.services.meta_page_registry import pages
    tid = str(world.tenant_a.id)
    other = str(world.tenant_b.id)
    await pages().insert_many([
        {"_id": "11001", "tenant_id": tid, "state": "connected", "name": "Old Page Current Name"},
        {"_id": "11002", "tenant_id": other, "state": "connected", "name": "Private Other Page"},
    ])
    await Lead.insert_many([
        Lead(tenant_id=tid, source="facebook", full_name="Old A", phone="9825011111", custom_fields={"facebook_page_id": "11001"}),
        Lead(tenant_id=tid, source="facebook", full_name="Old B", phone="9825022222", custom_fields={"facebook_page_id": "11002"}),
    ])
    result = await world.admin_a.get("/api/v1/leads/")
    assert result.status_code == 200
    rows = {row["full_name"]: row for row in result.json()["items"]}
    assert rows["Old A"]["facebook_page_name"] == "Old Page Current Name"
    assert rows["Old A"]["facebook_page_name_current"] is True
    assert not rows["Old B"].get("facebook_page_name")
    assert rows["Old B"]["facebook_page_id"] == "11002"
    assert "Private Other Page" not in result.text
