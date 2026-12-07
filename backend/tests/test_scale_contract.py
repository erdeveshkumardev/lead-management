"""Functional scale contracts; these mock-DB tests are not throughput benchmarks."""
from app.models.tenant import Tenant
from tests.test_platform_security import platform_admin


async def test_paginated_directory_with_1000_companies(client):
    # Bulk fixture keeps test execution independent of external services.
    tenants = [Tenant(company_name=f"Scale Tenant {i:04d}", slug=f"scale-{i:04d}",
                      status="ACTIVE" if i % 2 == 0 else "TRIAL") for i in range(1000)]
    await Tenant.insert_many(tenants)
    root_client, headers = await platform_admin()
    url = "/api/v1/super-admin/companies/page"
    first = await root_client.get(url, headers=headers, params={"limit": 25})
    assert first.status_code == 200, first.text
    assert first.json()["total"] == 1000
    assert len(first.json()["items"]) == 25
    second = await root_client.get(url, headers=headers, params={"skip": 25, "limit": 25})
    assert second.status_code == 200
    assert not ({row["id"] for row in first.json()["items"]} & {row["id"] for row in second.json()["items"]})
    matched = await root_client.get(url, headers=headers, params={"search": "Scale Tenant 0042"})
    assert matched.status_code == 200 and matched.json()["total"] == 1
    trial = await root_client.get(url, headers=headers, params={"status": "TRIAL"})
    assert trial.status_code == 200 and trial.json()["total"] == 500
    assert (await root_client.get(url, headers=headers, params={"limit": 101})).status_code == 422
    assert (await client.get(url)).status_code == 401
    await root_client.aclose()


async def test_concurrent_marketplace_ingestion_is_tenant_scoped(world):
    import asyncio
    from app.models.lead import Lead
    from app.services.adapters.base import StandardLeadDTO
    from app.services.lead_service import process_and_save_lead

    async def ingest(tenant, source, external_id):
        dto = StandardLeadDTO(tenant_id=str(tenant.id), source=source, source_lead_id=external_id,
                              full_name="Concurrent Customer", email="concurrent@example.com",
                              phone="9825012345")
        return await process_and_save_lead(dto, notify=False)

    outcomes = await asyncio.gather(*(
        ingest(world.tenant_a, source, str(i % 2))
        for i, source in enumerate(["indiamart", "tradeindia", "justdial", "website"] * 3)
    ))
    assert sum(not duplicate for _, duplicate in outcomes) == 1
    assert await Lead.find({"tenant_id": str(world.tenant_a.id)}).count() == 1
    _, duplicate = await ingest(world.tenant_b, "indiamart", "0")
    assert not duplicate
    assert await Lead.find({"tenant_id": str(world.tenant_b.id)}).count() == 1


async def test_page_health_is_private_and_reconnect_clears_stale_health(world, monkeypatch):
    from app.services import meta_service
    from tests.test_meta import FakeMeta, configure_platform, connect_page
    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    assert (await connect_page(world.admin_a, "1001")).status_code == 200

    async def check(page_id, token):
        assert page_id == "1001" and token == "PAGE-TOKEN-1"
        return "reconnect_required"

    monkeypatch.setattr(meta_service, "check_page_health", check)
    path = "/api/v1/meta/pages/1001/check"
    assert (await world.admin_b.post(path)).status_code == 404
    checked = await world.admin_a.post(path)
    assert checked.status_code == 200, checked.text
    assert checked.json()["connected_pages"][0]["status"] == "reconnect_required"
    assert "PAGE-TOKEN" not in checked.text
    assert (await connect_page(world.admin_a, "1001")).status_code == 200
    status = (await world.admin_a.get("/api/v1/meta/status")).json()
    assert status["connected_pages"][0]["health"] == "unknown"
    await root_client.aclose()


async def test_interrupted_page_is_recoverable_only_by_its_owner(world, monkeypatch):
    from app.services import meta_page_registry
    from tests.test_meta import FakeMeta, configure_platform, connect_page

    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    registry = meta_page_registry.pages()
    await registry.insert_one({"_id": "1001", "tenant_id": str(world.tenant_a.id),
                               "name": "Alpha Page", "state": "connecting", "operation": "interrupted"})
    assert (await connect_page(world.admin_b, "1001")).status_code == 409
    status = (await world.admin_a.get("/api/v1/meta/status")).json()
    assert status["unfinished_pages"][0]["page_id"] == "1001"
    assert not (await world.admin_b.get("/api/v1/meta/status")).json()["unfinished_pages"]
    recovered = await connect_page(world.admin_a, "1001")
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["connected_pages"][0]["page_id"] == "1001"
    assert not recovered.json()["unfinished_pages"]
    await registry.update_one({"_id": "1001"}, {"$set": {"state": "disconnecting", "operation": "interrupted"}})
    result = await world.admin_a.post("/api/v1/meta/disconnect?page_id=1001")
    assert result.status_code == 200, result.text
    assert not await registry.find_one({"_id": "1001"})
    await root_client.aclose()


async def test_real_mongo_routing_with_1000_tenants_and_5000_pages(db, monkeypatch):
    """Synthetic provider traffic on an isolated real database, never live Meta."""
    import asyncio
    import os
    from time import perf_counter
    from datetime import datetime, timedelta
    from bson import ObjectId
    import pytest
    from app.core.crypto import encrypt_str
    from app.models.facebook_raw_data import FacebookRawData
    from app.models.lead import Lead
    from app.services.meta_page_registry import pages
    from app.services.meta_worker import run_meta_jobs_once

    if os.environ.get("TEST_REAL_MONGO") != "1":
        pytest.skip("Real MongoDB scale scenario runs in its isolated CI job")
    now = datetime.utcnow()
    tenants = []
    registry = []
    events = []
    expected = {}
    for i in range(1000):
        tid = ObjectId()
        base = 100000 + i * 5
        tenant = Tenant(id=tid, company_name=f"Load Workspace {i:04d}", slug=f"load-{i:04d}")
        token = encrypt_str(f"synthetic-provider-{i}")
        fb = tenant.integrations.facebook
        fb.account_id = str(base)
        fb.connected_via = "oauth"
        fb.is_enabled = True
        fb.api_key = token
        fb.connection_id = f"generation-{base}"
        fb.last_sync_at = now
        tenants.append(tenant)
        for offset in range(5):
            pid = str(base + offset)
            generation = f"generation-{pid}"
            registry.append({"_id": pid, "tenant_id": str(tid), "name": f"Page {pid}",
                             "token": token, "generation": generation, "connected_at": now,
                             "state": "connected"})
            if i % 50 == 0:
                lead_id = str(900000 + base + offset)
                expected[lead_id] = (str(tid), f"synthetic-provider-{i}")
                events.append(FacebookRawData(page_id=pid, leadgen_id=lead_id,
                    authorized_tenant_id=str(tid), connection_version=generation,
                    event_time=int(now.timestamp()), expires_at=now + timedelta(days=1)))
    await Tenant.insert_many(tenants)
    await pages().insert_many(registry)
    await FacebookRawData.insert_many(events)
    assert await Tenant.count() == 1000
    assert await pages().count_documents({}) == 5000

    async def fetch(lead_id, token):
        assert token == expected[lead_id][1]
        await asyncio.sleep(0.005)  # synthetic provider latency, no external traffic
        return {"id": lead_id, "field_data": [
            {"name": "full_name", "values": ["Synthetic Customer"]},
            {"name": "email", "values": [lead_id + "@example.com"]}]}

    monkeypatch.setattr("app.services.integration_service.fetch_meta_lead", fetch)
    start = perf_counter()
    for _ in range(10):
        if not await run_meta_jobs_once(limit=20):
            break
    elapsed = perf_counter() - start
    assert await Lead.count() == len(expected) == 100
    async for lead in Lead.find({}):
        assert lead.tenant_id == expected[lead.source_lead_id][0]
    assert await FacebookRawData.find({"distribution_status": "auto_distributed"}).count() == 100
    print(f"Synthetic scale: 1000 workspaces, 5000 Pages, 100 imports in {elapsed:.2f}s")
