"""Sign-up and tiers, entitlements, agent limits, roles, tenant isolation, CSRF, API keys, billing, audit chain, MFA."""
import hashlib
import hmac
import json
import time

from conftest import PW, login, signup

from trade_intel import security
from trade_intel.services import OUTBOX


def test_catalog_three_tiers(client):
    r = client.get("/api/public/catalog?currency=USD").json()
    assert [p["id"] for p in r["plans"]] == ["field", "national", "global"]
    assert len(r["modules"]) == 8
    field_plan, national, glob = r["plans"]
    assert set(field_plan["fixed_modules"]) == {"field", "retailers", "counterfeit"} and field_plan["agents"] == 200
    assert {"cash", "mesh"} <= set(national["fixed_modules"]) and "promotions" not in national["fixed_modules"]
    assert glob["price"] is None and glob["self_serve"] is False


def test_tier_entitlements(client):
    h = signup(client, "owner@field.ng", plan="field")
    me = client.get("/api/auth/me").json()
    assert me["org"]["modules"] == ["field", "retailers", "counterfeit"] and me["org"]["status"] == "trialing"
    assert client.get("/api/c/cash/summary").status_code == 403
    assert client.get("/api/c/retailers/stats").status_code == 200
    signup(client, "o@national.ng", plan="national")
    assert client.get("/api/c/cash/summary").status_code == 200 and client.get("/api/c/promotions").status_code == 403
    signup(client, "o@global.ng", plan="global")
    assert "stockout" in client.get("/api/auth/me").json()["org"]["modules"]


def test_agent_limit(client, monkeypatch):
    from trade_intel import plans

    h = signup(client, "lim@field.ng", plan="field")
    monkeypatch.setitem(plans.plans()["field"], "agents", 2)
    for i in (1, 2):
        assert client.post("/api/c/agents", json={"code": f"AG-{i}", "name": f"A{i}"}, headers=h).status_code == 200
    assert client.post("/api/c/agents", json={"code": "AG-3", "name": "A3"}, headers=h).status_code == 402
    assert client.post("/api/c/agents", json={"code": "AG-1", "name": "A1", "active": False}, headers=h).status_code == 200
    assert client.post("/api/c/agents", json={"code": "AG-3", "name": "A3"}, headers=h).status_code == 200


def test_csrf_and_roles_and_isolation(client):
    h1 = signup(client, "a@iso1.ng")
    assert client.post("/api/c/retailers/resolve").status_code == 403                    # no CSRF header
    assert client.post("/api/c/retailers/resolve", headers=h1).status_code == 200
    client.post("/api/c/regions", json={"code": "LAG", "name": "Lagos"}, headers=h1)
    inv = client.post("/api/org/invites", json={"email": "v@iso1.ng", "role": "viewer"}, headers=h1).json()
    signup(client, "b@iso2.ng")
    assert client.get("/api/c/regions").json() == []                                       # other tenant sees nothing
    client.cookies.clear()
    assert client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Vee", "password": PW}).status_code == 200
    hv = {"x-csrf-token": client.cookies.get("tih_csrf")}
    assert len(client.get("/api/c/regions").json()) == 1
    assert client.post("/api/c/retailers/resolve", headers=hv).status_code == 403          # viewer is read-only
    assert client.post("/api/org/api-keys", json={"name": "x"}, headers=hv).status_code == 403


def test_agent_role_is_narrow(client):
    h = signup(client, "own@agentrole.ng")
    client.post("/api/c/agents", json={"code": "AG-1", "name": "Ada", "email": "ada@agentrole.ng"}, headers=h)
    inv = client.post("/api/org/invites", json={"email": "ada@agentrole.ng", "role": "agent"}, headers=h).json()
    client.cookies.clear()
    client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Ada", "password": PW})
    assert client.get("/api/c/field/me").status_code == 200
    assert client.get("/api/c/overview").status_code == 403
    assert client.get("/api/c/retailers/stats").status_code == 403
    assert client.get("/api/c/field/captures").status_code == 403


def test_api_key_scoping(client):
    h = signup(client, "dev@keys.ng")
    key = client.post("/api/org/api-keys", json={"name": "bi", "scopes": ["mesh", "write"]}, headers=h).json()["key"]
    assert key.startswith("tih_")
    client.cookies.clear()
    assert client.post("/api/c/mesh/query", json={"metrics": ["revenue"]}, headers={"X-API-Key": key}).status_code == 200
    assert client.get("/api/c/cash/summary", headers={"X-API-Key": key}).status_code == 403
    assert client.get("/api/c/mesh/stats", headers={"X-API-Key": "tih_nope"}).status_code == 401


def test_manual_invoice_then_mark_paid(client):
    h = signup(client, "own@bill.ng", plan="field")
    r = client.post("/api/org/billing/checkout", json={"plan": "national", "modules": [], "interval": "month"}, headers=h).json()
    assert r["mode"] == "invoice" and r["invoice"]["amount_minor"] == 950_000_000
    oid = client.get("/api/auth/me").json()["org"]["id"]
    client.cookies.clear()
    client.post("/api/auth/signup", json=dict(name="Staff", email="staff@dataforge.test", password=PW, company="DataForge", plan="field", modules=[], accept_terms=True))
    hs = {"x-csrf-token": client.cookies.get("tih_csrf")}
    target = next(i for i in client.get("/api/admin/invoices?status=open").json() if i["org_id"] == oid)
    assert client.post(f"/api/admin/invoices/{target['id']}/mark-paid", headers=hs).status_code == 200
    login(client, "own@bill.ng")
    org = client.get("/api/auth/me").json()["org"]
    assert org["plan"] == "national" and org["status"] == "active" and "cash" in org["modules"]


def test_webhook_signatures(client):
    body = json.dumps({"event": "charge.success", "data": {"reference": "x"}}).encode()
    assert client.post("/api/hooks/billing/paystack", content=body, headers={"x-paystack-signature": "bad"}).status_code == 400
    sig = hmac.new(b"sk_test_paystack", body, hashlib.sha512).hexdigest()
    assert "Unknown payment reference" in client.post("/api/hooks/billing/paystack", content=body, headers={"x-paystack-signature": sig}).text
    t = str(int(time.time()))
    sb = json.dumps({"type": "x"}).encode()
    good = hmac.new(b"whsec_test", f"{t}.".encode() + sb, hashlib.sha256).hexdigest()
    assert client.post("/api/hooks/billing/stripe", content=sb, headers={"stripe-signature": f"t={t},v1={good}"}).json() == {"ignored": "x"}


def test_mfa_and_audit_chain(client):
    h = signup(client, "mfa@x.ng")
    sec = client.post("/api/auth/mfa/setup", headers=h).json()["secret"]
    assert client.post("/api/auth/mfa/enable", json={"code": security.totp(sec)}, headers=h).status_code == 200
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "mfa@x.ng", "password": PW}).json() == {"mfa_required": True}
    client.post("/api/auth/login", json={"email": "mfa@x.ng", "password": PW, "code": security.totp(sec)})
    a = client.get("/api/org/audit").json()
    assert a["chain"]["valid"]
