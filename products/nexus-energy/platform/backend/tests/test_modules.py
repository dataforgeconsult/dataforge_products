"""The six modules on a seeded workspace: each planted problem must be found, and nothing honest flagged in its place."""
import time

import pytest
from conftest import PW, login, signup

from nexus_energy.engines import common, reservoir


@pytest.fixture(scope="module")
def ws(client):
    h = signup(client, "ops@delta.ng", plan="enterprise", modules=[], company="Delta Basin")
    t = time.time()
    r = client.post("/api/c/sample-data", headers=h)
    assert r.status_code == 200, r.text
    assert time.time() - t < 120
    me = client.get("/api/auth/me").json()
    return {"h": h, "org": me["org"], "seed": r.json()}


def _as_owner(client):
    return login(client, "ops@delta.ng")


def test_optimus_flags_the_drifting_machines_only(client, ws):
    _as_owner(client)
    assets = {a["tag"]: a for a in client.get("/api/c/optimus/assets").json()}
    assert assets["P-104B"]["failure_prob"] > 0.5 and assets["K-201"]["failure_prob"] > 0.5
    assert assets["GT-301"]["failure_prob"] < 0.2            # runs hot but steady
    wos = client.get("/api/c/optimus/work-orders?status=open").json()
    assert {w["asset_tag"] for w in wos} == {"P-104B", "K-201"}
    assert all(w["parts"] for w in wos) and all(w["evidence"]["rul_days"] for w in wos)
    model = ws["seed"]["optimus_model"]
    assert model["trained"] and model["auc"] > 0.8               # honest: reported whether or not it beat the rule


def test_optimus_closing_a_work_order_records_the_label(client, ws):
    h = _as_owner(client)
    wo = client.get("/api/c/optimus/work-orders?status=open").json()[0]
    r = client.post(f"/api/c/optimus/work-orders/{wo['id']}", json={"status": "done", "note": "Bearing replaced", "failure_found": "bearing wear"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "done"
    detail = client.get(f"/api/c/optimus/assets/{wo['asset_id']}").json()
    assert any(e["kind"] == "failure" and "predictive" in e["note"] for e in detail["events"])


def test_production_opportunities(client, ws):
    _as_owner(client)
    p = client.get("/api/c/optimus/production").json()
    wells = {o["well"]: " ".join(o["actions"]) for o in p["opportunities"]}
    assert "ESP trip" in wells["OB-07"] and "Water cut" in wells["OB-11"] and "last test" in wells["OB-15"]
    assert len(wells) <= 5


def test_sentinel_leak_found_and_located(client, ws):
    _as_owner(client)
    leaks = client.get("/api/c/sentinel/events?kind=leak&status=open").json()
    assert len(leaks) == 1
    lk = leaks[0]
    net = client.get("/api/c/sentinel/network").json()
    st = sorted(net["stations"], key=lambda x: x["km"])
    true_km = st[1]["km"] + (st[2]["km"] - st[1]["km"]) * 0.47
    assert abs(lk["km"] - true_km) <= lk["detail"]["location_uncertainty_km"]
    assert lk["detail"]["detection_minutes"] <= 5


def test_sentinel_interference_and_corrosion(client, ws):
    _as_owner(client)
    inter = client.get("/api/c/sentinel/events?kind=interference&status=open").json()
    kms = sorted(round(e["km"]) for e in inter)
    assert kms == [22, 71]                                       # vehicles at the km 12 crossing are not raised
    cor = client.get("/api/c/sentinel/events?kind=corrosion").json()
    assert any(55 <= e["km"] <= 56 for e in cor) and all(e["detail"]["years_left"] < 5 for e in cor)


def test_das_classifier_signatures():
    from nexus_energy.engines.sentinel import classify

    assert classify(8, 35, 900)[0] == "tapping"
    assert classify(160, 41, 120)[0] == "digging"
    assert classify(25, 28, 25)[0] == "vehicle"


def test_fuel_disputes_and_signed_ledger(client, ws):
    _as_owner(client)
    o = client.get("/api/c/fuel").json()
    assert o["disputed"] == 3 and o["auto_settled_pct"] > 90
    disputed = client.get("/api/c/fuel/trips?status=disputed").json()
    for t in disputed:
        codes = {f["code"] for f in t["flags"]}
        assert {"route_deviation", "valve_open", "short_delivery"} <= codes
    v = client.get("/api/c/fuel/ledger/verify").json()
    assert v["valid"] and v["entries"] > 100
    pub = client.get(f"/api/public/{ws['org']['slug']}/ledger").json()
    assert pub["valid"] and pub["public_key"] == v["public_key"]


def test_ledger_detects_tampering(client, ws):
    from sqlalchemy import select

    from nexus_energy.db import LedgerEntry, session_scope

    oid = ws["org"]["id"]
    with session_scope() as s:
        e = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == oid, LedgerEntry.kind == "trip.disputed")).scalars().first()
        seq, orig = e.seq, dict(e.payload)
        e.payload = {**orig, "received_l": orig["loaded_l"]}
    res = common.ledger_verify(oid)
    assert not res["valid"] and res["broken_at"] == seq
    with session_scope() as s:
        s.execute(select(LedgerEntry).where(LedgerEntry.org_id == oid, LedgerEntry.seq == seq)).scalar_one().payload = orig
    assert common.ledger_verify(oid)["valid"]


def test_fuel_tolerance_and_route_optimisation(client, ws):
    h = _as_owner(client)
    fleet = client.get("/api/c/fuel/fleet").json()
    busy = {t["tanker"] for t in client.get("/api/c/fuel/trips?status=in_transit").json()}
    tk = next(t for t in fleet["tankers"] if t["code"] not in busy)
    r = client.post("/api/c/fuel/trips", json={"tanker": tk["code"], "depot": "APP", "station": "ST-IKJ", "product": "PMS", "litres": 30000}, headers=h)
    assert r.status_code == 200, r.text
    code = r.json()["code"]
    assert client.post("/api/c/fuel/trips", json={"tanker": tk["code"], "depot": "APP", "station": "ST-LKI", "litres": 30000}, headers=h).status_code == 422
    d = client.post(f"/api/c/fuel/trips/{code}/deliver", json={"received_l": 29900}, headers=h).json()   # 0.33%: inside 0.5%
    assert d["status"] == "settled" and d["settlement"]["auto"]
    demand = {s["code"]: 12000 for s in fleet["stations"] if s["lat"] < 7.0}
    opt = client.post("/api/c/fuel/optimise", json={"depot": "APP", "demand": demand}, headers=h).json()
    assert opt["km"] < opt["baseline_km"] and all(run["litres"] <= 33000 for run in opt["runs"])


def test_flare_satellite_check(client, ws):
    _as_owner(client)
    rec = client.get("/api/c/flare/reconcile").json()
    assert rec["under_reported"] and {u["stack"] for u in rec["under_reported"]} == {"OBD-FS2"}
    assert len(rec["unregistered"]) >= 5 and rec["source"].startswith("calibrated")
    ov = client.get("/api/c/flare").json()
    assert ov["facilities_over_cap"] == 1


def test_flare_report_and_credit_lifecycle(client, ws):
    h = _as_owner(client)
    reps = client.get("/api/c/flare/reports").json()
    assert reps and all(r["status"] == "draft" for r in reps)
    rid = reps[0]["id"]
    assert client.post(f"/api/c/flare/reports/{rid}/status", json={"status": "submitted"}, headers=h).status_code == 422   # approve first
    assert client.post(f"/api/c/flare/reports/{rid}/status", json={"status": "approved"}, headers=h).status_code == 200
    csv = client.get(f"/api/c/flare/reports/{rid}.csv").text
    assert "penalty_usd" in csv and "NUPRC" in csv
    cr = client.get("/api/c/flare/credits").json()
    est = next(c for c in cr["credits"] if c["status"] == "estimated")
    assert client.post(f"/api/c/flare/credits/{est['id']}", json={"action": "sell", "price_usd": 10, "buyer": "X"}, headers=h).status_code == 422
    assert client.post(f"/api/c/flare/credits/{est['id']}", json={"action": "verify"}, headers=h).status_code == 200
    assert client.post(f"/api/c/flare/credits/{est['id']}", json={"action": "issue"}, headers=h).status_code == 422          # serial needed
    sold = next(c for c in cr["credits"] if c["status"] == "sold")
    assert client.post(f"/api/c/flare/credits/{sold['id']}", json={"action": "retire", "buyer": "Harbourline"}, headers=h).json()["status"] == "retired"


def test_reservoir_declines_logs_and_prospectivity(client, ws):
    _as_owner(client)
    dec = client.get("/api/c/reservoir/declines").json()
    assert len(dec) >= 15 and all(d["eur_p90"] <= d["eur_p50"] <= d["eur_p10"] for d in dec)
    assert sum(d["backtest_mape"] for d in dec if d["backtest_mape"] is not None) / len(dec) < 15
    ov = client.get("/api/c/reservoir").json()
    assert ov["wells_with_logs"] == 3
    p = client.get(f"/api/c/reservoir/prospectivity/{ov['fields'][0]['id']}").json()
    assert p["validation"]["skill_pct"] > 50 and len(p["sweet_spots"]) >= 3
    assert all(s["nearest_well_km"] >= 0.6 and s["p90_bpd"] <= s["p50_bpd"] <= s["p10_bpd"] for s in p["sweet_spots"])


def test_las_parser():
    from nexus_energy.seed import las_text
    import random

    las = reservoir.parse_las(las_text("X-1", random.Random(1), True))
    assert [c["mnemonic"] for c in las["curves"]] == ["DEPT", "GR", "RHOB", "RT"] and las["well"]["WELL"] == "X-1"
    pp = reservoir.petrophysics(las)
    assert 25 <= pp["net_pay_m"] <= 45 and 0.2 < pp["porosity"] < 0.3 and pp["sw"] < 0.3
    with pytest.raises(ValueError):
        reservoir.parse_las("not a log")


def test_revenue_queue_is_precise(client, ws):
    from sqlalchemy import func, select

    from nexus_energy.db import MeterDay, TamperEvent, session_scope

    _as_owner(client)
    oid = ws["org"]["id"]
    with session_scope() as s:
        planted = {m for m, nm, z in s.execute(select(MeterDay.meter_id, func.sum(MeterDay.neutral_mismatch), func.sum(MeterDay.zero_intervals))
                                                  .where(MeterDay.org_id == oid).group_by(MeterDay.meter_id)) if nm or z}
        planted |= {m for (m,) in s.execute(select(TamperEvent.meter_id).where(TamperEvent.org_id == oid))}
    q = [i for i in client.get("/api/c/revenue/inspections").json() if i["status"] in ("queued", "assigned")]
    hits = sum(1 for i in q if i["meter_id"] in planted)
    assert hits / len(q) >= 0.9 and hits / len(planted) >= 0.8
    meters = client.get("/api/c/revenue/meters").json()
    changed = [m for m in meters if m["tariff_changed_on"]]
    assert changed and all((m["theft_score"] or 0) < 40 for m in changed)           # honest drops are not sent out
    bal = client.get("/api/c/revenue/balance").json()
    assert bal[0]["loss_pct"] > 12 and bal[0]["flagged_meters"] >= 1


def test_inspector_app_sync(client, ws):
    h = _as_owner(client)
    client.post("/api/org/invites", json={"email": "inspector@nexus.example", "role": "agent"}, headers=h)
    inv = client.post("/api/org/invites", json={"email": "inspector@nexus.example", "role": "agent"}, headers=h).json()
    client.cookies.clear()
    assert client.post("/api/auth/invite/accept", json={"token": inv["link"].split("token=")[1], "name": "Ifeoma", "password": PW}).status_code == 200
    hi = {"x-csrf-token": client.cookies.get("nxe_csrf")}
    me = client.get("/api/c/field/me").json()
    assert me["agent"]["code"] == "IN-001"
    pull = client.get("/api/c/field/sync/pull?device_id=phone-1").json()
    jobs = [d for d in pull["docs"] if d["collection"] == "inspections"]
    assert jobs, "assigned jobs reach the phone"
    job = jobs[0]["id"]
    ms = int(time.time() * 1000)
    ops = [{"collection": "inspections", "id": job, "field": k, "value": v, "hlc": f"{ms:013d}:{i:04d}:phone1"}
           for i, (k, v) in enumerate({"result": "theft_confirmed", "findings": "Bypass cable at cut-out", "recovered_minor": 45_000_000,
                                       "lat": 6.6, "lon": 3.35, "submitted": True}.items())]
    ops.append({"collection": "inspections", "id": "IN-FAKE", "field": "result", "value": "no_issue", "hlc": f"{ms:013d}:0099:phone1"})
    ops.append({"collection": "inspections", "id": job, "field": "note", "value": "x", "hlc": f"{ms + 3_600_000:013d}:0000:phone1"})   # clock in the future
    ops.append({"collection": "inspections", "id": job, "field": "meter_no", "value": "HACK", "hlc": f"{ms:013d}:0100:phone1"})       # office field
    r = client.post("/api/c/field/sync/push", json={"device_id": "phone-1", "ops": ops}, headers=hi).json()
    assert r["applied"] == 6 and r["rejected"] == 3 and r["projected"] == 1
    again = client.post("/api/c/field/sync/push", json={"device_id": "phone-1", "ops": ops}, headers=hi).json()
    assert again["applied"] == 0                                                    # replaying is harmless
    assert client.get("/api/c/revenue/inspections").status_code == 403
    _as_owner(client)
    done = next(i for i in client.get("/api/c/revenue/inspections?status=done").json() if i["code"] == job)
    assert done["result"] == "theft_confirmed" and done["recovered_minor"] == 45_000_000


def test_device_ingest(client, ws):
    h = _as_owner(client)
    k = client.post("/api/c/devices", json={"code": "SCADA-OBD-1", "kind": "scada"}, headers=h).json()
    slug = ws["org"]["slug"]
    client.cookies.clear()
    rows = [{"asset": "P-101A", "sensor": "vibration_mm_s", "ts": "2026-12-01T10:00:00Z", "value": 2.5}, {"asset": "NOPE", "sensor": "x", "ts": "2026-12-01", "value": 1}]
    hdr = {"X-Device-Code": "SCADA-OBD-1", "X-Device-Key": k["key"]}
    assert client.post(f"/api/ingest/{slug}/readings", json={"rows": rows}, headers=hdr).json() == {"accepted": 1, "rejected": 1}
    assert client.post(f"/api/ingest/{slug}/gps", json={"rows": []}, headers=hdr).status_code == 403             # wrong stream for the device
    assert client.post(f"/api/ingest/{slug}/readings", json={"rows": rows}, headers={**hdr, "X-Device-Key": "nxd_wrong"}).status_code == 401
    assert client.post(f"/api/ingest/{slug}/nope", json={"rows": rows}, headers=hdr).status_code == 404


def test_meter_interval_ingest_rolls_up(client, ws):
    from nexus_energy.engines import revenue

    oid = ws["org"]["id"]
    from sqlalchemy import select

    from nexus_energy.db import Meter, MeterDay, session_scope

    with session_scope() as s:
        mm = s.execute(select(Meter).where(Meter.org_id == oid)).scalars().first()
        no, mid = mm.meter_no, mm.id
    rows = [{"meter": no, "ts": f"2030-01-01T{h:02d}:{mi:02d}:00Z", "kwh": 0.05 if h != 3 else 0, "neutral_mismatch": h == 4} for h in range(24) for mi in range(0, 60, 5)]
    res = revenue.ingest_intervals(oid, rows)
    assert res["accepted"] == 288
    with session_scope() as s:
        days = s.execute(select(MeterDay).where(MeterDay.org_id == oid, MeterDay.meter_id == mid, MeterDay.day.like("2030-01-0%"))).scalars().all()
        assert round(sum(d.kwh for d in days), 2) == round(0.05 * 276, 2) and sum(d.zero_intervals for d in days) == 12 and sum(d.neutral_mismatch for d in days) == 12


def test_settings_validation(client, ws):
    h = _as_owner(client)
    assert client.patch("/api/org", json={"settings": {"leak_imbalance_pct": 500}}, headers=h).status_code == 422
    assert client.patch("/api/org", json={"settings": {"volume_tolerance_pct": 0.3, "tariff_ngn_kwh": {"A": 225.0}}}, headers=h).status_code == 200
    assert common.org_settings(ws["org"]["id"])["volume_tolerance_pct"] == 0.3
