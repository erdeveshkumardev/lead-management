"""Meta (Facebook / Instagram) Lead Ads: platform app settings, "Connect with Facebook" and the shared webhook."""
import hashlib
import hmac
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from app.core.crypto import decrypt_str, is_encrypted
from app.models.facebook_raw_data import FacebookRawData
from app.models.lead import Lead
from app.models.meta_connection import MetaPendingConnection
from app.models.platform_config import PlatformConfig
from app.models.tenant import Tenant
from app.services import meta_service
from tests.test_platform_security import platform_admin

APP_ID = "123456789012345"
APP_SECRET = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
PAGES = [
    {"id": "1001", "name": "Alpha Page", "access_token": "PAGE-TOKEN-1"},
    {"id": "1002", "name": "Alpha Second Page", "access_token": "PAGE-TOKEN-2"},
]


class FakeMeta:
    """Stands in for graph.facebook.com so no test needs a network."""

    def __init__(self, monkeypatch, pages=None):
        self.calls = []
        self.identity = {"id": "9001", "name": "Demo account"}
        self.pages = PAGES if pages is None else pages
        monkeypatch.setattr("app.services.meta_service._graph", self.graph)

    async def graph(self, method, path, params=None):
        self.calls.append((method, path))
        params = params or {}
        if path == "oauth/access_token":
            if params.get("code"):
                return {"access_token": "short-user-token"}
            if params.get("grant_type") == "fb_exchange_token":
                return {"access_token": "long-user-token"}
            return {"access_token": "app-token"}
        if path == "me":
            return self.identity
        if path == "me/accounts":
            return {"data": self.pages}
        if path.endswith("/leadgen_forms"):
            return {"data": [{"id": "77", "name": "Main Enquiry", "status": "ACTIVE"},
                             {"id": "555", "name": "Second Enquiry", "status": "ARCHIVED"}]}
        if path.endswith("/subscribed_apps"):
            return {"success": True}
        raise AssertionError(f"unexpected Graph call {method} {path}")


async def configure_platform(root_client, root_headers):
    resp = await root_client.put("/api/v1/meta/platform", headers=root_headers,
                                 json={"app_id": APP_ID, "app_secret": APP_SECRET})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def connect_page(session, page_id, *, configure=True):
    """The whole browser journey: start, Facebook sends the person back, choose a Page."""
    started = await session.post("/api/v1/meta/connect/start")
    assert started.status_code == 200, started.text
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]
    back = await session.client.get("/api/v1/meta/callback", params={"code": "abc", "state": state})
    assert back.status_code == 303 and back.headers["location"].endswith("?meta=connected"), back.headers.get("location")
    response = await session.post("/api/v1/meta/connect/select", json={"page_id": page_id})
    if configure and response.status_code == 200:
        saved = await session.put(f"/api/v1/meta/pages/{page_id}/forms", json={"form_ids": ["77", "555"], "auto_reconcile": False})
        assert saved.status_code == 200, saved.text
    return response


async def test_platform_settings_are_super_admin_only_and_the_secret_is_never_returned(world):
    assert (await world.admin_a.get("/api/v1/meta/platform")).status_code == 403
    assert (await world.admin_a.put("/api/v1/meta/platform", json={"app_id": APP_ID})).status_code == 403

    client, root = await platform_admin()
    first = (await client.get("/api/v1/meta/platform", headers=root)).json()
    assert first["configured"] is False and first["verify_token"].startswith("vt_")
    assert first["webhook_url"].endswith("/api/v1/webhooks/meta") and first["redirect_uri"].endswith("/api/v1/meta/callback")
    assert "leads_retrieval" in first["permissions"] and first["graph_version"] == "v25.0"

    assert (await client.put("/api/v1/meta/platform", headers=root, json={"app_id": "not-a-number"})).status_code == 400
    assert (await client.put("/api/v1/meta/platform", headers=root, json={"app_secret": "short"})).status_code == 400
    assert (await client.put("/api/v1/meta/platform", headers=root, json={"graph_version": "latest"})).status_code == 400

    saved = await configure_platform(client, root)
    assert saved["configured"] is True and saved["app_id"] == APP_ID
    assert APP_SECRET not in json.dumps(saved) and "••••" in saved["app_secret"]
    stored = await PlatformConfig.find_one({"key": "meta"})
    assert is_encrypted(stored.meta_app_secret) and decrypt_str(stored.meta_app_secret) == APP_SECRET

    # sending the masked value back keeps the stored secret
    again = await client.put("/api/v1/meta/platform", headers=root, json={"app_id": APP_ID, "app_secret": saved["app_secret"]})
    assert again.status_code == 200
    assert decrypt_str((await PlatformConfig.find_one({"key": "meta"})).meta_app_secret) == APP_SECRET

    old = first["verify_token"]
    rotated = (await client.post("/api/v1/meta/platform/regenerate-verify-token", headers=root)).json()
    assert rotated["verify_token"] != old

    # platform administrators have no company; the company screens refuse them (and ordinary staff)
    assert (await client.get("/api/v1/meta/status", headers=root)).status_code == 403
    assert (await world.staff_a.get("/api/v1/meta/status")).status_code == 403


async def test_platform_credentials_check_with_meta(world, monkeypatch):
    fake = FakeMeta(monkeypatch)
    client, root = await platform_admin()
    assert (await client.post("/api/v1/meta/platform/test", headers=root)).status_code == 400  # nothing saved yet
    await configure_platform(client, root)
    ok = await client.post("/api/v1/meta/platform/test", headers=root)
    assert ok.status_code == 200 and ("GET", "oauth/access_token") in fake.calls


async def test_connect_with_facebook_end_to_end(world, monkeypatch):
    fake = FakeMeta(monkeypatch)
    admin = world.admin_a

    # the platform's Meta app is not set up yet
    assert (await admin.post("/api/v1/meta/connect/start")).status_code == 409
    status = (await admin.get("/api/v1/meta/status")).json()
    assert status["platform_ready"] is False and status["connected"] is False

    client, root = await platform_admin()
    await configure_platform(client, root)
    assert (await admin.get("/api/v1/meta/status")).json()["platform_ready"] is True

    started = (await admin.post("/api/v1/meta/connect/start")).json()
    query = parse_qs(urlparse(started["url"]).query)
    assert started["url"].startswith("https://www.facebook.com/v25.0/dialog/oauth?")
    assert query["client_id"] == [APP_ID] and query["redirect_uri"][0].endswith("/api/v1/meta/callback")
    assert "leads_retrieval" in query["scope"][0] and "pages_manage_metadata" in query["scope"][0]
    state = query["state"][0]

    callback = "/api/v1/meta/callback"
    # a forged state, a state without the browser cookie of the person who started it, and a cancelled login
    forged = await admin.client.get(callback, params={"code": "abc", "state": state + "x"})
    assert forged.status_code == 303 and "reason=state" in forged.headers["location"]
    other_browser = await world.admin_b.client.get(callback, params={"code": "abc", "state": state})
    assert other_browser.status_code == 303 and "reason=state" in other_browser.headers["location"]
    cancelled = await admin.client.get(callback, params={"error": "access_denied", "state": state})
    assert cancelled.status_code == 303 and "reason=denied" in cancelled.headers["location"]
    assert await MetaPendingConnection.find({}).count() == 0 and ("GET", "me/accounts") not in fake.calls

    # a good journey
    chosen = await connect_page(admin, "1001")
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["connected"] is True and chosen.json()["page_name"] == "Alpha Page"
    assert ("POST", "1001/subscribed_apps") in fake.calls
    assert await MetaPendingConnection.find({}).count() == 0

    tenant = await Tenant.get(world.tenant_a.id)
    fb = tenant.integrations.facebook
    assert fb.is_enabled and fb.connected_via == "oauth" and fb.account_id == "1001"
    assert is_encrypted(fb.api_key) and decrypt_str(fb.api_key) == "PAGE-TOKEN-1"

    shown = await admin.get(f"/api/v1/tenants/{world.tenant_a.id}/integrations")
    facebook = shown.json()["integrations"]["facebook"]
    assert facebook["status"] == "Connected" and facebook["page_name"] == "Alpha Page" and facebook["connected_via"] == "oauth"
    assert "PAGE-TOKEN-1" not in shown.text

    # hand-typed tokens cannot silently replace a Facebook-sign-in connection
    clash = await admin.put(f"/api/v1/tenants/{world.tenant_a.id}/integrations",
                            json={"integrations": {"facebook": {"api_key": "EAAB-typed-by-hand"}}})
    assert clash.status_code == 409
    keep = await admin.put(f"/api/v1/tenants/{world.tenant_a.id}/integrations",
                           json={"integrations": {"facebook": {"is_enabled": True, "account_id": "1001", "api_key": facebook["api_key"]}}})
    assert keep.status_code == 200, keep.text

    # a Page feeds one company only
    taken = await connect_page(world.admin_b, "1001")
    assert taken.status_code == 409
    assert taken.json()["detail"]["code"] == "META_PAGE_ALREADY_CONNECTED"
    unavailable = (await world.admin_b.get("/api/v1/meta/status")).json()["pending_pages"]
    assert next(p for p in unavailable if p["id"] == "1001")["availability"] == "unavailable"
    assert next(p for p in unavailable if p["id"] == "1002")["availability"] == "available"
    assert "PAGE-TOKEN" not in json.dumps(unavailable)



async def test_choosing_a_page_needs_a_fresh_login_and_a_listed_page(world, monkeypatch):
    FakeMeta(monkeypatch)
    client, root = await platform_admin()
    await configure_platform(client, root)
    admin = world.admin_a

    assert (await admin.post("/api/v1/meta/connect/select", json={"page_id": "1001"})).status_code == 400  # no login yet
    started = (await admin.post("/api/v1/meta/connect/start")).json()
    state = parse_qs(urlparse(started["url"]).query)["state"][0]
    assert (await admin.client.get("/api/v1/meta/callback", params={"code": "abc", "state": state})).status_code == 303
    pages = (await admin.get("/api/v1/meta/status")).json()["pending_pages"]
    assert [p["id"] for p in pages] == ["1001", "1002"] and "PAGE-TOKEN" not in json.dumps(pages)
    assert (await admin.post("/api/v1/meta/connect/select", json={"page_id": "9999"})).status_code == 404
    # nobody else in the company can finish somebody else's login
    assert (await world.manager_a.post("/api/v1/meta/connect/select", json={"page_id": "1001"})).status_code in (400, 403)


async def test_shared_meta_webhook_routes_each_page_to_its_company(world, client, monkeypatch):
    fake = FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    assert (await connect_page(world.admin_a, "1001")).status_code == 200

    verify = (await root_client.get("/api/v1/meta/platform", headers=root)).json()["verify_token"]
    url = "/api/v1/webhooks/meta"
    assert (await client.get(url, params={"hub.mode": "subscribe", "hub.challenge": "777", "hub.verify_token": "wrong"})).status_code == 403
    good = await client.get(url, params={"hub.mode": "subscribe", "hub.challenge": "777", "hub.verify_token": verify})
    assert good.status_code == 200 and good.text == "777"

    fetched = []

    async def fake_fetch(leadgen_id, token):
        fetched.append((leadgen_id, token))
        return {"id": leadgen_id, "created_time": datetime.now(timezone.utc).isoformat(), "campaign_name": "Diwali Sale", "field_data": [
            {"name": "full_name", "values": ["Meera Shah"]}, {"name": "phone_number", "values": ["+919898077665"]},
            {"name": "email", "values": ["meera@shah.example"]}]}

    monkeypatch.setattr("app.services.integration_service.fetch_meta_lead", fake_fetch)

    def event(page_id, leadgen_id="555111"):
        return json.dumps({"object": "page", "entry": [{"id": page_id, "time": int(datetime.now(timezone.utc).timestamp()), "changes": [
            {"field": "leadgen", "value": {"leadgen_id": leadgen_id, "form_id": "77", "page_id": page_id}}]}]}).encode()

    def sign(raw, secret=APP_SECRET):
        return {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()}

    raw = event("1001")
    assert (await client.post(url, content=raw, headers={"Content-Type": "application/json"})).status_code == 401  # unsigned
    assert (await client.post(url, content=raw, headers=sign(raw, "not-the-secret-0000000000000000"))).status_code == 401
    assert fetched == [] and await Lead.find({}).count() == 0

    ok = await client.post(url, content=raw, headers=sign(raw))
    assert ok.status_code == 200 and ok.json()["received"] == 1
    from app.services.meta_worker import run_meta_jobs_once
    assert fetched == []  # the webhook only persists the job
    await run_meta_jobs_once()
    assert fetched == [("555111", "PAGE-TOKEN-1")], "the lead is read with the Page token of the company that owns the Page"
    lead = await Lead.find_one({})
    assert lead.tenant_id == str(world.tenant_a.id) and lead.source == "facebook" and lead.full_name == "Meera Shah"
    assert lead.custom_fields["facebook_campaign_name"] == "Diwali Sale" and lead.custom_fields["facebook_page_id"] == "1001"

    # a Page nobody connected is acknowledged (so Meta does not retry) but creates nothing
    stranger = event("4242", "999000")
    ignored = await client.post(url, content=stranger, headers=sign(stranger))
    assert ignored.status_code == 200 and ignored.json()["received"] == 0 and len(fetched) == 1

    # after disconnecting, the same Page stops delivering and Meta is told to stop sending
    gone = await world.admin_a.post("/api/v1/meta/disconnect")
    assert gone.status_code == 200 and gone.json()["connected"] is False
    assert ("DELETE", "1001/subscribed_apps") in fake.calls
    fb = (await Tenant.get(world.tenant_a.id)).integrations.facebook
    assert fb.api_key is None and fb.account_id is None and fb.connected_via is None
    later = event("1001", "555222")
    assert (await client.post(url, content=later, headers=sign(later))).json()["received"] == 0
    assert (await world.admin_a.post("/api/v1/meta/disconnect")).status_code == 400


async def test_graph_version_default_is_a_supported_one(world):
    assert await meta_service.graph_version() == "v25.0"


def test_redirect_uri_strips_accidental_env_whitespace(monkeypatch):
    monkeypatch.setattr("app.core.config.settings.FRONTEND_BASE_URL", " https://leadcrm.wagorbit.com / ")
    assert meta_service.redirect_uri() == "https://leadcrm.wagorbit.com/api/v1/meta/callback"
    assert meta_service.webhook_url() == "https://leadcrm.wagorbit.com/api/v1/webhooks/meta"


async def test_unmapped_events_are_quarantined_even_with_platform_token(world, client, monkeypatch):
    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    saved = await root_client.put("/api/v1/meta/platform", headers=root,
                                  json={"system_access_token": "EAAB_SYSTEM_TEST_TOKEN_1234567890"})
    assert saved.status_code == 200
    fetched = []

    async def fake_fetch(leadgen_id, token):
        fetched.append((leadgen_id, token))
        return None

    monkeypatch.setattr("app.services.integration_service.fetch_meta_lead", fake_fetch)
    payload = {"object": "page", "entry": [{"id": "777001", "changes": [{"field": "leadgen",
        "value": {"leadgen_id": "888001", "form_id": "555", "page_id": "777001", "email": "private@example.com"}}]}]}
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()}
    result = await client.post("/api/v1/webhooks/meta", content=body, headers=headers)
    assert result.status_code == 200 and result.json()["received"] == 0
    raw = await FacebookRawData.find_one({"leadgen_id": "888001"})
    assert raw.distribution_status == "quarantined" and raw.graph_fetch_status == "skipped_unauthorized"
    assert not raw.raw_webhook_payload and not raw.raw_change_value and raw.full_name is None
    assert raw.authorized_tenant_id is None and raw.expires_at is not None
    assert (await world.admin_a.get("/api/v1/super-admin/facebook-raw")).status_code == 403
    detail = await root_client.get(f"/api/v1/super-admin/facebook-raw/{raw.id}", headers=root)
    assert "private@example.com" not in detail.text
    assert (await root_client.post(f"/api/v1/super-admin/facebook-raw/{raw.id}/fetch", headers=root)).status_code == 403
    assert (await root_client.post("/api/v1/super-admin/facebook-raw/distribute", headers=root,
        json={"tenant_id": str(world.tenant_b.id), "page_id": "777001"})).status_code == 403
    assert fetched == [] and await Lead.find({}).count() == 0


async def test_authorized_retry_cannot_cross_tenants_or_connection_generations(world, client, monkeypatch):
    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    assert (await connect_page(world.admin_a, "1001")).status_code == 200
    from app.services.meta_authorization import connection_version, authorized_page
    tenant = await Tenant.get(world.tenant_a.id)
    generation = connection_version(await authorized_page('1001'))
    raw = FacebookRawData(page_id="1001", leadgen_id="888001", form_id="555",
        authorized_tenant_id=str(tenant.id), connection_version=generation, event_time=int(datetime.now(timezone.utc).timestamp()),
        distribution_status="failed", raw_graph_payload={"email": "legacy@example.com"},
        full_name="Private Person", email="legacy@example.com")
    await raw.insert()
    fetched = []

    async def fake_fetch(leadgen_id, token):
        fetched.append((leadgen_id, token))
        return {"id": leadgen_id, "field_data": [{"name": "full_name", "values": ["Demo Customer"]},
                {"name": "email", "values": ["demo@example.com"]}]}

    monkeypatch.setattr("app.services.integration_service.fetch_meta_lead", fake_fetch)
    url = "/api/v1/super-admin/facebook-raw"
    detail = await root_client.get(f"{url}/{raw.id}", headers=root)
    assert "legacy@example.com" not in detail.text and "raw_graph_payload" not in detail.json()["item"]
    listing = await root_client.get(url, headers=root, params={"search": "legacy@example.com"})
    assert listing.json()["total"] == 0
    wrong = await root_client.post(f"{url}/distribute", headers=root,
        json={"tenant_id": str(world.tenant_b.id), "raw_ids": [str(raw.id)]})
    assert wrong.status_code == 403 and fetched == []
    custom = await root_client.post(f"{url}/{raw.id}/fetch", headers=root, json={"access_token": "other-token"})
    assert custom.status_code == 400 and fetched == []
    ok = await root_client.post(f"{url}/{raw.id}/fetch", headers=root)
    assert ok.status_code == 200 and ok.json()["fetched"] is True
    assert fetched == [("888001", "PAGE-TOKEN-1")]
    assert await Lead.find({"tenant_id": str(tenant.id)}).count() == 1
    assert await Lead.find({"tenant_id": str(world.tenant_b.id)}).count() == 0
    stale = FacebookRawData(page_id="1001", leadgen_id="888002", authorized_tenant_id=str(tenant.id),
        connection_version=generation, event_time=int(datetime.now(timezone.utc).timestamp()), distribution_status="failed")
    await stale.insert()
    assert (await world.admin_a.post("/api/v1/meta/disconnect")).status_code == 200
    assert (await connect_page(world.admin_b, "1001")).status_code == 200
    assert (await root_client.post(f"{url}/{stale.id}/fetch", headers=root)).status_code == 403
    assert len(fetched) == 1


async def test_facebook_login_for_business_config_id_oauth_url(world, monkeypatch):
    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)

    # Non-numeric config_id is rejected
    bad = await root_client.put("/api/v1/meta/platform", headers=root, json={"login_config_id": "bad-config!"})
    assert bad.status_code == 400

    saved = await root_client.put("/api/v1/meta/platform", headers=root, json={"login_config_id": "2718411095276150"})
    assert saved.status_code == 200 and saved.json()["login_config_id"] == "2718411095276150"

    started = await world.admin_a.post("/api/v1/meta/connect/start")
    assert started.status_code == 200
    query = parse_qs(urlparse(started.json()["url"]).query)
    assert query["client_id"] == [APP_ID]
    assert query["config_id"] == ["2718411095276150"]
    assert query["response_type"] == ["code"]
    assert query["override_default_response_type"] == ["true"]
    assert "scope" not in query
    assert query["redirect_uri"][0].endswith("/api/v1/meta/callback")

    # End-to-end callback + connect still works cleanly with config_id enabled
    chosen = await connect_page(world.admin_a, "1001")
    assert chosen.status_code == 200 and chosen.json()["connected"] is True


async def test_meta_page_unique_index_allows_unconnected_companies_and_blocks_duplicates(db):
    import pytest
    from pymongo.errors import DuplicateKeyError
    from app.core.database import ensure_meta_page_index, get_db
    from tests.conftest import make_tenant

    a = await make_tenant("Index Alpha")
    b = await make_tenant("Index Beta")
    assert a.integrations.facebook.account_id is None
    assert b.integrations.facebook.account_id is None
    collection = Tenant.get_motor_collection()
    spec = (await collection.index_information())["unique_meta_oauth_page"]
    assert spec["unique"] is True
    assert spec["partialFilterExpression"] == {"integrations.facebook.connected_via": "oauth"}
    # Repeated startup must not rebuild the index against existing null values.
    await ensure_meta_page_index(get_db())
    fields = {"integrations.facebook.account_id": "1001",
              "integrations.facebook.connected_via": "oauth"}
    await collection.update_one({"_id": a.id}, {"$set": fields})
    with pytest.raises(DuplicateKeyError):
        await collection.update_one({"_id": b.id}, {"$set": fields})


async def test_multiple_pages_keep_independent_tokens_and_ownership(world, client, monkeypatch):
    fake = FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    admin = world.admin_a
    started = await admin.post("/api/v1/meta/connect/start")
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]
    assert (await admin.client.get("/api/v1/meta/callback", params={"code": "abc", "state": state})).status_code == 303
    selected = await admin.post("/api/v1/meta/connect/select-many", json={"page_ids": ["1001", "1002"]})
    assert selected.status_code == 200, selected.text
    assert selected.json()["status"] == "success"
    assert {row["page_id"] for row in selected.json()["connected_pages"]} == {"1001", "1002"}
    for pid in ("1001", "1002"):
        saved = await admin.put(f"/api/v1/meta/pages/{pid}/forms", json={"form_ids": ["77"], "auto_reconcile": False})
        assert saved.status_code == 200, saved.text
    assert "PAGE-TOKEN" not in selected.text
    assert ("DELETE", "1001/subscribed_apps") not in fake.calls
    from app.services.meta_authorization import authorized_page, connection_version
    one = await authorized_page("1001")
    two = await authorized_page("1002")
    assert str(one.id) == str(two.id) == str(world.tenant_a.id)
    assert decrypt_str(one.encrypted_token) == "PAGE-TOKEN-1"
    assert decrypt_str(two.encrypted_token) == "PAGE-TOKEN-2"
    generation = connection_version(two)
    assert (await connect_page(world.admin_b, "1002")).status_code == 409
    assert (await world.admin_b.post("/api/v1/meta/disconnect?page_id=1002")).status_code == 404

    fetched = []
    async def fake_fetch(leadgen_id, token):
        fetched.append((leadgen_id, token))
        return {"id": leadgen_id, "field_data": [{"name": "full_name", "values": ["Demo " + leadgen_id]},
                    {"name": "email", "values": [leadgen_id + "@example.com"]}]}

    monkeypatch.setattr("app.services.integration_service.fetch_meta_lead", fake_fetch)
    for pid, lead_id in [("1001", "88101"), ("1002", "88102")]:
        payload = {"object": "page", "entry": [{"id": pid, "time": int(datetime.now(timezone.utc).timestamp()),
            "changes": [{"field": "leadgen", "value": {"leadgen_id": lead_id, "page_id": pid, "form_id": "77"}}]}]}
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()}
        result = await client.post("/api/v1/webhooks/meta", content=body, headers=headers)
        assert result.status_code == 200 and result.json()["received"] == 1
    from app.services.meta_worker import run_meta_jobs_once
    assert fetched == []
    await run_meta_jobs_once()
    assert sorted(fetched) == [("88101", "PAGE-TOKEN-1"), ("88102", "PAGE-TOKEN-2")]
    page_names = {"1001": "Alpha Page", "1002": "Alpha Second Page"}
    records = await Lead.find({"tenant_id": str(world.tenant_a.id)}).to_list()
    assert {lead.facebook_page_id: lead.facebook_page_name for lead in records} == page_names
    response = await admin.get("/api/v1/leads/")
    assert response.status_code == 200
    assert {row["facebook_page_id"]: row["facebook_page_name"] for row in response.json()["items"]} == page_names
    kanban = await admin.get("/api/v1/leads/kanban")
    assert kanban.status_code == 200
    assert {row["facebook_page_id"]: row["facebook_page_name"] for rows in kanban.json().values() for row in rows} == page_names

    assert await Lead.find({"tenant_id": str(world.tenant_a.id)}).count() == 2
    assert await Lead.find({"tenant_id": str(world.tenant_b.id)}).count() == 0

    assert (await admin.post("/api/v1/meta/disconnect")).status_code == 400
    removed = await admin.post("/api/v1/meta/disconnect?page_id=1001")
    assert removed.status_code == 200, removed.text
    assert [p["page_id"] for p in removed.json()["connected_pages"]] == ["1002"]
    assert await authorized_page("1001") is None
    assert connection_version(await authorized_page("1002")) == generation
    assert ("DELETE", "1002/subscribed_apps") not in fake.calls
    assert (await connect_page(world.admin_b, "1001")).status_code == 200
    assert str((await authorized_page("1001")).id) == str(world.tenant_b.id)


async def test_page_registry_migrates_existing_generation(db):
    from app.core.database import get_db
    from app.core.crypto import encrypt_str
    from app.services.meta_page_registry import initialize, pages
    from app.services.meta_authorization import authorized_page, connection_version
    from tests.conftest import make_tenant
    tenant = await make_tenant("Migration Tenant")
    fb = tenant.integrations.facebook
    fb.is_enabled = True
    fb.account_id = "80001"
    fb.page_name = "Migrated Page"
    fb.connected_via = "oauth"
    fb.api_key = encrypt_str("legacy-token")
    fb.connection_id = "existing-generation"
    fb.last_sync_at = datetime.utcnow()
    await tenant.save()
    await get_db()["schema_migrations"].delete_one({"_id": "meta_page_registry_v1"})
    await initialize(get_db())
    await initialize(get_db())
    assert await pages().count_documents({"_id": "80001"}) == 1
    owner = await authorized_page("80001")
    assert owner and connection_version(owner) == "existing-generation"
    assert decrypt_str(owner.encrypted_token) == "legacy-token"


async def test_durable_meta_worker_retries_transient_errors_and_deduplicates(world, client, monkeypatch):
    import httpx
    from datetime import timedelta
    from app.services.meta_worker import run_meta_jobs_once
    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    assert (await connect_page(world.admin_a, "1001")).status_code == 200
    calls = []

    async def fetch(lead_id, token):
        calls.append(lead_id)
        if len(calls) == 1:
            raise httpx.ReadTimeout("temporary provider error")
        return {"id": lead_id, "field_data": [{"name": "full_name", "values": ["Queue Customer"]},
                {"name": "email", "values": ["queue@example.com"]}]}

    monkeypatch.setattr("app.services.integration_service.fetch_meta_lead", fetch)
    payload = {"object": "page", "entry": [{"id": "1001", "time": int(datetime.now(timezone.utc).timestamp()),
        "changes": [{"field": "leadgen", "value": {"leadgen_id": "99001", "page_id": "1001", "form_id": "77"}}]}]}
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()}
    assert (await client.post("/api/v1/webhooks/meta", content=body, headers=headers)).status_code == 200
    assert calls == []
    await run_meta_jobs_once()
    raw = await FacebookRawData.find_one({"leadgen_id": "99001"})
    assert raw.distribution_status == "failed" and raw.retryable and raw.attempt_count == 1
    await run_meta_jobs_once()
    assert calls == ["99001"]
    raw.next_attempt_at = datetime.utcnow() - timedelta(seconds=1)
    await raw.save()
    await run_meta_jobs_once()
    assert calls == ["99001", "99001"]
    assert await Lead.find({"tenant_id": str(world.tenant_a.id)}).count() == 1
    assert (await client.post("/api/v1/webhooks/meta", content=body, headers=headers)).status_code == 200
    await run_meta_jobs_once()
    assert calls == ["99001", "99001"], "successful duplicate delivery must not fetch the lead again"
    assert await Lead.find({"tenant_id": str(world.tenant_a.id)}).count() == 1


async def test_two_facebook_accounts_can_connect_pages_without_replacing_each_other(world, monkeypatch):
    fake = FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    assert (await connect_page(world.admin_a, "1001")).status_code == 200
    fake.identity = {"id": "9002", "name": "Another demo account"}
    fake.pages = [PAGES[1]]
    assert (await connect_page(world.admin_a, "1002")).status_code == 200
    status = (await world.admin_a.get("/api/v1/meta/status")).json()
    assert {row["account_id"] for row in status["connected_pages"]} == {"9001", "9002"}
    assert len(status["connected_pages"]) == 2
    assert ("DELETE", "1001/subscribed_apps") not in fake.calls


async def test_concurrent_workspaces_cannot_claim_same_page(world, monkeypatch):
    import asyncio
    from app.services.meta_page_registry import pages
    fake = FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    results = await asyncio.gather(connect_page(world.admin_a, "1001"),
                                   connect_page(world.admin_b, "1001"))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert await pages().count_documents({"_id": "1001"}) == 1
    assert fake.calls.count(("POST", "1001/subscribed_apps")) == 1


async def test_connected_page_pictures_are_private_cached_and_generation_scoped(world, monkeypatch):
    from app.services import meta_pictures
    FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    assert (await connect_page(world.admin_a, "1001")).status_code == 200
    assert (await connect_page(world.admin_b, "1002")).status_code == 200
    calls = []
    image = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR5kAAAAASUVORK5CYII="

    async def fetch(pid, token):
        calls.append((pid, token))
        return image

    monkeypatch.setattr(meta_pictures, "fetch_thumbnail", fetch)
    path = "/api/v1/meta/pages/pictures"
    first = await world.admin_a.post(path, json={"page_ids": ["1001", "1002"]})
    assert first.status_code == 200, first.text
    assert first.json() == {"images": {"1001": image}}
    assert "PAGE-TOKEN" not in first.text
    assert first.headers["cache-control"] == "private, no-store"
    again = await world.admin_a.post(path, json={"page_ids": ["1001"]})
    assert again.json() == first.json()
    assert calls == [("1001", "PAGE-TOKEN-1")]
    other = await world.admin_b.post(path, json={"page_ids": ["1001"]})
    assert other.json() == {"images": {}}
    assert calls == [("1001", "PAGE-TOKEN-1")]
    assert (await connect_page(world.admin_a, "1001")).status_code == 200
    refreshed = await world.admin_a.post(path, json={"page_ids": ["1001"]})
    assert refreshed.json() == first.json()
    assert calls == [("1001", "PAGE-TOKEN-1"), ("1001", "PAGE-TOKEN-1")]
    assert (await world.admin_a.post(path, json={"page_ids": ["https://example.com"]})).status_code == 400
    assert (await world.admin_a.post(path, json={"page_ids": ["1001"] * 13})).status_code == 422
    assert (await world.staff_a.post(path, json={"page_ids": ["1001"]})).status_code == 403
    assert (await world.admin_a.post("/api/v1/meta/disconnect?page_id=1001")).status_code == 200
    assert (await world.admin_a.post(path, json={"page_ids": ["1001"]})).json() == {"images": {}}
    await root_client.aclose()


def test_page_picture_cdn_validation_and_raster_formats():
    from app.services.meta_pictures import allowed_cdn_url, image_mime
    assert allowed_cdn_url("https://scontent.example.fbcdn.net/v/t39.30808-1/picture.jpg?x=1")
    for url in ("https://fbcdn.net.attacker.example/photo.jpg", "http://fbcdn.net/picture",
                "https://user:pass@fbcdn.net/picture", "https://127.0.0.1/picture",
                "https://fbcdn.net:8443/picture"):
        assert not allowed_cdn_url(url)
    assert image_mime(b"\xff\xd8\xfftest") == "image/jpeg"
    assert image_mime(b"<svg onload='alert(1)'/>") is None


async def test_form_selection_and_all_history_are_scoped_and_paginated(world, client, monkeypatch):
    from datetime import timedelta
    from app.services import meta_history
    fake = FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    admin = world.admin_a
    connected = await connect_page(admin, "1001", configure=False)
    assert connected.status_code == 200
    assert connected.json()["connected_pages"][0]["form_mode"] == "pending"
    forms_path = "/api/v1/meta/pages/1001/forms"
    history_path = "/api/v1/meta/pages/1001/history"
    assert (await world.admin_b.get(forms_path)).status_code == 404
    assert (await world.staff_a.get(forms_path)).status_code == 403
    assert (await admin.post(history_path, json={"period": "all"})).status_code == 400
    assert (await admin.put(forms_path, json={"form_ids": []})).status_code == 422
    assert (await admin.put(forms_path, json={"form_ids": ["999"]})).status_code == 400
    listed = (await admin.get(forms_path)).json()
    assert {f["id"] for f in listed["forms"]} == {"77", "555"}
    assert listed["selected_ids"] == []

    def signed_event(fid, lead_id):
        payload = {"object": "page", "entry": [{"id": "1001", "time": int(datetime.now(timezone.utc).timestamp()),
            "changes": [{"field": "leadgen", "value": {"leadgen_id": lead_id, "form_id": fid, "page_id": "1001"}}]}]}
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()}
        return body, headers

    body, headers = signed_event("77", "81000")
    assert (await client.post("/api/v1/webhooks/meta", content=body, headers=headers)).json()["received"] == 0
    old = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
    calls = []
    original = fake.graph

    async def graph(method, path, params=None):
        if path == "77/leads":
            calls.append(params.get("after"))
            assert params["access_token"] == "PAGE-TOKEN-1"
            lead_id = "81002" if params.get("after") else "81001"
            result = {"data": [{"id": lead_id, "form_id": "77", "created_time": old,
                "field_data": [{"name": "full_name", "values": ["Historical Customer"]},
                               {"name": "email", "values": [lead_id + "@example.com"]}]}]}
            if not params.get("after"):
                result["paging"] = {"next": "ignored external URL", "cursors": {"after": "page2"}}
            return result
        return await original(method, path, params)

    monkeypatch.setattr("app.services.meta_service._graph", graph)
    saved = await admin.put(forms_path, json={"form_ids": ["77"], "history_range": "all", "auto_reconcile": False})
    assert saved.status_code == 200, saved.text
    assert saved.json()["job"]["status"] == "queued"
    assert (await admin.post(history_path, json={"period": "all"})).status_code == 409
    body, headers = signed_event("555", "81003")
    assert (await client.post("/api/v1/webhooks/meta", content=body, headers=headers)).json()["received"] == 0
    for _ in range(4):
        await meta_history.run_once()
    status = (await admin.get(history_path)).json()["jobs"][0]
    assert status["status"] == "completed", status
    assert status["imported"] == 2 and calls == [None, "page2"]
    assert "PAGE-TOKEN" not in json.dumps(status)
    leads = await Lead.find({"tenant_id": str(world.tenant_a.id)}).to_list()
    assert len(leads) == 2
    assert all(lead.facebook_form_name == "Main Enquiry" and lead.facebook_submitted_at for lead in leads)
    assert await Lead.find({"tenant_id": str(world.tenant_b.id)}).count() == 0
    assert (await admin.post(history_path, json={"period": "all", "form_id": "555"})).status_code == 400
    assert (await admin.post(history_path, json={"period": "all"})).status_code == 202
    for _ in range(4):
        await meta_history.run_once()
    again = (await admin.get(history_path)).json()["jobs"][0]
    assert again["duplicates"] == 2 and again["imported"] == 0
    assert await Lead.find({"tenant_id": str(world.tenant_a.id)}).count() == 2
    await root_client.aclose()


async def test_form_mapping_and_automatic_recovery_are_tenant_scoped(world, monkeypatch):
    from datetime import timedelta
    from app.models.product import Product
    from app.models.user import User
    from app.services import meta_history, meta_page_registry, meta_authorization
    from app.services.meta_form_mapping import apply
    from app.services.adapters.facebook import FacebookAdapter

    fake = FakeMeta(monkeypatch)
    root_client, root = await platform_admin()
    await configure_platform(root_client, root)
    admin = world.admin_a
    tid = str(world.tenant_a.id)
    product = await Product(tenant_id=tid, name="Residential Property").insert()
    foreign = await Product(tenant_id=str(world.tenant_b.id), name="Other Product").insert()
    staff = await User.find_one({"tenant_id": tid, "email": "staff1@alpha.example"})
    assert (await connect_page(admin, "1001", configure=False)).status_code == 200
    original = fake.graph

    async def graph(method, path, params=None):
        if path == "1001/leadgen_forms":
            return {"data": [{"id": "77", "name": "Main Enquiry", "status": "ACTIVE",
                              "questions": [{"key": "customer_email", "label": "Your email"},
                                            {"key": "requirements", "label": "Your requirements"}]}]}
        if path == "77/leads":
            now = datetime.now(timezone.utc)
            return {"data": [
                {"id": "82001", "form_id": "77", "created_time": (now - timedelta(days=1)).isoformat(),
                 "field_data": [{"name": "customer_email", "values": ["old@example.com"]}]},
                {"id": "82002", "form_id": "77", "created_time": (now - timedelta(seconds=1)).isoformat(),
                 "field_data": [{"name": "customer_email", "values": ["new@example.com"]},
                                {"name": "requirements", "values": ["Need site visit"]}]},
                {"id": "82003", "form_id": "77", "created_time": (now - timedelta(seconds=1)).isoformat(), "field_data": []}
            ]}
        return await original(method, path, params)

    monkeypatch.setattr("app.services.meta_service._graph", graph)
    path = "/api/v1/meta/pages/1001/forms"
    invalid = await admin.put(path, json={"form_ids": ["77"], "mappings": {"77": {"product_id": str(foreign.id)}}})
    assert invalid.status_code == 400
    invalid = await admin.put(path, json={"form_ids": ["77"], "mappings": {"77": {"fields": {"email": "not_a_question"}}}})
    assert invalid.status_code == 400
    saved = await admin.put(path, json={"form_ids": ["77"], "auto_reconcile": True,
        "mappings": {"77": {"product_id": str(product.id), "assignee_id": str(staff.id),
                              "fields": {"email": "customer_email", "inquiry_message": "requirements"}}}})
    assert saved.status_code == 200, saved.text
    owner = await meta_authorization.authorized_page("1001")
    row = await meta_page_registry.pages().find_one({"_id": "1001"})
    assert row["selected_forms"][0]["mapping"]["product_id"] == str(product.id)
    # Advance only the synthetic selection time for deterministic recovery coverage.
    cutoff = datetime.utcnow() - timedelta(minutes=2)
    await meta_page_registry.pages().update_one({"_id": "1001"}, {"$set": {
        "connected_at": cutoff, "form_enabled_at": cutoff, "selected_forms.0.enabled_at": cutoff,
        "next_history_sync_at": datetime.utcnow() - timedelta(seconds=1)}})
    await meta_history.schedule_reconciliation()
    for _ in range(3):
        await meta_history.run_once()
    status = (await admin.get("/api/v1/meta/pages/1001/history")).json()["jobs"][0]
    assert status["kind"] == "automatic" and status["status"] == "partial", status
    assert status["imported"] == 1 and status["skipped"] == 1 and status["failed"] == 1
    lead = await Lead.find_one({"tenant_id": tid})
    assert lead.email == "new@example.com" and lead.product_inquired == "Residential Property"
    assert lead.assigned_to_user_id == str(staff.id) and lead.inquiry_message == "Need site visit"
    assert lead.facebook_form_name == "Main Enquiry"
    assert await Lead.find({"tenant_id": str(world.tenant_b.id)}).count() == 0
    await root_client.aclose()
