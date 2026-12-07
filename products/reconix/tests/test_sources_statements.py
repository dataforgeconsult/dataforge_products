"""Uploaded sources, bank statements (formats, filters, fuzzy search), fuzzy matching and multi-source legs."""
from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from reconix import fuzzy, statements
from reconix.config.loader import load_config
from reconix.config.models import LegConfig, StatementOptions

ROOT = Path(__file__).resolve().parents[1]
STMT = ROOT / "examples" / "data" / "statements"
EXAMPLE = ROOT / "examples" / "configs" / "bank_statement_3way.yaml"


# ------------------------------------------------------------------ fuzzy
@pytest.mark.parametrize("a,b,low", [
    ("TRF FROM JOHN DOE REF 448812", "John Doe transfer 448812", 0.95),
    ("NIP TRF/ACME LTD/INV 2231", "ACME Limited invoice 2231", 0.95),
    ("Adebayo Ogunlesi", "Adebayo Ogunleshi", 0.9),
    ("CHQ DEP 000412 BLUEWATER HOTELS", "bluewatr hotel", 0.85),
])
def test_fuzzy_alike(a, b, low):
    assert fuzzy.score(a, b) >= low


@pytest.mark.parametrize("a,b,high", [
    ("POS PURCHASE SHOPRITE", "ATM WITHDRAWAL", 0.4),
    ("TRF FROM JOHN DOE REF 448812", "John Doe transfer 999999", 0.7),  # different reference numbers
    ("Emeka Okafor inv 1007", "Kano Agro Supplies Ltd inv 1004", 0.4),
])
def test_fuzzy_different(a, b, high):
    assert fuzzy.score(a, b) < high


def test_fuzzy_methods_and_terms():
    for m in fuzzy.METHODS:
        assert fuzzy.score("abc", "abc", m) == 1.0
        assert fuzzy.score(None, "abc", m) == 0.0
    with pytest.raises(ValueError):
        fuzzy.score("a", "b", "nope")
    terms = fuzzy.score_terms("abs(l.a - r.b) < 1 AND fuzzy_score(l.n, r.m) >= 0.8 AND fuzzy_score(lower(l.x), r.y, 'partial') > .5")
    assert terms == ["fuzzy_score(l.n, r.m)", "fuzzy_score(lower(l.x), r.y, 'partial')"]


# ------------------------------------------------------------------ statements
EXPECTED = [  # (date, signed amount) of the 12 sample lines
    ("2026-11-03", "250000.00"), ("2026-11-03", "184350.00"), ("2026-11-04", "-350.00"), ("2026-11-05", "92500.00"),
    ("2026-11-06", "1200000.00"), ("2026-11-07", "-1250.00"), ("2026-11-10", "96120.50"), ("2026-11-11", "45000.00"),
    ("2026-11-12", "310000.00"), ("2026-11-13", "-850000.00"), ("2026-11-17", "15000.00"), ("2026-11-18", "203775.00"),
]


@pytest.mark.parametrize("fname,fmt", [("statement.pdf", "pdf"), ("statement.docx", "docx"), ("statement.csv", "csv"),
                                       ("statement.sta", "mt940")])
def test_statement_formats(fname, fmt):
    data = (STMT / fname).read_bytes()
    assert statements.detect_format(fname, data) == fmt
    rows = [t.row() for t in statements.parse_statement(data, fname, StatementOptions())]
    assert [(str(r["txn_date"]), str(r["amount"])) for r in rows] == EXPECTED
    assert rows[1]["reference"] == "GW7781" and rows[1]["direction"] == "CR" and rows[2]["direction"] == "DR"
    if fmt != "mt940":
        assert rows[-1]["balance"] == Decimal("3045145.50")


def test_camt053_and_ofx():
    camt = b"""<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
      <Acct><Id><IBAN>NG00LAGB0123456789</IBAN></Id></Acct>
      <Ntry><Amt Ccy="NGN">1500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><BookgDt><Dt>2026-11-03</Dt></BookgDt>
        <ValDt><Dt>2026-11-04</Dt></ValDt><AcctSvcrRef>REF-1</AcctSvcrRef>
        <NtryDtls><TxDtls><RmtInf><Ustrd>Payment invoice 77</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
      <Ntry><Amt Ccy="NGN">20.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-11-05</Dt></BookgDt>
        <AddtlNtryInf>Charges</AddtlNtryInf></Ntry></Stmt></BkToCstmrStmt></Document>"""
    rows = [t.row() for t in statements.parse_statement(camt, "s.xml", StatementOptions())]
    assert [(str(r["txn_date"]), str(r["amount"]), r["reference"]) for r in rows] == [
        ("2026-11-03", "1500.00", "REF-1"), ("2026-11-05", "-20.00", None)]
    assert rows[0]["account"] == "NG00LAGB0123456789" and rows[0]["currency"] == "NGN"
    ofx = b"""OFXHEADER:100\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>NGN<BANKACCTFROM><ACCTID>0123</BANKACCTFROM>
      <BANKTRANLIST><STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261103<TRNAMT>500.00<FITID>F1<NAME>ACME LTD<MEMO>INV 9
      <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261104<TRNAMT>-75.50<FITID>F2<NAME>POS SHOPRITE</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""
    rows = [t.row() for t in statements.parse_statement(ofx, "s.ofx", StatementOptions())]
    assert [(str(r["amount"]), r["reference"], r["description"]) for r in rows] == [
        ("500.00", "F1", "ACME LTD INV 9"), ("-75.50", "F2", "POS SHOPRITE")]


def test_custom_line_pattern():
    text = b"""ACME BANK\n2026-11-03 | Salary NOV | +120,000.00\n2026-11-04 | Rent | -50,000.00\n"""
    opts = StatementOptions(format="csv", line_pattern=r"(?P<date>\d{4}-\d{2}-\d{2}) \| (?P<description>[^|]+?) \| (?P<amount>[+-][\d,.]+)")
    rows = [t.row() for t in statements.parse_text_lines(text.decode().splitlines(), opts)]
    assert [(r["description"], str(r["amount"])) for r in rows] == [("Salary NOV", "120000.00"), ("Rent", "-50000.00")]


def test_statement_filters_and_search():
    rows = statements.parse_statement((STMT / "statement.pdf").read_bytes(), "statement.pdf", StatementOptions())
    keep = lambda **kw: [t.row()["description"] for t, _ in statements.apply_filters(rows, StatementOptions(**kw))]  # noqa: E731
    assert len(keep(direction="credit")) == 9 and len(keep(direction="debit")) == 3
    assert len(keep(date_from="2026-11-10", date_to="2026-11-13")) == 4
    assert len(keep(min_amount=200000)) == 5 and len(keep(max_amount=1000)) == 1
    assert keep(include=["GATEWAY"], exclude=["7790"]) == ["POS SETTLEMENT GATEWAY BATCH 7781", "POS SETTLEMENT GATEWAY BATCH 7802"]
    assert len(keep(include=[r"re:INV(OICE)?\s?100[13]"])) == 2
    found = statements.apply_filters(rows, StatementOptions(search="bluewatr hotel"))
    assert [t.row()["description"] for t, _ in found] == ["CHQ DEP 000412 BLUEWATER HOTELS"] and found[0][1] >= 0.85
    assert keep(search="100231446188") == ["TRANSFER TO PAYROLL NOV"]  # exact reference


def test_statement_errors():
    with pytest.raises(statements.StatementError):
        statements.parse_statement(b"name,age\nbob,4\n", "x.csv", StatementOptions())


# ------------------------------------------------------------------ config
def test_leg_pairs_and_validation():
    leg = LegConfig.model_validate({
        "name": "three", "left": "a", "right": "b", "keys": [{"left": "id", "right": "id"}], "left_filter": "amt > 0",
        "additional_sources": [{"name": "gw", "dataset": "c", "keys": [{"left": "bid", "right": "batch"}], "anchor_filter": "bid <> ''"}]})
    pairs = leg.pairs()
    assert [p.name for p in pairs] == ["three", "three__gw"] and pairs[1].right == "c" and pairs[1].keys[0].right == "batch"
    assert pairs[1].left_filter == "(amt > 0) AND (bid <> '')" and pairs[0].left_filter == "amt > 0"
    assert "three_consolidated" in leg.produced_views() and "three__gw_exceptions" in leg.produced_views()
    with pytest.raises(ValueError, match="source names must be unique"):
        LegConfig.model_validate({"name": "x", "left": "a", "right": "b", "right_name": "gw", "keys": [{"left": "i", "right": "i"}],
                                  "additional_sources": [{"name": "gw", "dataset": "c", "keys": [{"left": "i", "right": "i"}]}]})
    with pytest.raises(ValueError, match="needs keys or a condition"):
        LegConfig.model_validate({"name": "x", "left": "a", "right": "b", "keys": [{"left": "i", "right": "i"}],
                                  "match_rules": [{"name": "r1"}]})


def _example():
    cfg = yaml.safe_load(EXAMPLE.read_text())
    cfg["parameters"]["data_dir"] = str(STMT)
    return cfg


def test_example_validates_and_counts_comparisons():
    from reconix import licensing

    cfg = load_config(_example())
    assert cfg.legs[0].multi_source and len(cfg.legs[0].pairs()) == 2
    lic = licensing._build("essentials", "active")
    licensing.check_recon(cfg, 1, lic)  # two comparisons fit Essentials' 2
    more = _example()
    more["legs"][0]["additional_sources"].append({**more["legs"][0]["additional_sources"][0], "name": "gateway2"})
    with pytest.raises(licensing.LicenseError, match="legs per reconciliation"):
        licensing.check_recon(load_config(more), 1, lic)


# ------------------------------------------------------------------ engine
def test_fuzzy_compare_and_best_match(spark):
    from reconix.engine.legs import compute_leg_metrics, run_leg

    a = spark.createDataFrame([(1, 100.0, "TRF FROM JOHN DOE"), (2, 100.0, "TRF FROM MARY ANN"), (3, 55.0, "POS SHOPRITE")],
                              "id INT, amt DOUBLE, narr STRING")
    b = spark.createDataFrame([(10, 100.0, "Mary Ann payment"), (11, 100.0, "John Doe transfer"), (12, 55.0, "ATM cash")],
                              "rid INT, amt DOUBLE, memo STRING")
    leg = LegConfig.model_validate({
        "name": "f", "left": "a", "right": "b", "keys": [{"left": "id", "right": "rid"}],
        "match_rules": [{"name": "fuzzy", "keys": [{"left": "amt", "right": "amt", "cast": "decimal(18,2)"}],
                         "condition": "fuzzy_score(l.narr, r.memo) >= 0.6", "best_match": True}],
        "compare": [{"name": "narr", "left": "narr", "right": "memo", "type": "fuzzy", "fuzzy_threshold": 0.6}]})
    res = run_leg(spark, leg, a, b)
    pairs = {(r["L__id"], r["R__rid"]) for r in res.result.filter("recon_status = 'MATCHED'").collect()}
    assert pairs == {(1, 11), (2, 10)}  # amounts tie, the narration decides
    m = compute_leg_metrics(leg, res)
    assert m["matched"] == 2 and m["forward_unmatched"] == 1 and m["matched_by_rule"]["fuzzy"]["MATCHED"] == 2


def test_three_way_statement_recon(spark, workdir):
    from reconix.engine.runner import ReconRunner
    from reconix.settings import get_settings
    from reconix.store import repository as repo

    cfg = _example()
    cfg["parameters"]["out_dir"] = str(workdir / "out")
    c = load_config(cfg)
    repo.save_recon(c)
    run = repo.create_run(c.recon_id, {})
    s = ReconRunner(run["run_id"], settings=get_settings(), spark=spark).execute()
    assert s["status"] == "COMPLETED", s.get("error")
    led, gw = s["legs"]["collections"], s["legs"]["collections__gateway"]
    assert (led["matched"], led["forward_unmatched"], led["backward_unmatched"]) == (8, 1, 1)
    assert led["matched_by_rule"]["fuzzy_narration"]["MATCHED"] == 1
    assert (gw["matched"], gw["forward_unmatched"], gw["backward_unmatched"]) == (3, 0, 0)
    con = s["consolidated"]["collections"]
    assert (con["anchor_records"], con["all_matched"], con["unmatched"]) == (9, 8, 1)
    assert con["by_source"]["gateway"] == {"MATCHED": 3, "NOT_APPLICABLE": 6}
    rows = {r["description"]: r for r in spark.table("collections_consolidated").collect()}
    unknown = rows["NIP TRF FROM UNKNOWN SENDER"]
    assert unknown["consolidated_status"] == "UNMATCHED" and unknown["missing_in"] == ["ledger"]
    out = list((workdir / "out" / c.recon_id).rglob("consolidated/*.csv"))
    assert out, "consolidated sink was not written"


# ------------------------------------------------------------------ uploads API
@pytest.fixture
def client(workdir, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from reconix.api.app import app
    from reconix.settings import reset_settings_cache

    monkeypatch.setenv("RECONIX_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("RECONIX_UPLOAD_MAX_MB_LOCAL", "1")
    reset_settings_cache()
    with TestClient(app) as c:
        yield c
    reset_settings_cache()


def test_upload_to_server_file_store_and_database(client, tmp_path):
    files = tmp_path / "nfs"
    files.mkdir()
    assert client.post("/api/v1/connections", json={"name": "up_files", "type": "local", "values": {"base_path": str(files)}}).status_code == 201
    assert client.post("/api/v1/connections", json={"name": "up_db", "type": "sqlite", "values": {"path": str(tmp_path / "ops.db")}}).status_code == 201
    opts = client.get("/api/v1/uploads/options").json()
    assert opts["server"]["max_mb"] == 1 and {"name": "up_files", "type": "local"} in opts["file_stores"]

    r = client.post("/api/v1/uploads", files={"file": ("statement.pdf", (STMT / "statement.pdf").read_bytes())},
                    data={"destination": "server", "statement": json.dumps({"direction": "credit"})}).json()
    assert r["kind"] == "statement" and r["dataset"]["connector"] == "bank_statement"
    assert r["dataset"]["statement"] == {"direction": "credit"} and r["preview"]["summary"]["kept"] == 9
    assert Path(r["stored"]["path"]).read_bytes()[:4] == b"%PDF"

    r = client.post("/api/v1/uploads", files={"file": ("ledger.csv", (STMT / "ledger.csv").read_bytes())},
                    data={"destination": "connection", "connection": "up_files", "folder": "in/nov"}).json()
    assert (files / "in" / "nov" / "ledger.csv").exists()
    assert r["dataset"] == {"name": "ledger", "connector": "file", "connection": "up_files", "path": "in/nov/ledger.csv",
                            "format": "csv", "options": {"header": "true", "delimiter": ","}}
    assert [c["type"] for c in r["preview"]["columns"]] == ["string", "date", "string", "decimal(20,4)", "string"]

    r = client.post("/api/v1/uploads", files={"file": ("ledger.csv", (STMT / "ledger.csv").read_bytes())},
                    data={"destination": "database", "connection": "up_db", "table": "ledger_in"})
    assert r.status_code == 200 and r.json()["stored"]["rows_loaded"] == 9
    assert r.json()["dataset"] == {"name": "ledger", "connector": "jdbc", "connection": "up_db", "table": "ledger_in"}
    again = client.post("/api/v1/uploads", files={"file": ("ledger.csv", (STMT / "ledger.csv").read_bytes())},
                        data={"destination": "database", "connection": "up_db", "table": "ledger_in"})
    assert again.status_code == 409
    r = client.post("/api/v1/uploads", files={"file": ("ledger.csv", (STMT / "ledger.csv").read_bytes())},
                    data={"destination": "database", "connection": "up_db", "table": "ledger_in", "mode": "append"})
    import sqlite3

    assert sqlite3.connect(tmp_path / "ops.db").execute("select count(*) from ledger_in").fetchone()[0] == 18


def test_upload_limits_and_preview(client):
    big = b"a,b\n" + b"1,2\n" * 300_000  # > 1 MB
    r = client.post("/api/v1/uploads", files={"file": ("big.csv", big)}, data={"destination": "server"})
    assert r.status_code == 413 and "1 MB" in r.json()["detail"]
    r = client.post("/api/v1/uploads", files={"file": ("statement.pdf", b"%PDF-1.4")}, data={"destination": "database", "connection": "x"})
    assert r.status_code == 400 and "stored as files" in r.json()["detail"]
    r = client.post("/api/v1/statements/preview", files={"file": ("s.docx", (STMT / "statement.docx").read_bytes())},
                    data={"statement": json.dumps({"search": "kano agro invoice 1004"})}).json()
    assert r["total"] == 1 and r["rows"][0]["amount"] == "1200000.00" and r["rows"][0]["search_score"] >= 0.7
    assert client.post("/api/v1/fuzzy/score", json={"a": "Adebayo", "b": "Adebayo"}).json()["token_set"] == 1.0
