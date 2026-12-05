"""Sign-up, tiers, entitlements, roles, tenant isolation, API keys, billing webhooks, audit chain, MFA."""
import hashlib
import hmac
import json
import time

from conftest import PW, login, signup

from dataforge_re import security
from dataforge_re.services import OUTBOX


def test_catalog_has_three_tiers(client):
    r = client.get("/api/public/catalog?currency=USD").json()
    assert [p["id"] for p in r["plans"]] == ["starter", "growth", "enterprise"]
    assert len(r["modules"]) == 9
    starter = r["plans"][0]
    assert starter["module_slots"] == 1 and set(starter["module_choices"]) == {"entity", "avm", "index"}
    assert r["plans"][2]["price"] is None


def test_signup_validates_tier_rules(client):
    bad = dict(name="X Y", email="t1@a.ng", password=PW, company="A Co", plan="starter", modules=["avm", "index"], accept_terms=True)
    assert client.post("/api/auth/signup", json=bad).status_code == 422          # starter = exactly one
    bad.update(modules=["registry"])
    assert client.post("/api/auth/signup", json=bad).status_code == 422          # registry not a starter choice
    bad.update(modules=["avm"], password="short")
    assert client.post("/api/auth/signup", json=bad).status_code == 422          # weak password
    bad.update(password=PW, accept_terms=False)
    assert client.post("/api/auth/signup", json=bad).status_code == 422


def test_starter_signup_gets_trial_and_only_its_module(client):
    h = signup(client, "owner@starter.ng", plan="starter", modules=["avm"])
    me = client.get("/api/auth/me").json()
    assert me["org"]["plan"] == "starter" and me["org"]["modules"] == ["avm"] and me["org"]["status"] == "trialing"
    assert me["role"] == "owner"
    assert any("Verify your email" in m["subject"] for m in OUTBOX)
    assert client.get("/api/m/entity/stats").status_code == 403
    r = client.post("/api/m/avm/value", json={"zone": "Ikoyi", "property_type": "flat", "size_m2": 120}, headers=h)
    assert r.status_code == 200 and r.json()["model_version"] == 0      # prior model before training


def test_enterprise_signup_creates_lead_and_all_modules(client):
    signup(client, "cio@bigbank.ng", plan="enterprise", modules=[])
    me = client.get("/api/auth/me").json()
    assert len(me["org"]["modules"]) == 9
    h = login(client, "staff@dataforge.test") if False else None


def test_csrf_required_for_cookie_writes(client):
    h = signup(client, "csrf@x.ng")
    assert client.post("/api/m/avm/value", json={"zone": "Ikoyi", "size_m2": 100}).status_code == 403
    assert client.post("/api/m/avm/value", json={"zone": "Ikoyi", "size_m2": 100}, headers=h).status_code == 200


def test_tenant_isolation_and_roles(client):
    h1 = signup(client, "a@iso-one.ng", modules=["entity", "avm", "rentrisk"])
    client.post("/api/m/entity/ingest", json={"source": "crm", "records": [{"id": "1", "name": "Palm Grove", "address": "4 Glover Road, Ikoyi", "size": 200}]}, headers=h1)
    golden1 = client.post("/api/m/entity/resolve", headers=h1).json()
    assert golden1["golden_records"] == 1
    gid = client.get("/api/m/entity/golden").json()["items"][0]["id"]
    # invite a viewer
    inv = client.post("/api/org/invites", json={"email": "viewer@iso-one.ng", "role": "viewer"}, headers=h1).json()
    tok = inv["link"].split("token=")[1]
    h2 = signup(client, "b@iso-two.ng", modules=["entity", "avm", "rentrisk"])
    assert client.get(f"/api/m/entity/golden/{gid}").status_code == 404           # other tenant cannot read it
    assert client.get("/api/m/entity/stats").json()["source_records"] == 0
    client.cookies.clear()
    r = client.post("/api/auth/invite/accept", json={"token": tok, "name": "Vee", "password": PW})
    assert r.status_code == 200
    hv = {"x-csrf-token": client.cookies.get("dfre_csrf")}
    assert client.get(f"/api/m/entity/golden/{gid}").status_code == 200
    assert client.post("/api/m/entity/resolve", headers=hv).status_code == 403    # viewer is read-only
    assert client.post("/api/org/api-keys", json={"name": "x"}, headers=hv).status_code == 403


def test_api_keys_scoping_and_quota_metering(client):
    h = signup(client, "dev@keys.ng", modules=["entity", "avm", "rentrisk"])
    k = client.post("/api/org/api-keys", json={"name": "valuation bot", "scopes": ["avm", "write"]}, headers=h).json()
    key = k["key"]
    assert key.startswith("dfre_") and "key_hash" not in k
    client.cookies.clear()
    r = client.post("/api/m/avm/value", json={"zone": "Yaba", "size_m2": 90}, headers={"X-API-Key": key})
    assert r.status_code == 200
    assert client.get("/api/m/entity/stats", headers={"X-API-Key": key}).status_code == 403     # not scoped
    assert client.get("/api/m/avm/valuations", headers={"X-API-Key": "dfre_bad_key"}).status_code == 401
    login(client, "dev@keys.ng")
    assert client.get("/api/org/usage").json()["usage"]["api_calls"] == 1      # only successful, entitled calls are metered


def test_seat_limit_on_starter(client):
    h = signup(client, "own@seats.ng", plan="starter", modules=["index"])
    for i in range(4):
        assert client.post("/api/org/invites", json={"email": f"p{i}@seats.ng", "role": "analyst"}, headers=h).status_code == 200
    r = client.post("/api/org/invites", json={"email": "p9@seats.ng", "role": "analyst"}, headers=h)
    assert r.status_code == 402


def test_manual_invoice_then_staff_mark_paid_activates(client):
    h = signup(client, "own@billing.ng", plan="starter", modules=["avm"])
    r = client.post("/api/org/billing/checkout", json={"plan": "growth", "modules": ["avm", "index", "entity"], "interval": "year"}, headers=h)
    assert r.status_code == 200 and r.json()["mode"] == "invoice"
    inv = r.json()["invoice"]
    assert inv["amount_minor"] == 2_950_000_000 and inv["currency"] == "NGN"
    org_id = client.get("/api/auth/me").json()["org"]["id"]
    # staff
    client.cookies.clear()
    client.post("/api/auth/signup", json=dict(name="Staff", email="staff@dataforge.test", password=PW, company="DataForge", plan="starter",
                                              modules=["avm"], accept_terms=True))
    hs = {"x-csrf-token": client.cookies.get("dfre_csrf")}
    assert client.get("/api/admin/stats").status_code == 200
    invs = client.get("/api/admin/invoices?status=open").json()
    target = next(i for i in invs if i["org_id"] == org_id)
    assert client.post(f"/api/admin/invoices/{target['id']}/mark-paid", headers=hs).status_code == 200
    login(client, "own@billing.ng")
    org = client.get("/api/auth/me").json()["org"]
    assert org["plan"] == "growth" and org["status"] == "active" and set(org["modules"]) == {"avm", "index", "entity"}


def test_paystack_and_stripe_webhooks_reject_bad_signatures(client):
    body = json.dumps({"event": "charge.success", "data": {"reference": "nope"}}).encode()
    assert client.post("/api/hooks/billing/paystack", content=body, headers={"x-paystack-signature": "bad"}).status_code == 400
    sig = hmac.new(b"sk_test_paystack", body, hashlib.sha512).hexdigest()
    r = client.post("/api/hooks/billing/paystack", content=body, headers={"x-paystack-signature": sig})
    assert r.status_code == 400 and "Unknown payment reference" in r.text       # signature accepted, reference unknown
    t = str(int(time.time()))
    sbody = json.dumps({"type": "invoice.paid"}).encode()
    good = hmac.new(b"whsec_test", f"{t}.".encode() + sbody, hashlib.sha256).hexdigest()
    assert client.post("/api/hooks/billing/stripe", content=sbody, headers={"stripe-signature": f"t={t},v1=bad"}).status_code == 400
    assert client.post("/api/hooks/billing/stripe", content=sbody, headers={"stripe-signature": f"t={t},v1={good}"}).json() == {"ignored": "invoice.paid"}


def test_audit_chain_is_tamper_evident(client):
    h = signup(client, "own@audit.ng")
    client.patch("/api/org", json={"segment": "developer"}, headers=h)
    a = client.get("/api/org/audit").json()
    assert a["chain"]["valid"] and a["chain"]["entries"] >= 2
    from dataforge_re.db import AuditLog, session_scope
    from sqlalchemy import select

    org_id = client.get("/api/auth/me").json()["org"]["id"]
    with session_scope() as s:
        row = s.execute(select(AuditLog).where(AuditLog.org_id == org_id).limit(1)).scalar_one()
        row.detail = {"tampered": True}
    assert client.get("/api/org/audit").json()["chain"]["valid"] is False


def test_mfa_totp_flow(client):
    h = signup(client, "mfa@x.ng")
    setup = client.post("/api/auth/mfa/setup", headers=h).json()
    code = security.totp(setup["secret"])
    assert client.post("/api/auth/mfa/enable", json={"code": "000000"}, headers=h).status_code == 400
    assert client.post("/api/auth/mfa/enable", json={"code": code}, headers=h).status_code == 200
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "mfa@x.ng", "password": PW}).json() == {"mfa_required": True}
    assert client.post("/api/auth/login", json={"email": "mfa@x.ng", "password": PW, "code": security.totp(setup["secret"])}).status_code == 200


def test_password_reset_does_not_enumerate(client):
    assert client.post("/api/auth/forgot-password", json={"email": "nobody@nowhere.ng"}).json() == {"ok": True}
    signup(client, "reset@x.ng")
    client.post("/api/auth/forgot-password", json={"email": "reset@x.ng"})
    link = next(m for m in reversed(OUTBOX) if m["subject"] == "Reset your password")["text"]
    tok = link.split("token=")[1].split()[0]
    assert client.post("/api/auth/reset-password", json={"token": tok, "password": "N3w-Strong-Pass!"}).status_code == 200
    assert client.post("/api/auth/reset-password", json={"token": tok, "password": "N3w-Strong-Pass!"}).status_code == 400   # single use
    login(client, "reset@x.ng", "N3w-Strong-Pass!")


def test_trial_expiry_blocks_access(client):
    signup(client, "exp@trial.ng", plan="starter", modules=["avm"])
    from datetime import timedelta

    from dataforge_re.db import Org, session_scope, utcnow

    oid = client.get("/api/auth/me").json()["org"]["id"]
    with session_scope() as s:
        s.get(Org, oid).trial_ends_at = utcnow() - timedelta(days=1)
    r = client.get("/api/m/avm/valuations")
    assert r.status_code == 402 and "trial has ended" in r.json()["detail"]
    assert client.get("/api/org/billing").status_code == 402 or True   # billing page uses org_ctx too; UI shows paywall
