"""Operator-only, explicit tenant backfill for active leads in a sole-admin company.

Dry run is the default. Before applying, take a restricted backup and pause all
application writers (including ingestion workers). This is not a startup migration.
"""
import argparse
import asyncio

from bson import ObjectId

from app.core.audit import audit
from app.core.config import settings
from app.core.database import close_db, init_db
from app.core.deps import INACTIVE_TENANT_STATUSES
from app.models.lead import Lead, TimelineItem
from app.models.tenant import Tenant
from app.models.user import User
from app.services.lead_service import append_timeline, default_lead_owner, mutate_lead


async def backfill(company_name: str, *, apply: bool = False, confirm_tenant: str = ""):
    companies = await Tenant.find({"company_name": company_name}).limit(2).to_list()
    if len(companies) != 1:
        raise ValueError("Expected exactly one company matching the exact name.")
    tenant = companies[0]
    tenant_id = str(tenant.id)
    if not tenant.is_active or (tenant.status or "").upper() in INACTIVE_TENANT_STATUSES:
        raise ValueError("Company is inactive.")
    admin_id, admin_name = await default_lead_owner(tenant_id)
    if not admin_id:
        raise ValueError("Company must have exactly one user record, an active company admin.")
    if apply and confirm_tenant != tenant_id:
        raise ValueError("--apply requires --confirm-tenant matching the dry-run tenant ID.")

    leads = Lead.get_motor_collection()
    active = {"tenant_id": tenant_id, "is_deleted": {"$ne": True}}
    pending = {**active, "assigned_to_user_id": {"$ne": admin_id}}
    total = await leads.count_documents(active)
    remaining = await leads.count_documents(pending)
    result = {"tenant_id": tenant_id, "active_leads": total, "to_assign": remaining,
              "updated": 0, "remaining": remaining}
    if not apply:
        return result

    users = User.get_motor_collection()
    last_id = None
    try:
        while True:
            # Recheck eligibility for every bounded batch. Run with writers paused.
            if (await default_lead_owner(tenant_id))[0] != admin_id:
                raise RuntimeError("Company membership changed; stopping backfill.")
            query = pending if last_id is None else {**pending, "_id": {"$gt": last_id}}
            rows = await leads.find(query, {"_id": 1}).sort("_id", 1).limit(100).to_list(length=100)
            if not rows:
                break
            for row in rows:
                def assign(lead):
                    old_id = lead.assigned_to_user_id
                    if old_id == admin_id:
                        return
                    lead.assigned_to_user_id = admin_id
                    lead.assigned_to_user_name = admin_name
                    append_timeline(lead, TimelineItem(
                        activity_type="ASSIGNMENT",
                        note="Lead assigned to sole company administrator by operator backfill.",
                        performed_by_id="SYSTEM", performed_by_name="Maintenance",
                        metadata={"from": old_id, "to": admin_id},
                    ))

                await mutate_lead(str(row["_id"]), tenant_id, assign)
                result["updated"] += 1
                last_id = row["_id"]
    finally:
        # Reconcile the sole administrator's counter, including a partially applied run.
        count = await leads.count_documents({**active, "assigned_to_user_id": admin_id})
        await users.update_one({"_id": ObjectId(admin_id), "tenant_id": tenant_id},
                               {"$set": {"assigned_leads_count": count}})
        result["remaining"] = await leads.count_documents(pending)
        await audit("lead.sole_admin_backfill", tenant_id=tenant_id, actor_role="operator",
                    entity_type="tenant", entity_id=tenant_id,
                    status="success" if result["remaining"] == 0 else "failure",
                    details={"updated": result["updated"], "remaining": result["remaining"]})
    return result


async def run(args):
    settings.validate_runtime()
    await init_db()
    try:
        result = await backfill(args.company, apply=args.apply, confirm_tenant=args.confirm_tenant)
        print("Tenant ID:", result["tenant_id"])
        print("Active leads:", result["active_leads"])
        print("Leads requiring assignment:", result["to_assign"])
        print("Updated:", result["updated"])
        print("Remaining:", result["remaining"])
        if not args.apply:
            print("Dry run only. No lead assignments changed.")
        return 0 if not args.apply or result["remaining"] == 0 else 1
    finally:
        await close_db()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", required=True, help="Exact registered company name")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-tenant", default="", help="Tenant ID printed by the dry run")
    args = parser.parse_args()
    try:
        return asyncio.run(run(args))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
