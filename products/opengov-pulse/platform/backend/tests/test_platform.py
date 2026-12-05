"""Sign-up and tiers, entitlements, roles, tenant isolation, CSRF, API keys, billing, audit chain, MFA."""
import hashlib
import hmac
import json
import time

from conftest import PW, login, signup

from opengov_pulse import security
from opengov_pulse.services import OUTBOX


def test_catalog_three_tiers(client):
    r = client.get("/api/public/catalog?currency=USD").json()
    assert [p["id"] for p in r["plans"]] == ["pilot", "national", "sovereign"]
    assert len(r["modules"]) == 12
    pilot = r["plans"][0]
    assert pilot["module_slots"] == 1 and set(pilot["module_choices"]) == {"health", "education", "infrastructure", "defense"}
    assert r["plans"][2]["price"] is None


def test_pilot_signup_rules(client):
    bad = dict(name="Ada Obi", email="p1@ngo.ng", password=PW, company="Civic Lab", plan="pilot", modules=["health", "education"], accept_terms=True)
    assert client.post("/api/auth/signup", json=bad).status_code == 422          # exactly one sector
    bad.update(modules=["legislative"])
    assert client.post("/api/auth/signup", json=bad).status_code == 422          # arms are not pilot choices
    h = signup(client, "owner@pilot.ng", plan="pilot", modules=["education"])
    me = client.get("/api/auth/me").json()
    assert me["org"]["modules"] == ["executive", "education"] and me["org"]["status"] == "trialing"
    assert client.get("/api/c/legislative/bills").status_code == 403
    assert client.get("/api/c/education").status_code == 200
    # one jurisdiction only
    assert client.post("/api/c/jurisdictions", json={"code": "LA", "name": "Lagos"}, headers=h).status_code == 200
    assert client.post("/api/c/jurisdictions", json={"code": "KN", "name": "Kano"}, headers=h).status_code == 402


def test_national_and_sovereign_modules(client):
    signup(client, "o@national.ng", plan="national")
    mods = client.get("/api/auth/me").json()["org"]["modules"]
    assert {"executive", "legislative", "judicial", "grievances", "whistleblower", "open_data"} <= set(mods) and "governance" not in mods
    signup(client, "o@sovereign.ng", plan="sovereign")
    assert "governance" in client.get("/api/auth/me").json()["org"]["modules"]


def test_csrf_and_roles_and_isolation(client):
    h1 = signup(client, "a@iso1.ng")
    assert client.post("/api/c/executive/detect").status_code == 403                    # no CSRF header
    assert client.post("/api/c/executive/detect", headers=h1).status_code == 200
    client.post("/api/c/agencies", json={"code": "MOH", "name": "Ministry of Health", "sector": "health"}, headers=h1)
    inv = client.post("/api/org/invites", json={"email": "v@iso1.ng", "role": "viewer"}, headers=h1).json()
    signup(client, "b@iso2.ng")
    assert client.get("/api/c/structure").json()["agencies"] == []                        # other tenant sees nothing
    client.cookies.clear()
    assert client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Vee", "password": PW}).status_code == 200
    hv = {"x-csrf-token": client.cookies.get("ogp_csrf")}
    assert len(client.get("/api/c/structure").json()["agencies"]) == 1
    assert client.post("/api/c/executive/detect", headers=hv).status_code == 403           # viewer is read-only
    assert client.post("/api/org/api-keys", json={"name": "x"}, headers=hv).status_code == 403


def test_investigator_role_is_narrow(client):
    h = signup(client, "own@inv.ng")
    inv = client.post("/api/org/invites", json={"email": "i@inv.ng", "role": "investigator"}, headers=h).json()
    client.cookies.clear()
    client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Ivy", "password": PW})
    assert client.get("/api/c/executive/budget").status_code == 403
    assert client.get("/api/c/whistle/reports").status_code == 200


def test_api_key_scoping(client):
    h = signup(client, "dev@keys.ng")
    key = client.post("/api/org/api-keys", json={"name": "newsroom", "scopes": ["executive", "write"]}, headers=h).json()["key"]
    assert key.startswith("ogp_")
    client.cookies.clear()
    assert client.get("/api/c/executive/budget", headers={"X-API-Key": key}).status_code == 200
    assert client.get("/api/c/legislative/bills", headers={"X-API-Key": key}).status_code == 403
    assert client.get("/api/c/executive/budget", headers={"X-API-Key": "ogp_nope"}).status_code == 401


def test_manual_invoice_then_mark_paid(client):
    h = signup(client, "own@bill.ng", plan="pilot", modules=["health"])
    r = client.post("/api/org/billing/checkout", json={"plan": "national", "modules": [], "interval": "month"}, headers=h).json()
    assert r["mode"] == "invoice" and r["invoice"]["amount_minor"] == 1_200_000_000
    oid = client.get("/api/auth/me").json()["org"]["id"]
    client.cookies.clear()
    client.post("/api/auth/signup", json=dict(name="Staff", email="staff@dataforge.test", password=PW, company="DataForge", plan="pilot", modules=["health"], accept_terms=True))
    hs = {"x-csrf-token": client.cookies.get("ogp_csrf")}
    target = next(i for i in client.get("/api/admin/invoices?status=open").json() if i["org_id"] == oid)
    assert client.post(f"/api/admin/invoices/{target['id']}/mark-paid", headers=hs).status_code == 200
    login(client, "own@bill.ng")
    org = client.get("/api/auth/me").json()["org"]
    assert org["plan"] == "national" and org["status"] == "active" and "judicial" in org["modules"]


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


def test_branding_white_label_gate(client):
    h = signup(client, "brand@national.ng")
    assert client.patch("/api/c/branding", json={"brand_name": "Lagos Open Gov", "brand_color": "#123456"}, headers=h).status_code == 200
    assert client.patch("/api/c/branding", json={"logo_url": "https://x/logo.svg"}, headers=h).status_code == 403
    signup(client, "brand@sovereign.ng", plan="sovereign")
    h2 = {"x-csrf-token": client.cookies.get("ogp_csrf")}
    assert client.patch("/api/c/branding", json={"logo_url": "https://x/logo.svg", "custom_domain": "open.lagos.gov.ng"}, headers=h2).status_code == 200
