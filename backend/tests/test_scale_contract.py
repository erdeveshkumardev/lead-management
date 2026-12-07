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
