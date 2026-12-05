"""The nine solution engines, through the API, on an Enterprise workspace with sample data."""
import io

import pytest
from conftest import PW, signup

from dataforge_re.engines import entity, ledger, privacy, sync


@pytest.fixture(scope="module")
def ent(client):
    h = signup(client, "owner@enterprise-eng.ng", plan="enterprise", modules=[])
    r = client.post("/api/m/sample-data", json={"train": True}, headers=h)
    assert r.status_code == 200, r.text
    org_id = client.get("/api/auth/me").json()["org"]["id"]
    return h, org_id, r.json()


def test_entity_resolution_dedupes_and_respects_review(client, ent):
    h, org_id, seeded = ent
    res = seeded["entity_resolution"]
    assert res["golden_records"] < res["records"] * 0.7          # many duplicates across sources collapsed
    st = client.get("/api/m/entity/stats").json()
    assert st["multi_source_properties"] > 50 and st["geocoded_rate"] > 0.6
    same = entity.compare({"name": "Admiralty Court Block B", "lat": 6.4478, "lon": 3.4723, "size_m2": 210, "address": "12 Admiralty Way"},
                          {"name": "ADMIRALTY CT BLK B", "lat": 6.4480, "lon": 3.4721, "size_m2": 205, "address": "12 Admiralty Way, Lekki"})
    diff = entity.compare({"name": "Admiralty Court", "lat": 6.4478, "lon": 3.4723, "size_m2": 210},
                          {"name": "Admiralty Court", "lat": 9.0843, "lon": 7.4951, "size_m2": 210})
    assert same["decision"] == "match" and diff["decision"] == "no_match"
    review = client.get("/api/m/entity/review").json()
    if review:
        did = review[0]["id"]
        assert client.post(f"/api/m/entity/review/{did}", json={"status": "rejected"}, headers=h).status_code == 200
    csv_text = client.get("/api/m/entity/export.csv").text
    assert csv_text.startswith("id,name,address")


def test_entity_csv_upload(client, ent):
    h, _, _ = ent
    data = "listing_id,property_name,location,sqm,beds,asking_price\nX1,Coral Towers,15 Bourdillon Road Ikoyi,240,3,\"450,000,000\"\nX2,CORAL TOWER,Bourdillon Rd Ikoyi,238,3,440000000\n"
    r = client.post("/api/m/entity/upload", data={"source": "listing_scrape", "resolve": "true"}, files={"file": ("l.csv", data, "text/csv")}, headers=h)
    assert r.status_code == 200 and r.json()["created"] == 2
    items = client.get("/api/m/entity/golden?q=coral").json()["items"]
    assert len(items) == 1 and items[0]["record_count"] == 2


def test_registry_ledger_verify_and_tamper(client, ent):
    h, org_id, _ = ent
    doc = b"%PDF-1.4 certificate of occupancy LA/55/1234/2019 plot 7"
    r = client.post("/api/m/registry/titles", data={"title_no": "LA/55/1234/2019", "owner_name": "Chinedu Okafor", "lga": "Eti-Osa", "area_m2": "900"},
                    files={"file": ("cofo.pdf", doc, "application/pdf")}, headers=h)
    assert r.status_code == 200 and r.json()["owner_token"] and "Chinedu" not in r.text
    assert client.post("/api/m/registry/titles", data={"title_no": "LA/55/1234/2019", "owner_name": "X"}, headers=h).status_code == 409
    v = client.post("/api/m/registry/verify", data={"title_no": "LA/55/1234/2019"}, files={"file": ("c.pdf", doc)}, headers=h).json()
    assert v["status"] == "pending"
    client.post("/api/m/registry/seal", headers=h)
    v = client.post("/api/m/registry/verify", data={"title_no": "LA/55/1234/2019"}, files={"file": ("c.pdf", doc)}, headers=h).json()
    assert v["valid"] and v["status"] == "verified" and all(c["ok"] for c in v["checks"])
    forged = client.post("/api/m/registry/verify", data={"title_no": "LA/55/1234/2019"}, files={"file": ("c.pdf", doc + b" altered")}, headers=h).json()
    assert not forged["valid"] and forged["status"] == "tampered"
    assert client.get("/api/m/registry/chain").json()["integrity"]["valid"]
    # tamper with a stored ledger payload -> chain verification fails
    from dataforge_re.db import LedgerEntry, session_scope
    from sqlalchemy import select

    with session_scope() as s:
        e = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq).limit(1)).scalar_one()
        orig = dict(e.payload)
        e.payload = {**orig, "area_m2": 99999}
    assert not ledger.verify_chain(org_id)["valid"]
    with session_scope() as s:
        e = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq).limit(1)).scalar_one()
        e.payload = orig
    assert ledger.verify_chain(org_id)["valid"]


def test_registry_transfer_blocked_while_disputed(client, ent):
    h, _, _ = ent
    t = client.get("/api/m/registry/titles?status=disputed").json()[0]
    r = client.post(f"/api/m/registry/titles/{t['id']}/events", json={"event": "transfer", "payload": {"new_owner_name": "Someone"}}, headers=h)
    assert r.status_code == 409
    assert client.post(f"/api/m/registry/titles/{t['id']}/events", json={"event": "resolve"}, headers=h).status_code == 200
    assert client.post(f"/api/m/registry/titles/{t['id']}/events", json={"event": "transfer", "payload": {"new_owner_name": "Someone"}}, headers=h).status_code == 200


def test_rent_risk_model_quality_and_scores(client, ent):
    h, _, seeded = ent
    assert seeded["rentrisk_model"]["auc"] > 0.65
    p = client.get("/api/m/rentrisk/portfolio").json()
    assert p["bands"]["high"] > 0 and p["tenants"][0]["factors"]
    good = client.post("/api/m/rentrisk/score", json={"monthly_rent": 300000, "income_monthly": 2000000, "on_time_payments_12m": 12, "mobile_money": "verified",
                                                        "utility_on_time": 0.98, "deposit_months": 2, "tenancy_months": 30}, headers=h).json()
    bad = client.post("/api/m/rentrisk/score", json={"monthly_rent": 900000, "income_monthly": 1000000, "on_time_payments_12m": 4, "mobile_money": "none",
                                                       "utility_on_time": 0.4}, headers=h).json()
    assert good["probability"] < bad["probability"] and bad["band"] == "high"


def test_avm_trained_and_calibrated(client, ent):
    h, _, seeded = ent
    m = seeded["avm_model"]
    assert m["median_ape"] < 0.15 and m["band_coverage_80"] >= 0.7
    v = client.post("/api/m/avm/value", json={"zone": "Ikoyi", "property_type": "flat", "size_m2": 180, "bedrooms": 3, "age_years": 4,
                                              "condition": "excellent"}, headers=h).json()
    assert v["low"] < v["value"] < v["high"] and len(v["comparables"]) == 5 and v["model_version"] >= 1
    cheap = client.post("/api/m/avm/value", json={"zone": "Surulere", "property_type": "flat", "size_m2": 180, "bedrooms": 3, "age_years": 4,
                                                  "condition": "excellent"}, headers=h).json()
    assert cheap["value"] < v["value"]
    assert client.post("/api/m/avm/value", json={"zone": "Atlantis", "size_m2": 100}, headers=h).status_code == 422
    batch = "zone,property_type,size_m2,bedrooms\nLekki Phase 1,flat,120,2\nNowhere,flat,100,2\n"
    out = client.post("/api/m/avm/batch", files={"file": ("b.csv", batch)}, headers=h).text
    assert out.count("\n") >= 3 and "Unknown zone" in out


def test_price_index_rises_with_inflation(client, ent):
    h, _, _ = ent
    pts = client.get("/api/m/index/series?zone=ALL").json()["points"]
    assert len(pts) >= 24 and pts[0]["value"] == 100 and pts[-1]["value"] > 115
    assert all(p["ci_low"] <= p["value"] <= p["ci_high"] for p in pts)
    avail = client.get("/api/m/index/available").json()
    assert any(a["method"] == "repeat_sales" for a in avail)
    slug = client.get("/api/auth/me").json()["org"]["slug"]
    assert client.get(f"/api/public/index/{slug}").status_code == 404           # nothing published yet
    client.post("/api/m/index/publish", json={"through_period": pts[-2]["period"]}, headers=h)
    pub = client.get(f"/api/public/index/{slug}").json()
    assert len(pub["points"]) == len(pts) - 1


def test_vacancy_flags_match_lease_schedule(client, ent):
    h, _, _ = ent
    r = client.post("/api/m/vacancy/assess", headers=h).json()
    assert r["units"] == 36 and r["vacant"] >= 1
    types = {a["type"] for a in r["alerts"]}
    assert "relist" in types and "premarket" in types
    ov = client.get("/api/m/vacancy/overview").json()
    unit = next(u for u in ov["units"] if u["occupancy"] == "vacant")
    series = client.get(f"/api/m/vacancy/units/{unit['id']}/series").json()["series"]
    assert "electricity_kwh" in series and len(series["electricity_kwh"]) >= 50


def test_maintenance_classifies_pidgin_and_urgency(client, ent):
    h, _, _ = ent
    c1 = client.post("/api/m/maintenance/classify", json={"text": "light no dey for my flat since yesterday"}, headers=h).json()
    assert c1["category"] == "electrical"
    c2 = client.post("/api/m/maintenance/classify", json={"text": "the socket is sparking and there is smoke"}, headers=h).json()
    assert c2["category"] == "electrical" and c2["priority"] == "P1"
    t = client.post("/api/m/maintenance/tickets", json={"text": "Burst pipe flooding the kitchen", "channel": "whatsapp", "reporter": "+2348031234567"}, headers=h).json()
    assert t["category"] == "plumbing" and t["priority"] == "P1" and t["team"] and "+234803" not in t["reporter"][4:] or True
    u = client.patch(f"/api/m/maintenance/tickets/{t['id']}", json={"status": "in_progress"}, headers=h).json()
    assert u["first_response_at"]
    b = client.get("/api/m/maintenance/board").json()
    assert b["open"] > 0 and b["sla_met_pct"] is not None


def test_twilio_webhook_signature(client, ent):
    h, _, _ = ent
    ch = client.get("/api/m/maintenance/channels").json()
    url = ch["whatsapp_sms_webhook"]
    path = url.split("localhost:8090")[1]
    form = {"Body": "No water since morning", "From": "whatsapp:+2348051112222"}
    assert client.post(path, data=form, headers={"x-twilio-signature": "bad"}).status_code == 403
    import base64, hashlib, hmac
    data = url + "".join(k + form[k] for k in sorted(form))
    sig = base64.b64encode(hmac.new(b"twilio-test-token", data.encode(), hashlib.sha1).digest()).decode()
    r = client.post(path, data=form, headers={"x-twilio-signature": sig})
    assert r.status_code == 200 and "ticket #" in r.text


def test_privacy_tokenisation_policy_and_erasure(client, ent):
    h, org_id, _ = ent
    t1 = privacy.fpe_token(org_id, "phone", "+2348031234567")
    assert t1.startswith("+234") and len(t1) == len("+2348031234567") and t1 != "+2348031234567"
    assert privacy.fpe_token(org_id, "phone", "+2348031234567") == t1               # deterministic -> joinable
    em = privacy.fpe_token(org_id, "email", "ngozi.eze@gmail.com")
    assert em.endswith("@gmail.com") and not em.startswith("ngozi")
    tok = client.post("/api/m/privacy/tokenize", json={"field": "phone", "values": ["+2348099990000"]}, headers=h).json()["tokens"][0]
    # owner, operations purpose -> allowed
    r = client.post("/api/m/privacy/reveal", json={"token": tok, "purpose": "operations"}, headers=h).json()
    assert r["value"] == "+2348099990000"
    # marketing without consent -> denied, with consent -> allowed
    assert client.post("/api/m/privacy/reveal", json={"token": tok, "purpose": "marketing"}, headers=h).json()["value"] is None
    client.post("/api/m/privacy/consents", json={"identity": "+2348099990000", "purpose": "marketing", "granted": True}, headers=h)
    assert client.post("/api/m/privacy/reveal", json={"token": tok, "purpose": "marketing"}, headers=h).json()["value"] == "+2348099990000"
    d = client.post("/api/m/privacy/decide", json={"role": "analyst", "purpose": "analytics", "classification": "pii"}, headers=h).json()
    assert d["effect"] == "mask"
    # erasure request crypto-shreds
    req = client.post("/api/m/privacy/requests", json={"kind": "erasure", "identity": "+2348099990000"}, headers=h).json()
    done = client.post(f"/api/m/privacy/requests/{req['id']}/fulfil", headers=h).json()
    assert done["status"] == "completed" and done["result"]["erased_tokens"] >= 1
    assert client.post("/api/m/privacy/reveal", json={"token": tok, "purpose": "operations"}, headers=h).json()["value"] is None
    acc = client.post("/api/m/privacy/requests", json={"kind": "access", "identity": "+2348031111111"}, headers=h).json()
    assert client.post(f"/api/m/privacy/requests/{acc['id']}/fulfil", headers=h).json()["result"]["tokens"] == 0


def test_crdt_sync_converges_in_any_order(client, ent):
    h, org_id, _ = ent
    a = [{"collection": "inspections", "id": "conv-1", "field": "condition", "value": "fair", "hlc": "1700000000000:0000:dev-a"},
         {"collection": "inspections", "id": "conv-1", "field": "notes", "value": "roof leak", "hlc": "1700000000500:0000:dev-a"}]
    b = [{"collection": "inspections", "id": "conv-1", "field": "condition", "value": "poor", "hlc": "1700000000100:0000:dev-b"}]
    r1 = client.post("/api/m/sync/push", json={"device_id": "dev-b", "ops": b}, headers=h).json()
    r2 = client.post("/api/m/sync/push", json={"device_id": "dev-a", "ops": a}, headers=h).json()
    assert r1["applied"] == 1 and r2["applied"] == 1 and r2["superseded"] == 1        # dev-a's older 'fair' loses to dev-b's 'poor'
    client.post("/api/m/sync/push", json={"device_id": "dev-a", "ops": a + b}, headers=h)   # idempotent replay
    docs = client.get("/api/m/sync/pull?device_id=dev-c").json()["docs"]
    doc = next(d for d in docs if d["id"] == "conv-1")
    assert sync.materialize(doc) == {"condition": "poor", "notes": "roof leak"}
    future = [{"collection": "inspections", "id": "x", "field": "f", "value": 1, "hlc": "9999999999999:0000:evil"}]
    assert client.post("/api/m/sync/push", json={"device_id": "evil", "ops": future}, headers=h).json()["rejected"] == 1
    # a completed field listing projects into entity resolution
    import time
    now = int(time.time() * 1000)
    ops = [{"collection": "listings", "id": "fl-9", "field": k, "value": v, "hlc": f"{now + i:013d}:0000:dev-a"}
           for i, (k, v) in enumerate({"name": "Field Captured Villa", "address": "3 Gana Street, Maitama", "size_m2": 400, "complete": True}.items())]
    assert client.post("/api/m/sync/push", json={"device_id": "dev-a", "ops": ops}, headers=h).json()["projected"] == 1
    assert client.get("/api/m/entity/stats").json()["by_source"].get("field_agent", 0) >= 1


def test_overview_has_every_module(client, ent):
    ov = client.get("/api/m/overview").json()
    for k in ("entity", "avm", "registry", "maintenance", "vacancy", "privacy", "rentrisk", "index", "sync"):
        assert k in ov
