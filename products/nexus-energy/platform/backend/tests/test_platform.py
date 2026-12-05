"""Sign-up and tiers, entitlements, facility limits, roles, tenant isolation, CSRF, API keys, billing, audit chain, MFA."""
import hashlib
import hmac
import json
import time

from conftest import PW, login, signup

from nexus_energy import security
from nexus_energy.services import OUTBOX


def test_catalog_three_tiers(client):
    r = client.get("/api/public/catalog?currency=USD").json()
    assert [p["id"] for p in r["plans"]] == ["modules", "suite", "enterprise"]
    assert len(r["modules"]) == 6 and {m["group"] for m in r["modules"]} == {"Upstream", "Midstream", "Downstream"}
    mods, suite, ent = r["plans"]
    assert mods["module_slots"] == 2 and mods["facilities"] == 3 and suite["module_slots"] == 4
    assert ent["price"] is None and ent["self_serve"] is False and len(ent["fixed_modules"]) == 6


def test_tier_entitlements(client):
    signup(client, "owner@two.ng", plan="modules", modules=["flare", "revenue"])
    me = client.get("/api/auth/me").json()
    assert me["org"]["modules"] == ["flare", "revenue"] and me["org"]["status"] == "trialing"
    assert client.get("/api/c/flare").status_code == 200
    assert client.get("/api/c/sentinel").status_code == 403
    client.cookies.clear()
    r = client.post("/api/auth/signup", json=dict(name="Tee", email="o@three.ng", password=PW, company="Three", plan="modules",
                                                   modules=["flare", "revenue", "optimus"], accept_terms=True))
    assert r.status_code == 422 and "exactly 2" in r.text
    signup(client, "o@ent.ng", plan="enterprise", modules=[])
    assert len(client.get("/api/auth/me").json()["org"]["modules"]) == 6


def test_facility_limit(client):
    h = signup(client, "lim@fac.ng", plan="modules", modules=["optimus", "reservoir"])
    for i in (1, 2, 3):
        assert client.post("/api/c/facilities", json={"code": f"F{i}", "name": f"Field {i}"}, headers=h).status_code == 200
    assert client.post("/api/c/facilities", json={"code": "F4", "name": "Field 4"}, headers=h).status_code == 402
    assert client.post("/api/c/facilities", json={"code": "F1", "name": "Field one renamed"}, headers=h).status_code == 200   # editing is free


def test_csrf_and_roles_and_isolation(client):
    h1 = signup(client, "a@iso1.ng")
    assert client.post("/api/c/optimus/score").status_code == 403                          # no CSRF header
    assert client.post("/api/c/optimus/score", headers=h1).status_code == 200
    client.post("/api/c/facilities", json={"code": "OBD", "name": "Obodo"}, headers=h1)
    inv = client.post("/api/org/invites", json={"email": "v@iso1.ng", "role": "viewer"}, headers=h1).json()
    signup(client, "b@iso2.ng")
    assert client.get("/api/c/facilities").json() == []                                    # other tenant sees nothing
    client.cookies.clear()
    assert client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Vee", "password": PW}).status_code == 200
    hv = {"x-csrf-token": client.cookies.get("nxe_csrf")}
    assert len(client.get("/api/c/facilities").json()) == 1
    assert client.post("/api/c/optimus/score", headers=hv).status_code == 403              # viewer is read-only
    assert client.post("/api/org/api-keys", json={"name": "x"}, headers=hv).status_code == 403


def test_inspector_role_is_narrow(client):
    h = signup(client, "own@agentrole.ng")
    client.post("/api/c/revenue/inspectors", json={"code": "IN-1", "name": "Ada", "email": "ada@agentrole.ng"}, headers=h)
    inv = client.post("/api/org/invites", json={"email": "ada@agentrole.ng", "role": "agent"}, headers=h).json()
    client.cookies.clear()
    client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Ada", "password": PW})
    assert client.get("/api/c/field/me").status_code == 200
    assert client.get("/api/c/overview").status_code == 403
    assert client.get("/api/c/revenue/meters").status_code == 403
    assert client.get("/api/c/optimus").status_code == 403


def test_api_key_scoping(client):
    h = signup(client, "dev@keys.ng")
    key = client.post("/api/org/api-keys", json={"name": "bi", "scopes": ["sentinel", "write"]}, headers=h).json()["key"]
    assert key.startswith("nxe_")
    client.cookies.clear()
    assert client.get("/api/c/sentinel/events", headers={"X-API-Key": key}).status_code == 200
    assert client.get("/api/c/revenue", headers={"X-API-Key": key}).status_code == 403
    assert client.get("/api/c/sentinel", headers={"X-API-Key": "nxe_nope"}).status_code == 401


def test_manual_invoice_then_mark_paid(client):
    h = signup(client, "own@bill.ng", plan="modules", modules=["optimus", "flare"])
    r = client.post("/api/org/billing/checkout", json={"plan": "suite", "modules": ["optimus", "flare", "sentinel", "reservoir"], "interval": "month"}, headers=h).json()
    assert r["mode"] == "invoice" and r["invoice"]["amount_minor"] == 3_800_000
    oid = client.get("/api/auth/me").json()["org"]["id"]
    client.cookies.clear()
    client.post("/api/auth/signup", json=dict(name="Staff", email="staff@dataforge.test", password=PW, company="DataForge", plan="modules",
                                              modules=["optimus", "flare"], accept_terms=True))
    hs = {"x-csrf-token": client.cookies.get("nxe_csrf")}
    target = next(i for i in client.get("/api/admin/invoices?status=open").json() if i["org_id"] == oid)
    assert client.post(f"/api/admin/invoices/{target['id']}/mark-paid", headers=hs).status_code == 200
    login(client, "own@bill.ng")
    org = client.get("/api/auth/me").json()["org"]
    assert org["plan"] == "suite" and org["status"] == "active" and "sentinel" in org["modules"]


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
