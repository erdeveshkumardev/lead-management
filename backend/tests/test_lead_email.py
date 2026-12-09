"""New-lead admin alerts: one queue entry per lead and current tenant authorization."""
from unittest.mock import AsyncMock

from app.models.tenant import Tenant
from app.models.user import User
from app.services import lead_email
from app.services.adapters.base import StandardLeadDTO
from app.services.lead_service import process_and_save_lead
from tests.conftest import create_lead


async def test_new_lead_email_only_once_and_to_own_admin(world, monkeypatch):
    tid = str(world.tenant_a.id)
    await Tenant.get_motor_collection().update_one({"_id": world.tenant_a.id},
        {"$set": {"communication_settings.email.is_enabled": True}})
    sender = AsyncMock(return_value={"status": "success"})
    monkeypatch.setattr(lead_email.NotificationService, "send_email", sender)
    lead = await create_lead(world.admin_a, phone="9825012345", full_name="Private Buyer")
    duplicate = await world.admin_a.post("/api/v1/leads/", json={"full_name": "Repeat", "phone": "9825012345"})
    assert duplicate.json()["is_duplicate"] is True
    assert await lead_email.jobs().count_documents({}) == 1
    assert sender.await_count == 0

    await lead_email.run_once()
    sender.assert_awaited_once()
    tenant, recipient, subject, body = sender.await_args.args
    assert str(tenant.id) == tid
    assert recipient == world.admin_a.user["email"]
    assert "New lead" in subject
    assert "Private Buyer" not in body and "9825012345" not in body
    assert (await lead_email.jobs().find_one({"_id": lead["_id"]}))["status"] == "success"
    await lead_email.run_once()
    assert sender.await_count == 1


async def test_bulk_history_and_opted_out_admin_do_not_receive_mail(world, monkeypatch):
    tid = str(world.tenant_a.id)
    await Tenant.get_motor_collection().update_one({"_id": world.tenant_a.id},
        {"$set": {"communication_settings.email.is_enabled": True}})
    await User.get_motor_collection().update_many({"tenant_id": tid, "role": "company_admin"},
        {"$set": {"receive_email_notifications": False}})
    sender = AsyncMock(return_value={"status": "success"})
    monkeypatch.setattr(lead_email.NotificationService, "send_email", sender)
    await process_and_save_lead(StandardLeadDTO(tenant_id=tid, source="facebook",
        full_name="Historical lead", phone="9825012346"), email_notify=False)
    assert await lead_email.jobs().count_documents({}) == 0
    lead = await create_lead(world.admin_a, phone="9825012347")
    await lead_email.run_once()
    sender.assert_not_awaited()
    assert (await lead_email.jobs().find_one({"_id": lead["_id"]}))["status"] == "skipped"
