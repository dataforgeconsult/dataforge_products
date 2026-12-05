"""Module behaviour: CRDT sync and falsification flags, retailer resolution, counterfeit registry and alerts, cash matching and
webhooks, data mesh, promotion models, Scope 3 calculation, stockout prediction, sample data."""
import hashlib
import hmac
import io
import json
import math
import random
import time
from datetime import datetime, timedelta, timezone

from conftest import PW, signup

from trade_intel.db import Batch, Org, session_scope
from trade_intel.engines import common

NOW_MS = lambda: int(time.time() * 1000)  # noqa: E731


def _hlc(ms, ctr=0, node="dev"):
    return f"{ms:013d}:{ctr:04d}:{node}"


def _ws(client, email, plan="global"):
    h = signup(client, email, plan=plan)
    with session_scope() as s:
        o = s.query(Org).filter(Org.slug == client.get("/api/auth/me").json()["org"]["slug"]).one()
        o.status = "active"                              # sales-led plans are activated by DataForge; tests skip that step
        oid, slug = o.id, o.slug
    return h, oid, slug


def _csv(rows):
    keys = list(rows[0].keys())
    return "\n".join([",".join(keys)] + [",".join(str(r[k]) for k in keys) for r in rows]).encode()


def _agent_login(client, h, email, code="AG-1", region_id=None):
    client.post("/api/c/agents", json={"code": code, "name": email.split("@")[0], "email": email, "region_id": region_id}, headers=h)
    inv = client.post("/api/org/invites", json={"email": email, "role": "agent"}, headers=h).json()
    client.cookies.clear()
    client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Agent", "password": PW})
    return {"x-csrf-token": client.cookies.get("tih_csrf")}


def _capture_ops(doc, fields, ms, node="dev"):
    return [{"collection": "captures", "id": doc, "field": k, "value": v, "hlc": _hlc(ms, i, node)} for i, (k, v) in enumerate(fields.items())]


# ------------------------------------------------------------------ F1
def test_crdt_sync_converges_and_is_owner_scoped(client):
    h, oid, slug = _ws(client, "own@sync.ng", plan="field")
    ha = _agent_login(client, h, "a1@sync.ng", "AG-1")
    base = NOW_MS() - 60_000
    # device B's later edit arrives first, device A's earlier edit arrives second: B's value must win either way
    later = [{"collection": "captures", "id": "doc-1", "field": "note", "value": "from B", "hlc": _hlc(base + 5000, 0, "B")}]
    earlier = [{"collection": "captures", "id": "doc-1", "field": "note", "value": "from A", "hlc": _hlc(base, 0, "A")}]
    r1 = client.post("/api/c/field/sync/push", json={"device_id": "dev-B", "ops": later}, headers=ha).json()
    r2 = client.post("/api/c/field/sync/push", json={"device_id": "dev-A", "ops": earlier}, headers=ha).json()
    assert r1["applied"] == 1 and r2["superseded"] == 1
    again = client.post("/api/c/field/sync/push", json={"device_id": "dev-B", "ops": later}, headers=ha).json()
    assert again["applied"] == 0                                     # idempotent
    doc = client.get("/api/c/field/sync/pull?device_id=dev-A").json()["docs"][0]
    assert doc["fields"]["note"]["v"] == "from B"
    future = [{"collection": "captures", "id": "doc-2", "field": "note", "value": "x", "hlc": _hlc(NOW_MS() + 3_600_000)}]
    assert client.post("/api/c/field/sync/push", json={"device_id": "dev-A", "ops": future}, headers=ha).json()["rejected"] == 1
    bad_field = [{"collection": "captures", "id": "doc-3", "field": "agent_id", "value": "someone", "hlc": _hlc(base)}]
    assert client.post("/api/c/field/sync/push", json={"device_id": "dev-A", "ops": bad_field}, headers=ha).json()["rejected"] == 1
    # a second agent can neither see nor overwrite the first agent's capture
    client.cookies.clear()
    from conftest import login
    h = login(client, "own@sync.ng")
    hb = _agent_login(client, h, "a2@sync.ng", "AG-2")
    assert client.get("/api/c/field/sync/pull?device_id=dev-C").json()["docs"] == []
    steal = [{"collection": "captures", "id": "doc-1", "field": "note", "value": "hijack", "hlc": _hlc(NOW_MS())}]
    assert client.post("/api/c/field/sync/push", json={"device_id": "dev-C", "ops": steal}, headers=hb).json()["rejected"] == 1


def test_submitted_capture_is_projected_and_flagged(client):
    h, oid, slug = _ws(client, "own@flags.ng", plan="field")
    reg = client.post("/api/c/regions", json={"code": "LAG", "name": "Lagos", "lat": 6.5, "lon": 3.35, "radius_km": 40}, headers=h).json()
    ha = _agent_login(client, h, "f1@flags.ng", "AG-1", reg["id"])
    t = datetime.now(timezone.utc).replace(hour=10, minute=0) - timedelta(days=1)
    base = NOW_MS() - 120_000
    caps = [("c1", "Iya Basira Stores", 6.6018, 3.3515, t, "p1"),
            ("c2", "Mama Joy Provisions", 6.6018, 3.3515, t + timedelta(minutes=30), "p2"),          # same exact spot, other outlet
            ("c3", "Bodija Wholesale", 7.43, 3.91, t + timedelta(minutes=50), "p1")]                 # Ibadan 20 min later, reused photo
    for i, (doc, name, lat, lon, at, photo) in enumerate(caps):
        fields = {"kind": "order", "retailer_name": name, "lat": lat, "lon": lon, "accuracy_m": 8, "captured_at": at.isoformat(), "photo_hash": photo,
                  "lines": [{"sku": "X", "qty": 2, "price_minor": 100_00}], "submitted": True}
        r = client.post("/api/c/field/sync/push", json={"device_id": "dev-1", "ops": _capture_ops(doc, fields, base + i * 1000)}, headers=ha).json()
        assert r.get("projected") == 1, r
    status = client.get("/api/c/field/sync/pull?device_id=dev-1").json()["status"]
    assert status["c1"]["status"] == "ok"
    from conftest import login
    login(client, "own@flags.ng")
    feed = {c["client_id"]: c for c in client.get("/api/c/field/captures").json()}
    assert "copied_location" in {f["code"] for f in feed["c2"]["flags"]}
    codes3 = {f["code"] for f in feed["c3"]["flags"]}
    assert {"impossible_travel", "reused_photo", "off_territory"} <= codes3 and feed["c3"]["status"] == "flagged"
    assert feed["c1"]["total_minor"] == 200_00 and feed["c1"]["retailer_id"]


# ------------------------------------------------------------------ F2
def test_retailer_resolution_merges_spellings_and_keeps_codes(client):
    h, oid, slug = _ws(client, "own@ret.ng", plan="field")
    rows = [{"ref": "D1", "name": "Iya B. Stores (Oshodi)", "phone": "", "lat": 6.6015, "lon": 3.3519, "area": "Oshodi", "type": "shop"},
            {"ref": "D2", "name": "IYA BASIRA STORE", "phone": "08031232211", "lat": 6.6020, "lon": 3.3512, "area": "Oshodi", "type": "shop"},
            {"ref": "D3", "name": "Iya Basira Stores", "phone": "+2348031232211", "lat": 6.6018, "lon": 3.3515, "area": "Oshodi", "type": "shop"},
            {"ref": "D4", "name": "Mama Joy Provisions", "phone": "", "lat": 6.6100, "lon": 3.3600, "area": "Oshodi", "type": "kiosk"},
            {"ref": "D5", "name": "Iya Basira Stores", "phone": "", "lat": 7.3800, "lon": 3.9300, "area": "Ibadan", "type": "shop"}]
    r = client.post("/api/c/retailers/upload", data={"source": "distributor"}, files={"file": ("d.csv", _csv(rows), "text/csv")}, headers=h).json()
    assert r["loaded"] == 5
    res = client.post("/api/c/retailers/resolve", headers=h).json()
    assert res["retailers"] == 3                                    # Oshodi Iya Basira (x3), Mama Joy, the Ibadan namesake
    found = client.get("/api/c/retailers?q=basira").json()
    oshodi = next(x for x in found if x["area"] == "Oshodi")
    assert oshodi["sources"] == 3 and oshodi["phone"].endswith("2211") and "•••" in oshodi["phone"]
    code = oshodi["code"]
    client.post("/api/c/retailers/resolve", headers=h)
    assert any(x["code"] == code for x in client.get("/api/c/retailers?q=basira").json())     # stable across re-runs
    detail = client.get(f"/api/c/retailers/{oshodi['id']}").json()
    assert len(detail["records"]) == 3 and detail["trust"] > 0


# ------------------------------------------------------------------ F3
def test_registry_proofs_alerts_and_tamper(client):
    h, oid, slug = _ws(client, "own@cf.ng", plan="field")
    now = datetime.now(timezone.utc)
    rows = [{"code": f"NG-{i:05d}-A", "sku": "SKU1", "produced_at": (now - timedelta(days=30)).date().isoformat(),
             "expires_at": (now + timedelta(days=300) if i else now - timedelta(days=2)).date().isoformat(), "units": 3, "region": ""} for i in range(9)]
    reg = client.post("/api/c/counterfeit/registries", data={"name": "Q1", "plant": "Agbara"}, files={"file": ("b.csv", _csv(rows), "text/csv")}, headers=h).json()
    assert reg["count"] == 9 and len(reg["merkle_root"]) == 64
    v = client.get("/api/c/counterfeit/verify/NG-00004-A").json()
    assert v["verdict"] == "genuine" and v["proof_valid"] and common.merkle_verify(v["leaf"], v["proof"], v["merkle_root"])
    # same code in Lagos and Kano within an hour
    t = now - timedelta(minutes=50)
    a1 = client.post("/api/c/counterfeit/scans", json={"code": "NG-00005-A", "lat": 6.4541, "lon": 3.3947, "place": "Idumota", "scanned_at": t.isoformat()}, headers=h).json()
    a2 = client.post("/api/c/counterfeit/scans", json={"code": "NG-00005-A", "lat": 12.0022, "lon": 8.5920, "place": "Kurmi", "scanned_at": (t + timedelta(minutes=38)).isoformat()}, headers=h).json()
    assert a1["verdict"] == "genuine" and a2["verdict"] == "conflict" and a2["alert_id"]
    unknown = client.post("/api/c/counterfeit/scans", json={"code": "NG-99999-Z", "lat": 6.5, "lon": 3.3}, headers=h).json()
    assert unknown["verdict"] == "unknown"
    assert client.post("/api/c/counterfeit/scans", json={"code": "NG-00000-A", "lat": 6.5, "lon": 3.3}, headers=h).json()["verdict"] == "expired"
    alerts = client.get("/api/c/counterfeit/alerts?status=open").json()
    geo = next(a for a in alerts if a["kind"] == "geo_conflict")
    assert geo["detail"]["distance_km"] > 800 and geo["detail"]["minutes"] == 38
    assert client.post(f"/api/c/counterfeit/alerts/{geo['id']}", json={"status": "confirmed_fake", "note": "sample bought"}, headers=h).json()["status"] == "confirmed_fake"
    # shopper check is public and records a consumer scan
    client.cookies.clear()
    pub = client.get(f"/api/public/{slug}/verify?code=NG-00001-A").json()
    assert pub["verdict"] == "genuine" and "issued" in pub["message"]
    assert client.get(f"/api/public/{slug}/verify?code=NG-88888-Q").json()["verdict"] == "unknown"
    # editing a sealed code in the database is detected
    with session_scope() as s:
        b = s.query(Batch).filter(Batch.org_id == oid, Batch.code == "NG-00003-A").one()
        b.sku = "OTHER"
    assert client.get(f"/api/public/{slug}/verify?code=NG-00003-A").json()["verdict"] == "tampered"


# ------------------------------------------------------------------ F4
def test_cash_webhooks_and_matching(client):
    h, oid, slug = _ws(client, "own@cash.ng", plan="national")
    agent = client.post("/api/c/agents", json={"code": "AG-7", "name": "Seven", "wallets": [{"provider": "paga", "account": "08030000007"}]}, headers=h).json()
    secret = client.post("/api/c/cash/integrations/paga/secret", headers=h).json()["secret"]
    now = datetime.now(timezone.utc)

    def hook(payload, sig_secret=secret):
        raw = json.dumps(payload).encode()
        sig = hmac.new(sig_secret.encode(), raw, hashlib.sha512).hexdigest()
        return client.post(f"/api/hooks/money/{slug}/paga", content=raw, headers={"x-signature": sig, "content-type": "application/json"})

    assert hook({"reference": "P-1", "amount": 1000}, "wrong").status_code == 401
    assert hook({"reference": "P-1", "amount": 150000.00, "payerPhoneNumber": "+2348030000007", "transactionDate": (now - timedelta(hours=1)).isoformat()}).json()["received"] == 1
    assert hook({"reference": "P-1", "amount": 150000.00, "payerPhoneNumber": "+2348030000007"}).json()["duplicates"] == 1     # retried webhook
    hook({"reference": "P-2", "amount": 40000, "narration": "Remit AG-7 part 1", "transactionDate": (now - timedelta(hours=2)).isoformat()})
    hook({"reference": "P-3", "amount": 60000, "narration": "Remit AG-7 part 2", "transactionDate": (now - timedelta(hours=2, minutes=-10)).isoformat()})
    hook({"reference": "P-4", "amount": 87500, "payerPhoneNumber": "08030000007", "transactionDate": (now - timedelta(hours=3)).isoformat()})
    d = lambda amt, hrs, ref="": client.post("/api/c/cash/declarations", json={"agent_id": agent["id"], "amount_minor": amt, "channel": "paga", "reference": ref,  # noqa: E731
                                                                              "declared_at": (now - timedelta(hours=hrs)).isoformat()}, headers=h).json()
    d(150_000_00 + 100, 1.2)                        # within N200 of P-1
    d(100_000_00, 2)                                # P-2 + P-3 split
    d(100_000_00, 3)                                # P-4 is 12.5% short: variance
    d(50_000_00, 9)                                 # nothing arrived: missing settlement
    res = client.post("/api/c/cash/reconcile", headers=h).json()
    assert res["matched"] == 1 and res["split"] == 1 and res["variance"] == 1 and res["missing_settlement"] == 1
    led = {x["amount_minor"]: x for x in client.get("/api/c/cash/ledger").json() if x["declared_at"] > (now - timedelta(hours=3.5)).isoformat()}
    assert led[100_000_00]["method"] in ("split", "closest")
    exc = client.get("/api/c/cash/exceptions").json()
    miss = next(e for e in exc if e["status"] == "missing_settlement")
    assert client.post(f"/api/c/cash/exceptions/{miss['id']}/resolve", json={"resolution": "recovered", "note": "Cash collected in person"}, headers=h).status_code == 200


# ------------------------------------------------------------------ F5
def test_mesh_fx_mapping_certification_and_query(client):
    h, oid, slug = _ws(client, "own@mesh.ng", plan="national")
    prod = _csv([{"sku": "CW-900", "name": "Clearwave Detergent 900g", "brand": "Clearwave", "category": "Home", "pack": "900g", "price": 2350, "cost": 1500, "weight_kg": 1}])
    client.post("/api/c/products/upload", files={"file": ("p.csv", prod, "text/csv")}, headers=h)
    client.post("/api/c/mesh/fx", json={"currency": "GHS", "to_base": 100}, headers=h)
    dom = client.post("/api/c/mesh/domains", json={"name": "Ghana", "brand": "Accra Pantry", "source_system": "Oracle EBS", "currency": "GHS"}, headers=h).json()
    dp = client.post("/api/c/mesh/products", json={"domain_id": dom["id"], "slug": "gh_sales", "title": "Ghana sales"}, headers=h).json()
    rows = [{"date": "2026-11-0" + str(i), "sku": "APX-DET-0900", "name": "Clearwave Det. 900g", "market": "Ghana", "warehouse": "Tema", "revenue": 10, "cost": 6, "units": 1, "currency": "GHS"}
            for i in range(1, 6)] + [{"date": "2026-11-01", "sku": "APX-DET-0450", "name": "Clearwave Det. 450g", "market": "Ghana", "warehouse": "Tema", "revenue": 5, "cost": 3, "units": 1, "currency": "GHS"},
                                    {"date": "bad", "sku": "x", "name": "x", "market": "", "warehouse": "", "revenue": 1, "cost": 1, "units": 1, "currency": "GHS"}]
    r = client.post(f"/api/c/mesh/products/{dp['id']}/load", files={"file": ("s.csv", _csv(rows), "text/csv")}, headers=h).json()
    assert r["loaded"] == 6 and r["quality"]["rejected_rows"] == 1 and r["quality"]["unmapped_skus"] == 1      # 450 g isn't the 900 g product
    maps = {m["sku_local"]: m for m in client.get("/api/c/mesh/skus").json()}
    assert maps["APX-DET-0900"]["sku_global"] == "CW-900" and maps["APX-DET-0450"]["method"] == "unmapped"
    assert client.post(f"/api/c/mesh/products/{dp['id']}/certify", headers=h).status_code == 422
    q = client.post("/api/c/mesh/query", json={"metrics": ["revenue", "units", "margin"], "group_by": ["sku"]}, headers=h).json()
    top = next(x for x in q["rows"] if x["sku"] == "CW-900")
    assert top["revenue"] == 5000 and top["margin"] == 2000 and top["product"].startswith("Clearwave")      # GHS 50 at 100 -> N5,000
    assert client.patch(f"/api/c/mesh/skus/{maps['APX-DET-0450']['id']}", json={"sku_global": "NOPE"}, headers=h).status_code == 422


# ------------------------------------------------------------------ F6
def test_promotion_model_recovers_elasticity(client):
    h, oid, slug = _ws(client, "own@promo.ng")
    from trade_intel.db import Product, Region, SalesDaily, Store
    from trade_intel.engines import promotions

    r = random.Random(1)
    with session_scope() as s:
        reg = Region(org_id=oid, code="LAG", name="Lagos")
        s.add(reg)
        s.add(Product(org_id=oid, sku="S1", name="Soap", price_minor=1000_00, cost_minor=600_00))
        s.flush()
        for k in range(4):
            st = Store(org_id=oid, code=f"S{k}", name=f"Store {k}", region_id=reg.id)
            s.add(st)
            s.flush()
            for d in range(150, 0, -1):
                depth = 0.2 if (d // 20) % 3 == 0 and d % 20 < 6 else 0.0
                price = 1000_00 * (1 - depth) * r.uniform(0.9, 1.1)
                lam = 20 * (price / 1000_00) ** -2.0
                s.add(SalesDaily(org_id=oid, store_id=st.id, sku="S1", day=(datetime.now(timezone.utc) - timedelta(days=d)).date().isoformat(),
                                 units=max(0, round(r.gauss(lam, math.sqrt(lam)))), price_minor=round(price), competitor_price_minor=1000_00, rain_mm=0, promo_depth=depth))
        reg_id = reg.id
    fit = client.post("/api/c/promotions/train", headers=h).json()
    assert fit["models"] == 1
    m = promotions._models(oid)["models"][f"S1|{reg_id}"]
    assert -2.6 < m["elasticity"] < -1.5
    sim = client.post("/api/c/promotions/simulate", json={"sku": "S1", "region_id": reg_id, "depth": 0.1, "days": 7}, headers=h).json()
    assert sim["uplift_pct"] > 10 and sim["ms"] < 100 and 0 <= sim["recommended_depth"] <= 0.4
    today = datetime.now(timezone.utc).date()
    p = client.post("/api/c/promotions", json={"sku": "S1", "region_id": reg_id, "depth": 0.1, "starts": today.isoformat(), "ends": (today + timedelta(days=6)).isoformat()}, headers=h).json()
    assert p["forecast"]["uplift_pct"] == sim["uplift_pct"]


# ------------------------------------------------------------------ F7
def test_scope3_calculation_and_zones(client):
    h, oid, slug = _ws(client, "own@em.ng")
    from trade_intel.db import EmissionZone

    with session_scope() as s:
        s.add(EmissionZone(org_id=oid, name="Congested", min_lat=6.0, min_lon=3.0, max_lat=6.5, max_lon=3.5, multiplier=1.5))
    route = ";".join(f"{6.1 + i * 0.1:.2f} 3.1" for i in range(9))      # 6.1 -> 6.9 N: half inside the zone
    rows = [{"bol": "B1", "mode": "road", "weight_kg": 10000, "leg": "outbound", "sku": "S1", "units": 1000, "route": route, "declared_km": "", "departed_at": "2026-06-01"},
            {"bol": "B2", "mode": "sea", "weight_kg": 20000, "leg": "inbound", "sku": "S1", "units": "", "route": "", "declared_km": 8000, "departed_at": "2026-06-01"},
            {"bol": "B3", "mode": "teleport", "weight_kg": 1, "leg": "", "sku": "", "units": "", "route": "", "declared_km": "", "departed_at": ""}]
    r = client.post("/api/c/emissions/shipments/upload", files={"file": ("s.csv", _csv(rows), "text/csv")}, headers=h).json()
    assert r["loaded"] == 2 and r["errors"][0]["row"] == 3
    ships = {x["bol"]: x for x in client.get("/api/c/emissions/shipments").json()}
    b1 = client.get(f"/api/c/emissions/shipments/{ships['B1']['id']}").json()
    km = b1["calc"]["km"]
    assert b1["data_quality"] == "gps" and 85 < km < 95 and b1["calc"]["km_zone_adjusted"] > km
    assert abs(b1["kgco2e"] - 10 * b1["calc"]["km_zone_adjusted"] * 0.105) < 0.05
    assert ships["B2"]["data_quality"] == "declared" and abs(ships["B2"]["kgco2e"] - 20 * 8000 * 0.016) < 0.05
    fp = client.get("/api/c/emissions/footprint?year=2026").json()
    assert {c["category"] for c in fp["categories"]} == {"1", "4", "9"} and fp["factors"]["custom"] is False
    client.post("/api/c/emissions/factors", json={"factors": {"road": 0.2}, "source": "Carrier data 2026"}, headers=h)
    again = client.get(f"/api/c/emissions/shipments/{ships['B1']['id']}").json()
    assert again["calc"]["factor_kg_per_tkm"] == 0.2
    assert "Carrier data 2026" in client.get("/api/c/emissions/report.csv?year=2026").text


# ------------------------------------------------------------------ F8
def test_stockout_device_auth_prediction_and_outcome(client):
    h, oid, slug = _ws(client, "own@so.ng")
    from trade_intel.db import PosHourly, Region, Store, StockoutAlert
    from trade_intel.engines import stockout

    with session_scope() as s:
        reg = Region(org_id=oid, code="LAG", name="Lagos")
        s.add(reg)
        s.flush()
        st = Store(org_id=oid, code="ST1", name="Store 1", region_id=reg.id)
        s.add(st)
        s.flush()
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        for k in range(1, 24 * 7):
            s.add(PosHourly(org_id=oid, store_id=st.id, sku="S1", hour=now - timedelta(hours=k), units=3))
        sid = st.id
    dev = client.post("/api/c/stockout/devices", json={"store_id": sid, "code": "CAM-1"}, headers=h).json()
    client.cookies.clear()
    obs = {"observations": [{"sku": "S1", "units_visible": 4, "capacity": 40, "observed_at": datetime.now(timezone.utc).isoformat()}]}
    assert client.post(f"/api/edge/{slug}/observations", json=obs, headers={"x-device-code": "CAM-1", "x-device-key": "nope"}).status_code == 401
    assert client.post(f"/api/edge/{slug}/observations", json=obs, headers={"x-device-code": "CAM-1", "x-device-key": dev["key"]}).json()["accepted"] == 1
    from conftest import login
    h = login(client, "own@so.ng")
    res = client.post("/api/c/stockout/predict", headers=h).json()
    assert res["raised"] == 1                      # 4 units left, ~3 an hour selling, nothing in the restock history to save it
    al = client.get("/api/c/stockout").json()["alerts"][0]
    assert al["probability"] >= 0.6 and al["eta_hours"] is not None and al["eta_hours"] < 3
    with session_scope() as s:
        a = s.query(StockoutAlert).filter(StockoutAlert.org_id == oid).one()
        a.created_at = datetime.now(timezone.utc) - timedelta(hours=8)
    stockout.observe(oid, sid, [{"sku": "S1", "units_visible": 0, "capacity": 40, "observed_at": (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()}])
    assert stockout.score_outcomes(oid) == 1
    assert client.get("/api/c/stockout").json()["precision"] == 1.0


# ------------------------------------------------------------------ sample data
def test_sample_data_every_module(client):
    h, oid, slug = _ws(client, "own@sample.ng")
    res = client.post("/api/c/sample-data", headers=h).json()
    assert res["captures"] > 500 and res["retailers"] > 50 and res["counterfeit_alerts"] >= 3
    assert res["cash"]["variance"] >= 1 and res["cash"]["missing_settlement"] >= 1
    o = client.get("/api/c/overview").json()
    assert o["field"]["open_flags"] >= 1 and o["mesh"]["certified"] >= 1 and o["emissions"]["total_tco2e"] > 0
    assert client.get("/api/c/mesh/saved/top_skus").json()["rows"]
    assert client.get("/api/c/stockout/backtest").json()["windows"] > 100
