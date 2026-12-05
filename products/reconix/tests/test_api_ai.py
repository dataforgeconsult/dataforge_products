"""API + AI features against a mocked AI gateway (OpenAI-compatible contract)."""
import json
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def _gateway(reply_fn):
    calls = []

    def handler(request: httpx.Request):
        calls.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deepseek-4.1"}, {"id": "kimi-2.6"}]})
        body = json.loads(request.content)
        return httpx.Response(200, json={"model": body["model"],
                                         "choices": [{"message": {"content": reply_fn(body, len(calls))}}]})

    return httpx.MockTransport(handler), calls


@pytest.fixture
def client(workdir):
    from reconix.api.app import app

    return TestClient(app)


def test_recon_crud_trigger_resume_cancel(client, example_config):
    r = client.post("/api/v1/recons/validate", content=yaml.safe_dump(example_config))
    assert r.status_code == 200, r.text
    assert r.json()["preview"]["datasets"]["switch_raw"]["path"].endswith("switch_20261105.csv")
    cfg = dict(example_config, recon_id="api_recon")
    assert client.post("/api/v1/recons", content=json.dumps(cfg)).status_code == 201
    assert client.put("/api/v1/recons/api_recon?comment=v2", content=yaml.safe_dump(cfg)).json()["current_version"] == 2
    assert len(client.get("/api/v1/recons/api_recon/versions").json()) == 2
    assert "recon_id: api_recon" in client.get("/api/v1/recons/api_recon?fmt=yaml").json()["config"]

    bad = dict(cfg, legs=[dict(cfg["legs"][0], right="nope")])
    r = client.post("/api/v1/recons/validate", content=json.dumps(bad))
    assert r.status_code == 422

    run = client.post("/api/v1/recons/api_recon/runs", json={"params": {"run_date": "2026-11-05"}}).json()
    assert run["status"] == "QUEUED"
    assert client.post(f"/api/v1/runs/{run['run_id']}/resume", json={}).status_code == 409  # not failed yet
    assert client.post(f"/api/v1/runs/{run['run_id']}/cancel").json()["status"] == "CANCELLED"
    assert client.post(f"/api/v1/runs/{run['run_id']}/resume", json={}).json()["status"] == "QUEUED"
    assert any(e["event_type"] == "RUN_QUEUED" for e in client.get(f"/api/v1/runs/{run['run_id']}/events").json())


def test_template_tools(client):
    r = client.post("/api/v1/tools/render", json={
        "template": "SELECT * FROM t WHERE d = '{{ biz | date_format(\"yyyy-MM-dd\") }}' AND c IN {{ ch | sql_in }}",
        "variables": {"biz": {"value": "05/11/2026", "type": "date", "input_format": "dd/MM/yyyy"}, "ch": "POS,ATM"}})
    assert r.json()["result"] == "SELECT * FROM t WHERE d = '2026-11-05' AND c IN ('POS', 'ATM')"


def test_auth(workdir, monkeypatch):
    from reconix.settings import reset_settings_cache
    from reconix.api.app import app

    monkeypatch.setenv("RECONIX_API_KEYS", "k1,k2")
    reset_settings_cache()
    c = TestClient(app)
    assert c.get("/api/v1/recons").status_code == 401
    assert c.get("/api/v1/recons", headers={"X-API-Key": "k2"}).status_code == 200
    assert c.get("/health").status_code == 200
    monkeypatch.delenv("RECONIX_API_KEYS")
    reset_settings_cache()


def test_frd_to_config_with_repair_and_approval(workdir, example_config):
    from reconix.ai import config_gen
    from reconix.ai.gateway import AIGateway
    from reconix.store import repository as repo

    good = dict(example_config, recon_id="wallet_vs_gl", name="Wallet vs GL")
    broken = dict(good, legs=[dict(good["legs"][0], direction="sideways")])

    def reply(body, n):
        assert body["model"] == "deepseek-4.1"
        cfg = broken if n == 1 else good  # first answer invalid -> repair loop
        return "```json\n" + json.dumps({"config": cfg, "assumptions": ["amount tolerance 0.01"],
                                         "open_questions": ["Where should exceptions be written?"],
                                         "field_sources": [{"field": "legs[0].keys", "source": "Section 4.2"}],
                                         "confidence": 0.8}) + "\n```"

    transport, calls = _gateway(reply)
    gw = AIGateway(transport=transport)
    d = config_gen.generate_config_draft("frd.md", b"# FRD\nWallet vs GL recon on reference ...", gateway=gw)
    assert len(calls) == 2 and "validation" in json.loads(calls[1].content)["messages"][-1]["content"]
    assert d["status"] == "PENDING_REVIEW" and not d["validation_errors"]
    assert d["open_questions"] == ["Where should exceptions be written?"]
    assert calls[0].headers["Authorization"] == "Bearer test-key"

    edited = d["config_yaml"].replace("Wallet vs GL", "Wallet vs GL (reviewed)")
    assert not config_gen.edit_draft(d["draft_id"], edited, "reviewer")["validation_errors"]
    rec = config_gen.approve_draft(d["draft_id"], "reviewer", "ok")
    assert rec["recon_id"] == "wallet_vs_gl" and rec["name"] == "Wallet vs GL (reviewed)"
    assert repo.get_draft(d["draft_id"])["status"] == "APPROVED"


def test_model_fallback_and_reports(workdir, example_config):
    from reconix.ai.gateway import AIGateway
    from reconix.ai.insights import recon_insights
    from reconix.ai.reports import generate_run_report
    from reconix.config.loader import load_config
    from reconix.store import repository as repo

    def handler(request):
        body = json.loads(request.content)
        if body["model"] == "deepseek-4.1":
            return httpx.Response(503, text="overloaded")
        return httpx.Response(200, json={"model": body["model"], "choices": [{"message": {"content": "## Outcome\nok"}}]})

    gw = AIGateway(transport=httpx.MockTransport(handler))
    gw.s = gw.s.model_copy(update={"ai_max_retries": 0})
    cfg = load_config(dict(example_config, recon_id="hist_recon"))
    repo.save_recon(cfg)
    for i, exc in enumerate([10, 12, 11, 9, 10, 500]):
        r = repo.create_run("hist_recon", {})
        repo.update_run(r["run_id"], status="COMPLETED", summary={
            "business_date": f"2026-11-0{i + 1}", "duration_seconds": 60,
            "legs": {"switch_vs_cbs": {"match_rate_forward": 0.99 - exc / 10000, "exceptions": exc, "left_count": 1000,
                                       "forward_unmatched": exc, "backward_unmatched": 0,
                                       "top_mismatch_fields": {"amount": 2}}}})
    rep = generate_run_report(r["run_id"], gateway=gw)
    assert rep["model"] == "kimi-2.6" and rep["content"].startswith("## Outcome")
    ins = recon_insights("hist_recon", 30, gateway=gw)
    leg = ins["stats"]["legs"]["switch_vs_cbs"]
    assert ins["stats"]["total_runs"] == 6 and leg["anomalies"][0]["exceptions"] == 500
    assert leg["recurring_mismatch_fields"] == {"amount": 12} and ins["narrative"]
