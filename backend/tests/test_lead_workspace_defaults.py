"""Default ownership for single-admin companies and source enquiry timestamps."""
from datetime import datetime

from app.models.user import User
from app.services.adapters.base import StandardLeadDTO, parse_enquiry_time
from app.services.adapters.indiamart import IndiaMARTAdapter
from app.services.adapters.facebook import FacebookAdapter
from app.services.lead_service import process_and_save_lead
from tests.conftest import make_tenant, make_user


async def test_single_admin_default_owner_changes_when_second_account_exists():
    tenant = await make_tenant("Solo Company")
    tid = str(tenant.id)
    admin = await make_user(tid, "company_admin", "solo@company.example")
    first, duplicate = await process_and_save_lead(StandardLeadDTO(
        tenant_id=tid, source="website", full_name="First enquiry", phone="9825011111"))
    assert not duplicate
    assert first.assigned_to_user_id == str(admin.id)
    assert first.assigned_to_user_name == admin.full_name
    assert first.enquiry_at is not None
    assert (await User.get(admin.id)).assigned_leads_count == 1
    await make_user(tid, "staff", "staff@company.example")
    second, duplicate = await process_and_save_lead(StandardLeadDTO(
        tenant_id=tid, source="website", full_name="Second enquiry", phone="9825011112"))
    assert not duplicate and second.assigned_to_user_id is None
    again, duplicate = await process_and_save_lead(StandardLeadDTO(
        tenant_id=tid, source="website", full_name="Repeat enquiry", phone="9825011111"))
    assert duplicate and again.assigned_to_user_id == str(admin.id)


async def test_provider_enquiry_timestamp_is_separate_from_created_date():
    tenant = await make_tenant("Timestamp Company")
    tid = str(tenant.id)
    india = IndiaMARTAdapter().parse_payload({
        "QUERY_TIME": "2026-12-01 14:25:30", "SENDER_MOBILE": "9825011113"}, tid)
    assert india.enquiry_at == datetime(2026, 12, 1, 8, 55, 30)
    saved, _ = await process_and_save_lead(india)
    assert saved.enquiry_at == india.enquiry_at
    assert saved.created_at != saved.enquiry_at
    meta = FacebookAdapter().parse_payload({
        "created_time": "2026-12-01T14:25:30+0530", "phone": "9825011114"}, tid)
    assert meta.enquiry_at == india.enquiry_at
    assert parse_enquiry_time("not a timestamp", assume_ist=True) is None
    assert parse_enquiry_time("2026-12-01", assume_ist=True) is None
    assert parse_enquiry_time("2026-12-01T14:25:30") is None
