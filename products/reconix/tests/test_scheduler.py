from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def recon(workdir, example_config):
    from reconix.config.loader import load_config
    from reconix.store import repository as repo

    cfg = load_config(dict(example_config, recon_id="sched_recon"))
    repo.save_recon(cfg)
    return cfg.recon_id


def _clear_runs(recon_id):
    from sqlalchemy import delete
    from reconix.store.db import Run, session_scope

    with session_scope() as s:
        s.execute(delete(Run).where(Run.recon_id == recon_id))


def test_next_fire_times_timezone_and_skip_dates():
    from reconix.scheduler import next_fire_times

    base = datetime(2026, 12, 23, 12, 0)  # UTC
    t = next_fire_times("0 6 * * 1-5", "Africa/Lagos", base, 3, skip_dates=["2026-12-25"])
    # 06:00 Lagos = 05:00 UTC; Thu 24th, (Fri 25th skipped), Mon 28th, Tue 29th
    assert t == [datetime(2026, 12, 24, 5), datetime(2026, 12, 28, 5), datetime(2026, 12, 29, 5)]
    # DST-aware: 09:00 New York is 14:00 UTC in winter and 13:00 UTC in summer
    assert next_fire_times("0 9 * * *", "America/New_York", datetime(2026, 1, 10), 1)[0].hour == 14
    assert next_fire_times("0 9 * * *", "America/New_York", datetime(2026, 7, 10), 1)[0].hour == 13


def test_validation(recon):
    from reconix import scheduler as sch
    from reconix.store.repository import NotFound

    with pytest.raises(ValueError, match="invalid cron"):
        sch.create_schedule(recon, "61 * * * *", "UTC")
    with pytest.raises(ValueError, match="time zone"):
        sch.create_schedule(recon, "0 * * * *", "Mars/Olympus")
    with pytest.raises(NotFound):
        sch.create_schedule("not_configured", "0 * * * *", "UTC")


def test_fire_once_across_workers_overlap_and_catchup(recon):
    from reconix import scheduler as sch
    from reconix.store import repository as repo

    _clear_runs(recon)
    s = sch.create_schedule(recon, "*/10 * * * *", "Africa/Lagos", params={"region": "NG"})
    due = datetime.fromisoformat(s["next_run_at"].rstrip("Z"))

    # downtime of ~1h: two schedulers tick concurrently -> exactly one run, for the LATEST missed slot
    late = due + timedelta(minutes=55)
    out = sch.Scheduler().tick(late) + sch.Scheduler().tick(late)
    fired = [o for o in out if "run_id" in o]
    assert len(fired) == 1
    run = repo.get_run(fired[0]["run_id"])
    assert run["params"]["region"] == "NG" and run["params"]["schedule_id"] == s["schedule_id"]
    assert run["triggered_by"] == f"schedule:{s['schedule_id']}"
    after = sch.get_schedule(s["schedule_id"])
    assert datetime.fromisoformat(after["next_run_at"].rstrip("Z")) > late       # no backlog
    assert after["last_run_id"] == run["run_id"] and after["fire_count"] == 1

    # overlap=skip: previous run still QUEUED -> next slot skipped
    out = sch.Scheduler().tick(late + timedelta(minutes=10))
    assert out and "still active" in out[0]["skipped"]
    assert sch.get_schedule(s["schedule_id"])["last_outcome"].startswith("SKIPPED")

    # overlap=queue fires regardless; disable stops firing
    sch.update_schedule(s["schedule_id"], overlap="queue")
    nxt = datetime.fromisoformat(sch.get_schedule(s["schedule_id"])["next_run_at"].rstrip("Z"))
    assert "run_id" in sch.Scheduler().tick(nxt + timedelta(seconds=1))[0]
    sch.update_schedule(s["schedule_id"], enabled=False)
    assert sch.get_schedule(s["schedule_id"])["next_run_at"] is None
    assert sch.Scheduler().tick(nxt + timedelta(days=1)) == []


def test_catchup_true_fires_each_missed_slot(recon):
    from reconix import scheduler as sch

    _clear_runs(recon)
    s = sch.create_schedule(recon, "0 * * * *", "UTC", overlap="queue", catchup=True)
    due = datetime.fromisoformat(s["next_run_at"].rstrip("Z"))
    now = due + timedelta(hours=2, minutes=5)
    fired = sum(len(sch.Scheduler().tick(now)) for _ in range(5))
    assert fired == 3  # due, due+1h, due+2h
    sch.delete_schedule(s["schedule_id"])


def test_schedule_api(recon):
    from reconix.api.app import app

    c = TestClient(app)
    r = c.post(f"/api/v1/recons/{recon}/schedules", json={"cron": "30 7 * * 1-5", "timezone": "Africa/Lagos",
                                                          "params": {"run_date": "2026-11-05"},
                                                          "skip_dates": ["2026-12-25"]})
    assert r.status_code == 201, r.text
    sid = r.json()["schedule_id"]
    assert r.json()["next_run_local"].endswith("07:30:00+01:00")
    assert c.post(f"/api/v1/recons/{recon}/schedules", json={"cron": "bad"}).status_code == 422
    assert c.post("/api/v1/recons/missing/schedules", json={"cron": "0 * * * *"}).status_code == 404
    nxt = c.get(f"/api/v1/schedules/{sid}/next?n=3").json()
    assert len(nxt) == 3 and all("07:30:00+01:00" in x["local"] for x in nxt)
    assert c.put(f"/api/v1/schedules/{sid}", json={"cron": "0 8 * * *"}).json()["cron"] == "0 8 * * *"
    assert c.post(f"/api/v1/schedules/{sid}/disable").json()["enabled"] is False
    run = c.post(f"/api/v1/schedules/{sid}/trigger").json()
    assert run["status"] == "QUEUED" and run["params"]["run_date"] == "2026-11-05"
    assert any(x["schedule_id"] == sid for x in c.get(f"/api/v1/recons/{recon}/schedules").json())
    assert c.post("/api/v1/tools/cron/validate", params={"cron": "0 6 * * 1", "timezone": "Africa/Lagos"}).json()["valid"]
    assert c.delete(f"/api/v1/schedules/{sid}").status_code == 204
    assert c.get(f"/api/v1/schedules/{sid}").status_code == 404
