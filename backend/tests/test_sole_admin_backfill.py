"""The operator backfill never crosses tenant boundaries or assigns to a multi-user company."""
import pytest

from app.assign_sole_admin import backfill
from app.models.lead import Lead
from app.models.user import User
from app.services.adapters.base import StandardLeadDTO
from app.services.lead_service import process_and_save_lead
from tests.conftest import make_tenant, make_user


async def test_backfill_existing_sole_admin_leads_is_scoped_and_repeatable():
    tenant = await make_tenant("Happy Life")
    other = await make_tenant("Other Workspace")
    tid, other_id = str(tenant.id), str(other.id)
    # These leads predate the first user/default assignment behavior.
    lead, _ = await process_and_save_lead(StandardLeadDTO(
        tenant_id=tid, source="manual", full_name="Existing", phone="9825011111"))
    deleted, _ = await process_and_save_lead(StandardLeadDTO(
        tenant_id=tid, source="manual", full_name="Deleted", phone="9825011112"))
    await Lead.get_motor_collection().update_one({"_id": deleted.id}, {"$set": {"is_deleted": True}})
    outside, _ = await process_and_save_lead(StandardLeadDTO(
        tenant_id=other_id, source="manual", full_name="Outside", phone="9825011113"))
    admin = await make_user(tid, "company_admin", "happy@company.example")

    preview = await backfill("Happy Life")
    assert preview["to_assign"] == 1 and preview["updated"] == 0
    assert (await Lead.get(lead.id)).assigned_to_user_id is None
    with pytest.raises(ValueError):
        await backfill("Happy Life", apply=True, confirm_tenant=other_id)

    result = await backfill("Happy Life", apply=True, confirm_tenant=tid)
    assert result["updated"] == 1 and result["remaining"] == 0
    updated = await Lead.get(lead.id)
    assert updated.assigned_to_user_id == str(admin.id)
    assert updated.timeline[-1].activity_type == "ASSIGNMENT"
    assert (await Lead.get(outside.id)).assigned_to_user_id is None
    assert (await Lead.get(deleted.id)).assigned_to_user_id is None
    assert (await User.get(admin.id)).assigned_leads_count == 1
    assert (await backfill("Happy Life", apply=True, confirm_tenant=tid))["updated"] == 0
    await make_user(tid, "staff", "second@company.example")
    with pytest.raises(ValueError):
        await backfill("Happy Life", apply=True, confirm_tenant=tid)
