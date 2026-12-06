"""Inspect/scrub pre-patch Meta diagnostics. Run from backend; dry-run unless --apply.

Uses the same configured MongoDB as the app. Never prints credentials or customer data.
Run with writers stopped and an access-restricted backup after the required review.
"""
import argparse
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient
from app.core.config import settings


LEGACY = {"$or": [{"authorized_tenant_id": None}, {"connection_version": None}]}
NULL_FIELDS = ("raw_graph_payload", "full_name", "phone", "email", "company_name", "city", "state",
               "campaign_name", "adset_name", "ad_name", "platform", "is_organic", "source_ip",
               "graph_fetch_error", "distribution_note")
DICT_FIELDS = ("raw_webhook_payload", "raw_change_value", "webhook_headers", "extra_fields")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Scrub legacy diagnostic payloads (irreversible)")
    parser.add_argument("--confirm-db", help="Exact configured database name, required with --apply")
    args = parser.parse_args()
    if args.apply and args.confirm_db != settings.DATABASE_NAME:
        parser.error("--apply requires --confirm-db matching DATABASE_NAME")
    with MongoClient(settings.MONGODB_URL, serverSelectionTimeoutMS=10000) as client:
        db = client[settings.DATABASE_NAME]
        tenants = db["tenants"]
        raw = db["facebook_raw_data"]
        oauth = {"integrations.facebook.connected_via": "oauth"}
        invalid = tenants.count_documents({**oauth, "integrations.facebook.account_id": {"$not": {"$regex": "^[0-9]{1,64}$"}}})
        duplicates = list(tenants.aggregate([{"$match": oauth},
            {"$group": {"_id": "$integrations.facebook.account_id", "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}}, {"$count": "duplicate_groups"}]))
        duplicate_count = duplicates[0]["duplicate_groups"] if duplicates else 0
        missing_timestamp = tenants.count_documents({**oauth, "integrations.facebook.last_sync_at": None})
        pending = raw.count_documents({**LEGACY, "distribution_status": {"$in": ["pending", "failed"]}})
        total = raw.count_documents(LEGACY)
        print(f"Database: {settings.DATABASE_NAME}")
        print(f"Duplicate OAuth page groups: {duplicate_count}; invalid OAuth Page IDs: {invalid}")
        print(f"OAuth connections needing reconnect (missing connection timestamp): {missing_timestamp}")
        print(f"Legacy diagnostics to scrub: {total}; pending/failed to quarantine: {pending}")
        if duplicate_count or invalid:
            print("STOP: resolve invalid/duplicate OAuth connections using the actual Page owner before deploying.")
            return 2
        if not args.apply:
            print("Dry run only. No records changed.")
            return 0
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        fields = {key: None for key in NULL_FIELDS}
        fields.update({key: {} for key in DICT_FIELDS})
        fields.update({"field_data": [], "updated_at": now})
        result = raw.update_many(LEGACY, {"$set": fields})
        quarantine = raw.update_many({**LEGACY, "distribution_status": {"$in": ["pending", "failed", "quarantined"]}},
            {"$set": {"distribution_status": "quarantined", "graph_fetch_status": "skipped_unauthorized"}})
        # Do not prolong a previously scheduled expiry on repeat runs.
        raw.update_many({**LEGACY, "expires_at": None, "distribution_status": "quarantined"},
            {"$set": {"expires_at": now + timedelta(days=7)}})
        raw.update_many({**LEGACY, "expires_at": None}, {"$set": {"expires_at": now + timedelta(days=30)}})
        print(f"Scrubbed {result.matched_count} legacy diagnostics; quarantined {quarantine.matched_count}.")
        print("No leads, invoices, tenant connections or tokens changed. TTL index is installed by patched backend startup.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
