"""Engines and the public portal, on a Sovereign workspace with sample data."""
import base64
import json

import pytest
from conftest import login, signup

OWNER = "owner@sovereign-mod.ng"

from opengov_pulse.engines import common, opendata


@pytest.fixture(scope="module")
def ws(client):
    h = signup(client, "owner@sovereign-mod.ng", plan="sovereign")
    r = client.post("/api/c/sample-data", headers=h)
    assert r.status_code == 200, r.text
    me = client.get("/api/auth/me").json()["org"]
    return h, me["id"], me["slug"], r.json()


def test_redaction():
    t, n = common.redact("Call Mrs Ngozi Okafor on 0803 123 4567 or ngozi@mail.com, NIN 12345678901, at 14 Allen Avenue")
    assert "Ngozi" not in t and "0803" not in t and "@mail" not in t and "12345678901" not in t and "Allen Avenue" not in t and n >= 5
    a, n2 = common.anonymise_parties("Chinedu Okafor v Lagos State Government. The claimant Chinedu Okafor appeared.")
    assert a.startswith("C.O.") and n2 >= 1


def test_every_detector_fires(client, ws):
    h, org_id, slug, seeded = ws
    h = login(client, OWNER)
    kinds = {a["kind"] for a in client.get("/api/c/executive/anomalies").json()}
    for k in ("above_market", "single_bidder", "contract_splitting", "related_parties", "new_vendor", "payment_irregular", "budget_drift",
              "project_overrun", "debarred_vendor"):
        assert k in kinds, k


def test_review_workflow_and_publication(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    a = next(x for x in client.get("/api/c/executive/anomalies").json() if x["kind"] == "contract_splitting")
    r = client.post(f"/api/c/executive/anomalies/{a['id']}", json={"status": "confirmed", "note": "Referred to BPP", "publish": True}, headers=h).json()
    assert r["status"] == "confirmed" and r["published"]
    client.post("/api/c/executive/detect", headers=h)                                     # re-detection keeps the decision
    again = next(x for x in client.get("/api/c/executive/anomalies").json() if x["id"] == a["id"])
    assert again["status"] == "confirmed"
    pub = client.get(f"/api/public/{slug}/anomalies").json()
    assert any(x["id"] == a["id"] for x in pub) and all("note" not in x for x in pub)
    d = next(x for x in client.get("/api/c/executive/anomalies").json() if x["status"] == "open")
    client.post(f"/api/c/executive/anomalies/{d['id']}", json={"status": "dismissed", "note": "Explained"}, headers=h)
    assert not any(x["id"] == d["id"] for x in client.get(f"/api/public/{slug}/anomalies").json())


def test_restricted_contracts_never_public(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    console = client.get("/api/c/executive/contracts?sector=defense").json()
    assert any(c["classification"] == "restricted" for c in console)
    client.cookies.clear()
    pub = client.get(f"/api/public/{slug}/contracts?sector=defense").json()
    assert pub and not any("Classified" in c["title"] for c in pub)
    assert "Classified" not in client.get(f"/api/v1/{slug}/datasets/contracts?format=csv").text


def test_open_api_serves_the_hashed_snapshot(client, ws):
    import hashlib, json
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    client.post("/api/c/opendata/contracts/publish", headers=h)
    client.cookies.clear()
    d = client.get(f"/api/v1/{slug}/datasets/contracts").json()
    assert hashlib.sha256(json.dumps(d["rows"], sort_keys=True, default=str).encode()).hexdigest() == d["content_hash"]


def test_legislative_comment_flow(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    client.cookies.clear()
    bills = client.get(f"/api/public/{slug}/bills").json()
    open_bill = next(b for b in bills if b["comments_open"])
    closed = next(b for b in bills if not b["comments_open"])
    r = client.post(f"/api/public/{slug}/bills/{open_bill['id']}/comments", json={"text": "I oppose this bill. Call me on 08031234567 to discuss.", "region": "Kano"}).json()
    assert r["status"] == "pending" and r["redactions"] >= 1
    assert client.post(f"/api/public/{slug}/bills/{closed['id']}/comments", json={"text": "Too late for this bill but here I am."}).status_code == 409
    detail = client.get(f"/api/public/{slug}/bills/{open_bill['id']}").json()
    assert all(c["status"] == "published" for c in detail["comments"])
    members = client.get(f"/api/public/{slug}/members").json()
    assert members[0]["attendance"] is not None


def test_judicial_and_ruling_delay(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    p = client.get("/api/c/judicial/performance").json()
    assert p["pending"] > 0 and p["by_court_type"][0]["disposal_rate"] is not None and len(p["trend"]) > 4
    court = p["courts"][0]["id"]
    client.post("/api/c/judicial/rulings", json={"court_id": court, "title": "Amaka Eze v Obinna Eze", "category": "family",
                                                 "text": "Amaka Eze v Obinna Eze. Custody of the child at 3 Gana Street is granted to the mother."}, headers=h)
    console = client.get("/api/c/judicial/rulings?q=custody").json()
    assert console and "Amaka" not in console[0]["text"] and "Gana Street" not in console[0]["text"]
    client.cookies.clear()
    assert client.get(f"/api/public/{slug}/rulings?q=custody").json() == []                # sensitive: delayed publication


def test_sectors(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    hl = client.get("/api/c/health").json()
    assert hl["flagged_items"] >= 1 and any(p["premium_pct"] is not None for p in hl["drug_prices"])
    ed = client.get("/api/c/education").json()
    assert ed["regions"] and all("teacher_attendance" in r for r in ed["regions"])
    inf = client.get("/api/c/infrastructure").json()
    assert inf["flagged"] >= 1 and inf["contractors"]


def test_grievance_lifecycle_and_ussd(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    client.cookies.clear()
    home = client.get(f"/api/public/{slug}").json()
    ag = next(a for a in home["agencies"] if a["arm"] == "executive")
    g = client.post(f"/api/public/{slug}/grievances", json={"agency_id": ag["id"], "category": "Service delay",
                                                            "description": "No water for two weeks on Freedom Way, call 08061234567", "contact": "+2348061234567"}).json()
    assert g["code"].startswith("G-") and len(g["pin"]) == 6
    t = client.post(f"/api/public/{slug}/grievances/track", json={"code": g["code"]}).json()
    assert t["status"] == "received" and "description" not in t
    t2 = client.post(f"/api/public/{slug}/grievances/track", json={"code": g["code"], "pin": g["pin"]}).json()
    assert "08061234567" not in t2["description"]
    # USSD: dial, choose 1 (report), office 1, category 1, text
    url = f"/api/public/{slug}/ussd?key=ussd-secret"
    assert client.post(url, data={"sessionId": "s", "phoneNumber": "+2348000000001", "text": ""}).text.startswith("CON")
    end = client.post(url, data={"sessionId": "s", "phoneNumber": "+2348000000001", "text": "1*1*1*Light no dey for 5 days"}).text
    assert end.startswith("END Logged. Code G-")
    code = end.split("Code ")[1].split()[0]
    assert "received" in client.post(url, data={"sessionId": "t", "phoneNumber": "+2348000000001", "text": f"2*{code}"}).text
    assert client.post(f"/api/public/{slug}/ussd?key=wrong", data={"text": ""}).status_code == 403
    sms = client.post(f"/api/public/{slug}/sms?key=sms-secret", data={"from": "+2348000000002", "text": "COMPLAIN MOH no drugs at the PHC"}).text
    assert sms.startswith("Logged G-")


def test_whistleblower_server_never_sees_plaintext(client, ws):
    """Simulate the browser: RSA-OAEP wraps an AES-GCM key; the server stores only the envelope."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nums = priv.public_key().public_numbers()
    b64 = lambda i: base64.urlsafe_b64encode(i.to_bytes((i.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()
    jwk = {"kty": "RSA", "n": b64(nums.n), "e": b64(nums.e), "alg": "RSA-OAEP-256", "ext": True}
    k = client.post("/api/c/whistle/key", json={"public_key": jwk, "wrapped_private_key": {"salt": "s", "iv": "i", "ct": "c", "iterations": 310000}}, headers=h).json()
    client.cookies.clear()
    pub = client.get(f"/api/public/{slug}/whistle/key").json()
    assert pub["id"] == k["id"] and "wrapped_private_key" not in pub
    secret = b"The procurement officer at the health ministry demanded 10% of the contract value."
    aes = AESGCM.generate_key(bit_length=256)
    iv = b"\x00" * 12
    ct = AESGCM(aes).encrypt(iv, secret, None)
    wrapped = priv.public_key().encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    env = {"wrapped_key": base64.b64encode(wrapped).decode(), "iv": base64.b64encode(iv).decode(), "ciphertext": base64.b64encode(ct).decode()}
    r = client.post(f"/api/public/{slug}/whistle/reports", json={"key_id": k["id"], "envelope": env, "category": "bribery"}).json()
    assert r["ref"].startswith("W-")
    from opengov_pulse.db import WhistleReport, session_scope
    from sqlalchemy import select

    with session_scope() as s:
        row = s.execute(select(WhistleReport).where(WhistleReport.ref == r["ref"])).scalar_one()
        stored = json.dumps(row.envelope)
        assert "procurement" not in stored and not hasattr(row, "created_at")
    st = client.post(f"/api/public/{slug}/whistle/status", json={"ref": r["ref"], "pin": r["pin"]}).json()
    assert st["status"] == "received"
    assert client.post(f"/api/public/{slug}/whistle/status", json={"ref": r["ref"], "pin": "000000"}).status_code == 404
    # investigator decrypts (in the browser in production)
    login(client, "owner@sovereign-mod.ng")
    rep = next(x for x in client.get("/api/c/whistle/reports").json() if x["ref"] == r["ref"])
    key = priv.decrypt(base64.b64decode(rep["envelope"]["wrapped_key"]), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    assert AESGCM(key).decrypt(base64.b64decode(rep["envelope"]["iv"]), base64.b64decode(rep["envelope"]["ciphertext"]), None) == secret


def test_scorecard_suppression(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    sc = client.get("/api/c/scorecard").json()["surveys"][0]
    assert sc["responses"] >= 400 and sc["overall"]["q1"] is not None
    h2 = {"x-csrf-token": client.cookies.get("ogp_csrf")}
    client.post("/api/c/scorecard/surveys", json={"title": "Tiny", "questions": ["Q?"], "period": "x", "min_responses": 10}, headers=h2)
    client.cookies.clear()
    sv = client.get(f"/api/public/{slug}/survey").json()["active"]
    client.post(f"/api/public/{slug}/survey", json={"survey_id": sv["id"], "answers": {"q1": 4}})
    tiny = next(s for s in client.get(f"/api/public/{slug}/survey").json()["results"] if s["title"] == "Tiny")
    assert tiny["overall"] is None and tiny["regions"][0]["suppressed"]


def test_open_data_chain_detects_silent_edits(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    v = client.get(f"/api/v1/{slug}/verify/budget-execution").json()
    assert v["matches_published"] and v["chain"]["valid"]
    from opengov_pulse.db import BudgetLine, session_scope
    from sqlalchemy import select

    with session_scope() as s:
        b = s.execute(select(BudgetLine).where(BudgetLine.org_id == org_id).limit(1)).scalar_one()
        b.actual += 1_000_000                                                             # silent edit after publication
    assert client.get(f"/api/v1/{slug}/verify/budget-execution").json()["matches_published"] is False
    from opengov_pulse.db import DatasetVersion

    with session_scope() as s:
        dv = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id).limit(1)).scalar_one()
        dv.content_hash = "f" * 64                                                        # tamper with history
    assert opendata.verify_chain(org_id)["valid"] is False


def test_public_api_gated_by_plan_and_flags(client, ws):
    h, org_id, slug, _ = ws
    h = login(client, OWNER)
    assert client.get(f"/api/v1/{slug}/executive/spending?department=health").json()["department"] == "health"
    signup(client, "o@pilotapi.ng", plan="pilot", modules=["health"])
    pslug = client.get("/api/auth/me").json()["org"]["slug"]
    client.cookies.clear()
    assert client.get(f"/api/v1/{pslug}/datasets").status_code == 404
    assert client.get(f"/api/public/{pslug}").status_code == 200
    f = client.post(f"/api/public/{slug}/data/flags", json={"dataset": "contracts", "record_id": "MOH/2026/0001", "reason": "Vendor name is misspelt in this record"}).json()
    assert f["status"] == "open"
