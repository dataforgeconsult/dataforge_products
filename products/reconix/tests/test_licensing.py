"""Editions: licence signing and expiry, and the limits enforced when saving recons, connections and schedules."""
from __future__ import annotations

import copy
import os
from datetime import date

import pytest

from reconix import licensing
from reconix.config.loader import load_config
from reconix.settings import reset_settings_cache


@pytest.fixture
def use_licence(test_signing_key, monkeypatch):
    """Install a licence for one test (None = no licence, i.e. Evaluation); restores the suite's licence after."""
    pem, _pub = test_signing_key
    saved = os.environ.get("RECONIX_LICENSE", "")

    def _use(edition, expires=date(2099, 1, 1), **kw):
        tok = "" if edition is None else licensing.issue(pem, "Lagoon Bank", edition, expires, **kw)
        monkeypatch.setenv("RECONIX_LICENSE", tok)
        reset_settings_cache()
        licensing.reset_cache()
        return licensing.current()

    yield _use
    monkeypatch.setenv("RECONIX_LICENSE", saved)
    reset_settings_cache()
    licensing.reset_cache()


def test_no_licence_is_evaluation(use_licence):
    lic = use_licence(None)
    assert lic.edition == "evaluation" and lic.status == "evaluation"
    assert lic.limit("active_recons") == 5 and lic.has("ai_reports") and not lic.has("ai_drafts")


def test_issue_verify_and_tamper(test_signing_key):
    pem, _ = test_signing_key
    tok = licensing.issue(pem, "Lagoon Bank", "professional", date(2027, 6, 30), limits={"active_recons": 100},
                          features=["ai_drafts"])
    p = licensing.verify(tok)
    assert p["edition"] == "professional" and p["limits"]["active_recons"] == 100
    body, sig = tok.split(".")
    forged = licensing._b64e(licensing._b64d(body).replace(b"professional", b"enterprise")) + "." + sig
    with pytest.raises(ValueError, match="signature"):
        licensing.verify(forged)
    with pytest.raises(ValueError):
        licensing.issue(pem, "x", "evaluation", date(2027, 1, 1))


def test_licence_from_another_key_falls_back_to_evaluation(monkeypatch):
    from cryptography.hazmat.primitives import serialization as S
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    other = Ed25519PrivateKey.generate().private_bytes(S.Encoding.PEM, S.PrivateFormat.PKCS8, S.NoEncryption())
    lic = licensing.load_license(licensing.issue(other, "Pirate", "enterprise", date(2099, 1, 1)))
    assert lic.edition == "evaluation" and lic.status == "invalid"


def test_custom_limits_and_features_apply(use_licence):
    lic = use_licence("essentials", limits={"active_recons": 25}, features=["ai_reports"])
    assert lic.limit("active_recons") == 25 and lic.has("ai_reports") and lic.limit("legs_per_recon") == 2


def test_expiry_grace_then_read_only(test_signing_key):
    pem, _ = test_signing_key
    tok = licensing.issue(pem, "Lagoon Bank", "professional", date(2027, 3, 31))
    assert licensing.load_license(tok, today=date(2027, 3, 20)).status == "active"
    grace = licensing.load_license(tok, today=date(2027, 4, 15))
    assert grace.status == "grace" and grace.edition == "professional" and not grace.read_only
    late = licensing.load_license(tok, today=date(2027, 5, 15))
    assert late.status == "expired" and late.read_only and late.edition == "professional"
    with pytest.raises(licensing.LicenseError) as e:
        licensing.require_writable(late)
    assert e.value.code == "licence_expired"
    assert licensing.run_slots_free(0, late)  # runs are never stopped by expiry


def _cfg(example_config, legs=None, **changes):
    c = copy.deepcopy(example_config)
    if legs is not None:
        c["legs"] = legs
    c.update(changes)
    return load_config(c)


def test_essentials_limits_on_recon_definition(example_config, use_licence):
    lic = use_licence("essentials")
    cfg = _cfg(example_config)
    licensing.check_recon(cfg, active_after_save=1, lic=lic)  # the sample (2 legs, files) fits Essentials
    with pytest.raises(licensing.LicenseError, match="10 active reconciliations"):
        licensing.check_recon(cfg, active_after_save=11, lic=lic)
    three = copy.deepcopy(example_config)
    extra = copy.deepcopy(three["legs"][0]); extra["name"] = "third_leg"
    three["legs"].append(extra)
    with pytest.raises(licensing.LicenseError, match="legs per reconciliation"):
        licensing.check_recon(load_config(three), 1, lic)
    ssh = copy.deepcopy(example_config); ssh["execution"] = {"launch_mode": "ssh"}
    with pytest.raises(licensing.LicenseError, match="SSH launch"):
        licensing.check_recon(load_config(ssh), 1, lic)
    kafka = copy.deepcopy(example_config)
    kafka["legs"][0]["output"] = {"exceptions": {"connector": "kafka", "topic": "exc"}}
    with pytest.raises(licensing.LicenseError, match="kafka connector") as e:
        licensing.check_recon(load_config(kafka), 1, lic)
    assert e.value.code == "connector_not_in_edition"
    assert licensing.check_recon(load_config(kafka), 1, use_licence("professional")) is None


def test_connection_types_by_edition(use_licence):
    lic = use_licence("essentials")
    licensing.check_connection("oracle", lic)
    licensing.check_connection("storagegrid", lic)
    for t in ("azure", "gcs", "kafka", "mongodb", "http"):
        with pytest.raises(licensing.LicenseError):
            licensing.check_connection(t, lic)
    licensing.check_connection("azure", use_licence("professional"))


def test_concurrency_limit(use_licence):
    lic = use_licence("essentials")
    assert licensing.run_slots_free(1, lic) and not licensing.run_slots_free(2, lic)
    assert licensing.run_slots_free(10_000, use_licence("enterprise"))


def test_api_enforces_edition(workdir, example_config, use_licence):
    from fastapi.testclient import TestClient

    from reconix.api.app import app

    with TestClient(app) as client:
        use_licence("essentials", limits={"active_recons": 1, "schedules": 1})
        before = [r["recon_id"] for r in client.get("/api/v1/recons", params={"active_only": True}).json()]
        for rid in before:
            client.post(f"/api/v1/recons/{rid}/disable")
        a = copy.deepcopy(example_config); a["recon_id"] = "tier_a"
        r = client.post("/api/v1/recons", json=a)
        assert r.status_code == 201, r.text
        b = copy.deepcopy(example_config); b["recon_id"] = "tier_b"
        r = client.post("/api/v1/recons", json=b)
        assert r.status_code == 403 and r.json()["code"] == "edition_limit" and r.json()["edition"] == "essentials"
        assert client.post("/api/v1/recons", json=a).status_code == 201  # a new version of an existing recon is fine
        r = client.post("/api/v1/connections", json={"name": "adls_x", "type": "azure", "values": {"account": "x"}})
        assert r.status_code == 403 and r.json()["code"] == "connector_not_in_edition"
        assert client.post("/api/v1/recons/tier_a/schedules", json={"cron": "0 6 * * *"}).status_code == 201
        r = client.post("/api/v1/recons/tier_a/schedules", json={"cron": "0 7 * * *"})
        assert r.status_code == 403
        info = client.get("/api/v1/license").json()
        assert info["edition"] == "essentials" and info["limits"]["active_recons"]["used"] == 1
        assert info["features"]["ai_reports"]["included"] is False
        assert client.get("/api/v1/ui/config").json()["edition"]["name"] == "Essentials"
        r = client.post("/api/v1/ai/drafts", files={"file": ("frd.md", b"# reconcile x")})
        assert r.status_code == 403 and r.json()["feature"] == "ai_drafts"
        # leave the shared test database as it was
        for sc in client.get("/api/v1/recons/tier_a/schedules").json():
            client.delete(f"/api/v1/schedules/{sc['schedule_id']}")
        client.post("/api/v1/recons/tier_a/disable")
        use_licence("enterprise")
        for rid in before:
            client.post(f"/api/v1/recons/{rid}/enable")
